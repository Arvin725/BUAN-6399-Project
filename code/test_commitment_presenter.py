"""v0.4 executive disclosure rendering contract. No paid LLM calls."""
from __future__ import annotations
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app_service import historical_candidates, process_job, result, submit_job
from commitment_presenter import (build_commitment_cards, build_other_progress,
                                  coding_labels, related_historical_links, render_summary)
from research_schema import ResearchBatch, Evidence


PROMISE='Wells Fargo announced that Fargo, a new virtual assistant, is set to roll out to customers in the coming months.'
PROGRESS='Our virtual assistant Fargo, which handled nearly 600 million autonomous customer interactions in 2025, enhancing personalization and efficiency.'


def make_fake(model):
    class Fake:
        def extract(self,payload):
            evidence=[]
            for s in payload['sources']:
                text=s['text']
                if PROMISE in text:
                    evidence.append({'section_id':s['section_id'],'quote':PROMISE,'initiative':'Fargo',
                        'type':'COMMITMENT','display_summary':'預計在接下來幾個月向客戶推出 Fargo 虛擬助理',
                        'commitment':{'specificity':1,'success_metric':0,'timeframe':0,
                          'rollout':'PHASED','governance':0,'tracking':0,
                          'rationale':'The announcement describes a future rollout.'}})
                if PROGRESS in text:
                    evidence.append({'section_id':s['section_id'],'quote':PROGRESS,'initiative':'Fargo',
                        'type':'ADOPTION','display_summary':'Fargo 已投入使用並持續提供自主客戶互動服務',
                        'metric_name':'Autonomous customer interactions',
                        'metric_value':'nearly 600 million','metric_period':'2025'})
            return {'initiatives':[{'bank':'Wells Fargo','name':'Fargo','aliases':[]}],
                    'evidence':evidence}
    return Fake()


class CommitmentPresenterTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=Path(tmp.name)/'research.sqlite3'
        self.upload=Path(tmp.name)/'upload'

    def _job(self, files):
        j=submit_job(files,db=self.db,upload_root=self.upload)
        finished=process_job(j,db=self.db,extractor_factory=make_fake)
        self.assertEqual(finished['status'],'PRELIMINARY')
        return j

    def test_commitment_card_and_source_drilldown_contract(self):
        j=self._job([('News_Fargo_2022.txt',('News Details. 10/24/2022 | Share '+PROMISE).encode()),
                    ('Report_2025.txt',('2025 Annual Report. '+PROGRESS).encode())])
        batch,audit,_=result(j,self.db)
        cards=build_commitment_cards(batch,audit)
        self.assertEqual(len(cards),1)
        card=cards[0]
        self.assertEqual(card['initiative'],'Fargo')
        self.assertIn('虛擬助理',card['summary'])
        self.assertTrue(card['ai_summary'])
        self.assertEqual(card['date'],'2022-10-24')
        self.assertEqual(card['quality'],'SOURCE_SUPPORTED')
        self.assertEqual(card['coding'].rollout.value,'PHASED')
        self.assertEqual(len(card['followups']),1)
        self.assertIn('成功指標',str(coding_labels(card['coding'])))
        links=historical_candidates(j,self.db)
        self.assertEqual(len(related_historical_links(card,links)),1)
        self.assertIn('2025',links[0]['later_date'])
        # A result is not declared 'verified' merely by grouping.
        self.assertEqual(links[0]['status'],'CANDIDATE_NEEDS_REVIEW')

    def test_no_promise_does_not_misrepresent_progress_as_commitment(self):
        j=self._job([('Report_2025.txt',('2025 Annual Report. '+PROGRESS).encode())])
        batch,audit,_=result(j,self.db)
        self.assertEqual(build_commitment_cards(batch,audit),[])
        progress=build_other_progress(batch,audit)
        self.assertEqual(len(progress),1)
        self.assertEqual(progress[0]['kind'],'採用與使用')

    def test_old_records_use_source_excerpt_not_made_up_summary(self):
        record=SimpleNamespace(verbatim_quote=PROMISE)
        self.assertEqual(render_summary(record)[1],False)
        self.assertEqual(render_summary(record)[0],PROMISE)

    def test_existing_batches_without_display_summary_remain_readable(self):
        item=Evidence(evidence_id='old',document_id='doc',section_id='sec',
                      source_locator='第 1 頁',verbatim_quote=PROMISE,
                      evidence_type='COMMITMENT')
        self.assertIsNone(item.display_summary)
        self.assertEqual(render_summary(item)[1],False)

    def test_new_numeric_value_in_ai_summary_is_dropped(self):
        from research_pipeline import build_batch,prepare
        raw=('News Details. 10/24/2022 | Share '+PROMISE).encode()
        prepared=prepare([('Test.txt',raw)])
        sid=prepared.sections[0].section_id
        reply={'initiatives':[{'bank':'Wells Fargo','name':'Fargo','aliases':[]}],
               'evidence':[{'section_id':sid,'quote':PROMISE,'initiative':'Fargo',
                            'type':'COMMITMENT','display_summary':'將額外節省 95% 成本',
                            'commitment':{'specificity':1,'success_metric':0,'timeframe':0,
                            'rollout':'PHASED','governance':0,'tracking':0,'rationale':'Future rollout for customers.'}}]}
        batch,diag=build_batch(prepared,[reply],model='fake')
        self.assertEqual(len(batch.evidence),1)
        self.assertIsNone(batch.evidence[0].display_summary)
        self.assertIn('DISPLAY_SUMMARY_UNSUPPORTED',[x['code'] for x in diag['issues']])


if __name__=='__main__':unittest.main()
