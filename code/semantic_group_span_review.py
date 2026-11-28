"""Explicit, offline recovery of overlapping atomic claims in a saved group.

The reviewer selects exact subquotes and can only withhold entire groups.
No new facts, identity edits, provider dispatch, or product approval here.
The original group remains available to independent quality review.
"""
from contextlib import closing
import json
import sqlite3
from semantic_resolution import canonical, digest
import semantic_product_store as p

ERROR='Claim span already assigned; overlaps an existing detail'
VERSION='reviewed-group-spans1'


def _text(v):
    if not isinstance(v,str) or not v.strip():raise ValueError('Explicit source review text required')


def audit_for(db,rid):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='product_group_span_review'").fetchone():return None
    row=db.execute('SELECT payload FROM product_group_span_review WHERE request_id=?',(rid,)).fetchone()
    return json.loads(row[0]) if row else None


def project(q,raw,review,additional_holds=None):
    """Pure translation: only a counted span or whole-group deferral may change."""
    from semantic_group_plan import compile_plan,resolve_packet_aliases,SPAN_CONTRACTS
    from semantic_product_decisions import _reviewed_group_projection
    if q['group']['version'] in SPAN_CONTRACTS:raise ValueError('Model-span contract requires explicit new-version review; legacy span recovery unavailable')
    if not isinstance(review,dict) or set(review)!={'reviewer','reason','claims','defer_groups'}:raise ValueError('Invalid source span review fields')
    _text(review['reviewer']);_text(review['reason'])
    claims=review['claims'];holds=review['defer_groups']
    if not isinstance(claims,dict) or not claims or not isinstance(holds,dict):raise ValueError('Explicit claim selections and group holds required')
    raw_resolved,_=resolve_packet_aliases(q['group'],raw)
    base=compile_plan(q['batch'],q['group'],raw)
    packets={x['alias']:x for x in q['group']['packets']}
    by_id={d['fact_id']:d for d in base['decisions']}
    selections={}
    for alias,items in claims.items():
        if alias not in packets or not isinstance(items,list) or not items:raise ValueError('Unknown claim selection or empty spans')
        packet=packets[alias];fid=packet['fact']['id'];d=by_id[fid]
        if d['action']!='NEW_DETAIL':raise ValueError('Select spans only for already atomic new details')
        original_refs={v for k,v in packet['refs'].items() if k.startswith('A')}
        supported={x['ref'] for x in d['evidence']}
        if packet['fact']['payload'].get('claim_requires_all_anchors'):raise ValueError('Explicit cross-block facts require all original anchors')
        for item in items:
            if not isinstance(item,dict) or set(item)!={'ref','quote'} or item['ref'] not in original_refs & supported:raise ValueError('Claim selection outside supported original anchor')
            _text(item['quote']);text=q['group']['refs'][item['ref']]['text']
            if text.count(item['quote'])!=1:raise ValueError('Reviewed quote must be unique within original anchor')
            if item['quote']==text:raise ValueError('Select an exact smaller claim span')
        selections[fid]=items
    # Explicit source holds cannot be lifted by a later quality verdict. The
    # original proposal and every member remain available for that review.
    for name,reason in holds.items():_text(name);_text(reason)
    merged=dict(additional_holds or {});merged.update(holds)
    out=_reviewed_group_projection(q,raw_resolved,base,merged) if merged else base
    kept={d['fact_id'] for d in out['decisions'] if d['action']=='NEW_DETAIL'}
    selected={fid:items for fid,items in selections.items() if fid in kept}
    if selected:out['reviewed_claims']=selected
    return out


def verified_projection(db,row,q,raw):
    """Recreate and check the stored derivative before quality or approval."""
    from semantic_group_plan import compile_plan
    audit=audit_for(db,row['request_id'])
    if audit is None:
        from semantic_group_candidate_review import verified_result
        result,_=verified_result(db,row,q,raw)
        return compile_plan(q['batch'],q['group'],result),None
    if (audit.get('version')!=VERSION or audit.get('request_id')!=row['request_id'] or
        audit.get('receipt_sha')!=digest(row['receipt']) or audit.get('wire_sha')!=row['wire_sha'] or
        audit.get('raw_sha')!=digest(json.loads(row['receipt'])['provider']['raw'])):raise ValueError('Source span review binding differs')
    compiled=project(q,raw,audit['review'])
    if audit.get('projection_sha')!=digest(compiled):raise ValueError('Source span review projection differs')
    return compiled,audit


def recover(db,root,rid,document_sha,receipt_sha,review):
    """Recover a known structural failure into PENDING_REVIEW; no approval.

    Caller holds the normal worker lock. All structural writes are rehearsed on
    a disposable copy, never on the original evidence store.
    """
    import semantic_product_decisions as d
    from semantic_group_plan import resolve_packet_aliases
    from semantic_product_reader import _original
    d._idle(db)
    row=d._get(db,rid);q,raw,origin=d._response(row)
    if origin!='PROVIDER' or q['stage']!='EVENT_GROUP':raise ValueError('Completed provider event group required')
    if receipt_sha!=digest(row['receipt']):raise ValueError('Source review receipt binding differs')
    if db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone():raise ValueError('Unresolved dispatch; no source recovery')
    bound=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(row['run_id'],)).fetchone()
    if not bound or bound[0]!=document_sha:raise ValueError('Wrong source document')
    if not db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(document_sha,)).fetchone():raise ValueError('Independent quality workflow required')
    _original(root,db,document_sha)
    d.fresh_request(db,q)
    if {x[0] for x in db.execute('SELECT fact_id FROM semantic_proposal_fact WHERE request_id=?',(rid,))}!=set(q['fact_ids']):raise ValueError('Fact linkage differs')
    for fid in q['fact_ids']:
        docs={x[0] for x in db.execute('SELECT a.document_id FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id WHERE f.fact_id=?',(fid,))}
        if docs!={document_sha}:raise ValueError('Source candidate binding differs')
        if db.execute('SELECT 1 FROM integration_decision WHERE fact_id=?',(fid,)).fetchone():raise ValueError('Candidate already dispositioned')
    compiled=project(q,raw,review)
    audit=dict(version=VERSION,request_id=rid,receipt_sha=receipt_sha,wire_sha=row['wire_sha'],raw_sha=digest(json.loads(row['receipt'])['provider']['raw']),prior_error=ERROR,review=review,projection_sha=digest(compiled))
    if row['status']=='PENDING_REVIEW':
        saved=audit_for(db,rid)
        derivative=db.execute('SELECT * FROM product_group_derivative WHERE request_id=?',(rid,)).fetchone()
        if saved!=audit or not derivative or derivative['raw_sha']!=audit['raw_sha'] or derivative['batch_id']!=q['batch']['request_id'] or derivative['compiled']!=canonical(compiled):raise ValueError('Previously recovered source review differs')
        return row
    if row['status']!='VALIDATION_FAILED' or row['error']!=ERROR:raise ValueError('Not a confirmed overlapping-claim failure')
    if audit_for(db,rid) or db.execute('SELECT 1 FROM product_group_derivative WHERE request_id=?',(rid,)).fetchone() or db.execute('SELECT 1 FROM product_quality_link WHERE parent_id=?',(rid,)).fetchone():raise ValueError('Unexpected prior group review')
    # Prove the exact archived failure and the explicit projection on copies.
    with closing(p.open_product(':memory:')) as scratch:
        db.backup(scratch)
        try:d._apply(scratch,q,raw,'STRUCTURAL_REPLAY_ONLY_NOT_APPROVAL','ENGINEERING_FIXTURE_REVIEW')
        except ValueError as exc:
            if str(exc)!=ERROR:raise
        else:raise ValueError('Original overlap failure no longer reproduced')
        p.apply_reviewed_batch(scratch,q['batch'],compiled,reviewer='STRUCTURAL_REPLAY_ONLY_NOT_APPROVAL',origin='ENGINEERING_FIXTURE_REVIEW')
        if scratch.execute('PRAGMA foreign_key_check').fetchone():raise ValueError('Recovery rehearsal integrity failed')
    with p.store.transaction(db):
        if d._get(db,rid)!=row:raise ValueError('Source proposal changed during recovery')
        d.fresh_request(db,q)
        _,changes=resolve_packet_aliases(q['group'],raw)
        if changes:
            p.store._put(db,'product_group_reference_audit',dict(request_id=rid,raw_sha=audit['raw_sha'],payload=canonical(dict(version='packet-alias-resolution1',prior_status=row['status'],prior_error=row['error'],expansions=changes))))
        p.store._put(db,'product_group_span_review',dict(request_id=rid,payload=canonical(audit)))
        p.store._put(db,'product_group_derivative',dict(request_id=rid,batch_id=q['batch']['request_id'],raw_sha=audit['raw_sha'],compiled=canonical(compiled)))
        db.execute("UPDATE semantic_proposal SET status='PENDING_REVIEW',error=NULL WHERE request_id=?",(rid,))
    return d._get(db,rid)
