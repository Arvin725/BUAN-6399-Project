"""Five authentic receipts; two fixture-only continuation slots; no network."""
import argparse,json,hashlib,sqlite3,zipfile
from pathlib import Path
from contextlib import closing
from replay_teammate_quality_actual import verify
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
import semantic_product_quality as quality
from semantic_product_continuation import apply_verified_review

def reject(fn,expected):
    try:fn()
    except (ValueError,sqlite3.IntegrityError) as exc:assert expected.lower() in str(exc).lower(),str(exc)
    else:raise AssertionError('Expected rejection: '+expected)

def check(db,root,h,auth,journal,qid):
    run=auth['id'];reviewer='OFFLINE_SOURCE_REVIEW_EXPERIMENT_NOT_PRODUCTION';receipt_sha=hashlib.sha256(journal[-1]['receipt'].encode()).hexdigest()
    assert apply_verified_review(db,h,run,qid,receipt_sha,reviewer)=='ALREADY_APPLIED'
    reject(lambda:apply_verified_review(db,h,run,qid,'0'*64,reviewer),'hash differs')
    reject(lambda:apply_verified_review(db,h,run,qid,receipt_sha,'another reviewer'),'review differs')
    def forbidden(_):raise AssertionError('Unexpected dispatch')
    reject(lambda:r.advance(db,root,h,run,7,send=forbidden),'no implicit top-up')
    g=d.authorize_continuation(db,h,run,'offline-tranche-2',5)
    assert d.authorize_continuation(db,h,run,'offline-tranche-2',5)==g
    assert d.effective_cap(db,run)==7 and p.store._row(db,'semantic_run',run)['cap']==5
    reject(lambda:d.authorize_continuation(db,h,run,'different-grant',5),'exhausted exactly')
    reject(lambda:d.authorize_continuation(db,h,run,'offline-tranche-2',7),'bound differently')
    reject(lambda:r.advance(db,root,h,run,5,send=forbidden),'no implicit top-up')
    reject(lambda:r.advance(db,root,h,'new-run',7,send=forbidden),'original run')
    q=json.loads(g['group_payload']);assert len(q['fact_ids'])==4
    assert not set(q['fact_ids'])&set(json.loads(journal[3]['request'])['fact_ids'])
    reject(lambda:d._check_continuation_stage(db,p.store._row(db,'semantic_run',run),5,{'stage':'SUPPLEMENT_READ','request_id':'other'}),'frozen group')
    # Negative branches use their own ephemeral database copies and never touch
    # the verified baseline or the successful continuation test.
    for mode in ('invalid','unknown'):
        with closing(p.open_product(':memory:')) as bad:
            db.backup(bad)
            seen=[]
            def broken(w):
                seen.append(w)
                if mode=='unknown':raise TimeoutError('fixture dispatch uncertainty')
                return dict(status='completed',provider_response_id='fixture_invalid',raw='{}',reported_model='engineering_fixture')
            state=r.advance(bad,root,h,run,7,send=broken,stop_at=6)
            assert state['attempts_used']==6 and len(seen)==1,state
            state=r.advance(bad,root,h,run,7,send=forbidden,stop_at=7)
            assert state['attempts_used']==6 and len(seen)==1,state
            assert state['status'] in ('DECISION_REVIEW_REQUIRED','UNRESOLVED_DISPATCH'),state
            assert not bad.execute('SELECT 1 FROM product_quality_link WHERE parent_id=?',(g['group_request'],)).fetchone()
            assert p.product_metrics(bad)==p.product_metrics(db)
    calls=[]
    def send(w):
        data=json.loads(w['input']);calls.append(data['request_id'])
        if 'targets' in data:
            raw=dict(request_id=data['request_id'],verdicts=[dict(target=t['target'],status='CONFIRM_HOLD',reason='Fixture, no semantic verdict.',anchors=list(dict.fromkeys(a for m in t['members'] for a in m['anchors']))) for t in data['targets']])
        else:
            assert data['request_id']==g['group_request']
            held=[]
            for packet in data['packets']:
                ref=next(x for x in packet['refs'].values() if data['refs'][x]['type']=='anchor')
                held.append(dict(member=dict(fact=packet['alias'],reason='Fixture defers, not a source judgment.',support=[dict(ref=ref,quote=None)],classification_correction=None),status='DEFER'))
            raw=dict(request_id=data['request_id'],initiatives=[],new_groups=[],existing_groups=[],held=held)
        return dict(status='completed',provider_response_id='fixture_cont_'+data['request_id'],reported_model='engineering_fixture',raw=json.dumps(raw),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))
    before=p.product_metrics(db)
    state=r.advance(db,root,h,run,7,send=send,stop_at=6);assert state['attempts_used']==6 and state['decision_status'].get('PENDING_REVIEW')==1,state
    assert calls==[g['group_request']]
    path=db.execute('PRAGMA database_list').fetchone()['file']
    with closing(p.open_product(path)) as reopened:
        state=r.advance(reopened,root,h,run,7,send=send,stop_at=7)
        assert state['attempts_used']==7 and state['quality_status']=={'QUALITY_PENDING_REVIEW':1,'QUALITY_REVIEW_APPLIED':1},state
        assert len(calls)==2
        reject(lambda:quality.apply_review(reopened,calls[-1],reviewer='TEST'),'Fixture quality')
        assert d.authorize_continuation(reopened,h,run,'offline-tranche-2',5)==g
        reject(lambda:d.authorize_continuation(reopened,h,run,'offline-tranche-3',7),'Resolve earlier')
        state=r.advance(reopened,root,h,run,7,send=forbidden);assert state['attempts_used']==7,state
        assert p.product_metrics(reopened)==before
        assert not reopened.execute('PRAGMA foreign_key_check').fetchall()
        for j in journal:assert d._get(reopened,j['request_id'])['receipt']==j['receipt']
        target=root/'continuation.zip';r.export(reopened,root,h,target)
        with zipfile.ZipFile(target) as z:
            assert len(json.loads(z.read('journal.json')))==7
            assert json.loads(z.read('continuation_grants.json'))==[g]
            assert json.loads(z.read('authorizations.json'))==[auth]
    print('CONTINUATION PASS: original cap and receipts unchanged; idempotent bound grant; exactly two fixture calls; wrong cap/run/stage rejected; fixture approval blocked; restart/export/foreign keys pass.')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('result',type=Path);ap.add_argument('--baseline',type=Path,required=True);a=ap.parse_args();verify(a.result,a.baseline,check)
