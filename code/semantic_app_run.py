"""Explicit Analyze controls over the shared reader, journal and worker lock.
Paid actions and append-only continuation require separate confirmation.
Live dispatch requires separate owner approval for one frozen request.
"""
from pathlib import Path
from contextlib import closing
import hashlib
import os
import sqlite3
import semantic_product_reader as reader
import semantic_product_decisions as decisions
import semantic_product_store as product
from semantic_resolution import digest, RequestCapacityError
from semantic_pilot import worker_lock
from semantic_product_supplement import queue_reviewed_parents, continuation_work


def owner_dispatch_allowed(state):
    """One exact spending permit in local operator mode, separate from UI confirmation."""
    return bool(local_reviewer() and state['request_id'] and
                state['request_id']==os.getenv('BANKAI_OWNER_APPROVED_APP_REQUEST'))


def snapshot(db,h):
    st = reader.status(db, h)
    run_id = 'app-common-' + h
    initial_cap = st['planned_read_calls'] + 2
    run = db.execute('SELECT cap FROM semantic_run WHERE id=?', (run_id,)).fetchone()
    bindings = {r[0] for r in db.execute('SELECT run_id FROM product_document_run WHERE document_id=?', (h,))}
    resumed = decisions.reviewed_resume_run(db,h) if len(bindings)>1 else None
    if resumed:
        run_id=resumed
        run=db.execute('SELECT cap FROM semantic_run WHERE id=?',(run_id,)).fetchone()
        initial_cap=run['cap']
    used = db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?', (run_id,)).fetchone()[0]
    out = dict(document=h, run_id=run_id, cap=initial_cap, used=used, authorized=bool(run),
               stage=None, reason='', request_id=None)
    if resumed:
        out.update(reviewed_resume=True,visual_pending=bool(st['visual_review_pages']))

    def state(*, stage=None, reason='', request_id=None, issue=None):
        out.update(stage=stage, reason=reason, request_id=request_id, issue=issue)
        return dict(out, ticket=digest([out, st]))

    if (not db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?', (h,)).fetchone()
        or (not resumed and bindings != ({run_id} if run else set()))
        or (run and run['cap'] != initial_cap)
        or db.execute('SELECT 1 FROM product_identity_revision WHERE document_id=?', (h,)).fetchone()):
        return state(reason='BACKEND_MANAGED')

    cap = decisions.effective_cap(db, run_id) if run else initial_cap
    out['cap'] = cap
    if db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone():
        return state(reason='UNRESOLVED_DISPATCH')

    received = db.execute(
        "SELECT request_id FROM semantic_proposal WHERE run_id=? AND status='RECEIVED'", (run_id,)
    ).fetchall()
    if received:
        if len(received) != 1:
            return state(reason='DECISION_REVIEW')
        return state(reason='RECEIPT_RECOVERY', request_id=received[0][0])

    if (st['reading_has_issues'] and not (resumed and out['visual_pending'])) or set(st['read_status']) - {'READ_APPLIED'}:
        return state(reason='SOURCE_REVIEW')
    if set(st['decision_status']) - {'PENDING_REVIEW','APPLIED','SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP'}:
        return state(reason='DECISION_REVIEW')

    quality = db.execute("""SELECT j.* FROM product_quality_link l
        JOIN semantic_proposal j ON j.request_id=l.request_id
        WHERE l.document_id=? AND j.run_id=? AND j.status!='QUALITY_REVIEW_APPLIED'""", (h, run_id)).fetchall()
    if quality:
        if len(quality)!=1:
            return state(reason='QUALITY_ERROR',issue='JOURNAL')
        row=quality[0]
        if row['status']=='QUALITY_PENDING_REVIEW':
            return state(reason='QUALITY_REVIEW',request_id=row['request_id'])
        from semantic_product_quality import validation_issue
        issue=validation_issue(row=row,db=db)
        return state(reason='QUALITY_RECOVERY' if issue=='PARENT_BINDING_RECOVERABLE' else 'QUALITY_ERROR',
                     request_id=row['request_id'],issue=issue)
    if not st['reading_complete']:
        if used >= cap:
            return state(reason='BUDGET_EXHAUSTED')
        packet=db.execute("""SELECT p.request_id FROM product_read_packet p
            LEFT JOIN semantic_proposal j ON j.request_id=p.request_id
            WHERE p.document_id=? AND j.request_id IS NULL ORDER BY p.ordinal LIMIT 1""",(h,)).fetchone()
        if packet is None:return state(reason='SOURCE_REVIEW')
        return state(stage='NEW_DOCUMENT_READ',request_id=packet[0])

    pending = st['decision_status'].get('PENDING_REVIEW', 0)
    if pending:
        if pending != 1 or used >= cap:
            return state(reason='DECISION_REVIEW')
        parent = db.execute("""SELECT request_id FROM semantic_proposal
            WHERE run_id=? AND status='PENDING_REVIEW'""", (run_id,)).fetchone()
        if parent is None:
            return state(reason='DECISION_REVIEW')
        from semantic_product_quality import prepare

        try:
            quality_request = prepare(db, parent[0])
        except RequestCapacityError:
            return state(reason='CONTEXT_LIMIT_REVIEW', issue='QUALITY_CAPACITY')
        return state(stage='EVENT_QUALITY', request_id=quality_request['request_id'])

    if used < cap and cap > initial_cap:
        supplemental=decisions.supplement_at(db,run_id,used)
        if supplemental:
            return state(stage='SUPPLEMENT_READ',request_id=supplemental['request_id'])
        grant = db.execute("""SELECT group_request FROM product_continuation_grant
            WHERE run_id=? AND prior_cap=?""", (run_id, used)).fetchone()
        if grant:
            return state(stage='EVENT_GROUP', request_id=grant[0])
        return state(reason='DECISION_REVIEW')

    try:
        work=continuation_work(db,h,reviewed_resume=bool(resumed))
    except RequestCapacityError:
        # Preserve all pending work; no usable request or grant exists.
        return state(reason='CONTEXT_LIMIT_REVIEW',issue='REQUEST_CAPACITY')
    supplement=work['saved']
    if work['parent_ids']:
        out['atomization_pending']=len(work['parent_ids'])
        out['atomization_deferred']=work['deferred']
    if supplement:
        if resumed:return state(reason='SOURCE_REVIEW',issue='SUPPLEMENT_REVIEW',request_id=supplement['request_id'])
        return state(reason='SUPPLEMENT_REVIEW' if supplement['status'] else 'SUPPLEMENT_AVAILABLE',
                     request_id=supplement['request_id'])
    plans,unplanned=work['plans'],work['unplanned']
    if work['blocks_group']:
        if resumed:return state(reason='SOURCE_REVIEW',issue='SUPPLEMENT_REVIEW')
        if unplanned:return state(reason='SUPPLEMENT_REVIEW',issue='SOURCE_CONTEXT')
        if plans:return state(reason='SUPPLEMENT_PREPARE',request_id=plans[0]['request_id'])

    group = work['group']
    if group is None:
        if resumed and out['visual_pending']:return state(reason='SOURCE_REVIEW',issue='VISUAL_PENDING')
        return state(reason='COMPLETE' if st['decision_status'] else 'NO_CANDIDATES')
    if used < cap:
        return state(stage='EVENT_GROUP', request_id=group['request_id'])
    return state(reason='CONTINUATION_AVAILABLE', request_id=group['request_id'])


def inspect(root,h):
    path=Path(root).resolve()/product.AREA
    if not path.is_file():raise ValueError('Existing canonical DB required')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN');return snapshot(db,h)


def _checked_snapshot(db, h, ticket):
    current = snapshot(db, h)
    if current['ticket'] != ticket:
        raise ValueError('Stale action; refresh before confirming')
    return current


def _product_path(root):
    path = Path(root).resolve() / product.AREA
    if not path.is_file():
        raise ValueError('Existing canonical DB required')
    return path


def recover_receipt(root, h, ticket):
    """Replay a committed receipt without dispatching or changing its bytes."""
    path = _product_path(root)
    with worker_lock(path), closing(product.open_product(path)) as db:
        current = _checked_snapshot(db, h, ticket)
        if current['reason'] not in ('RECEIPT_RECOVERY','QUALITY_RECOVERY'):
            raise ValueError('No eligible saved receipt')
        reader._original(Path(root).resolve(), db, h)
        if current['reason']=='QUALITY_RECOVERY':
            from semantic_product_quality import recover_parent_binding
            recover_parent_binding(db,current['request_id'],h)
        else:
            decisions.check_proposal(db, current['request_id'])
        return snapshot(db, h)


def local_reviewer():
    # Opt-in for the loopback-only operator App. Browser users cannot set it.
    return os.getenv('BANKAI_LOCAL_SOURCE_REVIEWER','').strip()


def source_review_packet(root,h,ticket):
    if not local_reviewer():raise ValueError('Local source-review operator required')
    with closing(sqlite3.connect(_product_path(root).as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute('BEGIN')
        current=_checked_snapshot(db,h,ticket)
        if current['reason']!='QUALITY_REVIEW':raise ValueError('No pending source review')
        reader._original(Path(root).resolve(),db,h)
        row=decisions._get(db,current['request_id'])
        q,result,origin=decisions._response(row)
        if origin!='PROVIDER':raise ValueError('Fixture is not eligible for source review')
        from semantic_product_quality import prepare, verified_review
        if prepare(db,q['parent_id'])!=q:raise ValueError('Stale quality source')
        projection=verified_review(db,row,q,result,origin)
        refs=q['payload']['refs']
        verdicts={x['target']:x for x in result['verdicts']}
        proposal=q['payload']['proposal']
        groups={'group:'+g['group']:g for g in proposal['new_groups']+proposal['existing_groups']}
        accepted={d['id']:d for d in q['payload']['registry']['details']}
        members={p['alias']:p['fact']['payload'] for p in q['payload']['packets']}
        span_review=q['payload'].get('source_span_review',{})
        targets=[]
        for t in q['payload']['targets']:
            v=verdicts[t['target']]
            anchors=sorted({a for m in t['members'] for a in m['anchors']})
            group=groups.get(t['target'])
            if group is None:
                detail=members[t['members'][0]['member']]
            elif 'existing_detail_id' in group:
                detail=accepted[group['existing_detail_id']]
            else:
                detail=group['detail']
            local_hold=span_review.get('defer_groups',{}).get(t['target'].removeprefix('group:')) if group is not None else None
            selected=[x['quote'] for m in t['members'] for x in span_review.get('claims',{}).get(m['member'],[])]
            targets.append(dict(target=t['target'],verdict=v['status'],reason=v['reason'],local_hold=local_hold,selected_claims=selected,
                                statement=detail['statement'],kind=detail['kind'],modality=detail['modality'],
                                sources=[dict(quote=refs[a]['text'],locator=refs[a].get('locator')) for a in anchors]))
        return dict(receipt_sha=hashlib.sha256(row['receipt'].encode('utf-8')).hexdigest(),
                    targets=targets,requires_adjudication=bool(projection['reconsider']))


def apply_source_review(root,h,ticket,receipt_sha,note,*,confirmed=False):
    reviewer=local_reviewer()
    if not reviewer or confirmed is not True or not isinstance(note,str) or not note.strip() or len(note)>1000:
        raise ValueError('Explicit local reviewer, confirmation and source-review note required')
    path=_product_path(root)
    with worker_lock(path),closing(product.open_product(path)) as db:
        current=_checked_snapshot(db,h,ticket)
        if current['reason']!='QUALITY_REVIEW':raise ValueError('No pending source review')
        reader._original(Path(root).resolve(),db,h)
        from semantic_product_continuation import apply_verified_review
        apply_verified_review(db,h,current['run_id'],current['request_id'],receipt_sha,
                              reviewer+' | Original source review: '+note.strip())
        return snapshot(db,h)


def prepare_supplement(root,h,ticket):
    path=_product_path(root)
    with worker_lock(path),closing(product.open_product(path)) as db:
        current=_checked_snapshot(db,h,ticket)
        if current['reason']!='SUPPLEMENT_PREPARE':raise ValueError('No eligible source window')
        reader._original(Path(root).resolve(),db,h)
        unresolved=queue_reviewed_parents(db,h)
        if unresolved:raise ValueError('Some reviewed source windows require adjudication')
        return snapshot(db,h)


def authorize_supplement(root,h,ticket,*,confirmed=False):
    if confirmed is not True:raise ValueError('Explicit supplement authorization required')
    path=_product_path(root)
    with worker_lock(path),closing(product.open_product(path)) as db:
        current=_checked_snapshot(db,h,ticket)
        if current['reason']!='SUPPLEMENT_AVAILABLE':raise ValueError('No eligible supplement')
        reader._original(Path(root).resolve(),db,h)
        decisions.authorize_supplement(db,h,current['run_id'],'app-supplement-'+ticket,current['cap'],current['request_id'])
        return snapshot(db,h)


def authorize_next_group(root, h, ticket, *, confirmed=False,text_layer_only=False):
    """Authorize the frozen next group and its quality check without dispatch."""
    if confirmed is not True:
        raise ValueError('Explicit continuation authorization required')
    path = _product_path(root)
    with worker_lock(path), closing(product.open_product(path)) as db:
        current = _checked_snapshot(db, h, ticket)
        if current['reason'] != 'CONTINUATION_AVAILABLE':
            raise ValueError('No eligible continuation')
        reader._original(Path(root).resolve(), db, h)
        decisions.authorize_continuation(db, h, current['run_id'], 'app-continuation-' + ticket,
                                         current['cap'], expected_request_id=current['request_id'],text_layer_only=text_layer_only)
        return snapshot(db, h)


def execute(root,h,ticket,*,confirmed=False,max_attempts=1,send=None):
    if confirmed is not True:raise ValueError('Explicit authorization required')
    if type(max_attempts) is not int or not 1<=max_attempts<=10:raise ValueError('Invalid per-action attempt limit')
    root=Path(root).resolve();path=_product_path(root)
    with worker_lock(path),closing(product.open_product(path)) as db:
        before=_checked_snapshot(db,h,ticket)
        if not before['stage']:raise ValueError('No eligible next request')
        # Stage-specific confirmation: multiple READ packets are allowed only
        # within the explicit bound. Never cross into grouping/quality on a
        # reading grant, or continue after an issue/unknown dispatch.
        if before['stage']!='NEW_DOCUMENT_READ' and max_attempts!=1:raise ValueError('Decision and quality actions require one attempt')
        if before['used']+max_attempts>before['cap']:raise ValueError('Action exceeds remaining authorization')
        if send is None:
            if max_attempts!=1 or not owner_dispatch_allowed(before):
                raise ValueError('Local operator mode and exact Project Owner spending approval required')
        reader.prepare_workspace(db,root)
        _checked_snapshot(db,h,ticket)
        after=before
        for _ in range(max_attempts):
            previous=after
            result=reader.advance(db,root,h,before['run_id'],before['cap'],send=send,
                                  stop_at=previous['used']+1,expected_request_id=previous['request_id'])
            after=snapshot(db,h)
            delta=after['used']-previous['used']
            if not 0<=delta<=1:raise RuntimeError('Unexpected dispatch count; stop')
            if delta==0 or after['stage']!=before['stage'] or before['stage']!='NEW_DOCUMENT_READ':break
        return dict(result,new_attempts=after['used']-before['used'],next=after)


def export_result(root,h,target):
    if not local_reviewer():
        raise ValueError('Local operator mode required to export raw analysis records')
    root=Path(root).resolve();path=root/product.AREA
    if not path.is_file():raise ValueError('Existing canonical DB required')
    with worker_lock(path),closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN');return reader.export(db,root,h,target)
