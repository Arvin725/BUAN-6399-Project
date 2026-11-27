"""Offline regression tests for jobs contracts."""
from __future__ import annotations


# --- Commitment Presenter ---
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from jobs import historical_candidates, process_job, result, submit_job
from jobs import build_commitment_cards, build_other_progress, coding_labels, related_historical_links, render_summary
from models import ResearchBatch, Evidence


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
                    ('Report_2025.txt',('2025 Annual Report. Wells Fargo. '+PROGRESS).encode())])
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
        j=self._job([('Report_2025.txt',('2025 Annual Report. Wells Fargo. '+PROGRESS).encode())])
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
        from extraction import build_batch, prepare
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


# --- App Service ---
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import extraction as research_pipeline
from jobs import AppError, add_review, approved_dataset, authorize_next_stage, connect, historical_candidates, job_info, latest_reviews, list_jobs, process_job, result, submit_job


def make_llm(model: str):
    class SourceGroundedFake:
        def extract(self, payload):
            source = payload["sources"][0]
            content, section_id = source["text"], source["section_id"]
            initiatives = ([{"name":"Atlas AI Assistant","bank":"Northstar Bank","aliases":[]}]
                           if "Atlas AI Assistant" in content else [])
            evidence=[]
            commitment = "Northstar Bank plans to launch Atlas AI Assistant in 2024."
            deployment = "Northstar Bank confirms that Atlas AI Assistant has launched."
            if commitment in content:
                evidence.append({"section_id":section_id,"quote":commitment,
                                 "initiative":"Atlas AI Assistant","type":"COMMITMENT",
                                 "commitment":{"specificity":1,"success_metric":0,"timeframe":2,
                                               "rollout":"UNCLEAR","governance":0,"tracking":0,
                                               "rationale":"A future date-specific launch is promised."}})
            if deployment in content:
                evidence.append({"section_id":section_id,"quote":deployment,
                                 "initiative":"Atlas AI Assistant","type":"DEPLOYMENT"})
            return {"initiatives":initiatives,"evidence":evidence}
    return SourceGroundedFake()


class AppServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.db = root / "research.sqlite3"
        self.uploads = root / "uploads"

    def submit(self, filename, data, **options):
        return submit_job([(filename,data)],db=self.db,upload_root=self.uploads,**options)

    def run_fake(self, job):
        return process_job(job,db=self.db,extractor_factory=make_llm)

    def test_new_document_persistence_human_review_and_history(self):
        older = (b"November 5, 2023\nNorthstar Bank announced Atlas AI Assistant. "
                 b"Northstar Bank plans to launch Atlas AI Assistant in 2024.")
        later = (b"November 6, 2025\nNorthstar Bank confirms that Atlas AI Assistant "
                 b"has launched.")
        j1 = self.submit("northstar_2023.txt",older)
        self.assertEqual(self.run_fake(j1)["status"],"PRELIMINARY")
        batch,audit,diag = result(j1,self.db)
        self.assertEqual(len(batch.coding),1)
        self.assertEqual(len(batch.evidence),1)
        self.assertFalse(audit["blocked_ids"])
        self.assertTrue(diag["full_document_scan_attempted"])
        self.assertEqual(job_info(j1,self.db)["completed_chunks"],1)
        # A new invocation loads results from SQLite, without any JSON files.
        self.assertTrue(result(j1,self.db)[0].evidence[0].verbatim_quote.startswith("Northstar Bank plans"))
        j2 = self.submit("northstar_2025.txt",later)
        self.assertEqual(self.run_fake(j2)["status"],"PRELIMINARY")
        candidates = historical_candidates(j2,self.db)
        self.assertTrue(candidates)
        candidate = candidates[0]
        self.assertEqual(candidate["earlier_job"],j1)
        self.assertEqual(candidate["later_job"],j2)
        self.assertEqual(candidate["status"],"CANDIDATE_NEEDS_REVIEW")
        self.assertEqual(len(list_jobs(self.db)),2)
        with self.assertRaisesRegex(AppError,"requires a supporting rationale"):
            add_review(j2,target_type="CROSS_LINK",target_id=candidate["candidate_id"],
                       decision="CORRECT",reviewer="analyst1",db=self.db)
        ev = batch.evidence[0]
        coding = batch.coding[0]
        self.assertEqual(approved_dataset(self.db),[])
        add_review(j1,target_type="EVIDENCE",target_id=ev.evidence_id,
                   decision="CORRECT",reviewer="analyst1",db=self.db)
        self.assertEqual(approved_dataset(self.db),[])
        add_review(j1,target_type="CODING",target_id=coding.coding_id,
                   decision="CORRECT",reviewer="analyst1",db=self.db)
        approved=approved_dataset(self.db)
        self.assertEqual(len(approved),1)
        self.assertEqual(approved[0]["outcome_status"],"NOT_ASSESSED")
        add_review(j2,target_type="CROSS_LINK",target_id=candidate["candidate_id"],
                   decision="CORRECT",reviewer="analyst1",rationale="Same assistant, later public deployment.",db=self.db)
        self.assertEqual(approved_dataset(self.db)[0]["outcome_status"],"NOT_ASSESSED")
        later_ev=result(j2,self.db)[0].evidence[0]
        add_review(j2,target_type="EVIDENCE",target_id=later_ev.evidence_id,
                   decision="CORRECT",reviewer="analyst1",db=self.db)
        self.assertEqual(approved_dataset(self.db)[0]["outcome_status"],"DEPLOYMENT_FOLLOWUP")
        add_review(j1,target_type="EVIDENCE",target_id=ev.evidence_id,
                   decision="UNCERTAIN",reviewer="analyst2",db=self.db)
        self.assertEqual(approved_dataset(self.db),[])
        self.assertEqual(latest_reviews(j1,self.db)[("EVIDENCE",ev.evidence_id)]["decision"],"UNCERTAIN")
        with connect(self.db) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM app_batches").fetchone()[0],2)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM app_reviews").fetchone()[0],5)

    def test_resume_only_recomputes_missing_chunks(self):
        text=("November 5, 2023\n"+"A generic corporate report section. "*15).encode("utf-8")
        calls=[]
        class Flaky:
            def extract(self,payload):
                calls.append(payload["instruction"])
                if len(calls)==2:
                    raise RuntimeError("simulated API interruption")
                return {"initiatives":[],"evidence":[]}
        class Good:
            def extract(self,payload):
                calls.append(payload["instruction"])
                return {"initiatives":[],"evidence":[]}
        with patch.object(research_pipeline,"MAX_CHUNK_CHARS",160):
            job=self.submit("long.txt",text)
            with self.assertRaisesRegex(RuntimeError,"simulated API interruption"):
                process_job(job,db=self.db,extractor_factory=lambda model:Flaky())
            self.assertEqual(job_info(job,self.db)["status"],"FAILED")
            with connect(self.db) as con:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM app_chunks").fetchone()[0],1)
            self.assertEqual(process_job(job,db=self.db,extractor_factory=lambda model:Good())["status"],"PRELIMINARY")
        self.assertEqual(sum("Chunk 1 of" in c for c in calls),1)
        self.assertEqual(job_info(job,self.db)["completed_chunks"],job_info(job,self.db)["total_chunks"])

    def test_long_document_pauses_then_resumes_in_approved_stages(self):
        """Budget must stop requests, save chunks, and resume same job without loss."""
        data = ("November 5, 2023\n" + "Generic annual-report disclosure. " * 50).encode()
        calls = []
        class Fake:
            def extract(self, payload):
                calls.append(payload["instruction"])
                return {"initiatives": [], "evidence": []}
        with patch.object(research_pipeline, "MAX_CHUNK_CHARS", 160):
            job = self.submit("large.txt", data, max_calls=2)
            first = process_job(job, db=self.db, extractor_factory=lambda model: Fake())
            self.assertEqual(first["status"], "PAUSED")
            self.assertEqual(job_info(job, self.db)["completed_chunks"], 2)
            self.assertEqual(job_info(job, self.db)["api_attempts"], 2)
            with self.assertRaisesRegex(AppError, "No completed research batch"):
                result(job, self.db)
            # No unapproved API request is made, even if the worker is manually invoked.
            second = process_job(job, db=self.db, extractor_factory=lambda model: Fake())
            self.assertEqual(second["status"], "PAUSED")
            self.assertEqual(len(calls), 2)
            with self.assertRaisesRegex(AppError, "Job not found"):
                authorize_next_stage("missing", 1, db=self.db)
            with self.assertRaises(AppError):
                authorize_next_stage(job, 0, db=self.db)
            while job_info(job,self.db)["status"] == "PAUSED":
                before = job_info(job, self.db)["api_attempts"]
                authorize_next_stage(job, 2, db=self.db)
                self.assertEqual(job_info(job,self.db)["status"],"QUEUED")
                output=process_job(job, db=self.db, extractor_factory=lambda model: Fake())
                self.assertLessEqual(job_info(job,self.db)["api_attempts"] - before, 2)
            self.assertEqual(output["status"], "PRELIMINARY")
            self.assertEqual(job_info(job, self.db)["completed_chunks"], job_info(job, self.db)["total_chunks"])
            self.assertEqual(len(calls), job_info(job, self.db)["total_chunks"])
            self.assertEqual(len(set(calls)), len(calls))
            self.assertTrue(result(job, self.db)[2]["full_document_scan_attempted"])

    def test_failed_attempt_counts_against_authorization(self):
        class Broken:
            def extract(self, payload):
                raise RuntimeError("API failed")
        job = self.submit("failed.txt", b"November 5, 2023\nSome arbitrary text.", max_calls=1)
        with self.assertRaisesRegex(RuntimeError,"API failed"):
            process_job(job,db=self.db,extractor_factory=lambda model: Broken())
        state=job_info(job,self.db)
        self.assertEqual(state["status"],"FAILED")
        self.assertEqual(state["api_attempts"],1)
        self.assertEqual(state["completed_chunks"],0)
        # User must approve more calls; no completed source data is fabricated.
        authorize_next_stage(job,1,db=self.db)
        self.assertEqual(job_info(job,self.db)["max_calls"],2)
        final=process_job(job,db=self.db,extractor_factory=make_llm)
        self.assertEqual(final["status"],"PRELIMINARY")
        self.assertEqual(job_info(job,self.db)["api_attempts"],2)

    def test_existing_database_gets_attempt_counter_without_deleting_data(self):
        with connect(self.db) as con:
            con.execute("CREATE TABLE app_jobs(job_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, "
                        "updated_at TEXT NOT NULL,status TEXT NOT NULL,files_json TEXT NOT NULL,"
                        "model TEXT NOT NULL,max_calls INTEGER NOT NULL,total_chunks INTEGER NOT NULL "
                        "DEFAULT 0,completed_chunks INTEGER NOT NULL DEFAULT 0,error_message TEXT,batch_id TEXT)")
            con.execute("INSERT INTO app_jobs(job_id,created_at,updated_at,status,files_json,model,max_calls,"
                        "total_chunks,completed_chunks) VALUES(?,?,?,?,?,?,?,?,?)",
                        ("old_job","2026-11-03","2026-11-03","FAILED","[]","model",30,5,2))
        state=job_info("old_job",self.db)
        self.assertEqual(state["completed_chunks"],2)
        self.assertEqual(state["api_attempts"],2)

    def test_wrong_bank_duplicate_uploads_and_legacy_tables(self):
        with connect(self.db) as con:
            con.execute("CREATE TABLE claims(id TEXT PRIMARY KEY)")
            con.execute("INSERT INTO claims VALUES ('old-record')")
        old=b"November 5, 2023\nNorthstar Bank plans to launch Atlas AI Assistant in 2024."
        newer=b"November 6, 2025\nOther Bank confirms that Atlas AI Assistant has launched."
        a=self.submit("old.txt",old)
        self.run_fake(a)
        b=self.submit("new.txt",newer)
        self.run_fake(b)
        self.assertEqual(historical_candidates(b,self.db),[])
        with self.assertRaises(AppError):
            submit_job([("a.txt",old),("b.txt",old)],db=self.db,upload_root=self.uploads)
        with connect(self.db) as con:
            self.assertEqual(con.execute("SELECT id FROM claims").fetchone()[0],"old-record")


# --- Display Summaries ---
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from jobs import process_job, result, submit_job
from jobs import attach_display_summaries, load_display_summaries, summarize_existing_job

class FakeSummaryClient:
    def __init__(self,extra_number=False):
        self.calls=0
        self.extra_number=extra_number
        self.responses=self
    def create(self,**kwargs):
        self.calls+=1
        items=json.loads(kwargs['input'])
        summary='將節省 99% 作業成本' if self.extra_number else '計畫向客戶推出 Fargo 虛擬助理'
        return SimpleNamespace(output_text=json.dumps({'items':[
             {'id':i['id'],'summary':summary} for i in items]},ensure_ascii=False))

class DisplaySummariesTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=Path(tmp.name)/'db.sqlite3'
        self.root=Path(tmp.name)/'files'
        job=submit_job([('news2022.txt',('News Details 10/24/2022 | Share '+PROMISE).encode())],
                       db=self.db,upload_root=self.root)
        process_job(job,db=self.db,extractor_factory=make_fake)
        self.job=job

    def test_old_batch_summary_cached_without_modifying_immutable_batch(self):
        from jobs import connect
        batch,_,_=result(self.job,self.db)
        # Simulate a legacy record without per-evidence Chinese summary.
        with connect(self.db) as con:
            row=con.execute('SELECT batch_json FROM app_batches WHERE job_id=?',(self.job,)).fetchone()
            p=json.loads(row['batch_json'])
            for ev in p['evidence']:ev.pop('display_summary',None)
            con.execute('UPDATE app_batches SET batch_json=? WHERE job_id=?',(json.dumps(p),self.job))
        batch,_,_=result(self.job,self.db)
        self.assertIsNone(batch.evidence[0].display_summary)
        client=FakeSummaryClient()
        self.assertEqual(summarize_existing_job(self.job,batch,'fake',db=self.db,client=client),1)
        self.assertEqual(client.calls,1)
        reloaded,_,_=result(self.job,self.db)
        self.assertIsNone(reloaded.evidence[0].display_summary)
        self.assertEqual(attach_display_summaries(reloaded,self.job,self.db),1)
        self.assertIn('推出 Fargo',reloaded.evidence[0].display_summary)
        self.assertEqual(summarize_existing_job(self.job,reloaded,'fake',db=self.db,client=client),0)
        self.assertEqual(client.calls,1)

    def test_bad_numbers_never_get_cached(self):
        from jobs import connect
        batch,_,_=result(self.job,self.db)
        with connect(self.db) as con:
            row=con.execute('SELECT batch_json FROM app_batches WHERE job_id=?',(self.job,)).fetchone()
            p=json.loads(row['batch_json'])
            for ev in p['evidence']:ev.pop('display_summary',None)
            con.execute('UPDATE app_batches SET batch_json=? WHERE job_id=?',(json.dumps(p),self.job))
        batch,_,_=result(self.job,self.db)
        client=FakeSummaryClient(extra_number=True)
        self.assertEqual(summarize_existing_job(self.job,batch,'fake',db=self.db,client=client),0)
        self.assertEqual(load_display_summaries(self.job,self.db),{})


# --- Analysis Budget ---
import os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from bs4 import BeautifulSoup
from jobs import plan_calls
from jobs import validate_job_files, submit_job, job_info, process_job
from extraction import prepare
from legacy_ui_pages import analyze_page
from test_ui import WidgetDouble

class Upload:
    def __init__(self,name,raw): self.name=name; self.raw=raw; self.size=len(raw)
    def getvalue(self): return self.raw

class BudgetTests(unittest.TestCase):
    def test_plan_bounds(self):
        for n,total,stage,stages,feasible in [(1,2,2,1,True),(83,92,92,1,True),(100,110,100,1,True),(101,112,100,2,True),(280,300,100,3,True),(301,300,100,4,False)]:
            p=plan_calls(n);self.assertEqual((p.recommended_total,p.recommended_stage,p.stages,p.feasible),(total,stage,stages,feasible))
        self.assertEqual(plan_calls(20,5).recommended_stage,5)
        self.assertFalse(plan_calls(20,5).feasible)

    def test_preview_matches_actual_worker_calls(self):
        inputs=[('Bank® disclosure.txt',b'Bank public disclosure. ' * 1000),('other.txt',b'Another public disclosure.'*1000)]
        expected=len(prepare([(n,b) for n,b,_ in validate_job_files(inputs)]).call_groups)
        class FakeExtractor:
            def __init__(self): self.calls=0
            def extract(self,payload): self.calls+=1; return {'initiatives':[],'evidence':[]}
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);db=root/'db.sqlite3';fake=FakeExtractor()
            jid=submit_job(inputs,db=db,upload_root=root/'uploads',max_calls=plan_calls(expected).recommended_stage)
            process_job(jid,db=db,extractor_factory=lambda _:fake)
            j=job_info(jid,db)
            self.assertEqual((j['total_chunks'],j['api_attempts'],fake.calls),(expected,expected,expected))
            self.assertEqual(j['completed_chunks'],expected)

    def test_bilingual_auto_estimate_and_consent(self):
        raw=b'Public research disclosure. '*1000
        expected=len(prepare([('source.txt',raw)]).call_groups)
        for lang,label in [('en','Expected API calls'),('zh','預計 API 呼叫次數')]:
            ui=WidgetDouble({'ref_upload':[Upload('source.txt',raw)],'ref_start':True})
            with patch('legacy_ui_pages.list_jobs',return_value=[]),patch('legacy_ui_pages.submit_job') as submit,patch('legacy_ui_pages.start_worker') as worker:
                analyze_page(ui,lang)
                cards={c.select_one('.bankai-kpi-label').get_text():int(c.select_one('.bankai-kpi-value').get_text()) for n,a,k in ui.seen if n=='html' and 'bankai-kpi-grid' in a[0] for c in BeautifulSoup(a[0],'html.parser').select('.bankai-kpi')}
                self.assertEqual(cards[label],expected)
                submit.assert_not_called(); worker.assert_not_called()
                key=next(k['key'] for n,a,k in ui.seen if n=='checkbox' and k.get('key','').startswith('ref_consent_'))
                ui.values[key]=True
                with patch.dict(os.environ,{'OPENAI_API_KEY':'offline-test-only'}):
                    analyze_page(ui,lang)
                self.assertEqual(submit.call_args.kwargs['max_calls'],plan_calls(expected).recommended_stage)
                worker.assert_called_once()
                submit.reset_mock();worker.reset_mock()
                ui.values['ref_upload']=[Upload('source.txt',raw+b'changed')]
                analyze_page(ui,lang);submit.assert_not_called();worker.assert_not_called()

    def test_manual_budget_changes_require_new_consent(self):
        ui=WidgetDouble({'ref_upload':[Upload('source.txt',b'Public disclosure.'*1000)],'ref_start':True})
        with patch('legacy_ui_pages.list_jobs',return_value=[]),patch('legacy_ui_pages.submit_job') as submit:
            analyze_page(ui,'en')
            c=next(k['key'] for n,a,k in ui.seen if n=='checkbox' and k.get('key','').startswith('ref_consent_'))
            m=next(k['key'] for n,a,k in ui.seen if n=='checkbox' and k.get('key','').startswith('ref_manual_limit_'))
            ui.values[c]=True;ui.values[m]=True;ui.values[m.replace('ref_manual_limit_','ref_limit_')]=1
            analyze_page(ui,'en');submit.assert_not_called()
            self.assertTrue(any(n=='info' and 'authorized now' in a[0] for n,a,k in ui.seen))

    def test_invalid_duplicate_does_not_offer_budget(self):
        ui=WidgetDouble({'ref_upload':[Upload('a.txt',b'x'),Upload('b.txt',b'x')],'ref_start':True})
        with patch('legacy_ui_pages.list_jobs',return_value=[]),patch('legacy_ui_pages.submit_job') as submit:
            analyze_page(ui,'en');submit.assert_not_called()
        self.assertTrue(any(n=='error' and 'Identical files' in a[0] for n,a,k in ui.seen))
        self.assertFalse(any(n=='html' and 'bankai-kpi-grid' in a[0] for n,a,k in ui.seen))


# --- Upload Policy ---
import tempfile
import unittest
import tomllib
from pathlib import Path
from unittest.mock import patch

from sources import MB, MAX_FILES, MAX_FILE_BYTES, MAX_FILE_MB, MAX_BATCH_BYTES, UploadLimitError, validate_upload_sizes
from extraction import prepare, ResearchError
from jobs import submit_job, job_info, AppError
from legacy_ui_pages import analyze_page
from test_ui import WidgetDouble


def docs(n):
    return [(f'disclosure_{i}.txt', f'Public disclosure number {i}: research document.'.encode()) for i in range(n)]


class UploadPolicyTests(unittest.TestCase):
    def test_exact_per_file_boundary(self):
        self.assertEqual(validate_upload_sizes([('large.pdf', MAX_FILE_BYTES)]), 300 * MB)
        with self.assertRaises(UploadLimitError):
            validate_upload_sizes([('large.pdf', MAX_FILE_BYTES + 1)])

    def test_exact_aggregate_boundary(self):
        items=[('a.pdf',300*MB),('b.pdf',300*MB),('c.pdf',300*MB),('d.pdf',124*MB)]
        self.assertEqual(validate_upload_sizes(items), MAX_BATCH_BYTES)
        with self.assertRaisesRegex(UploadLimitError, 'Combined size'):
            validate_upload_sizes(items + [('e.pdf',1)])
        with self.assertRaisesRegex(UploadLimitError, '文件合計'):
            validate_upload_sizes(items + [('e.pdf',1)], lang='zh')

    def test_25_files_real_parse_and_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); db=root/'test.sqlite3'; items=docs(MAX_FILES)
            parsed=prepare(items)
            self.assertEqual(len(parsed.documents),25)
            self.assertEqual(parsed.raw_bytes,sum(len(raw) for _,raw in items))
            jid=submit_job(items,db=db,upload_root=root/'uploads')
            info=job_info(jid,db)
            self.assertEqual(len(info['files']),25)
            self.assertEqual(info['status'],'QUEUED')
            self.assertEqual(info['api_attempts'],0)
            self.assertEqual([Path(item['path']).read_bytes() for item in info['files']], [raw for _,raw in items])

    def test_reject_26_empty_and_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); db=root/'test.sqlite3'
            for items in (docs(26), [], [('empty.txt',b'')], [('a.txt',b'same'),('b.txt',b'same')]):
                with self.subTest(count=len(items)):
                    with self.assertRaises(ResearchError):prepare(items)
                    with self.assertRaises(AppError):submit_job(items,db=db,upload_root=root/'uploads')
            self.assertFalse(db.exists())

    def test_old_30mb_limit_removed_with_valid_large_pdf(self):
        import pymupdf as fitz
        import random
        with fitz.open() as pdf:
            page=pdf.new_page();page.insert_text((50,50),'Public bank disclosure with an embedded attachment.')
            pdf.embfile_add('attachment.bin', random.Random(42).randbytes(31*MB))
            raw=pdf.tobytes()
        self.assertGreater(len(raw),30*MB)
        parsed=prepare([('large.pdf',raw)])
        self.assertEqual(len(parsed.documents),1)
        self.assertIn('Public bank disclosure', parsed.sections[0].text)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);db=root/'test.sqlite3'
            jid=submit_job([('large.pdf',raw)],db=db,upload_root=root/'uploads')
            self.assertEqual(job_info(jid,db)['files'][0]['bytes'],len(raw))

    def test_ui_config_and_preflight_before_reading_bytes(self):
        config=tomllib.loads((Path(__file__).resolve().parents[1]/'.streamlit'/'config.toml').read_text(encoding='utf8'))
        self.assertEqual(config['server']['maxUploadSize'],MAX_FILE_MB)
        class File:
            name='oversized.pdf';size=MAX_FILE_BYTES+1
            def getvalue(self):raise AssertionError('Must not read oversized payload')
        for lang in ('en','zh'):
            with tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);db=root/'test.sqlite3';ui=WidgetDouble({'ref_upload':[File()], 'ref_consent':True,'ref_start':True})
                with patch('legacy_ui_pages.list_jobs',return_value=[]),patch('legacy_ui_pages.prepare') as prep,patch('legacy_ui_pages.submit_job') as submit:
                    analyze_page(ui,lang,db,root)
                    prep.assert_not_called();submit.assert_not_called()
                uploader=next(k for n,a,k in ui.seen if n=='file_uploader')
                self.assertEqual(uploader['max_upload_size'],MAX_FILE_MB)
                self.assertTrue(any(n=='error' and '300 MB' in a[0] for n,a,k in ui.seen))
                self.assertTrue(next(k for n,a,k in ui.seen if n=='button' and k.get('key')=='ref_start')['disabled'])

    def test_ui_25_files_preflight_no_implicit_api(self):
        class File:
            def __init__(self,name,raw):self.name=name;self.raw=raw;self.size=len(raw)
            def getvalue(self):return self.raw
        files=[File(n,r) for n,r in docs(25)]
        for lang in ('en','zh'):
            ui=WidgetDouble({'ref_upload':files})
            with patch('legacy_ui_pages.list_jobs',return_value=[]),patch('legacy_ui_pages.submit_job') as submit:
                analyze_page(ui,lang);submit.assert_not_called()
            self.assertFalse(any(n=='error' for n,a,k in ui.seen))
            self.assertTrue(any(n=='caption' and '25 / 25' in a[0] for n,a,k in ui.seen))


# --- Targeted Reextract V08 ---
import ast
import tempfile
import unittest
from pathlib import Path

from jobs import AppError, authorize_repair_retry, connect, historical_candidates, list_repairs, process_job, process_repair, repair_candidates, repair_info, result, retry_repair, submit_job, submit_repair

BANK = "Northstar Bank"
PRODUCT = "Atlas AI Assistant"
REPAIR_PROMISE = "Northstar Bank plans to launch Atlas AI Assistant in 2024."
OUTCOME = "Atlas AI Assistant handled nearly 25 million customer interactions in 2025."
ANOTHER = "Atlas AI Assistant processed 18 million service requests in 2025."


class FirstPass:
    def extract(self, payload):
        text = payload['sources'][0]['text']
        sid = payload['sources'][0]['section_id']
        facts = []
        if REPAIR_PROMISE in text:
            facts.append({"section_id": sid, "quote": REPAIR_PROMISE,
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
        return self.run_job('2022.txt',f'November 6, 2022\n{REPAIR_PROMISE}')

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



    def test_older_date_parser_checkpoint_remains_repairable(self):
        # Older installed code did not resolve an article's release date.
        # Newer code must keep the original prompt hash and not alter the
        # paid model input when doing a targeted merge.
        from unittest.mock import patch
        import extraction as research_pipeline
        with patch.object(research_pipeline, 'publication_date', return_value=None):
            job = self.newer()
        self.assertIsNone(result(job,self.db)[0].documents[0].publication_date)
        rid = submit_repair(job,[repair_candidates(job,self.db)[0]['section_id']],db=self.db)
        out = process_repair(rid,db=self.db,extractor_factory=lambda m: Recover())
        self.assertEqual(out['status'],'COMPLETE')
        self.assertIsNone(result(job,self.db)[0].documents[0].publication_date)

    def test_bank_name_not_mistaken_for_product_mention(self):
        from extraction import _named_product
        from models import Initiative
        init = Initiative(initiative_id='test', bank_name='Wells Fargo & Company',
                          canonical_name='Fargo')
        self.assertFalse(_named_product('Wells Fargo reported 20 million dollars in loan revenue.',init))
        self.assertFalse(_named_product('Wells Fargo & Company reported 20 million dollars in 2025.',init))
        self.assertTrue(_named_product('Wells Fargo reported its Fargo virtual assistant handled 20 million requests.',init))

    def test_real_wells_fargo_pdfs_repaired_without_full_reanalysis(self):
        # This is an integration check with source parsing of original PDFs.
        # It intentionally uses a fake extractor; no external API is called.
        source_dir = Path(__file__).resolve().parents[1] / 'data' / 'Wells_Fargo'
        # Select the original Fargo pilot sources, independent of corpus growth.
        import hashlib
        expected = {
            'bb71610aa5ef72f080354f8f414d5d5ed17b036220fb97c4dc550e89e82c4775',
            'e6d20cbcb280b77f4628ee400b3c9e8c9eb818fb0ed8ce5ddefe3f5bf659aad6',
        }
        selected = {}
        for path in sorted(source_dir.glob('*.pdf')):
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest in expected:
                selected.setdefault(digest, (path.name, raw))
        if set(selected) != expected:
            self.skipTest('Original Fargo announcement and 2025 annual report are not both present')
        files = sorted(selected.values())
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


# --- FV-A5.1: large-document analysis sessions ---
class LargeAnalysisSessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / 'research.sqlite3'
        self.uploads = self.root / 'uploads'

    def submit(self, files, **kwargs):
        return submit_job(files, db=self.db, upload_root=self.uploads, session=True, **kwargs)

    def test_document_over_legacy_character_limit_keeps_all_sections(self):
        from extraction import prepare, partition_work_units, MAX_INPUT_CHARS
        from jobs import make_session_plan
        raw = ('Public annual report disclosure. ' * 45000).encode()
        prepared = prepare([('large.txt', raw)])
        chars = sum(len(s.text) for s in prepared.sections)
        self.assertGreater(chars, MAX_INPUT_CHARS)
        units = partition_work_units(prepared.call_groups)
        self.assertGreater(len(units), 1)
        self.assertEqual(sum(u['characters'] for u in units), chars)
        self.assertEqual([s.section_id for g in prepared.call_groups for s in g], [s.section_id for s in prepared.sections])
        self.assertEqual([i for u in units for i in range(u['first_chunk'], u['last_chunk'] + 1)], list(range(1,len(prepared.call_groups)+1)))
        self.assertTrue(all(u['characters'] <= MAX_INPUT_CHARS and u['last_chunk']-u['first_chunk']<100 for u in units))
        self.assertEqual(make_session_plan(prepared),make_session_plan(prepare([('large.txt',raw)])))

    def test_global_budget_over_300_with_pause_resume_failure_and_no_duplicate_calls(self):
        from extraction import prepare
        from jobs import make_session_plan, job_info, authorize_next_stage, process_job, result, connect
        calls=[]
        failed=set()
        class Fake:
            def extract(self,payload):
                index=int(payload['instruction'].split()[1]);calls.append(index)
                if index==101 and index not in failed:
                    failed.add(index);raise RuntimeError('simulated failed attempt')
                return {'initiatives':[],'evidence':[]}
        # Small chunk limit simulates >300 paid groups without a large fixture.
        with patch.object(research_pipeline,'MAX_CHUNK_CHARS',50):
            files=[('large.txt', b'Annual disclosure. '*950)]
            plan=make_session_plan(prepare(files));required=plan['required_calls']
            self.assertGreater(required,300);self.assertGreater(len(plan['work_units']),3)
            job=self.submit(files,max_calls=100,expected_plan_hash=plan['plan_sha256'])
            self.assertEqual(job_info(job,self.db)['analysis_plan'],plan)
            self.assertEqual(process_job(job,db=self.db,extractor_factory=lambda _:Fake())['status'],'PAUSED')
            self.assertEqual(len(calls),100)
            self.assertEqual(process_job(job,db=self.db,extractor_factory=lambda _:Fake())['status'],'PAUSED')
            self.assertEqual(len(calls),100)
            authorize_next_stage(job,100,db=self.db)
            with self.assertRaisesRegex(RuntimeError,'simulated'):
                process_job(job,db=self.db,extractor_factory=lambda _:Fake())
            self.assertEqual(job_info(job,self.db)['api_attempts'],101)
            # Existing authorization remains usable after the failed attempt.
            with self.assertRaises(AppError):authorize_next_stage(job,1,db=self.db)
            status=process_job(job,db=self.db,extractor_factory=lambda _:Fake())['status']
            while status=='PAUSED':
                authorize_next_stage(job,100,db=self.db)
                status=process_job(job,db=self.db,extractor_factory=lambda _:Fake())['status']
            self.assertEqual(status,'PRELIMINARY')
            info=job_info(job,self.db)
            self.assertEqual(info['api_attempts'],required+1)
            self.assertEqual(info['completed_chunks'],required)
            self.assertEqual(len(calls),required+1)
            self.assertEqual(len(set(calls)),required)
            self.assertEqual(calls.count(101),2)
            self.assertEqual(calls.count(1),1)
            with connect(self.db) as con:
                self.assertEqual(con.execute('SELECT count(*) FROM app_jobs').fetchone()[0],1)
                self.assertEqual(con.execute('SELECT count(*) FROM app_chunks').fetchone()[0],required)
            batch,_,diag=result(job,self.db)
            self.assertEqual(len(batch.documents),1)
            self.assertTrue(diag['full_document_scan_attempted'])
            self.assertEqual(diag['completed_work_units'],len(plan['work_units']))
            self.assertEqual(diag['api_attempts'],required+1)

    def test_session_plan_change_rejected_before_initial_api(self):
        from jobs import process_job, job_info, make_session_plan
        files=[('source.txt',b'Annual report. '*100)]
        plan=make_session_plan(prepare(files))
        with self.assertRaisesRegex(AppError,'plan changed'):
            self.submit(files,max_calls=1,expected_plan_hash='0'*64)
        self.assertFalse(self.db.exists())
        job=self.submit(files,max_calls=1,expected_plan_hash=plan['plan_sha256'])
        with patch.object(research_pipeline,'MAX_CHUNK_CHARS',50):
            with self.assertRaisesRegex(AppError,'plan or extraction policy changed'):
                process_job(job,db=self.db,extractor_factory=lambda _:self.fail('API factory called'))
        self.assertEqual(job_info(job,self.db)['api_attempts'],0)

    def test_extended_initial_authorization_capped_and_legacy_limit_preserved(self):
        from jobs import job_info, make_session_plan, plan_calls
        files=[('source.txt',b'Public text.')]
        for invalid in (0,101,True,1.5):
            with self.assertRaises(AppError):self.submit(files,max_calls=invalid)
        old=submit_job(files,max_calls=200,db=self.db,upload_root=self.uploads)
        self.assertIsNone(job_info(old,self.db)['analysis_plan'])
        self.assertEqual(job_info(old,self.db)['budget_ceiling'],300)
        self.assertFalse(plan_calls(301).feasible)
        self.assertTrue(plan_calls(1401,1752).feasible)
        self.assertEqual(plan_calls(1401,1752).recommended_total,1542)

    def test_worker_lock_prevents_stale_recovery_and_concurrent_worker(self):
        from jobs import _worker_lock, recover_stale_job, process_job, connect, job_info
        job=self.submit([('source.txt',b'Public text.')],max_calls=1)
        with connect(self.db) as con:
            con.execute("UPDATE app_jobs SET status='PREPARING',updated_at='2020-01-01T00:00:00+00:00' WHERE job_id=?",(job,))
        with _worker_lock(self.db,job):
            self.assertFalse(recover_stale_job(job,db=self.db,stale_minutes=0))
            with self.assertRaisesRegex(AppError,'lock busy'):
                process_job(job,db=self.db,extractor_factory=lambda _:self.fail('Concurrent API call'))
        self.assertTrue(recover_stale_job(job,db=self.db,stale_minutes=0))
        self.assertEqual(job_info(job,self.db)['api_attempts'],0)
        self.assertEqual(job_info(job,self.db)['status'],'FAILED')

    def test_corrupt_future_checkpoint_refused_before_spending(self):
        import json
        from jobs import connect, process_job, job_info
        with patch.object(research_pipeline,'MAX_CHUNK_CHARS',50):
            job=self.submit([('source.txt',b'Annual report. '*100)],max_calls=2)
            with connect(self.db) as con:
                con.execute('INSERT INTO app_chunks VALUES(?,?,?,?)',(job,2,'invalid',json.dumps({'initiatives':[],'evidence':[]})))
            with self.assertRaisesRegex(AppError,'checkpoint does not match'):
                process_job(job,db=self.db,extractor_factory=lambda _:self.fail('API factory called'))
        self.assertEqual(job_info(job,self.db)['api_attempts'],0)

    def test_ui_benign_blank_pages_do_not_trigger_warning_in_either_language(self):
        from test_evaluation import sample_pdf
        for lang in ('en','zh'):
            ui=WidgetDouble({'ref_upload':[Upload('report.pdf',sample_pdf('blank'))]})
            with patch('legacy_ui_pages.list_jobs',return_value=[]),patch('legacy_ui_pages.submit_job') as submit:
                analyze_page(ui,lang,self.db,self.root)
                submit.assert_not_called()
            self.assertFalse(any(n in ('warning','error') for n,a,k in ui.seen))
            self.assertTrue(any(n=='caption' and ('Normally skipped pages: 2' in a[0] if lang=='en' else '正常略過頁碼：2' in a[0]) for n,a,k in ui.seen))

    def test_ui_cover_confirmation_requires_new_consent_and_retains_page_review(self):
        from test_evaluation import PageCoverageUpgradeTests
        raw=PageCoverageUpgradeTests().pdf_with_cover('image')
        ui=WidgetDouble({'ref_upload':[Upload('report.pdf',raw)]})
        with patch('legacy_ui_pages.list_jobs',return_value=[]),patch('legacy_ui_pages.submit_job') as submit:
            analyze_page(ui,'en',self.db,self.root)
            self.assertTrue(any(n=='warning' and 'page(s) 1' in a[0] for n,a,k in ui.seen))
            old=next(k['key'] for n,a,k in ui.seen if n=='checkbox' and k.get('key','').startswith('ref_consent_'))
            cover=next(k['key'] for n,a,k in ui.seen if n=='checkbox' and k.get('key','').startswith('ref_cover_'))
            ui.values.update({old:True,cover:True,'ref_start':True});ui.seen.clear()
            analyze_page(ui,'en',self.db,self.root)
            submit.assert_not_called()
            new=next(k['key'] for n,a,k in ui.seen if n=='checkbox' and k.get('key','').startswith('ref_consent_'))
            self.assertNotEqual(old,new)
            self.assertFalse(any(n in ('warning','error') for n,a,k in ui.seen))

class FocusedJobTests(unittest.TestCase):
    def test_focus_plan_hash_checkpoint_and_scope_are_durable(self):
        from extraction import prepare
        from jobs import make_session_plan,job_info,authorize_next_stage,result,process_job,submit_repair,connect
        from models import ResearchBatch
        files=[('large.txt',('Ordinary disclosure. '*15000+'\nAI tools support customers.\n'+'Ordinary disclosure. '*15000).encode())]
        full=make_session_plan(prepare(files));focus=make_session_plan(prepare(files,analysis_mode='focused'))
        self.assertNotEqual(full['plan_sha256'],focus['plan_sha256'])
        self.assertLess(focus['required_calls'],full['required_calls']);self.assertGreater(focus['required_calls'],1)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);db=root/'db.sqlite3';upload=root/'upload';seen=[]
            class Fake:
                def extract(self,payload):
                    seen.extend(s['section_id'] for s in payload['sources']);return {'initiatives':[],'evidence':[]}
            with self.assertRaisesRegex(AppError,'plan changed'):
                submit_job(files,db=db,upload_root=upload,session=True,analysis_mode='focused',max_calls=1,expected_plan_hash=full['plan_sha256'])
            jid=submit_job(files,db=db,upload_root=upload,session=True,analysis_mode='focused',max_calls=1,expected_plan_hash=focus['plan_sha256'])
            paused=process_job(jid,db=db,extractor_factory=lambda _:Fake());self.assertEqual(paused['status'],'PAUSED')
            authorize_next_stage(jid,focus['required_calls']-1,db=db)
            done=process_job(jid,db=db,extractor_factory=lambda _:Fake());self.assertEqual(done['status'],'PRELIMINARY')
            b,a,diag=result(jid,db)
            self.assertFalse(diag['full_document_scan_attempted']);self.assertEqual(diag['analysis_mode'],'focused')
            self.assertEqual(diag['analysis_selection'],focus['analysis_selection']);self.assertEqual(job_info(jid,db)['api_attempts'],focus['required_calls'])
            self.assertEqual(len(seen),len(set(seen)));self.assertEqual(set(seen)|set(diag['analysis_selection']['omitted_section_ids']),{s.section_id for s in b.source_sections})
            with self.assertRaisesRegex(AppError,'Focused exploratory'):
                submit_repair(jid,[b.source_sections[0].section_id],db=db)
            self.assertEqual(b.documents[0].analysis_scope,'FOCUSED_EXPLORATORY')

    def test_mode_change_requires_new_consent(self):
        raw=b'Public research disclosure. '*2500
        ui=WidgetDouble({'ref_upload':[Upload('source.txt',raw)],'ref_start':True})
        with patch('legacy_ui_pages.list_jobs',return_value=[]),patch('legacy_ui_pages.submit_job') as submit,patch('legacy_ui_pages.start_worker') as worker:
            analyze_page(ui,'zh');old=next(k['key'] for n,a,k in ui.seen if n=='checkbox' and k.get('key','').startswith('ref_consent_'))
            ui.values.update({old:True,'ref_analysis_mode':'focused'});ui.seen.clear();analyze_page(ui,'zh')
            new=next(k['key'] for n,a,k in ui.seen if n=='checkbox' and k.get('key','').startswith('ref_consent_'))
            self.assertNotEqual(old,new);submit.assert_not_called();worker.assert_not_called()
            ui.values[new]=True
            with patch.dict(os.environ,{'OPENAI_API_KEY':'offline-test-only'}):analyze_page(ui,'zh')
            self.assertEqual(submit.call_args.kwargs['analysis_mode'],'focused');worker.assert_called_once()

    def test_old_session_policy_change_is_rejected_before_attempt(self):
        from extraction import prepare
        from jobs import make_session_plan,job_info,connect
        files=[('source.txt',b'Public source disclosure.')]
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);db=root/'db.sqlite3';jid=submit_job(files,db=db,upload_root=root/'upload',session=True,max_calls=1)
            j=job_info(jid,db);j['files'][0]['analysis_plan']['prompt_policy']='fva3.2-context-intent-1'
            with connect(db) as con:con.execute('UPDATE app_jobs SET files_json=? WHERE job_id=?',(json.dumps(j['files']),jid))
            with self.assertRaisesRegex(AppError,'plan or extraction policy changed'):
                process_job(jid,db=db,extractor_factory=lambda _:self.fail('Unexpected API factory'))
            self.assertEqual(job_info(jid,db)['api_attempts'],0)


class ExactAnalysisReuseTests(unittest.TestCase):
    def setUp(self):
        from jobs import job_info, make_session_plan
        from extraction import PROMPT_VERSION, extraction_request_fingerprint
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.db=self.root/'reuse.sqlite3';self.model='offline-model'
        self.files=[('source.txt',PROMISE.encode())]
        self.prepared=prepare(self.files)
        self.job=submit_job(self.files,db=self.db,upload_root=self.root/'uploads',model=self.model,session=True,max_calls=1)
        class Fake:
            def extract(inner,payload):
                answer=make_fake(self.model).extract(payload)
                answer['_bankai_prompt_version']=PROMPT_VERSION
                answer['_bankai_request_sha256']=extraction_request_fingerprint(self.model,payload)
                for item in answer['evidence']:item['_bankai_prompt_version']=PROMPT_VERSION
                return answer
        process_job(self.job,db=self.db,extractor_factory=lambda _:Fake())
        self.assertEqual(job_info(self.job,self.db)['status'],'PRELIMINARY')

    def test_exact_reuse_returns_existing_job_without_writes(self):
        from jobs import reusable_full_analysis,job_info
        before=self.db.read_bytes()
        match=reusable_full_analysis(self.prepared,self.model,db=self.db)
        self.assertEqual(match['job_id'],self.job)
        self.assertEqual(match['avoided_calls'],1)
        self.assertEqual(self.db.read_bytes(),before)
        self.assertEqual(job_info(self.job,self.db)['api_attempts'],1)

    def test_changed_source_model_name_or_scope_not_reused(self):
        from jobs import reusable_full_analysis
        for p,m in [(prepare([('source.txt',PROMISE.encode()+b' extra')]),self.model),
                    (prepare([('renamed.txt',PROMISE.encode())]),self.model),
                    (self.prepared,'other-model'),
                    (prepare(self.files,analysis_mode='focused'),self.model)]:
            self.assertIsNone(reusable_full_analysis(p,m,db=self.db))

    def test_old_prompt_or_corrupt_checkpoint_not_reused(self):
        from jobs import reusable_full_analysis,connect
        with connect(self.db) as con:
            row=con.execute('SELECT response_json FROM app_chunks WHERE job_id=?',(self.job,)).fetchone()
            reply=json.loads(row['response_json']);reply['_bankai_request_sha256']='wrong'
            con.execute('UPDATE app_chunks SET response_json=? WHERE job_id=?',(json.dumps(reply),self.job))
        self.assertIsNone(reusable_full_analysis(self.prepared,self.model,db=self.db))

    def test_blocked_or_incomplete_job_not_reused(self):
        from jobs import reusable_full_analysis,connect
        for status in ('BLOCKED','PAUSED','FAILED'):
            with connect(self.db) as con:con.execute('UPDATE app_jobs SET status=? WHERE job_id=?',(status,self.job))
            self.assertIsNone(reusable_full_analysis(self.prepared,self.model,db=self.db))

    def test_existing_result_ui_does_not_submit_or_start_worker(self):
        ui=WidgetDouble({'ref_upload':[Upload('source.txt',self.files[0][1])], 'ref_model':self.model,
                         'ref_reuse_full_'+self.job:True})
        with patch('legacy_ui_pages.list_jobs',return_value=[]),patch('legacy_ui_pages.submit_job') as submit,patch('legacy_ui_pages.start_worker') as worker:
            analyze_page(ui,'zh',db=self.db,root=self.root)
        self.assertEqual(ui.session_state['m4_active_job'],self.job)
        submit.assert_not_called();worker.assert_not_called()
