"""Synthetic tests for compact staged candidate pipeline, not model quality."""
import json,sys,tempfile,unittest
from pathlib import Path
from dataclasses import asdict
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'code'))
import analysis_pipeline as ap
from test_b2 import setup_source,RAW,code_reply
from jobs import _r2_write
from models import sha256,R1ResearchSnapshot

class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.parsed,self.row,self.source,self.g,self.payload,self.mapping,self.targets=setup_source();(self.root/'data').mkdir();(self.root/'data/test.html').write_bytes(RAW)
        self.job='job_'+'b'*24;folder=self.root/'output/jobs'/self.job;ch=_r2_write(folder/'sources'/f'{sha256(RAW)}.json.gz',asdict(self.parsed),compressed=True)
        plan={'job_id':self.job,'model':'test-model','sources':[{'registry':self.row,'cache_sha256':ch,'group_ids':[self.g['group_id']]}]};plan['plan_sha256']=ap.digest(plan);_r2_write(folder/'plan.json',plan);self.out=self.root/'output/analysis/run';ap.prepare(self.root,self.job,self.out,[1]);self.calls=0
    def fake(self,model,prompt,payload,max_tokens):
        self.calls+=1
        if prompt==ap.DISCOVER:
            u=next(x for x in payload['units'] if 'will deploy' in x['text']);d={'candidates':[[{'id':u['id'],'phrase':None}]],'unresolved_target_ids':[]}
        elif prompt==ap.CLASSIFY:
            d={'decisions':[{'candidate_id':c['candidate_id'],'decision':'FACT','rationale':'Explicit future action','fact':{'kind':'COMMITMENT','modality':'PROSPECTIVE','issuer_attribution':'ISSUER'}} for c in payload['candidates']]}
        else:d=code_reply(payload)
        return {'status':'completed','raw':json.dumps(d),'usage':{'total_tokens':100},'seconds':0.01}
    def test_zero_and_resume_with_coding(self):
        a=ap.run(self.root,self.out,0,injected=self.fake);self.assertEqual(a['facts'],0)
        a=ap.run(self.root,self.out,2,injected=self.fake);self.assertEqual(a['facts'],1);self.assertEqual(a['coded_candidates'],0);self.assertEqual(a['accounted_groups'],1)
        b=ap.run(self.root,self.out,1,injected=self.fake);self.assertEqual(b['coded_candidates'],1);self.assertEqual(self.calls,3);self.assertEqual(b['provider_attempts'],0);self.assertEqual(b['formal_approvals'],0)
        c=ap.run(self.root,self.out,0,injected=self.fake);self.assertEqual(c['candidate_snapshot_sha256'],b['candidate_snapshot_sha256']);self.assertEqual(self.calls,3)
    def test_discovery_partial_keeps_valid(self):
        def broken(model,prompt,payload,max_tokens):
            if prompt!=ap.DISCOVER:return self.fake(model,prompt,payload,max_tokens)
            self.calls+=1;u=next(x for x in payload['units'] if 'will deploy' in x['text']);return {'status':'incomplete','incomplete_reason':'max_output_tokens','raw':'{"candidates":['+json.dumps([{'id':u['id'],'phrase':None}])+', [','usage':None}
        a=ap.run(self.root,self.out,3,injected=broken);self.assertEqual(a['facts'],1);self.assertEqual(a['accounted_groups'],0);self.assertEqual(a['coded_candidates'],1)
    def test_invalid_row_keeps_valid(self):
        _,mapping,_=ap.compact_group(self.g,self.source);u=next(k for k,s in mapping.items() if 'will deploy' in s['text']);cc,aa,ee,_=ap.discovery_rows(self.parsed,self.source,self.g,[[{'id':u,'phrase':None}],[{'id':'bad','phrase':None}]]);self.assertEqual(len(cc),1);self.assertEqual(len(ee),1)
    def test_strict_prefix_no_guessing(self):
        self.assertEqual(ap.safe_array('{"candidates":[{"x":1}, {"x":2','candidates'),[{'x':1}]);self.assertEqual(ap.safe_array('{"candidates":[{"x":1}','candidates'),[]);self.assertEqual(ap.safe_array('{"candidates":[{"x":1,"x":2},{}]}','candidates'),[])
    def test_local_context_cross_candidate_reference_rejected(self):
        _,mapping,_=ap.compact_group(self.g,self.source);u=next(k for k,s in mapping.items() if 'will deploy' in s['text']);cc,aa,_,_=ap.discovery_rows(self.parsed,self.source,self.g,[[{'id':u,'phrase':None}]]);payload,ids,allowed,mapping=ap.local_payload(self.source,self.g,list(cc.values()),aa,None)
        row={'candidate_id':'c1','decision':'FACT','rationale':'test','fact':{'kind':'COMMITMENT','modality':'PROSPECTIVE','issuer_attribution':'ISSUER','initiative_label':'AI','initiative_ref':'bad'}}
        dd,ee=ap.validate_decisions(self.parsed,self.source,self.g,cc,aa,[row],ids=ids,allowed=allowed,mapping=mapping);self.assertFalse(dd);self.assertEqual(len(ee),1)
    def test_one_repair_only_missing(self):
        errors=0
        def broken(model,prompt,payload,max_tokens):
            nonlocal errors
            if prompt==ap.CLASSIFY and not errors:errors+=1;self.calls+=1;return {'status':'completed','raw':'{"decisions":[','usage':None}
            return self.fake(model,prompt,payload,max_tokens)
        a=ap.run(self.root,self.out,4,injected=broken,repair=True);self.assertEqual(a['facts'],1);self.assertEqual(self.calls,4);b=ap.run(self.root,self.out,0,injected=broken);self.assertEqual(b['facts'],1);self.assertEqual(self.calls,4)
    def test_coding_reserve(self):
        a=ap.run(self.root,self.out,2,injected=self.fake,coding_reserve=1);self.assertEqual(self.calls,1);self.assertEqual(a['discovery_candidates'],1);self.assertEqual(a['facts'],0)
    def test_tampered_receipt_blocks(self):
        ap.run(self.root,self.out,1,injected=self.fake);(self.out/'receipts/1.json').write_text('{}');
        with self.assertRaises((ValueError,KeyError)):ap.run(self.root,self.out,1,injected=self.fake)
        self.assertEqual(self.calls,1)
    def test_missing_receipt_blocks_dispatch(self):
        ap.run(self.root,self.out,1,injected=self.fake);(self.out/'receipts/1.json').unlink();a=ap.run(self.root,self.out,2,injected=self.fake);self.assertTrue(a['dispatch_blocked']);self.assertEqual(self.calls,1)
    def test_source_change_blocks_dispatch(self):
        (self.root/'data/test.html').write_text('changed');
        with self.assertRaises(ValueError):ap.run(self.root,self.out,1,injected=self.fake)
        self.assertEqual(self.calls,0)
if __name__=='__main__':unittest.main()
