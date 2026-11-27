"""Real source/receipt replay; simulated dispatch is not new LLM evidence."""
from contextlib import closing
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
import semantic_pilot as p
from initiative_store import open_store, import_snapshot, metrics
from semantic_batch import batch_request
from semantic_resolution import followup_request
from semantic_contract import validate
ROOT=Path(__file__).resolve().parents[1]

class PairingPilot(unittest.TestCase):
    def test_three_receipts_and_pairing_first(self):
        with closing(open_store()) as base, tempfile.TemporaryDirectory() as tmp:
            imp=import_snapshot(base,ROOT)
            with closing(open_store()) as db:
                base.backup(db)
                p.recover_original(db,ROOT,ROOT/p.ORIGINAL)
                p.recover_prior(db,ROOT,ROOT/p.PRIOR)
                r=p.recover_third(db,ROOT,ROOT/p.THIRD)
                self.assertEqual([x['status'] for x in r['applied']],['APPLIED']*6)
                self.assertEqual((metrics(db)['initiatives'],metrics(db)['details']),(3,5))
                self.assertEqual((metrics(db,scope='DIGITAL')['initiatives'],metrics(db,scope='DIGITAL')['details']),(3,11))
                self.assertEqual(metrics(db,scope='DIGITAL')['followed_details'],0)
                self.assertEqual(r['applied'][1]['parts'][0]['detail_id'],r['applied'][2]['parts'][0]['detail_id'])
                q=batch_request(db,p.NOVEL[1]);self.assertTrue(q['version'].endswith('-batch2'))
                self.assertTrue(all('path' not in x['document'] for x in q['sources']))
            def cached(db,root):base.backup(db);return imp
            calls=[]
            def dispatch(model,prompt,req,limit):
                calls.append(req['stage'])
                if req['stage']=='FOLLOWUP':
                    ds=[];detail={x['id']:x for x in req['details']}
                    for pair in req['pairs']:
                        a,b=pair['earlier_id'],pair['later_id']
                        evidence=[dict(ref=k,quote=req['refs'][k]['text']) for d in (a,b) for k in req['claim_refs'][d]]
                        if req['initiative']['issuer']=='Citi' and 'pilot enabling' in detail[a]['statement'].lower() and 'live commercial' in detail[b]['statement'].lower():
                            d=dict(**pair,action='LINK',kind='DEPLOYMENT_PROGRESS',time_basis='REPORTED_SEQUENCE',reason='Fixture: explicit pilot to commercial transition, institutional Cash scope.',evidence=evidence)
                        else:d=dict(**pair,action='DEFER',reason='Fixture: no demonstrated later compatible event.',evidence=evidence)
                        ds.append(d)
                else:
                    ds=[]
                    for f in req['packets']:
                        ev=[dict(ref=k,quote=req['refs'][k]['text']) for k in f['refs'].values() if req['refs'][k]['type']=='anchor']
                        ds.append(dict(fact_id=f['fact']['id'],action='DEFER',reason='Fixture only: do not infer actual model quality.',evidence=ev))
                reply=dict(request_id=req['request_id'],decisions=ds);validate(req['stage'],reply)
                return dict(status='completed',raw=json.dumps(reply),provider_response_id='fixture-'+str(len(calls)),reported_model=model,usage={'input_tokens':1,'output_tokens':1,'total_tokens':2},seconds=0)
            with patch.object(p,'import_snapshot',cached):
                out=Path(tmp)/p.PAIRING_OUT
                z=p.run(ROOT,out,ROOT/p.ORIGINAL,'gpt-6-luna',6,dispatch,prior=ROOT/p.PRIOR,third=ROOT/p.THIRD)
                summary=p.read(out/'summary.json');print('mock summary:',summary['status'],summary['remaining_budget'],summary['metrics'])
                self.assertEqual(calls,['FOLLOWUP','FOLLOWUP','RESOLVE_BATCH'])
                self.assertEqual(summary['status'],'COMPLETED');self.assertEqual(summary['remaining_budget'],0)
                self.assertEqual(summary['metrics']['DIGITAL']['followed_details'],1)
                self.assertEqual(summary['metrics']['AI']['followed_details'],0)
                self.assertEqual(p.run(ROOT,out,ROOT/p.ORIGINAL,'gpt-6-luna',6,lambda *args:self.fail('duplicate dispatch'),prior=ROOT/p.PRIOR,third=ROOT/p.THIRD),z)
if __name__=='__main__':unittest.main()
