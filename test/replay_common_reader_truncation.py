"""Offline replay of the actual returned pilot ZIP on a fresh disposable baseline.
Usage: PYTHONPATH=code python test/replay_common_reader_truncation.py RESULT.zip
No network dispatch; the one continuation response is an explicitly labeled fixture.
"""
import argparse,json,sqlite3,tempfile,zipfile
from pathlib import Path
from contextlib import closing
from unittest.mock import Mock
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
from semantic_product_migration import migrate_reviewed


def verify(result,root):
    with tempfile.TemporaryDirectory() as tmp,zipfile.ZipFile(result) as z:
        work=Path(tmp);source=json.loads(z.read('source_index.json'));journal=json.loads(z.read('journal.json'))
        original=work/Path(source['source']).name;original.write_bytes(z.read('original.pdf'))
        auth=json.loads(z.read('authorizations.json'))[0]
        with closing(p.open_product(work/'product.sqlite3')) as db:
            p.import_history(db,root);p.sync_workspace(db,root);migrate_reviewed(db,root)
            h=r.register(db,work,original,source['bank'],auth['model'],url=source['source_url'])
            assert r._plan(db,h)==json.loads(z.read('read_plan.json'))
            with p.store.transaction(db):
                p.store._put(db,'semantic_run',auth);p.store._put(db,'product_document_run',dict(run_id=auth['id'],document_id=h))
            for j in journal[:3]:
                with p.store.transaction(db):p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
                assert d.check_proposal(db,j['request_id'])['status']==j['status']
            j=journal[3];q=json.loads(j['request']);assert d.fresh_request(db,q)==q
            with p.store.transaction(db):
                p.store._put(db,'semantic_proposal',j)
                for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=j['request_id'],fact_id=fid))
            assert r.status(db,h)==json.loads(z.read('status.json'))
            before=p.product_metrics(db)
            for rid,doc in [(journal[0]['request_id'],h),(j['request_id'],'wrong-document')]:
                try:d.release_truncated(db,rid,doc)
                except ValueError:pass
                else:raise AssertionError('Unexpected release')
            released=d.release_truncated(db,j['request_id'],h)
            assert released['status']=='SUPERSEDED_TRUNCATED' and released['receipt']==j['receipt'] and released['wire']==j['wire']
            assert d.release_truncated(db,j['request_id'],h)['status']==released['status']
            groups=d.plan_document(db,h);assert list(map(len,groups))==[4,4,4,4,4,2]
            assert db.execute('SELECT COUNT(*) FROM semantic_proposal').fetchone()[0]==4
            def send(w):
                q=json.loads(w['input']);ds=[]
                for packet in q['packets']:
                    f=packet['fact']['id'];ref=next(x for x in packet['refs'].values() if q['refs'][x]['type']=='anchor')
                    ds.append(dict(fact_id=f,action='DEFER',reason='Engineering fixture, not model judgment.',evidence=[dict(ref=ref,quote=q['refs'][ref]['text'])]))
                return dict(status='completed',provider_response_id='fixture_after_truncation',reported_model=auth['model'],raw=json.dumps(dict(request_id=q['request_id'],decisions=ds)),usage=None)
            sender=Mock(side_effect=send)
            a=r.advance(db,work,h,auth['id'],auth['cap'],send=sender)
            assert a['attempts_used']==5 and a['remaining_authorization']==7 and sender.call_count==1 and a['decision_status']['PENDING_REVIEW']==1
            assert r.advance(db,work,h,auth['id'],auth['cap'],send=sender)['attempts_used']==5 and sender.call_count==1
            assert p.product_metrics(db)==before and db.execute('PRAGMA foreign_key_check').fetchall()==[]
            print('PASS: exact pilot replay, original receipt preserved, bounded replan, one fixture dispatch, no approval or duplicate reading.')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('result',type=Path);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a=ap.parse_args();verify(a.result,a.root)
