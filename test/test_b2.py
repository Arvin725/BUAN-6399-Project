"""Synthetic B2 contract and ledger tests; not a model benchmark."""
import copy
import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'code'))
import b2
from extraction import r2_groups,r2_source_record
from models import R1Fact,R1Anchor,R1ResearchSnapshot,R1_CODING_VALUES,sha256
from sources import r2_parse
from jobs import _r2_write

RAW=b'<html><body><p>The bank will deploy an AI platform.</p><p>Initial rollout will be phased.</p><p>The bank deployed a payment service.</p></body></html>'

def setup_source():
    p=r2_parse('test.html',RAW)
    row={'path':'data/test.html','file_sha256':sha256(RAW),'issuer_id':'Citi','source_type':'PRESS_RELEASE','source_url':None,'fiscal_year':None,'decorative_reviews':{},'publication_dateline':None}
    s,_=r2_source_record(p,row);g=r2_groups(p)[0]
    payload,mapping,targets=b2.compact_group(g,s)
    return p,row,s,g,payload,mapping,targets

def row(uid,kind='COMMITMENT',modality='PROSPECTIVE',**fields):
    return {'evidence':[{'id':uid,'phrase':None}], 'fact':{'kind':kind,'modality':modality,'issuer_attribution':'ISSUER',**fields},'rationale':'Synthetic example.'}

def code_reply(payload):
    f=payload['commitment_facts'][0]; aids=f['anchor_ids'];phase=next(a['anchor_id'] for a in payload['anchors'] if 'rollout will be phased' in a['quote'])
    codes={k:{'value':None,'status':'UNASSESSABLE','rationale':'Limited evidence.','anchor_ids':[]} for k in R1_CODING_VALUES}
    codes['specificity']={'value':1,'status':'STATED','rationale':'Identifiable action.','anchor_ids':aids}
    codes['rollout']={'value':'PHASED','status':'STATED','rationale':'Phased rollout explicit.','anchor_ids':[phase]}
    return {'commitments':[{'fact_id':f['fact_id'],'scope_type':'AI','investment_type':None,'stated_goal':None,'delivery_timeframe':None,'field_anchor_ids':{'scope_type':aids},'coding':codes}]}

class ContractTests(unittest.TestCase):
    def setUp(self):
        self.p,self.r,self.s,self.g,self.payload,self.mapping,self.ids=setup_source()
        self.uid=next(k for k,v in self.mapping.items() if 'will deploy' in v['text'])
    def validate(self,*facts,unresolved=None):
        return b2.validate_facts(self.p,self.s,self.g,{'facts':list(facts),'unresolved_target_ids':unresolved or []})
    def test_source_mapping_preserves_text_and_exact_anchor(self):
        for x in self.payload['units']:self.assertEqual(x['text'],self.mapping[x['id']]['text'])
        r=self.validate(row(self.uid));self.assertEqual(len(r['facts']),1)
        a=R1Anchor.model_validate(r['anchors'][0]);block=next(b for b in self.p.blocks if b.block_id==a.block_id)
        self.assertTrue(a.verify(RAW,block.text,block.block_id,block.locator))
    def test_one_bad_row_retains_other_fact_and_unresolved_coverage(self):
        r=self.validate(row(self.uid),row('missing'));self.assertEqual(len(r['facts']),1);self.assertEqual(len(r['invalid']),1);self.assertEqual(set(r['unresolved_target_ids']),set(self.ids))
    def test_unresolved_accounting_does_not_discard_valid_rows(self):
        r=self.validate(row(self.uid),unresolved=['missing']);self.assertEqual(len(r['facts']),1);self.assertEqual(r['coverage_status'],'UNRESOLVED')
    def test_exact_narrow_phrase_and_no_offsets(self):
        q=row(self.uid);q['evidence'][0]['phrase']='deploy an AI platform';r=self.validate(q);self.assertEqual(r['anchors'][0]['quote'],'deploy an AI platform')
        q['evidence'][0]['phrase']='deploy an AI tool';self.assertEqual(len(self.validate(q)['facts']),0)
    def test_duplicates_dedup_and_distinct_facts_preserved(self):
        a=row(self.uid);b=row(self.uid,kind='CONTEXT',modality='UNCLEAR');r=self.validate(a,a,b);self.assertEqual(len(r['facts']),2)
    def test_wrong_value_direction_and_unsupported_metric_rejected(self):
        a=row(self.uid,value_direction='POSITIVE');b=row(self.uid,metric_name='cost',metric_value='5');self.assertEqual(len(self.validate(a,b)['facts']),0)
    def test_context_origin_rejected(self):
        g=copy.deepcopy(self.g);moved=g['targets'].pop(0);g['context_before'].append(moved);p,mp,_=b2.compact_group(g,self.s);uid=next(k for k,v in mp.items() if v['segment_id']==moved['segment_id']);r=b2.validate_facts(self.p,self.s,g,{'facts':[row(uid)],'unresolved_target_ids':[]});self.assertFalse(r['facts'])
    def test_coding_context_separate_from_origin(self):
        r=self.validate(row(self.uid));f=R1Fact.model_validate(r['facts'][0]);a={x['anchor_id']:R1Anchor.model_validate(x) for x in r['anchors']};p,base=b2.baseline_payload(f,a,self.p,self.g);c,aa=b2.validate_code(f,base,code_reply(p));self.assertEqual(c.coding['rollout'].value,'PHASED');self.assertTrue(set(f.anchor_ids)<set(c.baseline_anchor_ids));self.assertEqual(f.anchor_ids,r['facts'][0]['anchor_ids']);self.assertEqual(c.review_status,'CANDIDATE')
    def test_coding_absence_and_unknown_refs_rejected(self):
        r=self.validate(row(self.uid));f=R1Fact.model_validate(r['facts'][0]);a={x['anchor_id']:R1Anchor.model_validate(x) for x in r['anchors']};p,base=b2.baseline_payload(f,a,self.p,self.g);reply=code_reply(p);reply['commitments'][0]['coding']['tracking']={'value':0,'status':'NOT_STATED','rationale':'Not seen','anchor_ids':f.anchor_ids}
        with self.assertRaises(ValueError):b2.validate_code(f,base,reply)
        reply=code_reply(p);reply['commitments'][0]['coding']['rollout']['anchor_ids']=['invented']
        with self.assertRaises(ValueError):b2.validate_code(f,base,reply)
    def test_strict_json(self):
        for raw in ['{"a":1,"a":2}','{"a":NaN}','{"a":1','[]']:
            with self.assertRaises(ValueError):b2.parse_reply(raw)

class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.p,row_,self.s,self.g,_,_,_=setup_source();(self.root/'data').mkdir();(self.root/'data/test.html').write_bytes(RAW)
        self.job='job_'+'a'*24;folder=self.root/'output/jobs'/self.job;cache=folder/'sources'/f'{sha256(RAW)}.json.gz';ch=_r2_write(cache,asdict(self.p),compressed=True)
        plan={'job_id':self.job,'model':'test-model','sources':[{'registry':row_,'cache_sha256':ch,'group_ids':[self.g['group_id']]}]};plan['plan_sha256']=b2.digest(plan);_r2_write(folder/'plan.json',plan);self.out=self.root/'output/b2/pilot';b2.prepare(self.root,self.job,self.out,[1]);self.calls=0
    def fake(self,model,prompt,payload,max_tokens):
        self.calls+=1
        if prompt==b2.FACT_PROMPT:
            uid=next(u['id'] for u in payload['units'] if 'will deploy' in u['text']);res={'facts':[row(uid),row('bogus')],'unresolved_target_ids':[]}
        else:res=code_reply(payload)
        return {'status':'completed','raw':json.dumps(res),'usage':{'total_tokens':100},'seconds':0.01}
    def test_zero_budget_and_resume_and_separate_test_receipts(self):
        a=b2.run(self.root,self.out,0,injected=self.fake);self.assertEqual(self.calls,0);self.assertEqual(a['provider_attempts'],0)
        b=b2.run(self.root,self.out,1,injected=self.fake);self.assertEqual(b['facts'],1);self.assertEqual(b['coded_candidates'],0);self.assertEqual(b['accepted_extraction_groups'],0)
        c=b2.run(self.root,self.out,1,injected=self.fake);self.assertEqual(c['coded_candidates'],1);self.assertEqual(c['injected_attempts'],2);self.assertEqual(c['provider_usage']['total_tokens']['reported_count'],0);self.assertEqual(self.calls,2)
        d=b2.run(self.root,self.out,0,injected=self.fake);self.assertEqual(d['candidate_snapshot_sha256'],c['candidate_snapshot_sha256']);self.assertEqual(self.calls,2);self.assertEqual(d['formal_approvals'],0)
    def test_tampered_source_refuses_new_calls(self):
        (self.root/'data/test.html').write_bytes(b'changed')
        with self.assertRaises(ValueError):b2.run(self.root,self.out,1,injected=self.fake)
        self.assertEqual(self.calls,0)
    def test_missing_receipt_no_automatic_repay(self):
        b2.run(self.root,self.out,1,injected=self.fake);(self.out/'receipts/1.json').unlink()
        with self.assertRaises(ValueError):b2.run(self.root,self.out,1,injected=self.fake)
        self.assertEqual(self.calls,1)
    def test_malformed_response_preserved_no_retry(self):
        def malformed(*args):self.calls+=1;return {'status':'completed','raw':'{broken','usage':None}
        r=b2.run(self.root,self.out,2,injected=malformed);self.assertEqual(r['facts'],0);self.assertEqual(self.calls,1);self.assertEqual(json.loads((self.out/'receipts/1.json').read_text())['raw'],'{broken');b2.run(self.root,self.out,2,injected=malformed);self.assertEqual(self.calls,1)

    def test_staged_control_and_frozen_requests(self):
        out=self.root/'output/b2/control';b2.prepare(self.root,self.job,out,[1],engine='staged')
        from extraction import R2_STAGE_PROMPTS
        def fake(model,prompt,payload,max_tokens):
            self.calls+=1
            if prompt==R2_STAGE_PROMPTS['discover']:
                t=next(t for t in payload['targets'] if 'will deploy' in t['text']);v={'reviewed_segment_ids':[t['segment_id'] for t in payload['targets']],'candidates':[{'spans':[{'segment_id':t['segment_id'],'quote':t['text'],'start':None}]}]}
            elif prompt==R2_STAGE_PROMPTS['classify']:
                v={'decisions':[{'candidate_id':c['candidate_id'],'decision':'FACT','rationale':'Synthetic control','fact':{'kind':'COMMITMENT','modality':'PROSPECTIVE','issuer_attribution':'ISSUER'}} for c in payload['candidates']]}
            else:raise AssertionError('Unexpected coding call in extract-only run')
            return {'status':'completed','raw':json.dumps(v),'usage':None}
        r=b2.run(self.root,out,4,injected=fake,extract_only=True);self.assertEqual(r['engine'],'staged');self.assertEqual(r['facts'],1);self.assertEqual(r['accepted_extraction_groups'],1);self.assertEqual(r['coded_candidates'],0);self.assertEqual(self.calls,2);self.assertEqual(len(list((out/'requests').glob('*.json'))),2)
        b2.run(self.root,out,0,injected=fake,extract_only=True);self.assertEqual(self.calls,2)
    def test_tampered_request_refuses_new_calls(self):
        b2.run(self.root,self.out,1,injected=self.fake);(self.out/'requests/1.json').write_text('{}')
        with self.assertRaises(ValueError):b2.run(self.root,self.out,1,injected=self.fake)
        self.assertEqual(self.calls,1)

if __name__=='__main__':unittest.main()
