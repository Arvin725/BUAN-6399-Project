"""Six actual receipts and a source-based engineering fixture, no network.
PYTHONPATH=code python test/replay_group_plan.py <result ZIP> --root <project>
"""
import argparse, copy, json, tempfile, zipfile
from pathlib import Path
from contextlib import closing
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
from semantic_product_migration import migrate_reviewed
from semantic_group_plan import group_request, compile_plan
from semantic_resolution import canonical


def verify(result,root):
    with tempfile.TemporaryDirectory() as tmp,zipfile.ZipFile(result) as z:
        assert z.testzip() is None
        work=Path(tmp);source=json.loads(z.read('source_index.json'));journal=json.loads(z.read('journal.json'));auth=json.loads(z.read('authorizations.json'))[0]
        original=work/Path(source['source']).name;original.write_bytes(z.read('original.pdf'))
        assert len(journal)==6
        with closing(p.open_product(work/'product.sqlite3')) as db:
            p.import_history(db,root);p.sync_workspace(db,root);migrate_reviewed(db,root)
            h=r.register(db,work,original,source['bank'],auth['model'],url=source['source_url'])
            assert r._plan(db,h)==json.loads(z.read('read_plan.json'))
            with p.store.transaction(db):
                p.store._put(db,'semantic_run',auth);p.store._put(db,'product_document_run',dict(run_id=auth['id'],document_id=h))
            for j in journal[:3]:
                with p.store.transaction(db):p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
                assert d.check_proposal(db,j['request_id'])['status']==j['status']
            for j in journal[3:]:
                q=json.loads(j['request']);assert d.fresh_request(db,q)==q
                assert d.wire_for(q,auth['model'])==json.loads(j['wire'])
                with p.store.transaction(db):
                    p.store._put(db,'semantic_proposal',j)
                    for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=j['request_id'],fact_id=fid))
            assert d.check_proposal(db,journal[-1]['request_id'])['error']=='Split claim overlaps an existing detail'
            assert r.status(db,h)==json.loads(z.read('status.json'))
            before=p.product_metrics(db); snapshot=list(db.execute('SELECT request_id,wire,receipt,status FROM semantic_proposal ORDER BY request_id'))
            batch=json.loads(journal[-1]['request']); req=group_request(batch)
            # These are independently source-reviewed engineering inputs only;
            # never passed to a model, never counted as autonomous analysis.
            def member(i,reason):
                packet=req['packets'][i-1];return dict(fact=f'F{i}',reason=reason,support=[dict(ref=packet['refs']['A1'])],classification_correction=None)
            a=member(1,'Source reports the launch.');b=member(2,'Repeated heading, same launch.');c=member(3,'Qualitative benefit without measured effect; needs review.');e=member(4,'Coherent design quality functionality.')
            plan=dict(request_id=req['request_id'],new_groups=[
                dict(group='G1',members=[a,b],initiative=dict(name='Design Assistant',scope='AI',reason='Named AI solution in the original heading.',support=a['support']),feature=None,detail=dict(kind='DEPLOYMENT',modality='OBSERVED',statement='U.S. Bank launched Design Assistant.')),
                dict(group='G2',members=[e],initiative=dict(existing_id='local:G1'),feature=None,detail=dict(kind='CAPABILITY',modality='OBSERVED',statement='Design Assistant detects design-standard issues, suggests compliant replacements and supports one-click fixes.'))],existing_groups=[],held=[dict(member=c,status='DEFER')])
            compiled=compile_plan(batch,req,plan)
            assert [x['action'] for x in compiled['decisions']]==['NEW_DETAIL','SAME_EVENT','DEFER','NEW_DETAIL']
            with closing(p.open_product(':memory:')) as scratch:
                db.backup(scratch)
                result=p.apply_reviewed_batch(scratch,batch,compiled,reviewer='ENGINEERING_FIXTURE_ONLY',origin='ENGINEERING_FIXTURE_REVIEW')
                after=p.product_metrics(scratch); print('Fixture only',before,after)
                assert after['initiatives']==before['initiatives']+1 and after['details']==before['details']+2
                assert result[0]['detail_id']==result[1]['detail_id']
                assert scratch.execute('PRAGMA foreign_key_check').fetchall()==[]
            # Guard conditions: partition, evidence, local identity, not semantic truth.
            for case in ('duplicate','missing','foreign_evidence','forward','invented_quote','wrong_binding'):
                bad=copy.deepcopy(plan)
                if case=='duplicate':bad['new_groups'][1]['members'].append(copy.deepcopy(a))
                if case=='missing':bad['held']=[]
                if case=='foreign_evidence':bad['new_groups'][0]['members'][1]['support']=a['support']
                if case=='forward':bad['new_groups'][0]['initiative']={'existing_id':'local:G2'}
                if case=='invented_quote':bad['new_groups'][0]['members'][0]['support'][0]['quote']='Invented'
                if case=='wrong_binding':bad['request_id']='wrong'
                try:compile_plan(batch,req,bad)
                except ValueError:pass
                else:raise AssertionError(case)
            held=copy.deepcopy(plan);held['held'][0]['status']='NEEDS_ATOMIZATION'
            assert compile_plan(batch,req,held)['decisions'][2]['reason'].startswith('NEEDS_ATOMIZATION:')
            assert p.product_metrics(db)==before and snapshot==list(db.execute('SELECT request_id,wire,receipt,status FROM semantic_proposal ORDER BY request_id'))
            assert db.execute('SELECT COUNT(*) FROM semantic_proposal').fetchone()[0]==6
            # Compare like-for-like engineering fixture output (not actual API tokens).
            print('Fixture JSON characters: writer',len(canonical(compiled)),'group',len(canonical(plan)))
            print('PASS: six exact receipts, real rejection, source-bound grouping fixture, six rejection guards, baseline and all receipts unchanged; no dispatch.')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('result',type=Path);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a=ap.parse_args();verify(a.result,a.root)
