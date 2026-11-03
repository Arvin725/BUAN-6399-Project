"""Offline, dependency-free unit tests: real parsing/SQLite, fake LLM only."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import research_pipeline
from app_service import (
    AppError, add_review, approved_dataset, authorize_next_stage, connect, historical_candidates, job_info,
    latest_reviews, list_jobs, process_job, result, submit_job,
)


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


if __name__=="__main__":
    unittest.main()
