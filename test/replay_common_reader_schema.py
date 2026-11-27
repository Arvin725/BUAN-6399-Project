"""Offline replay of the actual returned pilot ZIP on a fresh disposable baseline.
Usage: PYTHONPATH=code python test/replay_common_reader_schema.py RESULT.zip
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
            for j in journal[3:]:
                q=json.loads(j['request']);assert d.fresh_request(db,q)==q
                assert d.wire_for(q,auth['model'])==json.loads(j['wire'])
                with p.store.transaction(db):
                    p.store._put(db,'semantic_proposal',j)
                    for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=j['request_id'],fact_id=fid))
            j=journal[-1];assert d.check_proposal(db,j['request_id'])['status']=='VALIDATION_FAILED'
            assert r.status(db,h)==json.loads(z.read('status.json'))
            before=p.product_metrics(db)
            for rid,doc in [(journal[0]['request_id'],h),(journal[3]['request_id'],h),(j['request_id'],'wrong-document')]:
                try:d.release_invalid_schema(db,rid,doc)
                except ValueError:pass
                else:raise AssertionError('Unexpected release')
            released=d.release_invalid_schema(db,j['request_id'],h)
            assert released['status']=='SUPERSEDED_VALIDATION' and released['receipt']==j['receipt'] and released['wire']==j['wire']
            assert d.release_invalid_schema(db,j['request_id'],h)['status']==released['status']
            groups=d.plan_document(db,h);assert list(map(len,groups))==[4,4,4,4,4,2]
            assert db.execute('SELECT COUNT(*) FROM semantic_proposal').fetchone()[0]==5
            new=p.prepare_batch(db,groups[0]);old=json.loads(j['request']);assert new['fact_ids']==old['fact_ids'] and new['request_id']!=old['request_id']
            wire=d.wire_for(new,auth['model']);fmt=wire['text']['format']['schema']
            assert fmt['$defs']['Split']['properties']['parts']['minItems']==2
            assert fmt['properties']['decisions']['minItems']==fmt['properties']['decisions']['maxItems']==4
            assert 'response_contract' not in json.loads(wire['input'])
            from jsonschema import Draft202012Validator
            raw=json.loads(json.loads(j['receipt'])['provider']['raw']);raw['request_id']=new['request_id']
            assert Draft202012Validator(json.loads(j['wire'])['text']['format']['schema']).is_valid(raw)
            assert not Draft202012Validator(fmt).is_valid(raw)
            print('wire JSON characters old/new:',len(j['wire']),len(d.canonical(wire)))
            # Developer reference fixture, NOT a normalization or provider judgment.
            # Construct explicit source-bound new/duplicate/defer/new decisions
            # to exercise the local-ID writer in an isolated replay.
            def send(w):
                q=json.loads(w['input']);ds=[]
                for ix,packet in enumerate(q['packets']):
                    f=packet['fact']['id'];ref=next(x for x in packet['refs'].values() if q['refs'][x]['type']=='anchor')
                    evidence=[dict(ref=ref,quote=q['refs'][ref]['text'])]
                    item=dict(fact_id=f,reason='Developer source reference; engineering fixture only.',evidence=evidence)
                    if ix==1:
                        item.update(action='SAME_EVENT',existing_detail_id='local:'+q['fact_ids'][0],classification_correction=None)
                    elif ix==2:
                        item.update(action='DEFER')
                    else:
                        orig=raw['decisions'][ix]['parts'][0]
                        item.update(action='NEW_DETAIL',initiative=orig['initiative'],feature=orig['feature'],detail=orig['detail'])
                    ds.append(item)
                response=dict(request_id=q['request_id'],decisions=ds)
                assert Draft202012Validator(w['text']['format']['schema']).is_valid(response)
                return dict(status='completed',provider_response_id='fixture_after_schema_upgrade',reported_model=auth['model'],raw=json.dumps(response),usage=None)
            sender=Mock(side_effect=send)
            a=r.advance(db,work,h,auth['id'],auth['cap'],send=sender)
            assert a['attempts_used']==6 and a['remaining_authorization']==6 and sender.call_count==1 and a['decision_status']['PENDING_REVIEW']==1
            assert r.advance(db,work,h,auth['id'],auth['cap'],send=sender)['attempts_used']==6 and sender.call_count==1
            assert p.product_metrics(db)==before and db.execute('PRAGMA foreign_key_check').fetchall()==[]
            # Verify the exact fixture can write one new identity and two unique
            # details, including the earlier-local duplicate, on a disposable copy.
            with closing(p.open_product(':memory:')) as scratch:
                db.backup(scratch)
                d.approve(scratch,new['request_id'],reviewer='ENGINEERING_FIXTURE_ONLY')
                after=p.product_metrics(scratch)
                print('fixture projection only:',before,after)
                assert after['initiatives']==before['initiatives']+1 and after['details']==before['details']+2
            assert p.product_metrics(db)==before
            print('PASS: exact five-receipt replay, original receipt preserved, versioned schema upgrade, one fixture dispatch, no approval or duplicate reading.')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('result',type=Path);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a=ap.parse_args();verify(a.result,a.root)
