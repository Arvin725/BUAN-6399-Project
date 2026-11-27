"""Reconstruct and replay the eight actual provider receipts, offline.
Usage: PYTHONPATH=code python test/replay_event_group_actual.py <result.zip> --root <project>
Requires original verified corpus/workspace (on Linux, Windows-style artifact paths
in original workspace may require test-only local aliases in an isolated copy).
No provider dispatch, no writes to the original corpus or product DB.
"""
import argparse, copy, json, tempfile, zipfile
from contextlib import closing
from pathlib import Path
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
from semantic_product_migration import migrate_reviewed
from semantic_product_supplement import prepare, audit_source_coverage
from semantic_group_plan import V2, group_request, journal_request, compile_plan


def verify(path,root,revision=False,after_replay=None):
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        work=Path(tmp);source=json.loads(z.read('source_index.json'));journal=json.loads(z.read('journal.json'));auth=json.loads(z.read('authorizations.json'))[0]
        assert len(journal)==8
        original=work/Path(source['source']).name;original.write_bytes(z.read('original.pdf'))
        with closing(p.open_product(work/'product.sqlite3')) as db:
            p.import_history(db,root);p.sync_workspace(db,root);migrate_reviewed(db,root)
            h=r.register(db,work,original,source['bank'],auth['model'],url=source['source_url'])
            assert r._plan(db,h)==json.loads(z.read('read_plan.json'))
            with p.store.transaction(db):
                p.store._put(db,'semantic_run',auth);p.store._put(db,'product_document_run',dict(run_id=auth['id'],document_id=h))
            for j in journal[:3]:
                with p.store.transaction(db):p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
                assert d.check_proposal(db,j['request_id'])['status']==j['status']
            for j in journal[3:6]:
                q=json.loads(j['request']);assert d.fresh_request(db,q)==q;assert d.wire_for(q,auth['model'])==json.loads(j['wire'])
                with p.store.transaction(db):
                    p.store._put(db,'semantic_proposal',j)
                    for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=j['request_id'],fact_id=fid))
            with p.store.transaction(db):p.store._put(db,'product_group_mode',dict(document_id=h,predecessor=journal[5]['request_id']))
            j=journal[6];q=json.loads(j['request']);assert prepare(db,h,q['binding']['original_blocks'])==q
            with p.store.transaction(db):p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
            assert d.check_proposal(db,j['request_id'])['status']==j['status']
            cards=[c for c in json.loads(z.read('cards.json')) if c.get('request_id')==j['request_id']]
            audit=audit_source_coverage(q,cards);assert audit['covered_chars']==253 and audit['window_chars']==500
            j=journal[7];q=json.loads(j['request']);assert d.fresh_request(db,q)==q;assert d.wire_for(q,auth['model'])==json.loads(j['wire'])
            with p.store.transaction(db):
                p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
                for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=j['request_id'],fact_id=fid))
            check=d.check_proposal(db,j['request_id']);assert check['status']==j['status'] and check['error']==j['error']=='UNIQUE constraint failed: decision.id'
            assert r.status(db,h)==json.loads(z.read('status.json'))
            assert [(x['request_id'],x['receipt']) for x in db.execute('SELECT * FROM semantic_proposal ORDER BY rowid')]==[(x['request_id'],x['receipt']) for x in journal]
            baseline=p.product_metrics(db);print('ACTUAL REPLAY',check['status'],check['error'],baseline)
            snapshot=list(db.execute('SELECT request_id,receipt,status FROM semantic_proposal ORDER BY rowid'))
            # Independent developer fixture based on the original source and raw
            # response. NOT provider output or production approval.
            b=q['batch'];req=group_request(b,V2);assert d.fresh_request(db,journal_request(b,V2))==journal_request(b,V2)
            raw=json.loads(json.loads(j['receipt'])['provider']['raw']);model=copy.deepcopy(raw);model['request_id']=req['request_id']
            model['initiatives']=[dict(model['new_groups'][0]['initiative'],identity='local:I1',owner_fact='F1')]
            for g in model['new_groups']:g.pop('initiative');g['initiative_id']='local:I1'
            removed=model['new_groups'].pop(1);model['held']=[dict(member=removed['members'][0],status='DEFER')]
            with closing(p.open_product(':memory:')) as scratch:
                db.backup(scratch);out=p.apply_reviewed_batch(scratch,b,compile_plan(b,req,model),reviewer='ENGINEERING_FIXTURE_ONLY',origin='ENGINEERING_FIXTURE_REVIEW')
                after=p.product_metrics(scratch);assert out[0]['detail_id']==out[1]['detail_id'];assert after['initiatives']==baseline['initiatives']+1 and after['details']==baseline['details']+2
                assert not scratch.execute('PRAGMA foreign_key_check').fetchall();print('ENGINEERING FIXTURE ONLY',after)
            assert p.product_metrics(db)==baseline and snapshot==list(db.execute('SELECT request_id,receipt,status FROM semantic_proposal ORDER BY rowid'))
            print('PASS exact eight receipts, true failure, V2 fixture, original projection unchanged; zero dispatch.')
            if after_replay is not None:after_replay(db,work,h,journal,auth)
            if revision:
                from replay_identity_coverage import check_revision
                check_revision(db,work,h,journal,auth)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('result',type=Path);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);ap.add_argument('--revision',action='store_true');a=ap.parse_args();verify(a.result,a.root.resolve(),a.revision)
