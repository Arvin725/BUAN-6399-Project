"""Receipt-bound explicit review of an already returned quality batch.
Uses only the native verified reviewer and canonical writer; never dispatches.
"""
import hashlib,json
from semantic_group_plan import compile_plan
from semantic_product_continuation import apply_verified_review
import semantic_product_decisions as d
import semantic_product_quality as quality
import semantic_reviewed_pair as pair
import semantic_product_reader as reader
from semantic_resolution import canonical

def sha(s):return hashlib.sha256(s.encode('utf-8')).hexdigest()

def verify(db,root,m):
    h=m['document'];gid=m['group_id'];rid=m['quality_id'];rows=pair.prior_rows(db,h)
    pair.need(set(rows)==set(m['journal']),'Document journal inventory changed')
    applied=rows[rid]['status']=='QUALITY_REVIEW_APPLIED'
    for key,expected in m['journal'].items():
        r=rows[key];status=expected['status']
        if applied and key==gid:status='APPLIED'
        if applied and key==rid:status='QUALITY_REVIEW_APPLIED'
        pair.need(r['status']==status and all(r[k]==expected[k] for k in ('run_id','wire_sha','provider_id','error')),'Journal state changed: '+key)
        pair.need(all(sha(r[k])==expected[k+'_sha256'] for k in ('request','wire','receipt')),'Immutable receipt or request changed: '+key)
    pair.need(not db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone(),'Unresolved provider dispatch')
    pair.need(pair.state_metrics(db)==(m['after'] if applied else m['before']),'Product baseline changed')
    pair.need(d.effective_cap(db,m['run'])==m['cap'] and db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(m['run'],)).fetchone()[0]==m['cap'],'Authorization or attempt count changed')
    g,raw,go=d._response(rows[gid]);q,v,origin=d._response(rows[rid]);pair.need(go==origin=='PROVIDER' and q['parent_id']==gid and q['document_id']==h,'Provider lineage differs')
    pair.need(pair.scope(db,root,h,g['group'])==m['source_ids'] and pair.scope(db,root,h,q['payload'])==m['source_ids'],'Verified original scope changed')
    pair.need(hashlib.sha256(reader._original(root,db,h).read_bytes()).hexdigest()==h,'Original document changed')
    compiled=compile_plan(g['batch'],g['group'],raw)
    projection=quality.validate_review(q,v)
    pair.need(projection==m['quality_projection'],'Quality projection changed')
    final=d._reviewed_group_projection(g,raw,compiled,projection['withhold']) if projection['withhold'] else compiled
    pair.need({x['fact_id']:x['action'] for x in final['decisions']}==m['actions'],'Reviewed action set changed')
    pair.need(set(g['fact_ids'])==set(m['actions']),'Candidate identity changed')
    if not applied:
        pair.need(quality.prepare(db,gid)==q,'Frozen quality request changed')
        quality.verified_review(db,rows[rid],q,v,origin)
    return applied

def apply(db,root,m):
    applied=verify(db,root,m)
    old=pair.prior_rows(db,m['document'])
    authority={t:sorted(tuple(r) for r in db.execute('SELECT * FROM '+t)) for t in ('semantic_run','product_continuation_grant','product_supplement_grant')}
    outcome=apply_verified_review(db,m['document'],m['run'],m['quality_id'],m['journal'][m['quality_id']]['receipt_sha256'],m['reviewer'])
    if applied:pair.need(outcome=='ALREADY_APPLIED','Review replay differs')
    else:pair.need(isinstance(outcome,list) and sorted(x['action'] for x in outcome)==sorted(m['actions'].values()),'Native writer outcome differs')
    pair.need(verify(db,root,m),'Review not committed')
    after=pair.prior_rows(db,m['document']);pair.need(set(old)==set(after),'New journal during offline review')
    for key,r in old.items():
        r=dict(r)
        if key==m['group_id']:r['status']='APPLIED'
        if key==m['quality_id']:r['status']='QUALITY_REVIEW_APPLIED'
        pair.need(r==after[key],'Unexpected journal mutation')
    pair.need(authority=={t:sorted(tuple(r) for r in db.execute('SELECT * FROM '+t)) for t in authority},'Authority changed during offline review')
    return dict(status='ALREADY_APPLIED' if applied else 'PASS_REVIEWED_BATCH',metrics=pair.state_metrics(db),actions=m['actions'],paid_calls=0,formal_research_approval=False,visual_clearance=False)


def apply_retained(db,root,spec):
    """Explicit new source-review packet for prior PENDING candidates only.
    Separate from the model's immutable quality decision; never auto-overturn.
    All quoted spans and named registry IDs are checked by the existing writer.
    """
    import semantic_product_store as p
    h=spec['document'];pair.need(hashlib.sha256(reader._original(root,db,h).read_bytes()).hexdigest()==h,'Retained source changed')
    for rid,expected in spec['prior_receipts'].items():
        r=d._get(db,rid);pair.need(r['status']==expected['status'] and sha(r['receipt'])==expected['sha256'],'Prior review receipt changed')
        pair.need(d._response(r)[2]=='PROVIDER','Prior provider receipt required')
    ids=[x['fact_id'] for x in spec['items']];pair.need(len(ids)==len(set(ids)),'Duplicate reviewed candidate')
    for fid in ids:
        row=db.execute('SELECT status,origin FROM integration_decision WHERE fact_id=?',(fid,)).fetchone()
        pair.need(row and row['status']=='PENDING','Retained candidate is not pending')
        pair.need(not db.execute('SELECT 1 FROM detail_evidence WHERE fact_id=?',(fid,)).fetchone(),'Retained candidate already has a detail')
    q=p.prepare_local_review_batch(db,ids);decisions=[]
    for item,packet in zip(spec['items'],q['packets'],strict=True):
        fid=item['fact_id'];pair.need(packet['fact']['id']==fid,'Reviewed candidate changed')
        refs=[x for x in set(packet['refs'].values()) if q['refs'][x]['type']=='anchor' and q['refs'][x]['document_id']==h and q['refs'][x]['text']==item['anchor']]
        pair.need(len(refs)==1,'Exact retained anchor unavailable');ref=refs[0]
        evidence=[dict(ref=ref,quote=item['anchor'])]
        initiative=next((x for x in q['registry']['initiatives'] if x['name']==item['initiative_name']),None)
        pair.need(initiative is not None and (not item.get('initiative_id') or initiative['id']==item['initiative_id']),'Reviewed initiative unavailable')
        def part(x):
            pair.need(item['anchor'].count(x['quote'])==1,'Reviewed clause not unique')
            return dict(action='NEW_DETAIL',reason=x['reason'],evidence=list(evidence),initiative=dict(existing_id=initiative['id']),feature=None,detail=x['detail'])
        parts=item['parts']
        if len(parts)==1:
            pair.need(parts[0]['quote']==item['anchor'],'Single retained decision must use its full atomic anchor')
            decisions.append(dict(fact_id=fid,**part(parts[0])))
        else:
            decisions.append(dict(fact_id=fid,action='SPLIT',reason=item['reason'],parts=[dict(**part(x),claim=[dict(ref=ref,quote=x['quote'])]) for x in parts]))
    result=p.apply_reviewed_batch(db,q,dict(request_id=q['request_id'],decisions=decisions),reviewer=spec['reviewer'])
    pair.need(isinstance(result,list) and len(result)==sum(len(x['parts']) for x in spec['items']) and all(x['action']=='NEW_DETAIL' for x in result),'Retained source review result differs')
    return dict(status='EXPLICIT_PRODUCT_REVIEW_NOT_FORMAL_RESEARCH',request_id=q['request_id'],results=result,paid_calls=0)
