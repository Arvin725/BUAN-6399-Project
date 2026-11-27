"""Dispatch completion tests; no provider requests."""
import sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'code'))
import corpus_analysis as ca
from jobs import _r2_write, _r2_read
from b2 import bytes_digest, digest


def audit(groups,sent):
    return [dict(group=i,discovery_source={'attempt':i} if i<=sent else None,
                 target_units_planned=2,target_units_sent=2 if i<=sent else 0)
            for i in range(1,groups+1)]

class DispatchTests(unittest.TestCase):
    def test_unused_budget_with_unsent_groups_rejected(self):
        with self.assertRaisesRegex(ValueError,'undispatched'):
            ca.dispatch_drained({},audit(101,80),97,100,101)
    def test_budget_exhaustion_is_not_done(self):
        self.assertFalse(ca.dispatch_drained({},audit(101,80),100,100,101))
    def test_semantic_pending_does_not_trigger_repeat(self):
        a=audit(2,2);a[0]['status']='UNRESOLVED'
        self.assertTrue(ca.dispatch_drained({'accounted_groups':1},a,1,3,2))
    def test_blocked_cannot_be_done(self):
        with self.assertRaises(ValueError):ca.dispatch_drained({'dispatch_blocked':True},audit(1,1),0,1,1)
    def test_duplicate_audit_rows_rejected(self):
        with self.assertRaises(ValueError):ca.dispatch_drained({},audit(1,1)*2,0,1,2)
    def test_resume_old_finished_manifest_and_shared_limit(self):
        # Isolated orchestration test; synthetic provider ledger, real manifest/IO.
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);out=root/'output/analysis/batch';out.mkdir(parents=True)
            sel=root/'plan.json';archive=root/'result.zip';docs=[];reg=[]
            for i in range(2):
                path=f'data/{i}.txt';p=root/path;p.parent.mkdir(exist_ok=True);p.write_text(str(i));sha=bytes_digest(p);docs.append(dict(path=path,sha256=sha));reg.append(dict(path=path,file_sha256=sha));
            spec=dict(documents=docs,max_additional_calls=400,model='test');_r2_write(sel,spec);contract=ca.frozen_contract(); entries=[]
            for i,d in enumerate(docs,1):
                key=f'document_{i:02d}';j=f'job_{i}';folder=out/key;folder.mkdir();(root/'output/jobs'/j).mkdir(parents=True);plan=dict(source_plan_sha256='source',contract=contract);_r2_write(folder/'plan.json',dict(plan=plan,sha256=digest(plan)));_r2_write(folder/'state.json',dict(attempts=[{}]));entries.append({**d,'key':key,'source_job':j,'groups':3,'done_under_policy':True})
            _r2_write(out/'batch_manifest.json',dict(selection_sha256=digest(spec),contract=contract,documents=entries,invocations=[dict(status='FINISHED')]))
            def source(root,j):return {'plan_sha256':'source'},{'registry':docs[int(j[-1])-1]},None,None,None,None
            calls=[]
            def run(root,folder,allowance,**kwargs):
                self.assertEqual(kwargs['coding_reserve'],0);st=_r2_read(folder/'state.json');old=len(st['attempts']);delta=min(3-old,allowance);st['attempts'] += [{}]*delta;_r2_write(folder/'state.json',st);_r2_write(folder/'audit.json',audit(3,old+delta));calls.append((folder.name,delta));return dict(new_attempts_this_invocation=delta,dispatch_blocked=False)
            with patch.object(ca,'r2_registry',return_value=reg),patch.object(ca,'load_source',side_effect=source),patch.object(ca,'run',side_effect=run),patch.object(ca,'recover',return_value={'records':[]}):
                m=ca.batch(root,sel,out,archive,3,resume=True);self.assertEqual(m['invocations'][-1]['new_attempts'],3);self.assertEqual(calls,[('document_01',2),('document_02',1)]);self.assertTrue(m['documents'][0]['done_under_policy']);self.assertFalse(m['documents'][1]['done_under_policy'])
                m=ca.batch(root,sel,out,archive,5,resume=True);self.assertEqual(m['invocations'][-1]['new_attempts'],1);self.assertTrue(all(d['done_under_policy'] for d in m['documents']));self.assertTrue(archive.exists());self.assertEqual(calls[-1],('document_02',1))
if __name__=='__main__':unittest.main()
