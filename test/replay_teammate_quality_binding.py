"""Replay seven actual provider receipts in a disposable DB; no dispatch."""
import argparse,copy,hashlib,json,zipfile
from pathlib import Path
from contextlib import closing
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_product_reader as r
import semantic_product_quality as quality
from semantic_product_continuation import apply_verified_review
from replay_teammate_quality_actual import verify


def run(result,prior,baseline,after_check=None):
    with zipfile.ZipFile(result) as z:
        assert z.testzip() is None
        data={n[:-5]:json.loads(z.read(n)) for n in z.namelist() if n.endswith('.json')}
    journal=data['journal']; sixth,seventh=journal[-2:]; rid=sixth['request_id']; qid=seventh['request_id']; grant,=data['continuation_grants']
    reviewer=data['group_reviews'][0]['reviewer'].split(' | quality receipt ')[0]
    assert len(journal)==7 and seventh['status']=='VALIDATION_FAILED'
    def check(db,root,h,auth,previous,oldqid):
        assert journal[:5]==[d._get(db,j['request_id']) for j in journal[:5]]
        assert d.authorize_continuation(db,h,auth['id'],grant['id'],5)==grant
        q=json.loads(sixth['request']);assert d.fresh_request(db,q)==q and d.wire_for(q,auth['model'])==json.loads(sixth['wire'])
        with p.store.transaction(db):
            p.store._put(db,'semantic_proposal',dict(sixth,status='VALIDATION_FAILED',error='Unknown candidate alias'))
            for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=rid,fact_id=fid))
        assert d.recover_packet_aliases(db,rid,h)['status']=='PENDING_REVIEW'
        qr=json.loads(seventh['request']);assert quality.prepare(db,rid)==qr and d.wire_for(qr,auth['model'])==json.loads(seventh['wire'])
        with p.store.transaction(db):
            p.store._put(db,'semantic_proposal',dict(seventh,status='RECEIVED',error=None))
            p.store._put(db,'product_quality_link',data['quality_links'][1])
        assert d.check_proposal(db,qid)==seventh
        assert r.status(db,h)==data['status']
        before=p.product_metrics(db)
        assert (before['initiatives'],before['details'],before['source_documents'])==(7,41,14)
        _,raw,origin=d._response(seventh)
        try:quality.validate_review(qr,raw)
        except ValueError as e:assert str(e)=='Quality response binding differs'
        else:raise AssertionError('Strict validator accepted wrong ID')
        for case in ('foreign_id','missing_target','foreign_anchor','duplicate_target','fixture'):
            bad=copy.deepcopy(raw);o=origin
            if case=='foreign_id':bad['request_id']='unrelated'
            elif case=='missing_target':bad['verdicts'].pop()
            elif case=='foreign_anchor':bad['verdicts'][0]['anchors']=['unknown']
            elif case=='duplicate_target':bad['verdicts'].append(bad['verdicts'][0])
            else:o='ENGINEERING_FIXTURE'
            try:quality._binding_projection(db,seventh,qr,bad,o)
            except ValueError:pass
            else:raise AssertionError('Bad recovery accepted: '+case)
        assert quality.recover_parent_binding(db,qid,h)['status']=='QUALITY_PENDING_REVIEW'
        assert quality.recover_parent_binding(db,qid,h)['status']=='QUALITY_PENDING_REVIEW'
        assert p.product_metrics(db)==before
        assert d._get(db,qid)['receipt']==seventh['receipt']
        with closing(p.open_product(db.execute('PRAGMA database_list').fetchone()['file'])) as reopened:
            label='OFFLINE_SOURCE_REVIEW_EXPERIMENT_NOT_PRODUCTION'
            sig=hashlib.sha256(seventh['receipt'].encode()).hexdigest()
            apply_verified_review(reopened,h,auth['id'],qid,sig,label)
            assert apply_verified_review(reopened,h,auth['id'],qid,sig,label)=='ALREADY_APPLIED'
            after=p.product_metrics(reopened)
            assert (after['initiatives'],after['details'],after['source_documents'])==(7,44,14),after
            assert (after['followed_initiatives'],after['followed_details'])==(5,7)
            assert d._get(reopened,qid)['status']=='QUALITY_REVIEW_APPLIED'
            assert d._get(reopened,rid)['status']=='APPLIED'
            for j in journal:assert d._get(reopened,j['request_id'])['receipt']==j['receipt']
            assert d.effective_cap(reopened,auth['id'])==7
            assert reopened.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(auth['id'],)).fetchone()[0]==7
            assert not reopened.execute('PRAGMA foreign_key_check').fetchall()
            assert reopened.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            out=root/'reviewed.zip';r.export(reopened,root,h,out)
            with zipfile.ZipFile(out) as z:
                assert len(json.loads(z.read('quality_binding_audits.json')))==1
                assert len(json.loads(z.read('journal.json')))==7
                assert json.loads(z.read('continuation_grants.json'))==[grant]
            print('QUALITY RECOVERY PASS',before,after,'seven unchanged receipts; explicit isolated review; no new authorization or dispatch')
            if after_check:after_check(reopened,root,h)
    verify(prior,baseline,check,replay_reviewer=reviewer)

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('result',type=Path);a.add_argument('prior',type=Path);a.add_argument('--baseline',type=Path,required=True);x=a.parse_args();run(x.result,x.prior,x.baseline)
