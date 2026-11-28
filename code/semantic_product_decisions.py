"""Durable, budgeted provider proposals for the common product writer.

No automatic semantic approval. The real provider is called only through an
explicit, bounded run; receipt and request are preserved even on rejection.
A missing receipt is an unknown charge, never an automatic retry.
"""
from contextlib import closing
import json
import sqlite3
import semantic_product_store as p
from semantic_resolution import canonical, digest
from semantic_pilot import wire_for as decision_wire_for

def wire_for(q,model):
    if q['stage']=='EVENT_QUALITY':
        from semantic_product_quality import wire_for as quality_wire
        return quality_wire(q,model)
    if q['stage']=='EVENT_GROUP':
        from semantic_group_plan import journal_wire
        return journal_wire(q,model)
    if q['stage']=='SUPPLEMENT_READ':
        from semantic_product_supplement import wire_for as supplement_wire
        return supplement_wire(q,model)
    if q['stage']=='NEW_DOCUMENT_READ':
        from semantic_intake_pilot import wire_for as read_wire_for
        return read_wire_for(q,model)
    return decision_wire_for(q,model)
from semantic_contract import validate


def _idle(db):
    if db.in_transaction:raise ValueError('Provider journal requires a committed database boundary')


def start_run(db,run_id,model,cap):
    _idle(db)
    if not isinstance(run_id,str) or not run_id.strip() or not isinstance(model,str) or not model.strip() or type(cap) is not int or cap<1:raise ValueError('Explicit run ID, model and positive authorized call limit required')
    with p.store.transaction(db):
        p.store._put(db,'semantic_run',dict(id=run_id,model=model,cap=cap))
    return run_id


def effective_cap(db,run_id):
    """Original authorization stays immutable; extensions form a contiguous chain."""
    run=p.store._row(db,'semantic_run',run_id);cap=run['cap']
    tranches=[tuple(g) for g in db.execute(
        'SELECT prior_cap,extra_calls FROM product_continuation_grant WHERE run_id=?',(run_id,))]
    tranches.extend((g['prior_cap'],1) for g in supplement_grants(db,run_id=run_id))
    for prior,calls in sorted(tranches):
        if prior!=cap:raise ValueError('Invalid continuation authorization chain')
        cap+=calls
    return cap


def supplement_grants(db, *, run_id=None, document_id=None):
    # Older databases can still be inspected before opening the additive schema.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='product_supplement_grant' AND type='table'").fetchone():
        return []
    if run_id is not None:
        return db.execute('SELECT * FROM product_supplement_grant WHERE run_id=? ORDER BY prior_cap',(run_id,)).fetchall()
    return db.execute('SELECT * FROM product_supplement_grant WHERE document_id=? ORDER BY prior_cap',(document_id,)).fetchall()


# Resolved diagnostic branches may share a document with its original read
# run. Never adopt residual slots from a superseded run. Continue only an
# exhausted run that actually has an explicitly applied provider quality
# review, through the existing exact two-call continuation grant.
_RESOLVED_RUN_STATES = frozenset({
    'READ_APPLIED', 'SUPPLEMENT_APPLIED', 'APPLIED', 'QUALITY_REVIEW_APPLIED',
    'SUPERSEDED_TRUNCATED', 'SUPERSEDED_VALIDATION', 'SUPERSEDED_GROUP',
})


def reviewed_resume_run(db, h):
    """Select a reviewed multi-run continuation; read-only, no authorization.

    Visual flags are deliberately not cleared. Only complete, issue-free text
    reading is eligible. A grant over a visually pending original permits a
    text-backed proposal and independent review, not visual completion.
    """
    from semantic_product_reader import status
    bindings = {x[0] for x in db.execute(
        'SELECT run_id FROM product_document_run WHERE document_id=?', (h,))}
    if len(bindings) < 2 or not db.execute(
        'SELECT 1 FROM product_quality_pilot WHERE document_id=?', (h,)).fetchone():
        return None
    if db.execute('SELECT 1 FROM product_identity_revision WHERE document_id=?', (h,)).fetchone():
        return None
    st = status(db, h)
    if not st['reading_complete'] or set(st['read_status']) != {'READ_APPLIED'} or st['layout_fallback_pages']:
        return None
    job = db.execute('SELECT model FROM product_read_job WHERE document_id=?', (h,)).fetchone()
    if not job:
        return None
    # A completed quality review, not the last-created run or largest budget,
    # identifies the continuation lineage. Other runs must be fully resolved.
    row = db.execute("""SELECT j.* FROM product_quality_link l
        JOIN semantic_proposal j ON j.request_id=l.request_id
        WHERE l.document_id=? AND j.status='QUALITY_REVIEW_APPLIED'
        ORDER BY j.rowid DESC LIMIT 1""", (h,)).fetchone()
    if not row or row['run_id'] not in bindings:
        return None
    rid = row['run_id']
    try:
        q, _, origin = _response(dict(row))
        parent = _get(db, q['parent_id'])
        pq, _, porigin = _response(parent)
        review = db.execute('SELECT * FROM semantic_review WHERE request_id=?',
                            (pq['batch']['request_id'],)).fetchone()
        if (origin != 'PROVIDER' or porigin != 'PROVIDER' or q['stage'] != 'EVENT_QUALITY'
            or q['document_id'] != h or parent['run_id'] != rid or parent['status'] != 'APPLIED'
            or not review or review['request'] != canonical(pq['batch'])
            or not review['reviewer'].endswith(' | quality receipt ' + row['request_id'])):
            return None
        for run_id in bindings:
            run = p.store._row(db, 'semantic_run', run_id)
            rows = db.execute('SELECT request_id,status FROM semantic_proposal WHERE run_id=?', (run_id,)).fetchall()
            used, cap = len(rows), effective_cap(db, run_id)
            if run['model'] != job[0] or not rows or used > cap:
                return None
            if run_id != rid:
                if any(x['status'] not in _RESOLVED_RUN_STATES for x in rows):
                    return None
                continue
            if used < run['cap']:
                return None
            # Unresolved work on the selected lineage must belong to the most
            # recent explicitly frozen continuation pair, never an old slot.
            grant = db.execute('SELECT * FROM product_continuation_grant WHERE run_id=? ORDER BY prior_cap DESC LIMIT 1', (rid,)).fetchone()
            if used < cap and (not grant or grant['prior_cap'] > used or grant['prior_cap'] + 2 != cap):
                return None
            unresolved = [x for x in rows if x['status'] not in _RESOLVED_RUN_STATES]
            if unresolved:
                if not grant or grant['prior_cap'] + 2 != cap:
                    return None
                allowed = {grant['group_request']}
                allowed.update(x[0] for x in db.execute('SELECT request_id FROM product_quality_link WHERE parent_id=? AND document_id=?', (grant['group_request'], h)))
                if any(x['request_id'] not in allowed for x in unresolved):
                    return None
        return rid
    except (ValueError, KeyError, TypeError, sqlite3.Error):
        return None


def _resolved_tranche(db,h,run_id,expected_cap,*,allow_reviewed_resume=False,text_layer_only=False):
    run=p.store._row(db,'semantic_run',run_id)
    bindings={x[0] for x in db.execute('SELECT run_id FROM product_document_run WHERE document_id=?',(h,))}
    resumed = (allow_reviewed_resume and len(bindings)>1 and reviewed_resume_run(db,h)==run_id)
    if (bindings!={run_id} and not resumed) or not db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(h,)).fetchone():
        raise ValueError('Continuation requires original or explicitly reviewed quality-pilot run')
    if db.execute('SELECT 1 FROM product_identity_revision WHERE document_id=?',(h,)).fetchone():
        raise ValueError('Diagnostic stop limit cannot be extended here')
    if db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone():
        raise ValueError('Unresolved dispatch; no new authorization')
    if effective_cap(db,run_id)!=expected_cap or db.execute(
        'SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(run_id,)).fetchone()[0]!=expected_cap:
        raise ValueError('Previous authorized tranche must be exhausted exactly')
    from semantic_product_reader import status
    st=status(db,h)
    text_scope = resumed and text_layer_only is True and bool(st['visual_review_pages']) and not st['layout_fallback_pages'] and set(st['read_status'])=={'READ_APPLIED'}
    if not st['reading_complete'] or (st['reading_has_issues'] and not text_scope) or set(st['decision_status'])-{
            'APPLIED','SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP'}:
        raise ValueError('Resolve earlier reading and decisions before continuation')
    if not db.execute("""SELECT 1 FROM product_quality_link l JOIN semantic_proposal j ON j.request_id=l.request_id
        WHERE l.document_id=? AND j.run_id=? AND j.status='QUALITY_REVIEW_APPLIED'""",(h,run_id)).fetchone():
        raise ValueError('Explicitly reviewed quality receipt required before continuation')
    if db.execute("""SELECT 1 FROM semantic_proposal WHERE run_id=? AND status NOT IN
        ('READ_APPLIED','SUPPLEMENT_APPLIED','APPLIED','QUALITY_REVIEW_APPLIED',
         'SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP')""",(run_id,)).fetchone():
        raise ValueError('Prior tranche is not resolved')
    if run['model']!=db.execute('SELECT model FROM product_read_job WHERE document_id=?',(h,)).fetchone()[0]:
        raise ValueError('Original model binding differs')


def authorize_continuation(db,h,run_id,grant_id,expected_cap,*,expected_request_id=None,text_layer_only=False):
    """Explicit two-call tranche: a frozen next group and its own quality review.
    Never permits a reread, failed-group retry, supplemental call or new run.
    Idempotent grant ID, not an increment-on-every-invocation command.
    """
    _idle(db)
    if not isinstance(grant_id,str) or not grant_id.strip() or type(expected_cap) is not int or expected_cap<1:raise ValueError('Explicit grant ID and previous cap required')
    with p.store.transaction(db):
        old=db.execute('SELECT * FROM product_continuation_grant WHERE id=?',(grant_id,)).fetchone()
        if old:
            if (old['run_id'],old['document_id'],old['prior_cap'])!=(run_id,h,expected_cap):raise ValueError('Grant ID already bound differently')
            if expected_request_id is not None and old['group_request']!=expected_request_id:raise ValueError('Grant group binding differs')
            return dict(old)
        _resolved_tranche(db,h,run_id,expected_cap,allow_reviewed_resume=True,text_layer_only=text_layer_only)
        from semantic_product_supplement import continuation_work
        work=continuation_work(db,h,reviewed_resume=reviewed_resume_run(db,h)==run_id)
        if work['blocks_group']:
            raise ValueError('Pending supplement requires its own authorization')
        q=work['group']
        if q is None:raise ValueError('No remaining candidate batch')
        if expected_request_id is not None and q['request_id']!=expected_request_id:raise ValueError('Confirmed group is stale')
        entry=dict(id=grant_id,run_id=run_id,document_id=h,prior_cap=expected_cap,extra_calls=2,group_request=q['request_id'],group_payload=canonical(q))
        p.store._put(db,'product_continuation_grant',entry)
        return entry


def authorize_supplement(db,h,run_id,grant_id,expected_cap,request_id):
    """Reserve one exact, already-persisted supplement. No dispatch."""
    _idle(db)
    with p.store.transaction(db):
        old=db.execute('SELECT * FROM product_supplement_grant WHERE id=?',(grant_id,)).fetchone()
        entry=dict(id=grant_id,run_id=run_id,document_id=h,prior_cap=expected_cap,request_id=request_id)
        if old:
            if dict(old)!=entry:raise ValueError('Supplement grant binding differs')
            return dict(old)
        _resolved_tranche(db,h,run_id,expected_cap)
        packet=db.execute('SELECT request FROM product_supplement_packet WHERE request_id=? AND document_id=?',(request_id,h)).fetchone()
        if not packet or db.execute('SELECT 1 FROM semantic_proposal WHERE request_id=?',(request_id,)).fetchone():
            raise ValueError('Unsent original supplement required')
        fresh_request(db,json.loads(packet[0]))
        p.store._put(db,'product_supplement_grant',entry)
        return entry


def supplement_at(db,run_id,used):
    return next((g for g in supplement_grants(db,run_id=run_id) if g['prior_cap']==used),None)


def _check_continuation_stage(db,run,used,q):
    if used<run['cap']:return
    grant=supplement_at(db,run['id'],used)
    if grant:
        if q['stage']!='SUPPLEMENT_READ' or q['request_id']!=grant['request_id'] or q['binding']['document']!=grant['document_id']:
            raise ValueError('Supplement grant permits only its frozen original window')
        return
    grant=db.execute('SELECT * FROM product_continuation_grant WHERE run_id=? AND prior_cap<=? AND prior_cap+extra_calls>?',(run['id'],used,used)).fetchone()
    if not grant:raise ValueError('Authorized call limit reached')
    if used==grant['prior_cap']:
        if q['stage']!='EVENT_GROUP' or q['request_id']!=grant['group_request'] or canonical(q)!=grant['group_payload']:raise ValueError('Continuation permits only its frozen group request')
    elif used==grant['prior_cap']+1:
        if q['stage']!='EVENT_QUALITY' or q['parent_id']!=grant['group_request'] or q['document_id']!=grant['document_id'] or _get(db,grant['group_request'])['status']!='PENDING_REVIEW':raise ValueError('Continuation permits only quality of its validated group')
    else:raise ValueError('Invalid continuation stage')


def fresh_request(db,q):
    if q['stage']=='EVENT_QUALITY':
        from semantic_product_quality import prepare
        expected=prepare(db,q['parent_id'])
        if q!=expected:raise ValueError('Stale quality review request')
        return expected
    if q['stage']=='EVENT_GROUP':
        from semantic_group_plan import journal_request
        expected=journal_request(fresh_request(db,q['batch']),q['group']['version'])
        if q!=expected:raise ValueError('Stale group request')
        return expected
    if q['stage']=='SUPPLEMENT_READ':
        from semantic_product_supplement import verify_packet
        return verify_packet(db,q)
    if q['stage']=='NEW_DOCUMENT_READ':
        from semantic_product_reader import verify_packet
        return verify_packet(db,q)
    if q['stage']=='RESOLVE_BATCH':
        version=q.get('version','')
        policy='integration5-catalog' if version.endswith('-integration5-catalog') else 'integration4-compact' if version.endswith('-integration4-compact') else 'integration3' if version.endswith('-integration3') else 'integration2' if version.endswith('-integration2') else 'integration1' if version.endswith('-integration1') else None
        if policy is None:raise ValueError('Not a common product request')
        expected=p.batch.batch_request(db,q['fact_ids'],q['window'],policy=policy)
        for fid in q['fact_ids']:
            row=db.execute('SELECT status FROM integration_decision WHERE fact_id=?',(fid,)).fetchone()
            if row and row[0]!='PENDING':raise ValueError('Candidate already dispositioned')
    elif q['stage']=='FOLLOWUP':
        expected=p.prepare_followups(db,q['target'],q['earlier_id'],touched_id=q.get('touched_id'),version=q.get('version'),selected_pairs=q.get('selected_pairs'))
        if not q['pairs']:raise ValueError('No eligible follow-up pairs')
    else:raise ValueError('Not a common product request')
    if expected!=q:raise ValueError('Stale or modified semantic request')
    return expected


def _get(db,rid):
    row=db.execute('SELECT * FROM semantic_proposal WHERE request_id=?',(rid,)).fetchone()
    if row is None:raise ValueError('Unknown proposal')
    return dict(row)


def _apply(db,q,response,reviewer,origin):
    if q['stage']=='EVENT_GROUP':
        from semantic_group_plan import compile_plan,SPAN_CONTRACTS
        compiled=compile_plan(q['batch'],q['group'],response)
        return p.apply_reviewed_batch(db,q['batch'],compiled,reviewer=reviewer,origin=origin,model_claims=q['group']['version'] in SPAN_CONTRACTS)
    if q['stage']=='RESOLVE_BATCH':return p.apply_reviewed_batch(db,q,response,reviewer=reviewer,origin=origin)
    return p.apply_reviewed_followups(db,q,response,reviewer=reviewer)


def _bound_response(row):
    envelope=json.loads(row['receipt']);provider=envelope['provider'];q=json.loads(row['request']);wire=json.loads(row['wire'])
    if envelope['request_sha256']!=row['wire_sha'] or digest(wire)!=row['wire_sha'] or wire_for(q,wire['model'])!=wire or q['request_id']!=row['request_id'] or provider['provider_response_id']!=row['provider_id'] or provider['status']!='completed':raise ValueError('Proposal request/receipt binding differs')
    return q,json.loads(provider['raw']),envelope['origin']


def _response(row):
    q,result,origin=_bound_response(row)
    if q['stage'] in ('NEW_DOCUMENT_READ','SUPPLEMENT_READ','EVENT_GROUP','EVENT_QUALITY'):return q,result,origin
    validate(q['stage'],result,version=q.get('version'))
    if result['request_id']!=q['request_id']:raise ValueError('Provider response request mismatch')
    return q,result,origin


def check_proposal(db,rid):
    """Replay the normal writer on an isolated copy; never publish this replay."""
    _idle(db);row=_get(db,rid)
    if row['status'] not in ('RECEIVED','PENDING_REVIEW','VALIDATION_FAILED'):return row
    from semantic_group_span_review import audit_for,verified_projection
    from semantic_group_candidate_review import audit_for as candidate_audit_for
    if audit_for(db,rid) is not None or candidate_audit_for(db,rid) is not None:
        q,raw,_=_response(row);fresh_request(db,q)
        compiled,_=verified_projection(db,row,q,raw)
        saved=db.execute('SELECT * FROM product_group_derivative WHERE request_id=?',(rid,)).fetchone()
        if row['status']!='PENDING_REVIEW' or not saved or saved['batch_id']!=q['batch']['request_id'] or saved['raw_sha']!=digest(json.loads(row['receipt'])['provider']['raw']) or saved['compiled']!=canonical(compiled):raise ValueError('Recovered group provenance differs')
        return row
    try:
        q,response,_=_response(row)
        fresh_request(db,q)
        if q['stage']=='NEW_DOCUMENT_READ':
            from semantic_product_reader import apply_read
            return apply_read(db,q,response)
        if q['stage']=='SUPPLEMENT_READ':
            from semantic_product_supplement import apply_read
            return apply_read(db,q,response)
        if q['stage']=='EVENT_QUALITY':
            from semantic_product_quality import validate_review
            # A previously rejected contextual reference receipt needs its
            # own explicit, auditable local recovery rather than a silent retry.
            validate_review(q,response,allow_context=not (row['status']=='VALIDATION_FAILED' and row['error']=='Quality must reference each member original anchor'))
            status,error='QUALITY_PENDING_REVIEW',None
        else:
            with closing(p.open_product(':memory:')) as scratch:
                db.backup(scratch)
                _apply(scratch,q,response,'STRUCTURAL_REPLAY_ONLY_NOT_APPROVAL','ENGINEERING_FIXTURE_REVIEW')
            status,error='PENDING_REVIEW',None
    except (ValueError,TypeError,KeyError,sqlite3.IntegrityError) as exc:
        status,error='VALIDATION_FAILED',str(exc)[:3000]
    with p.store.transaction(db):
        if status=='PENDING_REVIEW' and q['stage']=='EVENT_GROUP':
            from semantic_group_plan import compile_plan,resolve_packet_aliases
            compiled=compile_plan(q['batch'],q['group'],response)
            _,changes=resolve_packet_aliases(q['group'],response)
            if changes and not db.execute('SELECT 1 FROM product_group_reference_audit WHERE request_id=?',(rid,)).fetchone():
                p.store._put(db,'product_group_reference_audit',dict(request_id=rid,raw_sha=digest(json.loads(row['receipt'])['provider']['raw']),payload=canonical(dict(version='packet-alias-resolution1',prior_status=row['status'],prior_error=row['error'],expansions=changes))))
            p.store._put(db,'product_group_derivative',dict(request_id=rid,batch_id=q['batch']['request_id'],raw_sha=digest(json.loads(row['receipt'])['provider']['raw']),compiled=canonical(compiled)))
        db.execute('UPDATE semantic_proposal SET status=?,error=? WHERE request_id=? AND status IN (\'RECEIVED\',\'PENDING_REVIEW\',\'VALIDATION_FAILED\')',(status,error,rid))
    return _get(db,rid)


def recover_packet_aliases(db,rid,document_sha):
    """Free, explicit revalidation of a completed alias-reference failure only."""
    _idle(db)
    row=_get(db,rid)
    q,raw,origin=_response(row)
    if origin!='PROVIDER' or q['stage']!='EVENT_GROUP':raise ValueError('Completed provider group required')
    bound=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(row['run_id'],)).fetchone()
    if not bound or bound[0]!=document_sha:raise ValueError('Recovery document mismatch')
    from semantic_group_plan import resolve_packet_aliases,compile_plan
    _,changes=resolve_packet_aliases(q['group'],raw)
    if not changes:raise ValueError('No explicit packet aliases to resolve')
    if row['status']=='PENDING_REVIEW':
        audit=db.execute('SELECT raw_sha,payload FROM product_group_reference_audit WHERE request_id=?',(rid,)).fetchone()
        if not audit or audit['raw_sha']!=digest(json.loads(row['receipt'])['provider']['raw']) or json.loads(audit['payload'])['expansions']!=changes:raise ValueError('Recovery audit missing or differs')
        return row
    if row['status']!='VALIDATION_FAILED' or row['error'] not in ('Evidence outside member packet','Unknown candidate alias'):raise ValueError('Not an eligible packet-reference failure')
    fresh_request(db,q)
    # Validate before changing any original failure status or audit record.
    compile_plan(q['batch'],q['group'],raw)
    with closing(p.open_product(':memory:')) as scratch:
        db.backup(scratch)
        _apply(scratch,q,raw,'STRUCTURAL_REPLAY_ONLY_NOT_APPROVAL','ENGINEERING_FIXTURE_REVIEW')
    return check_proposal(db,rid)


def submit(db,run_id,q,*,send=None):
    """Use existing provider transport; injected dispatch is explicitly a fixture.

    Reservation is committed before network dispatch. A second process cannot
    claim the same request or exceed the run's durable attempt limit.
    """
    if q['stage']=='RESOLVE_BATCH' and q['version'].endswith('-integration5-catalog'):
        raise ValueError('Catalog requires grouping and independent quality')
    _idle(db);rid=q['request_id'];origin='PROVIDER' if send is None else 'ENGINEERING_FIXTURE'
    if send is None:
        from semantic_intake_pilot import dispatch
        send=dispatch
    with p.store.transaction(db):
        run=p.store._row(db,'semantic_run',run_id);wire=wire_for(q,run['model']);sig=digest(wire)
        old=db.execute('SELECT * FROM semantic_proposal WHERE request_id=?',(rid,)).fetchone()
        if old:
            if json.loads(old['request'])!=q or old['wire_sha']!=sig:raise ValueError('Existing request/model differs; no resend')
            existing=True
        else:
            existing=False
            fresh_request(db,q)
            registry=q['group']['registry'] if q['stage']=='EVENT_GROUP' else q['payload']['registry'] if q['stage']=='EVENT_QUALITY' else {}
            from semantic_registry_context import CATALOG,check_wire_capacity
            if registry.get('encoding')==CATALOG:
                check_wire_capacity(wire)
            if q['stage'] in ('NEW_DOCUMENT_READ','SUPPLEMENT_READ'):
                binding=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(run_id,)).fetchone()
                job=db.execute('SELECT model FROM product_read_job WHERE document_id=?',(q['binding']['document'],)).fetchone()
                if not binding or binding[0]!=q['binding']['document'] or job[0]!=run['model']:raise ValueError('Reader authorization not bound to this document/model')
            if q['stage']=='EVENT_GROUP':
                binding=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(run_id,)).fetchone()
                if not binding or not (db.execute('SELECT 1 FROM product_group_mode WHERE document_id=?',(binding[0],)).fetchone() or db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(binding[0],)).fetchone()):raise ValueError('Group authorization not bound to a revised or quality-pilot document')
                for fid in q['fact_ids']:
                    docs={x[0] for x in db.execute('SELECT a.document_id FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id WHERE f.fact_id=?',(fid,))}
                    if docs!={binding[0]}:raise ValueError('Group candidate outside authorized document')
            if q['stage']=='EVENT_QUALITY':
                binding=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(run_id,)).fetchone()
                if not binding or binding[0]!=q['document_id'] or not db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(binding[0],)).fetchone():raise ValueError('Quality authorization not bound to pilot document')
                if _get(db,q['parent_id'])['run_id']!=run_id:raise ValueError('Quality requires original group run')
                if db.execute('SELECT 1 FROM product_quality_link WHERE parent_id=?',(q['parent_id'],)).fetchone():raise ValueError('Quality already journaled; no redispatch')
            bound=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(run_id,)).fetchone()
            if bound:
                resumed = reviewed_resume_run(db,bound[0])
                multi = db.execute('SELECT COUNT(*) FROM product_document_run WHERE document_id=?',(bound[0],)).fetchone()[0]>1
                reviewed = db.execute("SELECT 1 FROM product_quality_link l JOIN semantic_proposal j ON j.request_id=l.request_id WHERE l.document_id=? AND j.status='QUALITY_REVIEW_APPLIED'",(bound[0],)).fetchone()
                if multi and reviewed and resumed is None:
                    raise ValueError('Reviewed multi-run document requires reconciliation before dispatch')
                if resumed is not None:
                    if run_id != resumed:
                        raise ValueError('Residual authorization on prior reviewed run is frozen')
                    if q['stage'] not in ('EVENT_GROUP','EVENT_QUALITY'):
                        raise ValueError('Reviewed continuation permits only frozen group and quality')
                    used_resume=db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(run_id,)).fetchone()[0]
                    if used_resume<run['cap']:
                        raise ValueError('Reviewed continuation cannot consume original run slots')
            if bound and db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(bound[0],)).fetchone():
                if q['stage'] not in ('NEW_DOCUMENT_READ','SUPPLEMENT_READ','EVENT_GROUP','EVENT_QUALITY'):raise ValueError('Quality pilot cannot dispatch legacy decision stages')
                if q['stage']=='EVENT_GROUP':
                    from semantic_group_plan import V2,V3,V4
                    if q['group']['version'] not in (V2,V3,V4):raise ValueError('Quality pilot requires a supported identity contract')
            # Re-grouping an already dispatched candidate/pair is not a free
            # retry. Explicit revision/reconciliation is needed first.
            for fid in q.get('fact_ids',[]):
                pilot_docs={x[0] for x in db.execute('SELECT DISTINCT p.document_id FROM product_quality_pilot p JOIN anchor a ON a.document_id=p.document_id JOIN fact_anchor f ON f.anchor_id=a.id WHERE f.fact_id=?',(fid,))}
                if pilot_docs and (q['stage']!='EVENT_GROUP' or not bound or pilot_docs!={bound[0]}):raise ValueError('Quality pilot candidates require the bound group workflow')
                diagnostic=db.execute('SELECT DISTINCT r.run_id FROM product_identity_revision r JOIN anchor a ON a.document_id=r.document_id JOIN fact_anchor f ON f.anchor_id=a.id WHERE f.fact_id=?',(fid,)).fetchall()
                if diagnostic and (q['stage']!='EVENT_GROUP' or {x[0] for x in diagnostic}!={run_id}):raise ValueError('Revised candidate requires original diagnostic group run')
                if db.execute("SELECT 1 FROM semantic_proposal_fact f JOIN semantic_proposal j ON j.request_id=f.request_id WHERE f.fact_id=? AND j.status NOT IN ('SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP')",(fid,)).fetchone():raise ValueError('Candidate already has a journaled proposal; no automatic redispatch')
            for pair in q.get('pairs',[]):
                if db.execute('SELECT 1 FROM semantic_proposal_pair WHERE earlier_id=? AND later_id=?',(pair['earlier_id'],pair['later_id'])).fetchone():raise ValueError('Pair already has a journaled proposal; no automatic redispatch')
            if db.execute('SELECT 1 FROM input_receipt WHERE wire_sha=?',(sig,)).fetchone():raise ValueError('Previously paid wire requires original receipt replay; no resend')
            if db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone():raise ValueError('Unresolved dispatch; preserve/reconcile before more calls')
            used=db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(run_id,)).fetchone()[0]
            revision=db.execute('SELECT r.* FROM product_identity_revision r JOIN product_document_run b ON b.document_id=r.document_id WHERE b.run_id=?',(run_id,)).fetchone()
            if revision:
                if revision['run_id']!=run_id or used>=revision['stop_at']:raise ValueError('Durable diagnostic stop limit reached; no new run or dispatch')
                if q['stage']=='SUPPLEMENT_READ' and q['request_id']!=revision['coverage_request']:raise ValueError('Diagnostic permits only the frozen coverage request')
                if q['stage']=='EVENT_GROUP':
                    from semantic_group_plan import V2
                    if q['group']['version']!=V2 or _get(db,revision['coverage_request'])['status']!='SUPPLEMENT_APPLIED':raise ValueError('Diagnostic requires completed coverage and identity2')
                elif q['stage']!='SUPPLEMENT_READ':raise ValueError('Diagnostic stage not authorized')
            if used>=effective_cap(db,run_id):raise ValueError('Authorized call limit reached')
            _check_continuation_stage(db,run,used,q)
            p.store._put(db,'semantic_proposal',dict(request_id=rid,run_id=run_id,wire_sha=sig,request=json.dumps(q,ensure_ascii=False,separators=(',',':')),wire=canonical(wire),status='STARTED',provider_id=None,receipt=None,error=None))
            if q['stage']=='EVENT_QUALITY':p.store._put(db,'product_quality_link',dict(request_id=rid,parent_id=q['parent_id'],document_id=q['document_id']))
            for fid in q.get('fact_ids',[]):p.store._put(db,'semantic_proposal_fact',dict(request_id=rid,fact_id=fid))
            for pair in q.get('pairs',[]):p.store._put(db,'semantic_proposal_pair',dict(request_id=rid,**pair))
    if existing:
        return check_proposal(db,rid) if old['status']=='RECEIVED' else _get(db,rid)
    try:provider=send(wire)
    except Exception as exc:
        with p.store.transaction(db):db.execute('UPDATE semantic_proposal SET status=?,error=? WHERE request_id=?',('UNKNOWN_DISPATCH',type(exc).__name__,rid))
        return _get(db,rid)
    # Keep every returned response, including invalid/duplicate provider IDs.
    # If JSON serialization or durable write fails the reservation remains STARTED.
    envelope=dict(request_sha256=sig,origin=origin,provider=provider)
    pid=provider.get('provider_response_id') if isinstance(provider,dict) else None
    with p.store.transaction(db):
        duplicate=pid and (db.execute('SELECT 1 FROM input_receipt WHERE id=?',(pid,)).fetchone() or db.execute('SELECT 1 FROM semantic_proposal WHERE provider_id=?',(pid,)).fetchone())
        completed=isinstance(provider,dict) and provider.get('status')=='completed'
        if duplicate:status,error='VALIDATION_FAILED','Duplicate provider identity'
        elif completed and (not isinstance(pid,str) or not pid.strip()):status,error='VALIDATION_FAILED','Missing provider identity'
        elif not completed:status,error='PROVIDER_STOPPED','Provider did not complete'
        else:status,error='RECEIVED',None
        db.execute('UPDATE semantic_proposal SET status=?,provider_id=?,receipt=?,error=? WHERE request_id=?',(status,pid if isinstance(pid,str) and pid and not duplicate else None,canonical(envelope),error,rid))
    return check_proposal(db,rid) if status=='RECEIVED' else _get(db,rid)


def _reviewed_group_projection(q,result,compiled,defer_groups):
    """Explicit group-level source review, never a model-answer repair.

    Only withhold entire named groups. Preserve all retained model decisions
    exactly; do not manufacture new facts, identity choices or classifications.
    The existing atomic writer rejects unresolved identity/feature dependencies.
    The original provider response and original compiled plan remain immutable;
    semantic_review stores the actual reviewed response and reviewer.
    """
    if not isinstance(defer_groups,dict) or not defer_groups:raise ValueError('Explicit group deferral reasons required')
    from semantic_group_plan import resolve_packet_aliases,SPAN_CONTRACTS
    if q['group']['version'] in SPAN_CONTRACTS:result,_=resolve_packet_aliases(q['group'],result)
    groups={g['group']:g for g in result['new_groups']+result['existing_groups']}
    if not set(defer_groups)<=set(groups):raise ValueError('Unknown event group for review')
    reasons={}
    alias_ids={x['alias']:x['fact']['id'] for x in q['group']['packets']}
    for name,reason in defer_groups.items():
        if not isinstance(reason,str) or not reason.strip():raise ValueError('Source review reason required for each withheld group')
        for member in groups[name]['members']:
            reasons[alias_ids[member['fact']]]=reason.strip()
    reviewed=dict(request_id=compiled['request_id'],decisions=[
        dict(fact_id=x['fact_id'],action='DEFER',reason='SOURCE_REVIEW_DEFER: '+reasons[x['fact_id']],evidence=x['evidence'])
        if x['fact_id'] in reasons else x for x in compiled['decisions']])
    validate('RESOLVE_BATCH',reviewed)
    if q['group']['version'] in SPAN_CONTRACTS:
        retained={d['fact_id'] for d in reviewed['decisions'] if d['action'] in ('NEW_DETAIL','SAME_EVENT')}
        claims={fid:spans for fid,spans in compiled.get('reviewed_claims',{}).items() if fid in retained}
        if claims:reviewed['reviewed_claims']=claims
    return reviewed


def approve(db,rid,*,reviewer,defer_groups=None,quality_rid=None):
    """Explicit source review; optional whole-group deferrals are not provider output."""
    _idle(db)
    if not isinstance(reviewer,str) or not reviewer.strip():raise ValueError('Explicit source reviewer required')
    with p.store.transaction(db):
        row=_get(db,rid)
        if row['status'] not in ('PENDING_REVIEW','APPLIED'):raise ValueError('Proposal is not eligible for source review')
        q,result,origin=_response(row)
        pilot=any(db.execute('SELECT 1 FROM product_quality_pilot p JOIN anchor a ON a.document_id=p.document_id JOIN fact_anchor f ON f.anchor_id=a.id WHERE f.fact_id=?',(fid,)).fetchone() for fid in q.get('fact_ids',[]))
        if pilot and quality_rid is None:raise ValueError('Quality pilot requires reviewed quality receipt before approval')
        if quality_rid is not None:
            if not pilot or defer_groups is not None or q['stage']!='EVENT_GROUP':raise ValueError('Quality review requires a pilot group and no separate override')
            from semantic_product_quality import reviewed_projection
            defer_groups=reviewed_projection(db,quality_rid,rid)
            reviewer=reviewer+' | quality receipt '+quality_rid
        if defer_groups is not None and q['stage']!='EVENT_GROUP':raise ValueError('Group deferrals require event-group proposal')
        compiled=None;reviewed=None;span_audit=None;candidate_audit=None
        if q['stage']=='EVENT_GROUP':
            from semantic_group_span_review import verified_projection,project
            saved=db.execute('SELECT * FROM product_group_derivative WHERE request_id=?',(rid,)).fetchone()
            compiled,span_audit=verified_projection(db,row,q,result)
            if not saved or saved['batch_id']!=q['batch']['request_id'] or saved['raw_sha']!=digest(json.loads(row['receipt'])['provider']['raw']) or saved['compiled']!=canonical(compiled):raise ValueError('Derived decision provenance differs')
            from semantic_group_candidate_review import verified_result
            result,candidate_audit=verified_result(db,row,q,result)
            if candidate_audit and not quality_rid:raise ValueError('Recovered candidate binding requires independent quality receipt')
            if span_audit:
                if not quality_rid:raise ValueError('Recovered group requires independent quality receipt')
                reviewed=project(q,result,span_audit['review'],defer_groups)
            else:reviewed=compiled if defer_groups is None else _reviewed_group_projection(q,result,compiled,defer_groups)
        if row['status']=='APPLIED':
            if reviewed is not None:
                prior=db.execute('SELECT response,reviewer FROM semantic_review WHERE request_id=?',(q['batch']['request_id'],)).fetchone()
                if not prior or prior['response']!=canonical(reviewed) or prior['reviewer']!=reviewer:raise ValueError('Previously reviewed group differs; revision required')
            return 'ALREADY_APPLIED'
        fresh_request(db,q)
        label='MODEL_PROPOSAL_REVIEW' if origin=='PROVIDER' else 'ENGINEERING_FIXTURE_REVIEW'
        if defer_groups is not None or span_audit is not None or candidate_audit is not None:
            # Never label reviewer-modified decisions as an unchanged model review.
            if origin=='PROVIDER':label='EXPLICIT_REVIEW'
            from semantic_group_plan import SPAN_CONTRACTS
            outcome=p.apply_reviewed_batch(db,q['batch'],reviewed,reviewer=reviewer,origin=label,model_claims=q['group']['version'] in SPAN_CONTRACTS)
        else:outcome=_apply(db,q,result,reviewer,label)
        db.execute('UPDATE semantic_proposal SET status=? WHERE request_id=?',('APPLIED',rid))
        if quality_rid is not None:db.execute('UPDATE semantic_proposal SET status=? WHERE request_id=?',('QUALITY_REVIEW_APPLIED',quality_rid))
        return outcome


def release_truncated(db,rid,document_sha):
    """Explicit local replan of a known, paid, output-truncated RESOLVE_BATCH.
    Preserve the old receipt, fact links, attempt accounting and wire lock.
    No dispatch, no decision promotion, no retry of unknown/incomplete transport.
    """
    _idle(db)
    with p.store.transaction(db):
        row=_get(db,rid);q=json.loads(row['request']);wire=json.loads(row['wire'])
        if row['status'] not in ('PROVIDER_STOPPED','SUPERSEDED_TRUNCATED') or q.get('stage')!='RESOLVE_BATCH':raise ValueError('Only a confirmed output-truncated semantic batch may be replanned')
        envelope=json.loads(row['receipt']);provider=envelope['provider']
        if (envelope['request_sha256']!=row['wire_sha'] or digest(wire)!=row['wire_sha'] or wire_for(q,wire['model'])!=wire or q['request_id']!=rid or not row['provider_id'] or provider['provider_response_id']!=row['provider_id'] or provider['status']!='incomplete' or provider.get('incomplete_reason')!='max_output_tokens'):
            raise ValueError('No verified output-limit receipt; no replan')
        binding=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(row['run_id'],)).fetchone()
        if not binding or binding[0]!=document_sha:raise ValueError('Truncated request belongs to another document')
        ids=q['fact_ids'];linked={x[0] for x in db.execute('SELECT fact_id FROM semantic_proposal_fact WHERE request_id=?',(rid,))}
        if linked!=set(ids) or len(ids)<=4:raise ValueError('Cannot safely reduce this batch further; inspect before any additional call')
        if row['status']=='SUPERSEDED_TRUNCATED':return row
        for fid in ids:
            if db.execute('SELECT 1 FROM integration_decision WHERE fact_id=?',(fid,)).fetchone():raise ValueError('Candidate already dispositioned')
            if db.execute("SELECT 1 FROM semantic_proposal_fact f JOIN semantic_proposal j ON j.request_id=f.request_id WHERE f.fact_id=? AND j.request_id<>? AND j.status NOT IN ('SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP')",(fid,rid)).fetchone():raise ValueError('Another active proposal exists')
            if not db.execute('SELECT 1 FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id WHERE f.fact_id=? AND a.document_id=?',(fid,document_sha)).fetchone():raise ValueError('Candidate outside requested document')
        db.execute("UPDATE semantic_proposal SET status='SUPERSEDED_TRUNCATED' WHERE request_id=?",(rid,))
    return _get(db,rid)


def release_invalid_schema(db,rid,document_sha):
    """One explicit version upgrade for a completed integration2 schema failure.
    No semantic reinterpretation, no mutation of raw provider output, no dispatch.
    Other errors and further failures in integration3 stay stopped.
    """
    _idle(db)
    from pydantic import ValidationError
    with p.store.transaction(db):
        row=_get(db,rid);q=json.loads(row['request']);wire=json.loads(row['wire'])
        if row['status'] not in ('VALIDATION_FAILED','SUPERSEDED_VALIDATION') or q.get('stage')!='RESOLVE_BATCH' or not q.get('version','').endswith('-integration2'):
            raise ValueError('Only completed integration2 schema failures can be upgraded')
        env=json.loads(row['receipt']);provider=env['provider']
        if (env['origin']!='PROVIDER' or env['request_sha256']!=row['wire_sha'] or digest(wire)!=row['wire_sha'] or wire_for(q,wire['model'])!=wire or q['request_id']!=rid or not row['provider_id'] or provider['provider_response_id']!=row['provider_id'] or provider['status']!='completed'):
            raise ValueError('Unverified completed provider receipt')
        result=json.loads(provider['raw'])
        if result.get('request_id')!=rid or [x.get('fact_id') for x in result.get('decisions',[])]!=q['fact_ids']:raise ValueError('Response binding differs')
        try:validate('RESOLVE_BATCH',result)
        except ValidationError as exc:
            if not all(e['type']=='too_short' and e['loc'][-2:]==('SPLIT','parts') for e in exc.errors()):raise ValueError('Not a confirmed split cardinality failure') from exc
        else:raise ValueError('Response is structurally valid; no schema replan')
        binding=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(row['run_id'],)).fetchone()
        if not binding or binding[0]!=document_sha:raise ValueError('Request belongs to another document')
        if row['status']=='SUPERSEDED_VALIDATION':return row
        ids=q['fact_ids'];linked={x[0] for x in db.execute('SELECT fact_id FROM semantic_proposal_fact WHERE request_id=?',(rid,))}
        if linked!=set(ids):raise ValueError('Fact links differ')
        for fid in ids:
            if db.execute('SELECT 1 FROM integration_decision WHERE fact_id=?',(fid,)).fetchone():raise ValueError('Candidate already dispositioned')
            if db.execute("SELECT 1 FROM semantic_proposal_fact f JOIN semantic_proposal j ON j.request_id=f.request_id WHERE f.fact_id=? AND j.request_id<>? AND j.status NOT IN ('SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP')",(fid,rid)).fetchone():raise ValueError('Another active proposal exists')
            if not db.execute('SELECT 1 FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id WHERE f.fact_id=? AND a.document_id=?',(fid,document_sha)).fetchone():raise ValueError('Candidate outside requested document')
        fresh_request(db,q)
        db.execute("UPDATE semantic_proposal SET status='SUPERSEDED_VALIDATION' WHERE request_id=?",(rid,))
    return _get(db,rid)


def release_group_revision(db,rid,document_sha):
    """Explicit, one-time transition of a confirmed completed integration3 failure.
    Preserves original paid wire/response. No automatic retries or promotions.
    """
    _idle(db)
    with p.store.transaction(db):
        row=_get(db,rid);q,result,origin=_response(row)
        if origin!='PROVIDER' or q['stage']!='RESOLVE_BATCH' or not q['version'].endswith('-integration3'):raise ValueError('Not a completed integration3 provider response')
        bound=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(row['run_id'],)).fetchone()
        if not bound or bound[0]!=document_sha:raise ValueError('Wrong document')
        prior=db.execute('SELECT predecessor FROM product_group_mode WHERE document_id=?',(document_sha,)).fetchone()
        if prior:
            if prior[0]!=rid or row['status']!='SUPERSEDED_GROUP':raise ValueError('Group revision already registered')
            return row
        if row['status']!='VALIDATION_FAILED':raise ValueError('Only a verified failed decision may be revised')
        fresh_request(db,q)
        if {x[0] for x in db.execute('SELECT fact_id FROM semantic_proposal_fact WHERE request_id=?',(rid,))}!=set(q['fact_ids']):raise ValueError('Fact linkage differs')
        for fid in q['fact_ids']:
            if db.execute('SELECT 1 FROM integration_decision WHERE fact_id=?',(fid,)).fetchone():raise ValueError('Previously dispositioned fact')
            if not db.execute('SELECT 1 FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id WHERE f.fact_id=? AND a.document_id=?',(fid,document_sha)).fetchone():raise ValueError('Foreign candidate')
            if db.execute("SELECT 1 FROM semantic_proposal_fact f JOIN semantic_proposal j ON j.request_id=f.request_id WHERE f.fact_id=? AND j.request_id<>? AND j.status NOT IN ('SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP')",(fid,rid)).fetchone():raise ValueError('Other active proposal')
        p.store._put(db,'product_group_mode',dict(document_id=document_sha,predecessor=rid))
        db.execute("UPDATE semantic_proposal SET status='SUPERSEDED_GROUP' WHERE request_id=?",(rid,))
    return _get(db,rid)


def release_identity_revision(db,rid,h,coverage_rid):
    """One explicit offline transition; keep all receipts, prior failure and cap.
    Permit at most one coverage and one identity2 dispatch on the original run.
    """
    from semantic_group_plan import V1
    from semantic_product_supplement import prepare_coverage
    _idle(db)
    with p.store.transaction(db):
        row=_get(db,rid);q,_,origin=_response(row)
        prior=db.execute('SELECT * FROM product_identity_revision WHERE document_id=?',(h,)).fetchone()
        if prior:
            if prior['predecessor']!=rid or prior['coverage_request']!=prepare_coverage(db,h,coverage_rid)['request_id'] or row['status']!='SUPERSEDED_GROUP':raise ValueError('Identity revision differs')
            return dict(prior)
        if origin!='PROVIDER' or q['stage']!='EVENT_GROUP' or q['group']['version']!=V1 or row['status']!='VALIDATION_FAILED':raise ValueError('Only completed failed group1 provider proposal eligible')
        if not db.execute('SELECT 1 FROM product_group_mode WHERE document_id=?',(h,)).fetchone():raise ValueError('Group mode missing')
        run=p.store._row(db,'semantic_run',row['run_id']);bound=db.execute('SELECT document_id FROM product_document_run WHERE run_id=?',(run['id'],)).fetchone()
        if not bound or bound[0]!=h or _get(db,coverage_rid)['run_id']!=run['id']:raise ValueError('Revision document/run mismatch')
        if db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone():raise ValueError('Unknown dispatch; no revision')
        if db.execute('SELECT 1 FROM product_group_derivative WHERE request_id=?',(rid,)).fetchone():raise ValueError('Unexpected derivative on failed proposal')
        fresh_request(db,q)
        if {x[0] for x in db.execute('SELECT fact_id FROM semantic_proposal_fact WHERE request_id=?',(rid,))}!=set(q['fact_ids']):raise ValueError('Fact linkage differs')
        for fid in q['fact_ids']:
            if db.execute('SELECT 1 FROM integration_decision WHERE fact_id=?',(fid,)).fetchone():raise ValueError('Candidate already dispositioned')
            if db.execute("SELECT 1 FROM semantic_proposal_fact f JOIN semantic_proposal j ON j.request_id=f.request_id WHERE f.fact_id=? AND j.request_id<>? AND j.status NOT IN ('SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP')",(fid,rid)).fetchone():raise ValueError('Other active proposal')
        used=db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(run['id'],)).fetchone()[0]
        if used+2>run['cap']:raise ValueError('Original authorization insufficient')
        packet=prepare_coverage(db,h,coverage_rid)
        entry=dict(document_id=h,predecessor=rid,coverage_request=packet['request_id'],run_id=run['id'],stop_at=used+2)
        p.store._put(db,'product_identity_revision',entry)
        db.execute("UPDATE semantic_proposal SET status='SUPERSEDED_GROUP' WHERE request_id=?",(rid,))
    return entry


def eligible_document_facts(db,document_sha):
    """Exact lifecycle queue, independent of provider packet size or authorization."""
    if not db.execute('SELECT 1 FROM document WHERE id=?',(document_sha,)).fetchone():raise ValueError('Unknown document')
    pending=set(p.pending_facts(db))
    ids=[r[0] for r in db.execute("""SELECT DISTINCT a.fact_id FROM fact_anchor a JOIN anchor q ON q.id=a.anchor_id
      WHERE q.document_id=? AND NOT EXISTS(SELECT 1 FROM semantic_proposal_fact f JOIN semantic_proposal j ON j.request_id=f.request_id WHERE f.fact_id=a.fact_id AND j.status NOT IN ('SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP')) ORDER BY a.fact_id""",(document_sha,)) if r[0] in pending]
    return ids


def plan_document(db,document_sha,max_facts=4):
    policy='group-auto' if catalog_group(db,document_sha) else 'integration-auto'
    return p.batch.planned_batches(db,eligible_document_facts(db,document_sha),max_facts,policy=policy)


def catalog_group(db,document_sha):
    return (db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(document_sha,)).fetchone() is not None
            and db.execute('SELECT 1 FROM product_identity_revision WHERE document_id=?',(document_sha,)).fetchone() is None)


def next_quality_group(db, document_sha):
    """Return the next exact group for the quality workflow without changing state."""
    from semantic_group_plan import journal_request, V2, V4

    groups = plan_document(db, document_sha)
    revision = db.execute("SELECT 1 FROM product_identity_revision WHERE document_id=?",(document_sha,)).fetchone()
    if not groups:return None
    prepare=p.prepare_group_batch if catalog_group(db,document_sha) else p.prepare_batch
    return journal_request(prepare(db, groups[0]), V2 if revision else V4)


def main():
    """Explicit local execution/inspection; never launches from App implicitly."""
    import argparse
    from pathlib import Path
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    actions=ap.add_mutually_exclusive_group(required=True)
    actions.add_argument('--plan',action='store_true');actions.add_argument('--execute',action='store_true');actions.add_argument('--inspect',metavar='REQUEST_ID')
    actions.add_argument('--inspect-followup',metavar='REQUEST_ID',help='Inspect each pair in an existing receipt without writing or dispatching')
    ap.add_argument('--document-sha');ap.add_argument('--fact-id',action='append');ap.add_argument('--initiative-id');ap.add_argument('--touched-id');ap.add_argument('--model');ap.add_argument('--run-id');ap.add_argument('--max-calls',type=int)
    a=ap.parse_args();root=a.root.resolve();path=root/p.AREA
    if not path.is_file():ap.error('Build and migrate the product store first')
    if a.inspect_followup:
        from semantic_followup_partitions import inspect_receipt
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute('BEGIN')
            print(json.dumps(inspect_receipt(db,a.inspect_followup),ensure_ascii=False,indent=2))
        return
    with closing(p.open_product(path)) as db:
        if not db.execute('SELECT 1 FROM reviewed_migration').fetchone():ap.error('Migrate reviewed baseline before decisions')
        if a.inspect:
            row=_get(db,a.inspect);print(json.dumps(row,ensure_ascii=False,indent=2));return
        if sum(bool(x) for x in (a.document_sha,a.fact_id,a.initiative_id))!=1:ap.error('Select one document, explicit fact list or initiative')
        if a.document_sha:
            groups=plan_document(db,a.document_sha);prepare=p.prepare_group_batch if catalog_group(db,a.document_sha) else p.prepare_batch
            qs=[prepare(db,g) for g in groups]
        elif a.fact_id:qs=[p.prepare_batch(db,a.fact_id)]
        else:qs=[p.prepare_followups(db,a.initiative_id,touched_id=a.touched_id)]
        if a.plan:
            print(json.dumps([dict(request_id=q['request_id'],stage=q['stage'],fact_ids=q.get('fact_ids'),pairs=len(q.get('pairs',[])),characters=len(canonical(q))) for q in qs],ensure_ascii=False,indent=2));return
        if not a.model or not a.run_id or not a.max_calls or a.max_calls<1:ap.error('Execute requires explicit model, run ID and authorized max calls')
        if len(qs)>a.max_calls:ap.error('Plan exceeds authorized call limit; select a bounded fact list')
        if len(qs)>1:ap.error('Current guarded integration requires one batch at a time; select explicit fact IDs to avoid paying for a stale registry')
        from dotenv import load_dotenv
        import os
        load_dotenv(root/'.env')
        if not os.environ.get('OPENAI_API_KEY'):ap.error('Local API key unavailable; no calls sent')
        start_run(db,a.run_id,a.model,a.max_calls)
        for q in qs:
            row=submit(db,a.run_id,q);print(json.dumps({k:row[k] for k in ('request_id','status','provider_id','error')},ensure_ascii=False),flush=True)
            if row['status'] not in ('PENDING_REVIEW','APPLIED'):break
        print('Provider proposals saved; no automatic product approval.')

if __name__=='__main__':main()
