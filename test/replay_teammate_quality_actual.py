"""Replay actual five-receipt trial and test explicit review on a disposable database.
No provider dispatch, never approve in the caller's product database.
"""
import argparse, json, tempfile, zipfile, hashlib
from contextlib import closing
from pathlib import Path
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
import semantic_product_quality as quality


def verify(result, baseline, continuation_check=None, *, replay_reviewer=None, app_preview=None):
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(result) as z:
        assert z.testzip() is None
        root=Path(tmp); source=json.loads(z.read('source_index.json')); journal=json.loads(z.read('journal.json')); auth=json.loads(z.read('authorizations.json'))[0]
        assert len(journal)==5 and auth['cap']==5
        original=root/source['source']; original.write_bytes(z.read('original.pdf'))
        # Read-only source baseline: never open it via the schema-upgrading writer.
        import sqlite3
        with closing(p.open_product(root/'product.sqlite3')) as db, closing(sqlite3.connect(Path(baseline).resolve().as_uri()+'?mode=ro',uri=True)) as base:
            base.backup(db); db.executescript(p.SCHEMA); before=p.product_metrics(db)
            assert (before['initiatives'],before['details'])==(6,39)
            h=r.register(db,root,original,source['bank'],auth['model'],source['publication']['earliest'],source['source_url'],quality_pilot=True)
            assert hashlib.sha256(original.read_bytes()).hexdigest()==h
            assert r._source(db,h)==source and r._plan(db,h)==json.loads(z.read('read_plan.json'))
            if app_preview is not None:
                # Only local run ownership changes in the disposable replay.
                # The requests, wire and provider receipt bytes remain exact.
                auth=dict(auth,id='app-common-'+h)
                journal=[dict(j,run_id=auth['id']) for j in journal]
            with p.store.transaction(db):
                p.store._put(db,'semantic_run',auth);p.store._put(db,'product_document_run',dict(run_id=auth['id'],document_id=h))
            for j in journal[:3]:
                q=json.loads(j['request']);assert d.fresh_request(db,q)==q and d.wire_for(q,auth['model'])==json.loads(j['wire'])
                with p.store.transaction(db):p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
                assert d.check_proposal(db,j['request_id'])['status']==j['status']
            j=journal[3];q=json.loads(j['request']);rid=j['request_id']
            audit=json.loads(z.read('group_reference_audits.json'))[0];old=json.loads(audit['payload'])
            assert d.fresh_request(db,q)==q and d.wire_for(q,auth['model'])==json.loads(j['wire'])
            with p.store.transaction(db):
                p.store._put(db,'semantic_proposal',dict(j,status=old['prior_status'],error=old['prior_error']))
                for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=rid,fact_id=fid))
            assert d.recover_packet_aliases(db,rid,h)['status']=='PENDING_REVIEW'
            assert dict(db.execute('SELECT * FROM product_group_reference_audit WHERE request_id=?',(rid,)).fetchone())==audit
            assert dict(db.execute('SELECT * FROM product_group_derivative WHERE request_id=?',(rid,)).fetchone())==json.loads(z.read('group_derivatives.json'))[0]
            j=journal[4];qr=json.loads(j['request']);qid=j['request_id']
            assert quality.prepare(db,rid)==qr and d.wire_for(qr,auth['model'])==json.loads(j['wire'])
            with p.store.transaction(db):
                p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
                p.store._put(db,'product_quality_link',json.loads(z.read('quality_links.json'))[0])
            assert d.check_proposal(db,qid)['status']=='QUALITY_PENDING_REVIEW'
            assert r.status(db,h)==json.loads(z.read('status.json'))
            assert p.product_metrics(db)['details']==before['details']
            replay=root/'replay.zip';r.export(db,root,h,replay)
            with zipfile.ZipFile(replay) as zz:
                for name in ('cards.json','dispositions.json','journal.json','quality_links.json','group_reference_audits.json','group_derivatives.json'):
                    expected=journal if app_preview is not None and name=='journal.json' else json.loads(z.read(name))
                    assert json.loads(zz.read(name))==expected,name
            _,raw,origin=d._response(d._get(db,qid));assert origin=='PROVIDER'
            projection=quality.validate_review(qr,raw)
            assert set(projection['withhold'])=={'ai_teammate_claimed_operational_value'} and not projection['reconsider']
            if app_preview is not None:
                app_preview(db,root,h)
                return
            # Explicitly calibrated against original PDF: release and future channel commitment.
            # This is a source-reviewed experiment in a disposable DB, NOT auto-approval.
            if continuation_check:
                from semantic_product_continuation import apply_verified_review
                apply_verified_review(db,h,auth['id'],qid,hashlib.sha256(j['receipt'].encode()).hexdigest(),replay_reviewer or 'OFFLINE_SOURCE_REVIEW_EXPERIMENT_NOT_PRODUCTION')
            else:quality.apply_review(db,qid,reviewer='OFFLINE_SOURCE_REVIEW_EXPERIMENT_NOT_PRODUCTION')
            after=p.product_metrics(db)
            assert (after['initiatives'],after['details'],after['source_documents'])==(7,41,14),after
            assert (after['followed_initiatives'],after['followed_details'])==(before['followed_initiatives'],before['followed_details'])
            assert d._get(db,rid)['status']=='APPLIED' and d._get(db,qid)['status']=='QUALITY_REVIEW_APPLIED'
            for j in journal:assert d._get(db,j['request_id'])['receipt']==j['receipt']
            planned=d.plan_document(db,h)
            assert sum(map(len,planned))==4,planned
            print('REVIEW VERDICTS:',json.dumps(raw['verdicts'],ensure_ascii=False))
            print('BEFORE:',before,'AFTER:',after)
            print('NEXT BATCH SIZES:',list(map(len,planned)))
            decisions=json.loads(json.loads(z.read('group_derivatives.json'))[0]['compiled'])['decisions']
            applied=[(x['fact_id'],db.execute('SELECT status FROM integration_decision WHERE fact_id=?',(x['fact_id'],)).fetchone()[0]) for x in decisions]
            assert [status for _,status in applied]==['ACCEPTED','ACCEPTED','PENDING','ACCEPTED']
            print('APPLIED STATES:',applied)
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
            # A stopped original run never dispatches more work.
            def forbidden(_):raise AssertionError('Unexpected provider dispatch')
            state=r.advance(db,root,h,auth['id'],auth['cap'],send=forbidden,stop_at=5)
            assert state['attempts_used']==5 and state['status']=='PAUSED_BUDGET',state
            print('PASS: five exact real receipts; independent quality verdict; explicit isolated review; remaining candidate plan; unchanged receipts; cap; foreign keys. Zero new provider calls.')
            if continuation_check:continuation_check(db,root,h,auth,journal,qid)

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('result',type=Path);a.add_argument('--baseline',type=Path,required=True);x=a.parse_args();verify(x.result,x.baseline)
