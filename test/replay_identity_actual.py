"""Replay actual ten receipts. Separate isolated source review, zero dispatch."""
import argparse,json,zipfile
from contextlib import closing
from pathlib import Path
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
import semantic_product_supplement as s
from replay_event_group_actual import verify


def check_actual(db,work,h,old,auth,path):
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        journal=json.loads(z.read('journal.json'));status=json.loads(z.read('status.json'))
        assert len(journal)==10 and json.loads(z.read('authorizations.json'))==[auth]
        assert all(all(a[k]==b[k] for k in ('request_id','request','wire','receipt')) for a,b in zip(old,journal))
        assert z.read('original.pdf')==r._original(work,db,h).read_bytes()
        assert json.loads(z.read('read_plan.json'))==r._plan(db,h)
        baseline=p.product_metrics(db)
        revision=d.release_identity_revision(db,old[-1]['request_id'],h,old[-2]['request_id'])
        assert revision==json.loads(z.read('identity_revision.json'))[0]
        for j in journal[-2:]:
            q=json.loads(j['request']);assert d.fresh_request(db,q)==q
            assert d.wire_for(q,auth['model'])==json.loads(j['wire'])
            with p.store.transaction(db):
                p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
                for fid in q.get('fact_ids',[]):p.store._put(db,'semantic_proposal_fact',dict(request_id=j['request_id'],fact_id=fid))
            saved=d.check_proposal(db,j['request_id']);assert saved['status']==j['status'],saved
        assert status==r.status(db,h)
        assert [dict(x) for x in db.execute('SELECT * FROM semantic_proposal ORDER BY rowid')]==journal
        assert [dict(x) for x in db.execute('SELECT * FROM product_group_derivative')]==json.loads(z.read('group_derivatives.json'))
        assert p.product_metrics(db)==baseline
        export=work/'ten-replay.zip';r.export(db,work,h,export)
        with zipfile.ZipFile(export) as replay:
            assert sorted(json.loads(replay.read('cards.json')),key=lambda x:x['id'])==sorted(json.loads(z.read('cards.json')),key=lambda x:x['id'])
            assert json.loads(replay.read('supplements.json'))==json.loads(z.read('supplements.json'))
        print('ACTUAL TEN RECEIPTS:',r.status(db,h),flush=True)
        raw=json.loads(json.loads(journal[-1]['receipt'])['provider']['raw']);rid=journal[-1]['request_id']
        q=json.loads(journal[-1]['request']);compiled=json.loads(json.loads(z.read('group_derivatives.json'))[0]['compiled'])
        assert len(raw['initiatives'])==1 and len(raw['new_groups'])==2
        assert [x['action'] for x in compiled['decisions']]==['NEW_DETAIL','SAME_EVENT','NEW_DETAIL','DEFER']
        assert raw['held'][0]['status']=='NEEDS_ATOMIZATION'
        original_derivative=[dict(x) for x in db.execute('SELECT * FROM product_group_derivative')]
        # Prepare a new independent review of the real tenth receipt without dispatch.
        import semantic_product_quality as quality
        qr=quality.prepare(db,rid);assert d.fresh_request(db,qr)==qr
        assert len(qr['payload']['targets'])==3 and qr['payload']['proposal']==raw
        assert qr['payload']['refs']==q['group']['refs']
        assert qr['payload']['registry']==q['group']['registry']
        assert json.loads(d.wire_for(qr,auth['model'])['input'])['request_id']==qr['request_id']
        print('QUALITY PREPARATION ONLY:',len(qr['payload']['targets']),'targets; no provider call.',flush=True)
        def no_call(w):raise AssertionError('No additional calls allowed')
        with closing(p.open_product(':memory:')) as scratch:
            db.backup(scratch)
            for invalid in ({'nonexistent':'reason'},{raw['new_groups'][0]['group']:'Hold owner group while dependent remains'}):
                try:d.approve(scratch,rid,reviewer='ISOLATED_SOURCE_REVIEW_TEST',defer_groups=invalid)
                except (ValueError,KeyError):pass
                else:raise AssertionError('Invalid review should fail atomically')
                assert p.product_metrics(scratch)==baseline and d._get(scratch,rid)['status']=='PENDING_REVIEW'
            hold={raw['new_groups'][1]['group']:'General claimed product quality/speed benefit; no specific measurement, baseline or independent outcome is reported.'}
            outcome=d.approve(scratch,rid,reviewer='ISOLATED_SOURCE_REVIEW_TEST',defer_groups=hold)
            after=p.product_metrics(scratch)
            assert [x['action'] for x in outcome]==['NEW_DETAIL','SAME_EVENT','DEFER','DEFER']
            assert outcome[0]['detail_id']==outcome[1]['detail_id']
            assert after['initiatives']==baseline['initiatives']+1 and after['details']==baseline['details']+1
            assert d.approve(scratch,rid,reviewer='ISOLATED_SOURCE_REVIEW_TEST',defer_groups=hold)=='ALREADY_APPLIED'
            try:d.approve(scratch,rid,reviewer='ISOLATED_SOURCE_REVIEW_TEST')
            except ValueError:pass
            else:raise AssertionError('Changed review should not silently pass')
            assert original_derivative==[dict(x) for x in scratch.execute('SELECT * FROM product_group_derivative')]
            assert [x['receipt'] for x in scratch.execute('SELECT receipt FROM semantic_proposal ORDER BY rowid')]==[x['receipt'] for x in journal]
            review=json.loads(scratch.execute('SELECT response FROM semantic_review WHERE request_id=?',(q['batch']['request_id'],)).fetchone()[0])
            assert review['decisions'][0:2]==compiled['decisions'][0:2] and review['decisions'][3]==compiled['decisions'][3]
            assert review['decisions'][2]['action']=='DEFER' and review['decisions'][2]['reason'].startswith('SOURCE_REVIEW_DEFER:')
            assert s.queue_reviewed_parents(scratch,h)==[]
            assert scratch.execute('SELECT COUNT(*) FROM product_supplement_packet WHERE parent_fact=?',(compiled['decisions'][3]['fact_id'],)).fetchone()[0]==1
            state=r.advance(scratch,work,h,auth['id'],auth['cap'],send=no_call)
            assert state['status']=='PAUSED_PILOT_LIMIT' and state['attempts_used']==10
            assert not scratch.execute('PRAGMA foreign_key_check').fetchall()
            print('ISOLATED SOURCE REVIEW:',after,'; queued compound parent, no new calls',flush=True)
        assert p.product_metrics(db)==baseline and d._get(db,rid)['status']=='PENDING_REVIEW'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        print('PASS: actual ten receipts, source-reviewed whole-group deferral, rollback, idempotency, provenance, atomization queue, cap. No dispatch or live approval.',flush=True)

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('eight',type=Path);a.add_argument('ten',type=Path);a.add_argument('--root',type=Path,required=True);args=a.parse_args()
    verify(args.eight,args.root.resolve(),after_replay=lambda db,work,h,j,auth:check_actual(db,work,h,j,auth,args.ten))
