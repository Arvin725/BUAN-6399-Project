"""Reconstruct six actual receipts and exact original continuation grant in a disposable DB.
The seventh response is an injected fixture; no provider dispatch or product approval.
"""
import argparse, json, zipfile
from contextlib import closing
from pathlib import Path
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_product_reader as r
import semantic_product_quality as quality
from replay_teammate_quality_actual import verify
from replay_continuation_candidate_ids import verify as verify_ids


def run(result, prior, baseline):
    verify_ids(result,prior)
    with zipfile.ZipFile(result) as z:
        data={n[:-5]:json.loads(z.read(n)) for n in z.namelist() if n.endswith('.json')}
    journal=data['journal']; saved_grant,=data['continuation_grants']; sixth=journal[-1]; rid=sixth['request_id']
    review,=data['group_reviews']; reviewer=review['reviewer'].split(' | quality receipt ')[0]
    assert len(journal)==6 and sixth['status']=='VALIDATION_FAILED' and sixth['error']=='Unknown candidate alias'
    def check(db,root,h,auth,previous,qid):
        run_id=auth['id']; assert journal[:3]==previous[:3]
        assert d.authorize_continuation(db,h,run_id,saved_grant['id'],5)==saved_grant
        q=json.loads(sixth['request']); assert d.fresh_request(db,q)==q and d.wire_for(q,auth['model'])==json.loads(sixth['wire'])
        assert q==json.loads(saved_grant['group_payload']) and d.effective_cap(db,run_id)==7
        with p.store.transaction(db):
            p.store._put(db,'semantic_proposal',sixth)
            for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=rid,fact_id=fid))
        assert r.status(db,h)==data['status']
        out=root/'before.zip';r.export(db,root,h,out)
        with zipfile.ZipFile(out) as z:
            for n in ('journal','cards','dispositions','authorizations','continuation_grants','group_reviews','group_derivatives','group_reference_audits','quality_links'):
                assert json.loads(z.read(n+'.json'))==data[n],n
        def forbidden(_):raise AssertionError('Unexpected dispatch')
        before=p.product_metrics(db)
        assert r.advance(db,root,h,run_id,7,send=forbidden)['attempts_used']==6
        assert d.recover_packet_aliases(db,rid,h)['status']=='PENDING_REVIEW'
        assert d.recover_packet_aliases(db,rid,h)['status']=='PENDING_REVIEW'
        audit=dict(db.execute('SELECT * FROM product_group_reference_audit WHERE request_id=?',(rid,)).fetchone());assert json.loads(audit['payload'])['prior_error']==sixth['error']
        assert p.product_metrics(db)==before
        qr=quality.prepare(db,rid); assert len(qr['payload']['targets'])==4
        calls=[]
        def send(w):
            inp=json.loads(w['input']);assert inp['request_id']==qr['request_id'];calls.append(inp['request_id'])
            raw=dict(request_id=inp['request_id'],verdicts=[dict(target=t['target'],status='CONFIRM_HOLD' if t['kind']=='HELD' else 'WITHHOLD',reason='Engineering fixture; not a semantic verdict.',anchors=sorted({a for m in t['members'] for a in m['anchors']})) for t in inp['targets']])
            return dict(status='completed',provider_response_id='fixture_recovery_'+qr['request_id'],reported_model='engineering_fixture',raw=json.dumps(raw),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))
        with closing(p.open_product(db.execute('PRAGMA database_list').fetchone()['file'])) as reopened:
            state=r.advance(reopened,root,h,run_id,7,send=send,stop_at=7)
            assert state['attempts_used']==7 and state['quality_status']=={'QUALITY_PENDING_REVIEW':1,'QUALITY_REVIEW_APPLIED':1},state
            assert calls==[qr['request_id']]
            assert r.advance(reopened,root,h,run_id,7,send=forbidden)['attempts_used']==7
            try:quality.apply_review(reopened,qr['request_id'],reviewer='TEST')
            except ValueError as e:assert 'Fixture quality' in str(e),str(e)
            else:raise AssertionError('Fixture quality accepted')
            for j in journal:assert d._get(reopened,j['request_id'])['receipt']==j['receipt']
            assert p.product_metrics(reopened)==before and not reopened.execute('PRAGMA foreign_key_check').fetchall()
            assert reopened.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            out=root/'after.zip';r.export(reopened,root,h,out)
            with zipfile.ZipFile(out) as z:
                assert len(json.loads(z.read('journal.json')))==7
                assert json.loads(z.read('continuation_grants.json'))==[saved_grant]
                assert json.loads(z.read('authorizations.json'))==data['authorizations']
                metrics=json.loads(z.read('product_metrics.json'));assert metrics['all']==before
                for field in ('initiatives','details','source_documents','followed_initiatives','followed_details'):
                    assert sum(x[field] for x in metrics['by_bank'].values())==before[field]
            print('RECOVERY PASS:',rid,'quality targets',len(qr['payload']['targets']),'metrics',before,'six authentic receipts preserved; exactly one fixture dispatch; no approval or top-up.')
    verify(prior,baseline,check,replay_reviewer=reviewer)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('result',type=Path);ap.add_argument('prior',type=Path);ap.add_argument('--baseline',type=Path,required=True);a=ap.parse_args();run(a.result,a.prior,a.baseline)
