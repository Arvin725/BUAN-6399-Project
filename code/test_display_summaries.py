"""Cached language display does not overwrite research evidence or re-run extraction."""
from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from app_service import process_job, result, submit_job
from display_summaries import (attach_display_summaries,load_display_summaries,
                               summarize_existing_job)
from test_commitment_presenter import make_fake, PROMISE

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
        from app_service import connect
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
        from app_service import connect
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

if __name__=='__main__':unittest.main()
