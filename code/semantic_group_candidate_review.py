"""Explicit reviewed binding of a paid group's invalid candidate identifiers.

No fuzzy matching, semantic rewriting, automatic approval or dispatch. The
existing group compiler, quality reviewer and writer own all decisions.
"""
import json
from copy import deepcopy
from contextlib import closing
from semantic_resolution import canonical,digest
import semantic_product_store as p

VERSION='reviewed-candidate-binding1'
ERROR='Unknown candidate alias'

def audit_for(db,rid):
    row=db.execute('SELECT payload FROM product_group_reference_audit WHERE request_id=?',(rid,)).fetchone()
    if row:
        value=json.loads(row[0])
        if value.get('version')==VERSION:return value
    return None

def project(q,raw,review):
    from semantic_group_plan import V3,compile_plan,resolve_packet_aliases
    if q['group']['version']!=V3:raise ValueError('Review only the archived v3 candidate contract')
    if not isinstance(review,dict) or set(review)!={'reviewer','bindings'} or not isinstance(review['reviewer'],str) or not review['reviewer'].strip():raise ValueError('Explicit reviewer and bindings required')
    bindings=review['bindings']
    if not isinstance(bindings,dict) or not bindings:raise ValueError('Explicit invalid-label bindings required')
    packets={x['alias']:x for x in q['group']['packets']}
    known=set(packets)|{x['fact']['id'] for x in packets.values()}
    for label,item in bindings.items():
        if not isinstance(label,str) or not label.strip() or label in known or not isinstance(item,dict) or set(item)!={'alias','reason'} or item['alias'] not in packets or not isinstance(item['reason'],str) or not item['reason'].strip():raise ValueError('Invalid reviewed candidate binding')
    if len({x['alias'] for x in bindings.values()})!=len(bindings):raise ValueError('Multiple invalid labels assigned to one candidate')
    result=deepcopy(raw);used=set()
    def bind(obj,field):
        label=obj[field]
        if label in bindings:
            obj[field]=bindings[label]['alias'];used.add(label)
    for ident in result['initiatives']:bind(ident,'owner_fact')
    for g in result['new_groups']+result['existing_groups']:
        for m in g['members']:bind(m,'fact')
    for h in result['held']:bind(h['member'],'fact')
    if used!=set(bindings):raise ValueError('Unused reviewed candidate binding')
    # The compiler rejects wrong packet evidence, missing or repeated candidates,
    # incorrect original claims, and all other unchanged structural constraints.
    normalized,_=resolve_packet_aliases(q['group'],result)
    compiled=compile_plan(q['batch'],q['group'],normalized)
    return normalized,compiled

def make_audit(row,q,raw,review):
    result,compiled=project(q,raw,review)
    return result,compiled,dict(version=VERSION,request_id=q['request_id'],receipt_sha=digest(row['receipt']),wire_sha=row['wire_sha'],raw_sha=digest(json.loads(row['receipt'])['provider']['raw']),prior_error=ERROR,review=review,projection_sha=digest(result),compiled_sha=digest(compiled))

def verified_result(db,row,q,raw):
    audit=audit_for(db,row['request_id'])
    if audit is None:return raw,None
    result,_,expected=make_audit(row,q,raw,audit['review'])
    saved=db.execute('SELECT raw_sha FROM product_group_reference_audit WHERE request_id=?',(row['request_id'],)).fetchone()
    if expected!=audit or not saved or saved[0]!=audit['raw_sha']:raise ValueError('Reviewed candidate binding provenance differs')
    return result,audit

def recover(db,root,rid,document_sha,receipt_sha,review):
    import semantic_product_decisions as d
    from semantic_product_reader import _original
    from semantic_group_plan import compile_plan
    d._idle(db);row=d._get(db,rid);q,raw,origin=d._response(row)
    if origin!='PROVIDER' or q['stage']!='EVENT_GROUP' or digest(row['receipt'])!=receipt_sha:raise ValueError('Completed exact provider group required')
    bound=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(row['run_id'],)).fetchone()
    if not bound or bound[0]!=document_sha or not db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(document_sha,)).fetchone():raise ValueError('Wrong document or missing independent quality workflow')
    if db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone():raise ValueError('Unresolved dispatch')
    _original(root,db,document_sha);d.fresh_request(db,q)
    if {x[0] for x in db.execute('SELECT fact_id FROM semantic_proposal_fact WHERE request_id=?',(rid,))}!=set(q['fact_ids']):raise ValueError('Candidate linkage differs')
    for fid in q['fact_ids']:
        if {x[0] for x in db.execute('SELECT a.document_id FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id WHERE f.fact_id=?',(fid,))}!={document_sha}:raise ValueError('Candidate document differs')
    result,compiled,audit=make_audit(row,q,raw,review)
    if row['status']=='PENDING_REVIEW':
        saved=db.execute('SELECT * FROM product_group_derivative WHERE request_id=?',(rid,)).fetchone()
        if audit_for(db,rid)!=audit or not saved or saved['raw_sha']!=audit['raw_sha'] or saved['batch_id']!=q['batch']['request_id'] or saved['compiled']!=canonical(compiled):raise ValueError('Prior candidate review differs')
        verified_result(db,row,q,raw);return row
    if row['status']!='VALIDATION_FAILED' or row['error']!=ERROR:raise ValueError('Not an exact candidate-identifier failure')
    for table,field in [('product_group_reference_audit','request_id'),('product_group_derivative','request_id'),('product_group_span_review','request_id'),('product_quality_link','parent_id')]:
        if db.execute(f'SELECT 1 FROM {table} WHERE {field}=?',(rid,)).fetchone():raise ValueError('Conflicting prior review')
    # Prove the exact original failure and the corrected structure on a copy.
    try:compile_plan(q['batch'],q['group'],raw)
    except ValueError as exc:
        if str(exc)!=ERROR:raise
    else:raise ValueError('Original candidate failure no longer reproduced')
    with closing(p.open_product(':memory:')) as scratch:
        db.backup(scratch);d._apply(scratch,q,result,'STRUCTURAL_REPLAY_ONLY_NOT_APPROVAL','ENGINEERING_FIXTURE_REVIEW')
        if scratch.execute('PRAGMA foreign_key_check').fetchone():raise ValueError('Recovery rehearsal integrity failure')
    with p.store.transaction(db):
        if d._get(db,rid)!=row:raise ValueError('Receipt changed during review')
        d.fresh_request(db,q)
        p.store._put(db,'product_group_reference_audit',dict(request_id=rid,raw_sha=audit['raw_sha'],payload=canonical(audit)))
        p.store._put(db,'product_group_derivative',dict(request_id=rid,batch_id=q['batch']['request_id'],raw_sha=audit['raw_sha'],compiled=canonical(compiled)))
        db.execute('UPDATE semantic_proposal SET status=?,error=NULL WHERE request_id=?',('PENDING_REVIEW',rid))
    return d._get(db,rid)
