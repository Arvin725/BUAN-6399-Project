"""Explicit first-tranche UI control; same reader, journal and worker lock.
No autonomous approval, retry, supplemental dispatch or top-up from the UI.
A confirmed read-only batch can run up to ten attempts, stopping at stage change.
"""
from pathlib import Path
from contextlib import closing
import sqlite3
import semantic_product_reader as reader
import semantic_product_decisions as decisions
import semantic_product_store as product
from semantic_resolution import digest
from semantic_pilot import worker_lock


def snapshot(db,h):
    st=reader.status(db,h);run_id='app-common-'+h
    cap=st['planned_read_calls']+2
    bindings={r[0] for r in db.execute('SELECT run_id FROM product_document_run WHERE document_id=?',(h,))}
    run=db.execute('SELECT * FROM semantic_run WHERE id=?',(run_id,)).fetchone()
    used=db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(run_id,)).fetchone()[0]
    stage=None;reason=''
    if not db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(h,)).fetchone():reason='BACKEND_MANAGED'
    elif bindings not in (set(),{run_id}) or bool(run)!=bool(bindings):reason='BACKEND_MANAGED'
    elif run and (run['cap']!=cap or decisions.effective_cap(db,run_id)!=cap):reason='BACKEND_MANAGED'
    elif db.execute('SELECT 1 FROM product_identity_revision WHERE document_id=?',(h,)).fetchone():reason='BACKEND_MANAGED'
    elif db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone():reason='UNRESOLVED_DISPATCH'
    elif st['reading_has_issues'] or any(k!='READ_APPLIED' for k in st['read_status']):reason='SOURCE_REVIEW'
    elif any(k not in ('PENDING_REVIEW','APPLIED') for k in st['decision_status']):reason='DECISION_REVIEW'
    elif db.execute('SELECT 1 FROM product_supplement_packet WHERE document_id=?',(h,)).fetchone():reason='BACKEND_MANAGED'
    elif db.execute('SELECT 1 FROM product_quality_link WHERE document_id=?',(h,)).fetchone():reason='QUALITY_REVIEW'
    elif used>=cap:reason='BUDGET_EXHAUSTED'
    elif not st['reading_complete']:stage='NEW_DOCUMENT_READ'
    elif st['decision_status'].get('PENDING_REVIEW')==1 and len(st['decision_status'])==1:stage='EVENT_QUALITY'
    elif st['decision_status']:reason='DECISION_REVIEW'
    elif decisions.plan_document(db,h):stage='EVENT_GROUP'
    else:reason='NO_CANDIDATES'
    out=dict(document=h,run_id=run_id,cap=cap,used=used,stage=stage,reason=reason,authorized=bool(run))
    return dict(out,ticket=digest([out,st]))


def inspect(root,h):
    path=Path(root).resolve()/product.AREA
    if not path.is_file():raise ValueError('Existing canonical DB required')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN');return snapshot(db,h)


def execute(root,h,ticket,*,confirmed=False,max_attempts=1,send=None):
    if confirmed is not True:raise ValueError('Explicit authorization required')
    if type(max_attempts) is not int or not 1<=max_attempts<=10:raise ValueError('Invalid per-action attempt limit')
    root=Path(root).resolve();path=root/product.AREA
    if not path.is_file():raise ValueError('Existing canonical DB required')
    if send is None:
        from dotenv import load_dotenv
        load_dotenv(root/'.env')
    with worker_lock(path),closing(product.open_product(path)) as db:
        reader.prepare_workspace(db,root)
        before=snapshot(db,h)
        if before['ticket']!=ticket:raise ValueError('Stale action; refresh before confirming')
        if not before['stage']:raise ValueError('No eligible next request')
        # Stage-specific confirmation: multiple READ packets are allowed only
        # within the explicit bound. Never cross into grouping/quality on a
        # reading grant, or continue after an issue/unknown dispatch.
        if before['stage']!='NEW_DOCUMENT_READ' and max_attempts!=1:raise ValueError('Decision and quality actions require one attempt')
        if before['used']+max_attempts>before['cap']:raise ValueError('Action exceeds remaining authorization')
        after=before
        for _ in range(max_attempts):
            previous=after
            result=reader.advance(db,root,h,before['run_id'],before['cap'],send=send,stop_at=previous['used']+1)
            after=snapshot(db,h)
            delta=after['used']-previous['used']
            if not 0<=delta<=1:raise RuntimeError('Unexpected dispatch count; stop')
            if delta==0 or after['stage']!=before['stage'] or before['stage']!='NEW_DOCUMENT_READ':break
        return dict(result,new_attempts=after['used']-before['used'],next=after)


def export_result(root,h,target):
    root=Path(root).resolve();path=root/product.AREA
    if not path.is_file():raise ValueError('Existing canonical DB required')
    with worker_lock(path),closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN');return reader.export(db,root,h,target)
