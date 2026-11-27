"""Second real receipt, strict transport and archive tests; no real provider calls."""
import json
import sys
from types import SimpleNamespace
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch, MagicMock
from contextlib import closing
import semantic_pilot as p
from semantic_contract import provider_format, validate
from initiative_store import open_store, import_snapshot, add_followup, metrics
from semantic_resolution import followup_request
from test_semantic_recovery import ev
ROOT=Path(__file__).resolve().parents[1]

class Verification(unittest.TestCase):
    def test_schema_and_actual_provider_arguments(self):
        for stage in ('RESOLVE_BATCH','FOLLOWUP'):
            schema=provider_format(stage)['schema']
            def inspect(node):
                if isinstance(node,dict):
                    self.assertNotIn('oneOf',node);self.assertNotIn('discriminator',node)
                    if node.get('type')=='object':
                        self.assertFalse(node['additionalProperties']);self.assertEqual(set(node['required']),set(node['properties']))
                    for v in node.values():inspect(v)
                elif isinstance(node,list):
                    for v in node:inspect(v)
            inspect(schema)
        client=MagicMock();reply=MagicMock();reply.output=[];reply.output_text='{}';reply.status='completed';client.responses.create.return_value=reply
        req={'stage':'RESOLVE_BATCH','request_id':'fixture','instructions':'Return JSON'}
        with patch.dict(sys.modules,{'openai':SimpleNamespace(OpenAI=MagicMock(return_value=client),APIStatusError=type('FixtureAPIError',(Exception,),{}))}):p.structured_provider('gpt-6-luna',req['instructions'],{k:v for k,v in req.items() if k!='instructions'},p.MAX_OUTPUT_TOKENS)
        client.responses.create.assert_called_once_with(**p.wire_for(req,'gpt-6-luna'))
    def test_replay_and_remaining_sequence(self):
        with tempfile.TemporaryDirectory() as tmp, closing(open_store()) as base:
            imp=import_snapshot(base,ROOT)
            with closing(open_store()) as db:
                base.backup(db);p.recover_original(db,ROOT,ROOT/p.ORIGINAL);review=p.recover_prior(db,ROOT,ROOT/p.PRIOR)
                self.assertEqual([x['status'] for x in review['applied']],['APPLIED']*4)
                iid=db.execute("SELECT id FROM initiative WHERE issuer='Citi'").fetchone()[0];r=followup_request(db,iid)
                a,b=sorted([d for d in r['details'] if d['feature_id']==r['details'][0]['feature_id']],key=lambda x:'commercial solution' in x['statement'])
                aids=[r['refs'][k]['id'] for d in (a,b) for k in r['claim_refs'][d['id']]]
                add_followup(db,a['id'],b['id'],'DEPLOYMENT_PROGRESS',actor='Developer review only',reason='Explicit commercial transition, ordered disclosures, institutional Cash function.',evidence=aids,time_basis='REPORTED_SEQUENCE')
                self.assertEqual(metrics(db,scope='DIGITAL')['followed_details'],1)
            def cached(db,root):base.backup(db);return imp
            calls=[]
            def dispatch(model,prompt,payload,limit):
                calls.append(payload['stage']);self.assertTrue(p.wire_for(dict(payload,instructions=prompt),model)['text']['format']['strict'])
                if payload['stage']=='RESOLVE_BATCH':ds=[dict(fact_id=f,action='DEFER',reason='Transport fixture only.',evidence=ev(payload,f)) for f in payload['fact_ids']]
                else:ds=[dict(**pair,action='DEFER',reason='Transport fixture only.',evidence=[dict(ref=k,quote=payload['refs'][k]['text']) for k in (payload['claim_refs'][pair['earlier_id']][0],payload['claim_refs'][pair['later_id']][0])]) for pair in payload['pairs']]
                data=dict(request_id=payload['request_id'],decisions=ds);validate(payload['stage'],data)
                return dict(status='completed',raw=json.dumps(data),provider_response_id='fixture-'+str(len(calls)),reported_model=model,usage={'input_tokens':1,'output_tokens':1,'total_tokens':2},seconds=0)
            with patch.object(p,'import_snapshot',cached):
                out=Path(tmp)/p.VERIFICATION_OUT;z=p.run(ROOT,out,ROOT/p.ORIGINAL,'gpt-6-luna',6,dispatch,prior=ROOT/p.PRIOR)
                self.assertEqual(calls,['RESOLVE_BATCH','RESOLVE_BATCH','FOLLOWUP','FOLLOWUP']);self.assertEqual(p.read(out/'summary.json')['remaining_budget'],0)
                self.assertEqual(p.run(ROOT,out,ROOT/p.ORIGINAL,'gpt-6-luna',6,lambda *a:self.fail('duplicate dispatch'),prior=ROOT/p.PRIOR),z)
    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            t=Path(tmp)
            for rel in (p.ORIGINAL,p.PRIOR,p.RECOVERY,p.PRIOR_REVIEW):
                target=t/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/rel,target)
            shutil.copyfile(t/p.PRIOR,t/p.PRIOR.name);(t/p.ORIGINAL.name).write_text('unmatched')
            with zipfile.ZipFile(t/p.PRIOR) as z:z.extractall(t/p.PRIOR.stem)
            p.archive_reviewed_inputs(t)
            self.assertFalse((t/p.PRIOR.name).exists());self.assertFalse((t/p.PRIOR.stem).exists());self.assertTrue((t/p.ORIGINAL.name).exists());self.assertTrue((t/p.PRIOR).exists())
if __name__=='__main__':unittest.main()
