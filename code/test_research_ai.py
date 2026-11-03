#!/usr/bin/env python3
"""Offline regression tests for source-grounded AI retrieval and draft linking."""
from __future__ import annotations
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_ai as ai
import review_store as rs

class FakeResponses:
    def __init__(self,links=None,answer='According to the source, use increased [S1].'):
        self.links=links or []
        self.answer=answer
        self.calls=[]
    def parse(self,**kwargs):
        self.calls.append(('parse',kwargs))
        return SimpleNamespace(output_parsed=SimpleNamespace(links=self.links))
    def create(self,**kwargs):
        self.calls.append(('create',kwargs))
        return SimpleNamespace(output_text=self.answer)

class AIResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture=Path(__file__).resolve().parents[1]/'output'/'research.sqlite3'
        if not cls.fixture.exists():
            raise unittest.SkipTest('An imported sample research.sqlite3 is needed for full offline tests.')
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Path(self.tmp.name)/'research.sqlite3'
        shutil.copy2(self.fixture,self.db)
        rs.initialize(self.db)
        ai.initialize(self.db)
    def tearDown(self):
        self.tmp.cleanup()

    def test_01_existing_verified_claims(self):
        vals=ai.corpus(self.db,'BAC_CASHPRO_CHAT',False)
        self.assertEqual(len(vals),10)
        self.assertTrue(all(v['status']=='APPROVED' for v in vals))
    def test_02_preliminary_included_only_on_request(self):
        self.assertEqual(ai.corpus(self.db,'CITI_DIRECT_COMMERCIAL',False),[])
        docs=ai.corpus(self.db,'CITI_DIRECT_COMMERCIAL',True)
        self.assertGreaterEqual(len(docs),20)
        self.assertTrue(any(d['status']=='PENDING_HUMAN_REVIEW' for d in docs))
    def test_03_only_selected_initiative(self):
        docs=ai.corpus(self.db,'BAC_CASHPRO_CHAT',True)
        self.assertTrue(all(x['initiative_id']=='BAC_CASHPRO_CHAT' for x in docs))
    def test_04_retrieve_relevant_evidence(self):
        res=ai.retrieve(self.db,'CashPro Chat adoption usage 21 percent','BAC_CASHPRO_CHAT',False)
        self.assertGreaterEqual(len(res),1)
        self.assertTrue(any('21%' in c.get('kpi','') or '21%' in c.get('quote','') for c in res))
    def test_05_unreviewed_sources_for_unanalyzed_bank(self):
        docs=ai.corpus(self.db,'WF_FARGO_ASSISTANT',True)
        self.assertGreater(len(docs),0)
        self.assertTrue(all(d['status']=='UNVERIFIED_SOURCE_EXCERPT' for d in docs))
    def test_06_empty_evidence_skips_api(self):
        fake=SimpleNamespace(responses=FakeResponses())
        out=ai.ask_ai(self.db,'No support for Quokka Purple 991232323', 'CITI_TOKEN_SERVICES',False,client=fake)
        self.assertFalse(out['model_called'])
        self.assertEqual(fake.responses.calls,[])
    def test_07_cited_answers_use_grounded_context(self):
        fake=SimpleNamespace(responses=FakeResponses())
        out=ai.ask_ai(self.db,'CashPro Chat adoption 21%','BAC_CASHPRO_CHAT',False,client=fake)
        self.assertTrue(out['model_called'])
        self.assertTrue(out['sources'])
        self.assertTrue(all(d['status']=='APPROVED' for d in out['sources']))
        self.assertIn('[S1]',out['answer'])
        kind,kwargs=fake.responses.calls[0]
        self.assertEqual(kind,'create')
        self.assertIn('SOURCE',kwargs['input'])
        self.assertFalse(kwargs['store'])
    def test_08_undefined_citations_warn(self):
        fake=SimpleNamespace(responses=FakeResponses(answer='Not supported [S99].'))
        out=ai.ask_ai(self.db,'CashPro Chat adoption','BAC_CASHPRO_CHAT',False,client=fake)
        self.assertIn('來源標記',out['answer'])
    def test_09_candidate_pairs_are_chronological(self):
        pairs=ai.candidate_pairs(self.db,'CITI_DIRECT_COMMERCIAL')
        self.assertGreater(len(pairs),0)
        for a,b in pairs:
            self.assertLess(a.get('publication_date') or a.get('document_date'),b.get('publication_date') or b.get('document_date'))
            self.assertNotEqual(a['document'],b['document'])
            self.assertNotEqual(a['claim_id'],b['claim_id'])
    def test_10_matched_official_pairs_excluded(self):
        pairs=ai.candidate_pairs(self.db,'BAC_CASHPRO_CHAT')
        with closing(sqlite3.connect(self.db)) as c:
            official=set(c.execute('SELECT baseline_claim_id,followup_claim_id FROM matches').fetchall())
        self.assertFalse(any((a['claim_id'],b['claim_id']) in official for a,b in pairs))
    def test_11_unexpected_llm_pair_rejected(self):
        bogus=SimpleNamespace(baseline_claim_id='bad',followup_claim_id='another',
                              relationship='direct',reason='The same bank is involved so I assume causality')
        fake=SimpleNamespace(responses=FakeResponses(links=[bogus]))
        out=ai.suggest_links(self.db,'CITI_DIRECT_COMMERCIAL',client=fake)
        self.assertEqual(out['added'],0)
    def test_12_valid_llm_pair_is_saved_preliminary(self):
        a,b=ai.candidate_pairs(self.db,'CITI_DIRECT_COMMERCIAL')[0]
        suggestion=SimpleNamespace(baseline_claim_id=a['claim_id'],followup_claim_id=b['claim_id'],
                        relationship='related',reason='Same initiative, later sourced use measurement; no causal link inferred.')
        fake=SimpleNamespace(responses=FakeResponses(links=[suggestion]))
        with closing(sqlite3.connect(self.db)) as c:
            before=(c.execute('SELECT COUNT(*) FROM claims').fetchone()[0],
                    c.execute('SELECT COUNT(*) FROM matches').fetchone()[0],
                    c.execute('SELECT COUNT(*) FROM human_review_events').fetchone()[0])
        out=ai.suggest_links(self.db,'CITI_DIRECT_COMMERCIAL',client=fake)
        self.assertEqual(out['added'],1)
        stored=ai.get_preliminary_links(self.db,'CITI_DIRECT_COMMERCIAL')
        self.assertEqual(len(stored),1)
        self.assertEqual(stored[0]['status'],'PRELIMINARY_AI_SUGGESTION')
        with closing(sqlite3.connect(self.db)) as c:
            after=(c.execute('SELECT COUNT(*) FROM claims').fetchone()[0],
                    c.execute('SELECT COUNT(*) FROM matches').fetchone()[0],
                    c.execute('SELECT COUNT(*) FROM human_review_events').fetchone()[0])
        self.assertEqual(before,after)
        self.assertEqual(ai.suggest_links(self.db,'CITI_DIRECT_COMMERCIAL',client=fake)['added'],0)
    def test_13_no_api_if_no_pair(self):
        fake=SimpleNamespace(responses=FakeResponses())
        out=ai.suggest_links(self.db,'USB_AVVANCE',client=fake)
        self.assertEqual(out['added'],0)
        self.assertEqual(fake.responses.calls,[])
    def test_14_chinese_retrieval(self):
        res=ai.retrieve(self.db,'CashPro Chat 客戶使用成長率','BAC_CASHPRO_CHAT',True)
        self.assertGreater(len(res),0)

if __name__=='__main__':
    unittest.main(verbosity=2)
