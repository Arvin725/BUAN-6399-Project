"""Replay all four actual receipts; recover explicit reference aliases offline.
Requires verified migrated baseline (6/39), never dispatches provider calls.
"""
import argparse,copy,json,tempfile,zipfile
from contextlib import closing
from pathlib import Path
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
import semantic_product_quality as quality
from semantic_group_plan import compile_plan,resolve_packet_aliases

def verify(result,baseline):
    with tempfile.TemporaryDirectory() as tmp,zipfile.ZipFile(result) as z:
        assert z.testzip() is None
        root=Path(tmp);source=json.loads(z.read('source_index.json'));journal=json.loads(z.read('journal.json'));auth=json.loads(z.read('authorizations.json'))[0]
        assert len(journal)==4
        original=root/source['source'];original.write_bytes(z.read('original.pdf'))
        with closing(p.open_product(root/'product.sqlite3')) as db,closing(p.open_product(baseline)) as base:
            base.backup(db);before=p.product_metrics(db)
            assert (before['initiatives'],before['details'])==(6,39)
            h=r.register(db,root,original,source['bank'],auth['model'],source['publication']['earliest'],source['source_url'],quality_pilot=True)
            assert r._source(db,h)==source and r._plan(db,h)==json.loads(z.read('read_plan.json'))
            with p.store.transaction(db):
                p.store._put(db,'semantic_run',auth);p.store._put(db,'product_document_run',dict(run_id=auth['id'],document_id=h))
            for j in journal[:3]:
                q=json.loads(j['request']);assert d.fresh_request(db,q)==q and d.wire_for(q,auth['model'])==json.loads(j['wire'])
                with p.store.transaction(db):p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
                assert d.check_proposal(db,j['request_id'])['status']==j['status']
            j=journal[-1];q=json.loads(j['request']);rid=j['request_id'];raw=json.loads(json.loads(j['receipt'])['provider']['raw'])
            assert d.fresh_request(db,q)==q and d.wire_for(q,auth['model'])==json.loads(j['wire'])
            with p.store.transaction(db):
                p.store._put(db,'semantic_proposal',j)
                for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=rid,fact_id=fid))
            assert r.status(db,h)==json.loads(z.read('status.json'))
            initial=root/'before.zip';r.export(db,root,h,initial)
            with zipfile.ZipFile(initial) as replay:
                assert sorted(json.loads(replay.read('cards.json')),key=lambda x:x['id'])==sorted(json.loads(z.read('cards.json')),key=lambda x:x['id'])
                assert json.loads(replay.read('dispositions.json'))==json.loads(z.read('dispositions.json'))
            norm,changes=resolve_packet_aliases(q['group'],raw);assert len(changes)==5 and len({x['resolved'] for x in changes})==4
            assert raw['new_groups'][0]['members'][1]['support'][0]['ref']=='A1'
            for bad in ('unknown','foreign','bad_quote','missing_anchor'):
                altered=copy.deepcopy(raw);m=altered['new_groups'][0]['members'][1]
                if bad=='unknown':m['support'][0]['ref']='UNKNOWN'
                if bad=='foreign':m['support'][0]['ref']=changes[0]['resolved']
                if bad=='bad_quote':m['support'][0]['quote']='not the exact anchor'
                if bad=='missing_anchor':m['support'][0].update(ref='B1',quote='bogus')
                try:compile_plan(q['batch'],q['group'],altered)
                except ValueError:pass
                else:raise AssertionError('Invalid reference accepted: '+bad)
            row=d.recover_packet_aliases(db,rid,h);assert row['status']=='PENDING_REVIEW',row
            assert row['receipt']==j['receipt'] and row['wire']==j['wire'] and row['request']==j['request']
            audit=json.loads(db.execute('SELECT payload FROM product_group_reference_audit WHERE request_id=?',(rid,)).fetchone()[0]);assert audit['prior_error']==j['error'] and audit['expansions']==changes
            assert d.recover_packet_aliases(db,rid,h)==row
            compiled=json.loads(db.execute('SELECT compiled FROM product_group_derivative WHERE request_id=?',(rid,)).fetchone()[0]);assert [x['action'] for x in compiled['decisions']]==['NEW_DETAIL','SAME_EVENT','NEW_DETAIL','NEW_DETAIL'];assert compiled['decisions'][2]['detail']['modality']=='PROSPECTIVE'
            assert raw['new_groups'][1]['detail']['classification_correction'] in compiled['decisions'][2]['detail']['classification_correction'] and raw['new_groups'][1]['members'][0]['classification_correction'] in compiled['decisions'][2]['detail']['classification_correction']
            assert p.product_metrics(db)['details']==before['details']
            qr=quality.prepare(db,rid);assert d.fresh_request(db,qr)==qr and len(qr['payload']['targets'])==3
            assert qr['payload']['proposal']==norm and qr['version']==quality.SCOPED_VERSION
            assert set(d.wire_for(qr,auth['model'])['text']['format']['schema']['$defs']['Verdict']['properties']['anchors']['items']['enum'])=={a for t in qr['payload']['targets'] for m in t['members'] for a in m['anchors']}
            assert db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(auth['id'],)).fetchone()[0]==4
            try:d.approve(db,rid,reviewer='TEST_ONLY')
            except ValueError as e:assert 'Quality pilot requires' in str(e)
            else:raise AssertionError('Unreviewed approval accepted')
            # Exercise the fifth-call routing with an explicitly simulated quality response.
            calls=[]
            def fixture(w):
                calls.append(w);data=json.loads(w['input']);assert data['request_id']==qr['request_id']
                return dict(status='completed',provider_response_id='fixture_teammate_quality_only',reported_model='engineering_fixture',raw=json.dumps(dict(request_id=data['request_id'],verdicts=[dict(target=t['target'],status='WITHHOLD',reason='Engineering fixture only',anchors=list(dict.fromkeys(a for m in t['members'] for a in m['anchors']))) for t in data['targets']])))
            state=r.advance(db,root,h,auth['id'],auth['cap'],send=fixture,stop_at=5);assert state['attempts_used']==5 and state['quality_status']=={'QUALITY_PENDING_REVIEW':1},state
            state=r.advance(db,root,h,auth['id'],auth['cap'],send=fixture,stop_at=5);assert len(calls)==1 and state['attempts_used']==5
            try:quality.apply_review(db,qr['request_id'],reviewer='TEST_ONLY')
            except ValueError as e:assert 'Fixture quality' in str(e)
            else:raise AssertionError('Fixture quality approved')
            assert p.product_metrics(db)['details']==before['details'] and not db.execute('PRAGMA foreign_key_check').fetchall()
            print('PASS: four real receipts, exact original/plan/cards/dispositions, five scoped reference expansions, both correction rationales, four rejection cases, pending review, no approval, single simulated quality call, cap and idempotency. Zero provider calls.',flush=True)

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('result',type=Path);a.add_argument('--baseline',type=Path,required=True);x=a.parse_args();verify(x.result,x.baseline)
