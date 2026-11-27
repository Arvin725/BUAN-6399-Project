"""Audit fixtures mock provider locally; not evidence of a real model invocation."""
import unittest
from datetime import date
from unittest.mock import patch
from pathlib import Path
from test_compact_workspace import CompactWorkspaceTests
from compact_audit import verify,matches_subset
from candidate_intake import Intake
from jobs import _r2_read,_r2_write
from workspace import Workspace

class NativeAuditTests(unittest.TestCase):
    def setUp(self):
        self.fx=CompactWorkspaceTests();self.fx.setUp();self.addCleanup(self.fx.doCleanups);self.fx.prep();self.p=self.fx.cw.folder(self.fx.h)
    def dispatch(self,n,callback=None):
        t=self.fx.cw.authorize(self.fx.h,n,True)
        with patch.dict('os.environ',{'OPENAI_API_KEY':'TEST_ONLY_NOT_A_KEY'}),patch('analysis_pipeline.provider',side_effect=callback or self.fx.fake):self.fx.cw.execute(self.fx.h,t['nonce'])
        return t
    def test_native_complete_and_source_review_stays_pending(self):
        self.dispatch(2);original=(self.p/'state.json').read_bytes()
        with patch('analysis_pipeline.provider',side_effect=AssertionError('Unexpected paid call')):
            report,s=verify(self.fx.root,self.p);key=Intake(self.fx.root).task(self.fx.h,True);m=Workspace(self.fx.root).assemble([key],[],date.today());_,snap,review,dataset,stats=Workspace(self.fx.root).revision(m['id'])
        self.assertEqual(original,(self.p/'state.json').read_bytes());self.assertEqual(self.fx.calls,2);self.assertTrue(matches_subset(s,s));self.assertTrue(report['technical_replay_verified']);self.assertFalse(report['unresolved_groups']);self.assertEqual(dataset['original_source_coverage']['scanned_originals'],1);self.assertFalse(any(dataset['source_checks'].values()));self.assertEqual(stats['primary']['eligible_n'],0)
        # Source bytes are still not verified official receipts; cannot promote.
        self.assertTrue(all(x['positive_value_signal'] is None for x in dataset['rows']))
    def test_native_partial_preserves_unresolved(self):
        self.dispatch(1);r,_=verify(self.fx.root,self.p);self.assertEqual(len(r['unresolved_groups']),1);self.assertEqual(r['pending_classification'],1)
        key=Intake(self.fx.root).task(self.fx.h,True);m=Workspace(self.fx.root).assemble([key],[],date.today());d=Workspace(self.fx.root).revision(m['id'])[3];self.assertEqual(d['original_source_coverage']['scanned_originals'],0)
    def test_injected_rejected(self):
        self.fx.dispatch(2)
        with self.assertRaisesRegex(ValueError,'provider-only'):verify(self.fx.root,self.p)
    def test_changed_receipt_rejected(self):
        self.dispatch(2);p=self.p/'receipts/1.json';p.write_text('{}')
        with self.assertRaises((ValueError,KeyError)):verify(self.fx.root,self.p)
    def test_changed_audit_rejected(self):
        self.dispatch(2);a=_r2_read(self.p/'audit.json');a[0]['classified']=99;_r2_write(self.p/'audit.json',a)
        with self.assertRaisesRegex(ValueError,'accounting differs'):verify(self.fx.root,self.p)
    def test_pinned_invocation_survives_new_paid_attempt(self):
        self.dispatch(2);key=Intake(self.fx.root).task(self.fx.h,True);self.dispatch(1);self.assertEqual(len(Intake(self.fx.root).read(key)[1].commitments),1);self.assertEqual(self.fx.calls,3)
    def test_rejection_requires_named_review(self):
        import json,analysis_pipeline as ap
        def fake(model,prompt,payload,limit):
            if prompt!=ap.CLASSIFY:return self.fx.fake(model,prompt,payload,limit)
            self.fx.calls+=1
            return {'status':'completed','raw':json.dumps({'decisions':[{'candidate_id':c['candidate_id'],'decision':'REJECTED','rationale':'Test rejection','fact':None} for c in payload['candidates']]}),'usage':{},'seconds':0.01}
        self.dispatch(2,fake);r,_=verify(self.fx.root,self.p);self.assertEqual(len(r['rejected_candidates']),1);key=Intake(self.fx.root).task(self.fx.h,True);m=Workspace(self.fx.root).assemble([key],[],date.today());review=Workspace(self.fx.root).revision(m['id'])[2];self.assertEqual(len(review['source_reviews'][0]['rejected_candidate_reviews']),1);self.assertIsNone(review['source_reviews'][0]['rejected_candidate_reviews'][0]['decision'])
if __name__=='__main__':unittest.main()
