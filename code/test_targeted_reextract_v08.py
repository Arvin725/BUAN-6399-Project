"""v0.8 end-to-end, offline source-grounded targeted re-extraction tests.

Uses the real ingestion/parser, original sqlite checkpoints and validation;
only LLM network responses are replaced by deterministic local fakes.
"""
from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

from app_service import (
    AppError, authorize_repair_retry, connect, historical_candidates,
    list_repairs, process_job, process_repair, repair_candidates, repair_info,
    result, retry_repair, submit_job, submit_repair,
)

BANK = "Northstar Bank"
PRODUCT = "Atlas AI Assistant"
PROMISE = "Northstar Bank plans to launch Atlas AI Assistant in 2024."
OUTCOME = "Atlas AI Assistant handled nearly 25 million customer interactions in 2025."
ANOTHER = "Atlas AI Assistant processed 18 million service requests in 2025."


class FirstPass:
    def extract(self, payload):
        text = payload['sources'][0]['text']
        sid = payload['sources'][0]['section_id']
        facts = []
        if PROMISE in text:
            facts.append({"section_id": sid, "quote": PROMISE,
                          "initiative": PRODUCT, "type": "COMMITMENT",
                          "commitment": {"specificity": 2, "success_metric": 0,
                                         "timeframe": 2, "rollout": "UNCLEAR",
                                         "governance": 0, "tracking": 0,
                                         "rationale": "Identifies planned AI Assistant launch year."}})
        return {"initiatives": [{"name": PRODUCT, "bank": BANK, "aliases": []}]
                if PRODUCT in text else [], "evidence": facts}


class Recover:
    calls = 0
    def __init__(self, *, quote=OUTCOME, fail=False):
        self.quote = quote
        self.fail = fail

    def extract(self, payload):
        Recover.calls += 1
        if self.fail:
            raise RuntimeError("simulated API outage")
        src = payload['sources'][0]
        assert self.quote in src['text']
        assert payload['focus']
        return {"initiatives": [{"name": PRODUCT, "bank": BANK, "aliases": []}],
                "evidence": [{"section_id": src['section_id'], "quote": self.quote,
                              "initiative": PRODUCT, "type": "ADOPTION",
                              "metric_name": "Autonomous interactions",
                              "metric_value": "25 million" if self.quote == OUTCOME else "18 million",
                              "metric_unit": "interactions",
                              "metric_period": "2025"}]}


class TargetedRepairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.db = root/'research.sqlite3'
        self.uploads = root/'uploads'
        Recover.calls = 0

    def run_job(self, name, text):
        jid = submit_job([(name, text.encode('utf-8'))], db=self.db,
                         upload_root=self.uploads, max_calls=5)
        out = process_job(jid, db=self.db, extractor_factory=lambda m: FirstPass())
        self.assertEqual(out['status'], 'PRELIMINARY')
        return jid

    def newer(self, extra=''):
        return self.run_job('2025.txt', f'November 6, 2025\n{BANK} releases financial information. '
                             f'{OUTCOME} {extra}')

    def older(self):
        return self.run_job('2022.txt',f'November 6, 2022\n{PROMISE}')

    def test_repair_persists_new_evidence_and_generates_historical_candidates(self):
        early = self.older()
        late = self.newer()
        self.assertEqual(historical_candidates(late,self.db), [])
        initial, _, _ = result(late,self.db)
        self.assertFalse(initial.evidence)
        gaps = repair_candidates(late,self.db)
        self.assertTrue(any('25 million' in x['excerpt'] for x in gaps))
        selected = [x['section_id'] for x in gaps if '25 million' in x['excerpt']][:1]
        rid = submit_repair(late, selected, db=self.db)
        self.assertEqual(repair_info(rid,self.db)['status'],'QUEUED')
        self.assertEqual(result(late,self.db)[2]['research_revision'],0)
        out = process_repair(rid,db=self.db,extractor_factory=lambda m: Recover())
        self.assertEqual(out['status'],'COMPLETE')
        self.assertEqual(out['new_evidence'],1)
        self.assertEqual(Recover.calls,1)
        updated, audit, diag = result(late,self.db)
        self.assertEqual(diag['research_revision'],1)
        self.assertTrue(any(e.verbatim_quote==OUTCOME for e in updated.evidence))
        self.assertEqual(repair_candidates(late,self.db), [])
        self.assertTrue(historical_candidates(late,self.db))
        self.assertFalse(audit['blocked_ids'])
        # Source-of-truth initial output is immutable, even after repair.
        with connect(self.db) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM app_batches WHERE job_id=?',(late,)).fetchone()[0],1)
            original = con.execute('SELECT batch_json FROM app_batches WHERE job_id=?',(late,)).fetchone()[0]
            self.assertEqual(__import__('json').loads(original)['evidence'], [])
            self.assertEqual(con.execute('SELECT COUNT(*) FROM app_batch_revisions').fetchone()[0],1)
            self.assertEqual(con.execute('SELECT COUNT(*) FROM app_chunks WHERE job_id=?',(late,)).fetchone()[0],1)

    def test_invalid_input_and_duplicate_inflight_do_not_call_api(self):
        job = self.newer()
        with self.assertRaises(AppError):
            submit_repair(job,['arbitrary'],db=self.db)
        with self.assertRaises(AppError):
            submit_repair(job,[],db=self.db)
        source = repair_candidates(job,self.db)[0]['section_id']
        rid = submit_repair(job,[source],db=self.db)
        with self.assertRaisesRegex(AppError, 'already queued'):
            submit_repair(job,[source],db=self.db)
        self.assertEqual(Recover.calls,0)
        self.assertEqual(repair_info(rid,self.db)['api_attempts'],0)

    def test_failed_attempt_requires_explicit_additional_authorization(self):
        job = self.newer()
        rid = submit_repair(job,[repair_candidates(job,self.db)[0]['section_id']],db=self.db)
        with self.assertRaisesRegex(RuntimeError, 'simulated API outage'):
            process_repair(rid,db=self.db,extractor_factory=lambda m: Recover(fail=True))
        self.assertEqual(result(job,self.db)[2]['research_revision'],0)
        self.assertEqual(repair_info(rid,self.db)['api_attempts'],1)
        with self.assertRaises(AppError):
            retry_repair(rid,db=self.db)
        self.assertEqual(authorize_repair_retry(rid,1,db=self.db),2)
        self.assertEqual(process_repair(rid,db=self.db,extractor_factory=lambda m: Recover())['status'],'COMPLETE')
        self.assertEqual(Recover.calls,2)
        self.assertEqual(repair_info(rid,self.db)['api_attempts'],2)

    def test_no_new_evidence_leaves_original_intact(self):
        job = self.newer()
        rid = submit_repair(job,[repair_candidates(job,self.db)[0]['section_id']],db=self.db)
        class Empty:
            def extract(self,payload):
                return {'initiatives': [], 'evidence': []}
        out = process_repair(rid,db=self.db,extractor_factory=lambda m: Empty())
        self.assertEqual(out['status'],'NO_NEW_EVIDENCE')
        self.assertEqual(result(job,self.db)[2]['research_revision'],0)
        self.assertFalse(result(job,self.db)[0].evidence)

    def test_subsequent_repair_revision_keeps_previous_evidence(self):
        job = self.newer(ANOTHER)
        sec = repair_candidates(job,self.db)[0]['section_id']
        r1 = submit_repair(job,[sec],db=self.db)
        process_repair(r1,db=self.db,extractor_factory=lambda m: Recover(quote=OUTCOME))
        missing = repair_candidates(job,self.db)
        self.assertTrue(any('18 million' in x['excerpt'] for x in missing))
        r2 = submit_repair(job,[missing[0]['section_id']],db=self.db)
        result2 = process_repair(r2,db=self.db,extractor_factory=lambda m: Recover(quote=ANOTHER))
        self.assertEqual(result2['revision'],2)
        current,_,_ = result(job,self.db)
        self.assertEqual(len(current.evidence),2)
        self.assertEqual({e.verbatim_quote for e in current.evidence}, {OUTCOME,ANOTHER})
        with connect(self.db) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM app_batch_revisions').fetchone()[0],2)

    def test_ui_has_permission_gate_and_preserves_main_navigation(self):
        source = (Path(__file__).resolve().parents[1]/'demo'/'research_workbench.py').read_text('utf-8')
        tree = ast.parse(source)
        methods = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        self.assertIn('render_targeted_repair',methods)
        self.assertIn('show_result',methods)
        self.assertIn('workbench',methods)
        self.assertIn('consent = st.checkbox',source)
        self.assertIn('render_targeted_repair(jid, recall_screen)',source)

    def test_real_targeted_repair_panel_no_unapproved_request(self):
        from test_ui_runtime_v05 import FakeStreamlit
        source = (Path(__file__).resolve().parents[1]/'demo'/'research_workbench.py').read_text('utf-8')
        parsed = ast.parse(source)
        nodes = [node for node in parsed.body
                 if isinstance(node, ast.FunctionDef) and node.name == 'render_targeted_repair']
        self.assertEqual(len(nodes),1)
        class QuietUI(FakeStreamlit):
            def __getattr__(self, name):
                if name == 'multiselect':
                    return lambda label, options, **kwargs: kwargs['default']
                if name == 'checkbox':
                    return lambda *args, **kwargs: False
                return super().__getattr__(name)
        fake = QuietUI()
        called = []
        ctx = {'st':fake, 'REPAIR_LIMIT':5,
               'list_repairs': lambda job: [],
               'submit_repair': lambda *args: called.append(args),
               'start_repair_worker': lambda *args: called.append(args)}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'actual-targeted-ui', 'exec'),ctx)
        report={'potential_gaps':[{'section_id':'s1','initiative':'Atlas AI Assistant',
                    'source_locator':'Page 2','excerpt':'Atlas AI Assistant handled 25 million interactions'}]}
        ctx['render_targeted_repair']('test-job',report)
        self.assertEqual(called, [], 'Rendering the UI must never initiate paid API calls')

    def test_older_date_parser_checkpoint_remains_repairable(self):
        # Older installed code did not resolve an article's release date.
        # Newer code must keep the original prompt hash and not alter the
        # paid model input when doing a targeted merge.
        from unittest.mock import patch
        import research_pipeline
        with patch.object(research_pipeline, 'publication_date', return_value=None):
            job = self.newer()
        self.assertIsNone(result(job,self.db)[0].documents[0].publication_date)
        rid = submit_repair(job,[repair_candidates(job,self.db)[0]['section_id']],db=self.db)
        out = process_repair(rid,db=self.db,extractor_factory=lambda m: Recover())
        self.assertEqual(out['status'],'COMPLETE')
        self.assertIsNone(result(job,self.db)[0].documents[0].publication_date)

    def test_bank_name_not_mistaken_for_product_mention(self):
        from research_quality import _named_product
        from research_schema import Initiative
        init = Initiative(initiative_id='test', bank_name='Wells Fargo & Company',
                          canonical_name='Fargo')
        self.assertFalse(_named_product('Wells Fargo reported 20 million dollars in loan revenue.',init))
        self.assertFalse(_named_product('Wells Fargo & Company reported 20 million dollars in 2025.',init))
        self.assertTrue(_named_product('Wells Fargo reported its Fargo virtual assistant handled 20 million requests.',init))

    def test_real_wells_fargo_pdfs_repaired_without_full_reanalysis(self):
        # This is an integration check with source parsing of original PDFs.
        # It intentionally uses a fake extractor; no external API is called.
        source_dir = Path(__file__).resolve().parents[1] / 'data' / 'Wells_Fargo'
        files = [(x.name,x.read_bytes()) for x in sorted(source_dir.glob('*.pdf'))]
        if len(files) != 2:
            self.skipTest('Two Wells Fargo PDFs are not present')
        class RealInitial:
            def extract(self, payload):
                evidence, initiatives = [], []
                for sec in payload['sources']:
                    content = sec['text']
                    if 'Fargo, a new virtual assistant set to roll out' in content:
                        quoted = content[content.index('Fargo, a new virtual assistant set to roll out'):]
                        quoted = quoted[:quoted.index('banking experience.')+len('banking experience.')]
                        evidence.append({'section_id':sec['section_id'], 'quote':quoted,
                                         'initiative':'Fargo', 'type':'COMMITMENT',
                                         'commitment':{'specificity':2, 'success_metric':0, 'timeframe':1,
                                                       'rollout':'PHASED','governance':0,'tracking':0,
                                                       'rationale':'Published future virtual assistant rollout.'}})
                    if 'virtual assistant Fargo' in content or 'Fargo, a new virtual assistant' in content:
                        name = ('Wells Fargo & Company' if 'Fargo, a new virtual assistant' in content
                                else 'Wells Fargo')
                        initiatives.append({'name':'Fargo','bank':name,'aliases':[]})
                return {'initiatives':initiatives, 'evidence':evidence}
        class RealRepair:
            def extract(self,payload):
                source = payload['sources'][0]
                quote = ('our virtual assistant Fargo, which handled nearly '
                         '600 million autonomous customer interactions in 2025')
                assert quote in source['text']
                return {'initiatives':[{'name':'Fargo','bank':'Wells Fargo','aliases':[]}],
                        'evidence':[{'section_id':source['section_id'], 'quote':quote,
                                     'initiative':'Fargo', 'type':'ADOPTION',
                                     'metric_name':'autonomous customer interactions',
                                     'metric_value':'nearly 600 million', 'metric_unit':'interactions',
                                     'metric_period':'2025'}]}
        job = submit_job(files,db=self.db,upload_root=self.uploads,max_calls=100)
        info = process_job(job,db=self.db,extractor_factory=lambda m: RealInitial())
        self.assertEqual(info['calls'],84)
        self.assertEqual(len(historical_candidates(job,self.db)),0)
        gaps = repair_candidates(job,self.db)
        relevant = [gap['section_id'] for gap in gaps
                    if '600 million autonomous customer interactions' in gap['excerpt']]
        self.assertTrue(relevant, 'Recall screen must prioritize Fargo usage, not unrelated bank metrics')
        rid = submit_repair(job,relevant[:1],db=self.db)
        outcome = process_repair(rid,db=self.db,extractor_factory=lambda m: RealRepair())
        self.assertEqual(outcome['status'],'COMPLETE')
        self.assertEqual(outcome['new_evidence'],1)
        self.assertEqual(len(historical_candidates(job,self.db)),1)

if __name__=='__main__':
    unittest.main()
