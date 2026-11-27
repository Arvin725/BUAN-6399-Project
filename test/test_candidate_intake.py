import gzip,json,tempfile,unittest
from pathlib import Path
from datetime import date
from unittest.mock import patch
import test_compact_workspace as fixture_module
from candidate_intake import Intake,complete_origins
from models import sha256
from workspace import Workspace
from jobs import _r2_read

# Reuse injection fixture without pretending it is a real provider response.
class CandidateIntakeTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture_module.CompactWorkspaceTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root;self.cw=self.fixture.cw;self.intake=Intake(self.root);self.ws=Workspace(self.root)
    def prepared(self):
        self.fixture.prep();self.fixture.dispatch(2);_,s=self.cw.result(self.fixture.h)
        plan,_,_,_=self.cw._plan(self.fixture.h);cache=self.root/'output/jobs'/plan['source_job']/'sources'/f'{self.fixture.h}.json.gz'
        bindings=self.intake._cache_bindings(s,{self.fixture.h:sha256(gzip.decompress(cache.read_bytes()))})
        return s,bindings
    def draft(self):
        s,b=self.prepared();# explicitly synthetic private fixture; public API rejects injected tasks
        return self.intake._save(s,b,{'kind':'SYNTHETIC_TEST_FIXTURE'})
    def test_uncoded_origin_preserved(self):
        s,_=self.prepared();out=complete_origins(s);self.assertEqual(len(s.commitments),0);self.assertEqual(len(out.commitments),1);self.assertEqual(s.facts,out.facts);self.assertTrue(all(x.value is None for x in out.commitments[0].coding.values()))
    def test_injected_public_intake_refused(self):
        self.prepared()
        with self.assertRaisesRegex(ValueError,'Test or zero-provider'):self.intake.task(self.fixture.h,True)
        self.assertFalse(self.intake.choices())
    def test_consent_required(self):
        with self.assertRaises(ValueError):self.intake.task(self.fixture.h,False)
        with self.assertRaises(ValueError):self.intake.archive(False)
    def test_draft_null_outcome_no_fake_coverage(self):
        k=self.draft();m=self.ws.assemble([k],[],date.today());_,s,review,d,stats=self.ws.revision(m['id']);self.assertEqual(len(s.commitments),1);self.assertEqual(stats['primary']['eligible_n'],0);self.assertTrue(all(x['positive_value_signal'] is None for x in d['rows']));self.assertFalse(any(d['source_checks'].values()));self.assertEqual(d['original_source_coverage']['scanned_originals'],0);self.assertEqual(d['r2_jobs'][0]['engine'],'CANDIDATE_INTAKE');self.assertEqual(self.ws.raw_source(m['id'],self.fixture.h)[1],(self.root/'data/test.html').read_bytes());self.ws.export(m['id']);self.assertEqual(self.fixture.calls,2)
        with self.assertRaises(ValueError):self.ws.review_commitment(m['id'],s.commitments[0].commitment_id,'CONFIRMED','test','test',True)
    def test_duplicate_source_rejected_and_idempotent_pin(self):
        k=self.draft();m,s,_,_=self.intake.read(k);o=complete_origins(s);self.assertEqual(o,s)
        original=__import__('models').R1ResearchSnapshot.model_validate(_r2_read(self.intake.folder(k)/'original_snapshot.json'));self.assertEqual(k,self.intake._save(original,m['bindings'],m['lineage']))
        with self.assertRaises(ValueError):self.ws.assemble([k,k],[],date.today())
        self.fixture.dispatch(1);_,new=self.cw.result(self.fixture.h);k2=self.intake._save(new,m['bindings'],{'kind':'SYNTHETIC_TEST_FIXTURE_2'})
        self.assertNotEqual(k,k2);self.assertEqual(len(self.intake.read(k)[1].commitments),1)
        with self.assertRaises(ValueError):self.ws.assemble([k,k2],[],date.today())
    def test_tampered_pin_and_cache_rejected(self):
        k=self.draft();m,_,_,_=self.intake.read(k);p=self.root/m['bindings'][0]['cache'];before=p.read_bytes();p.write_bytes(gzip.compress(b'{}'))
        with self.assertRaises(ValueError):self.intake.read(k)
        p.write_bytes(before);(self.intake.folder(k)/'snapshot.json').write_text('{}')
        with self.assertRaises(ValueError):self.intake.read(k)
    def test_bilingual_review_route_no_dispatch(self):
        from ui_pages import _r5_review
        from test_ui import WidgetDouble
        self.draft()
        for lang in ('zh','en'):
            st=WidgetDouble()
            with patch('compact_workspace.CompactWorkspace.launch',side_effect=AssertionError('Unexpected provider')):_r5_review(st,lang,None,self.root,date.today().isoformat())
            self.assertTrue(any('intake_new' in str(x) for x in st.seen))
        self.assertEqual(self.fixture.calls,2)

if __name__=='__main__':unittest.main()
