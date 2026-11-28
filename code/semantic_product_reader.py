"""Common product reading orchestration; no second extraction or merge engine.
Reuses incremental source parser/read evaluator and the product provider journal.
A document is frozen before dispatch; each read packet commits independently.
"""
from __future__ import annotations
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import zipfile
import semantic_incremental as reader
import semantic_product_store as p
import semantic_product_decisions as decisions
from semantic_resolution import canonical,digest
from semantic_pilot import sha_file,worker_lock
from baseline import sha

SOURCE_AREA=Path('output/semantic_review/product_sources')
READ_OK=('READ_APPLIED','READ_WITH_ISSUES')

def _job(db,h):
    row=db.execute('SELECT * FROM product_read_job WHERE document_id=?',(h,)).fetchone()
    if not row:raise ValueError('Unknown common reading job')
    return dict(row)

def _source(db,h):
    j=_job(db,h);source=json.loads(j['source_index'])
    if digest(source)!=j['source_digest'] or source['document']!=h:raise ValueError('Frozen source index differs')
    return source

def _original(root,db,h):
    path=(Path(root)/p.store._row(db,'document',h)['path']).resolve()
    if not path.is_relative_to(Path(root).resolve()/SOURCE_AREA) or not path.is_file() or sha_file(path)!=h:raise ValueError('Frozen original missing or changed; no calls')
    return path

def _plan(db,h):
    qs=[json.loads(r[0]) for r in db.execute('SELECT request FROM product_read_packet WHERE document_id=? ORDER BY ordinal',(h,))]
    if digest(qs)!=_job(db,h)['plan_digest']:raise ValueError('Frozen reading plan differs')
    return qs

def register(db,root,path,bank,model,published=None,url=None,*,quality_pilot=False):
    """One source identity; do not reread prior corpus/workspace documents."""
    root=Path(root).resolve();path=Path(path).resolve();h=sha_file(path)
    from issuers import entries
    if not model or bank not in entries(root):raise ValueError('Explicit registered bank and model required')
    if path.suffix.lower() not in {'.pdf','.html','.htm','.mhtml','.mht','.txt'} or not 0<path.stat().st_size<=300*1024*1024:raise ValueError('Unsupported or oversized original')
    old=db.execute('SELECT issuer FROM document WHERE id=?',(h,)).fetchone()
    if old:
        j=db.execute('SELECT model FROM product_read_job WHERE document_id=?',(h,)).fetchone()
        if not j:raise ValueError('Already imported from historical/workspace evidence; no new read')
        source=_source(db,h)
        if old[0]!=bank or j[0]!=model or source['source_url']!=url or (source.get('publication') or {}).get('earliest')!=published:raise ValueError('Frozen document metadata/model differs; no new read')
        if quality_pilot and not db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(h,)).fetchone():raise ValueError('Quality pilot must be selected on fresh registration')
        _original(root,db,h);return h
    source=reader.parse_file(path,bank,published,url,exclude_print_metadata=True)
    if source['document']!=h:raise ValueError('Original changed during parse')
    qs=reader.product_read_plan(source)
    dest=root/SOURCE_AREA/h/('original'+path.suffix.lower());dest.parent.mkdir(parents=True,exist_ok=True)
    if not dest.exists():
        with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as f:
            tmp=Path(f.name);f.write(path.read_bytes());f.flush();os.fsync(f.fileno())
        try:
            if sha_file(tmp)!=h:raise ValueError('Original changed before preservation')
            try:p.publish_new_file(tmp,dest)
            except FileExistsError:pass
        finally:tmp.unlink(missing_ok=True)
    if sha_file(dest)!=h:raise ValueError('Frozen original differs')
    aid=digest(['product_read',h,digest(source)]);rel=dest.relative_to(root).as_posix()
    with p.store.transaction(db):
        p.store._put(db,'input_artifact',dict(id=aid,path=rel,payload=canonical(dict(kind='COMMON_ORIGINAL',source_sha=h,source_digest=digest(source)))))
        p.store._put(db,'batch',dict(id=aid,source=rel))
        p.store._put(db,'document',dict(id=h,issuer=bank,path=rel))
        for n,b in enumerate(source['blocks']):
            p.store._put(db,'source_block',dict(document_id=h,block_id=b['id'],block_sha=sha(b['text']),ordinal=n,page=b.get('page'),kind=b.get('kind'),parent_id=None,bbox=None,locator=b['locator'],text=b['text']))
        pub=source.get('publication');publication=None
        if pub:
            # Publication may have been parsed from an original part later joined
            # into a coherent reading unit. Bind it to exactly one saved unit.
            matches=[b for b in source['blocks'] if b['id']==pub['source_block'] or any(x['block_id']==pub['source_block'] for x in b.get('parts',[]))]
            if len(matches)!=1:raise ValueError('Publication source not uniquely bound')
            b=matches[0];lo,hi=reader.locate(b['text'],pub['quote']);a=p.store.context_anchor(db,h,b['id'],lo,hi)
            p.store._put(db,'anchor_alias',dict(raw_id=a,anchor_id=a));publication=dict(pub,anchor_ids=[a])
        metadata=dict(file_sha256=h,issuer_id=bank,source_type='UNCLASSIFIED',source_name=source['source'],source_url=url,parser_version=source['parser_version'],publication=publication,coverage='PARTIAL',provenance=source['qualification'])
        p.store._put(db,'disclosure',dict(batch_id=aid,document_id=h,metadata=canonical(metadata)))
        p.store._put(db,'product_read_job',dict(document_id=h,model=model,source_index=canonical(source),source_digest=digest(source),plan_digest=digest(qs)))
        if quality_pilot:p.store._put(db,'product_quality_pilot',dict(document_id=h))
        for n,q in enumerate(qs):p.store._put(db,'product_read_packet',dict(request_id=q['request_id'],document_id=h,ordinal=n,request=json.dumps(q,ensure_ascii=False,separators=(',',':'))))
        for d in reader.layout_decisions(source):p.store._put(db,'product_read_disposition',dict(document_id=h,block_id=d['block_id'],request_id=None,payload=canonical(d)))
    return h

def verify_packet(db,q):
    h=q['binding']['document'];source=_source(db,h)
    row=db.execute('SELECT request FROM product_read_packet WHERE document_id=? AND request_id=?',(h,q['request_id'])).fetchone()
    if not row or json.loads(row[0])!=q or digest({k:v for k,v in q.items() if k!='request_id'})!=q['request_id']:raise ValueError('Unregistered or modified read request')
    if q['issuer']!=source['bank']:raise ValueError('Cross-bank reading')
    for bid,b in zip(q['binding']['blocks'],q['payload']['blocks'],strict=True):
        stored=db.execute('SELECT text,locator FROM source_block WHERE document_id=? AND block_id=?',(h,bid)).fetchone()
        if not stored or tuple(stored)!=(b['text'],b['locator']):raise ValueError('Frozen source block differs')
    return q

def apply_read(db,q,response):
    """Apply extraction only; even source-valid claims are still candidates."""
    h=q['binding']['document'];rid=q['request_id'];source=_source(db,h)
    saved_q,saved_response,origin=decisions._response(decisions._get(db,rid))
    if (saved_q,saved_response)!=(q,response):raise ValueError('Reading differs from original journaled response')
    # The legacy evaluator ignores non-object rows and noninteger slots. They
    # are not a valid positive out-of-range slot eligible for explicit review.
    # Fail before creating candidates; the original journal receipt stays intact.
    if (not isinstance(response,dict) or set(response)!={'blocks'} or
            not isinstance(response['blocks'],list) or
            any(not isinstance(x,dict) or type(x.get('slot')) is not int for x in response['blocks'])):
        raise ValueError('Malformed READ envelope or unbound block slot')
    cards,dispositions=reader.evaluate_read(source,q,response)
    slots=[x['slot'] for x in response['blocks']]
    extra=any(not 1<=n<=len(q['binding']['blocks']) for n in slots)
    issues=extra or any(d['status'] in ('PARTIAL','UNRESOLVED','UNCERTAIN') for d in dispositions)
    aid=digest(['product_read',h,digest(source)])
    with p.store.transaction(db):
        status=db.execute('SELECT status FROM semantic_proposal WHERE request_id=?',(rid,)).fetchone()[0]
        if status in READ_OK:return decisions._get(db,rid)
        if status not in ('RECEIVED','VALIDATION_FAILED'):raise ValueError('Read receipt not eligible')
        for d in dispositions:p.store._put(db,'product_read_disposition',dict(document_id=h,block_id=d['block_id'],request_id=rid,payload=canonical(d)))
        for c in cards:
            fid=c['id'];anchors=[]
            for ev in c['evidence']:
                a=p.store.context_anchor(db,h,ev['block_id'],ev['start'],ev['end'])
                if p.store._row(db,'anchor',a)['quote']!=ev['quote']:raise ValueError('Read candidate source differs')
                anchors.append(a)
            payload=dict(c['detail'],fact_id=fid,issuer_id=c['bank'],initiative_id=None,anchor_ids=anchors,initiative=c['name'],feature=c['feature'],scope=c['scope'],scope_support=c['scope_support'],request_id=rid)
            p.store._put(db,'raw_fact',dict(id=fid,issuer=c['bank'],payload=canonical(payload),raw_identity_id=None))
            p.store._put(db,'batch_fact',dict(batch_id=aid,fact_id=fid))
            for a in anchors:p.store._put(db,'fact_anchor',dict(fact_id=fid,anchor_id=a))
            p.store._put(db,'candidate_input',dict(fact_id=fid,origin='COMMON_READER',input_status='PROPOSED',provenance=canonical(dict(artifact=aid,request_id=rid,response_origin=origin))))
            p.store._put(db,'candidate_observation',dict(id=digest([aid,fid]),fact_id=fid,payload=canonical(c)))
        db.execute('UPDATE semantic_proposal SET status=?,error=? WHERE request_id=?',('READ_WITH_ISSUES' if issues else 'READ_APPLIED','Reading issues require source review' if issues else None,rid))
    return decisions._get(db,rid)

def review_extra_read_slots(db,root,rid,*,reviewer):
    """Acknowledge out-of-range slots without changing the provider receipt."""
    if not reviewer.strip():raise ValueError('Explicit original-source reviewer required')
    decisions._idle(db)
    with p.store.transaction(db):
        row=decisions._get(db,rid)
        q,response,origin=decisions._response(row)
        if q['stage']!='NEW_DOCUMENT_READ' or origin!='PROVIDER' or row['status']!='READ_WITH_ISSUES':
            raise ValueError('A completed provider READ with issues is required')
        h=q['binding']['document']
        _original(root,db,h)
        verify_packet(db,q)
        n=len(q['binding']['blocks'])
        slots=[entry.get('slot') for entry in response['blocks']]
        if any(type(slot) is not int or slot<1 for slot in slots):
            raise ValueError('Only explicit positive out-of-range slots qualify')
        extra=[slot for slot in slots if slot>n]
        if not extra or sorted(slot for slot in slots if slot<=n)!=list(range(1,n+1)):
            raise ValueError('Every in-range slot must have exactly one decision')
        _,dispositions=reader.evaluate_read(_source(db,h),q,response)
        saved={x[0]:json.loads(x[1]) for x in db.execute(
            'SELECT block_id,payload FROM product_read_disposition WHERE request_id=?',(rid,))}
        if saved!={d['block_id']:d for d in dispositions} or any(
            d['status'] not in ('KEEP','EXCLUDE') or d['errors'] for d in dispositions
        ):
            raise ValueError('In-range evidence still requires adjudication')
        p.store._put(db,'semantic_review',dict(request_id=rid,stage='READ_EXTRA_SLOT_REVIEW',
            target=h,request=canonical(q),response=canonical(dict(excluded_slots=extra,receipt_sha=digest(row['receipt']))),
            reviewer=reviewer))
        db.execute("UPDATE semantic_proposal SET status='READ_APPLIED',error=NULL WHERE request_id=?",(rid,))
        return extra


def review_partial_read_holds(db,root,rid,*,reviewer,reasons):
    """Preserve explicitly reviewed partial slots without promoting their invalid claims."""
    if not reviewer.strip():raise ValueError('Explicit original-source reviewer required')
    decisions._idle(db)
    with p.store.transaction(db):
        row=decisions._get(db,rid)
        q,response,origin=decisions._response(row)
        if q['stage']!='NEW_DOCUMENT_READ' or origin!='PROVIDER' or row['status']!='READ_WITH_ISSUES':
            raise ValueError('A completed provider READ with issues is required')
        h=q['binding']['document']
        _original(root,db,h)
        verify_packet(db,q)
        n=len(q['binding']['blocks'])
        if sorted(x['slot'] for x in response['blocks'])!=list(range(1,n+1)):
            raise ValueError('Every frozen slot must have exactly one decision')
        _,found=reader.evaluate_read(_source(db,h),q,response)
        saved={x[0]:json.loads(x[1]) for x in db.execute(
            'SELECT block_id,payload FROM product_read_disposition WHERE request_id=?',(rid,))}
        partial={d['block_id']:d['errors'] for d in found if d['status']=='PARTIAL'}
        if saved!={d['block_id']:d for d in found} or not partial or set(reasons)!=set(partial) or any(
            d['status'] not in ('KEEP','EXCLUDE','PARTIAL') for d in found
        ) or any(not isinstance(reason,str) or not reason.strip() for reason in reasons.values()):
            raise ValueError('Every partial slot requires a source-review hold reason')
        p.store._put(db,'semantic_review',dict(request_id=rid,stage='READ_PARTIAL_SOURCE_HOLD',
            target=h,request=canonical(q),response=canonical(dict(held_errors=partial,reasons=reasons,
            receipt_sha=digest(row['receipt']))),reviewer=reviewer))
        db.execute("UPDATE semantic_proposal SET status='READ_APPLIED',error=NULL WHERE request_id=?",(rid,))
        return partial


def status(db,h,*,include_page_diagnostics=False):
    qs=_plan(db,h);source=_source(db,h)
    reads=dict(db.execute('SELECT a.status,COUNT(*) FROM semantic_proposal a JOIN product_read_packet b ON b.request_id=a.request_id WHERE b.document_id=? GROUP BY a.status',(h,)))
    dispositions={}
    for row in db.execute('SELECT payload FROM product_read_disposition WHERE document_id=?',(h,)):
        k=json.loads(row[0])['status'];dispositions[k]=dispositions.get(k,0)+1
    n=sum(dispositions.values());complete=sum(reads.get(k,0) for k in READ_OK)==len(qs) and n==len(source['blocks'])
    decision_status=dict(db.execute('''SELECT j.status,COUNT(DISTINCT j.request_id)
        FROM semantic_proposal j
        JOIN semantic_proposal_fact f ON f.request_id=j.request_id
        JOIN fact_anchor a ON a.fact_id=f.fact_id
        JOIN anchor x ON x.id=a.anchor_id
        WHERE x.document_id=? GROUP BY j.status''',(h,)))
    result=dict(document_sha=h,planned_read_calls=len(qs),read_status=reads,source_units=len(source['blocks']),disposed_units=n,dispositions=dispositions,reading_complete=complete,reading_has_issues=bool(reads.get('READ_WITH_ISSUES') or source['visual_review_pages'] or source['layout_fallback_pages']),visual_review_pages=source['visual_review_pages'],layout_fallback_pages=source['layout_fallback_pages'],decision_status=decision_status)
    if include_page_diagnostics:
        result['pages_requiring_visual_check']=[page['page'] for page in source.get('pages',())
                                                if page['status'] in ('IMAGE_WITHOUT_TEXT','NO_TEXT_UNCERTAIN')]
        result['reviewed_partial_slots']=sum(len(json.loads(row[0])['held_errors']) for row in db.execute(
            "SELECT response FROM semantic_review WHERE target=? AND stage='READ_PARTIAL_SOURCE_HOLD'",(h,)))
    return result

def advance(db,root,h,run_id,cap,*,send=None,stop_at=None,expected_request_id=None,expected_wire_sha=None):
    """Explicit cumulative authorization per tranche. Resume same ID without
    topping up; new ID is a separate explicit authorization. Never resend.
    """
    _original(root,db,h);job=_job(db,h);qs=_plan(db,h)
    if stop_at is not None and (type(stop_at) is not int or type(cap) is not int or not 1<=stop_at<=cap):raise ValueError('Invalid diagnostic cumulative stop limit')
    if send is None and not os.getenv('OPENAI_API_KEY'):raise ValueError('Local API key unavailable; no requests sent')
    quality_pilot=db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(h,)).fetchone() is not None
    reviewed_resume=False
    if quality_pilot:
        prior=db.execute('SELECT run_id FROM product_document_run WHERE document_id=?',(h,)).fetchall()
        if prior and {x[0] for x in prior}!={run_id}:
            resumed=decisions.reviewed_resume_run(db,h)
            used=db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(run_id,)).fetchone()[0]
            grant=db.execute('SELECT * FROM product_continuation_grant WHERE run_id=? AND prior_cap<=? AND prior_cap+extra_calls>?',(run_id,used,used)).fetchone()
            if resumed!=run_id or not grant or grant['document_id']!=h or expected_request_id is None or stop_at!=used+1:
                raise ValueError('Quality pilot bound to original or explicitly reviewed continuation; no new authorization')
            reviewed_resume=True
    revision=db.execute('SELECT * FROM product_identity_revision WHERE document_id=?',(h,)).fetchone()
    if revision:
        if revision['run_id']!=run_id:raise ValueError('Diagnostic bound to original run; no new authorization')
        stop_at=min(stop_at,revision['stop_at']) if stop_at is not None else revision['stop_at']
    with p.store.transaction(db):
        # start_run requires idle, so register authorization in this same transaction.
        if not isinstance(run_id,str) or not run_id.strip() or type(cap) is not int or cap<1:raise ValueError('Explicit run ID and positive authorized cap required')
        prior_run=db.execute('SELECT * FROM semantic_run WHERE id=?',(run_id,)).fetchone()
        if prior_run:
            if prior_run['model']!=job['model'] or decisions.effective_cap(db,run_id)!=cap:raise ValueError('Requested cap/model differs from durable authorization; no implicit top-up')
        else:p.store._put(db,'semantic_run',dict(id=run_id,model=job['model'],cap=cap))
        p.store._put(db,'product_document_run',dict(run_id=run_id,document_id=h))
    def remaining():return cap-db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE run_id=?',(run_id,)).fetchone()[0]
    def blocked():
        if remaining()<=0:return 'PAUSED_BUDGET'
        if stop_at is not None and cap-remaining()>=stop_at:return 'PAUSED_PILOT_LIMIT'
        return None
    def submit(q):
        if expected_request_id is not None and q['request_id']!=expected_request_id:
            raise ValueError('The confirmed request changed; no dispatch')
        if expected_wire_sha is not None and digest(decisions.wire_for(q,job['model']))!=expected_wire_sha:
            raise ValueError('The confirmed wire changed; no dispatch')
        return decisions.submit(db,run_id,q,send=send)
    atomization_unplanned=[]
    def finish(state):
        out=dict(status=state,run_id=run_id,attempts_used=cap-remaining(),remaining_authorization=remaining(),**status(db,h))
        if revision:out['identity_revision']=dict(revision)
        if quality_pilot:
            out['quality_pilot']=True
            out['quality_status']=dict(db.execute('SELECT j.status,COUNT(*) FROM product_quality_link l JOIN semantic_proposal j ON j.request_id=l.request_id WHERE l.document_id=? GROUP BY j.status',(h,)))
        if quality_pilot or db.execute('SELECT 1 FROM product_group_mode WHERE document_id=?',(h,)).fetchone():
            out['group_mode']=True
            out['atomization_unplanned']=atomization_unplanned
            out['supplement_status']=dict(db.execute("SELECT COALESCE(j.status,'PLANNED'),COUNT(*) FROM product_supplement_packet p LEFT JOIN semantic_proposal j ON j.request_id=p.request_id WHERE p.document_id=? GROUP BY COALESCE(j.status,'PLANNED')",(h,)))
        return out
    if db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone():return finish('UNRESOLVED_DISPATCH')
    # A continuation grant freezes its exact group; never route an unbudgeted
    # supplement or unrelated proposal into the extra two slots.
    if cap>p.store._row(db,'semantic_run',run_id)['cap'] and not blocked():
        used=cap-remaining()
        supplemental=decisions.supplement_at(db,run_id,used)
        if supplemental:
            packet=db.execute('SELECT request FROM product_supplement_packet WHERE request_id=? AND document_id=?',
                              (supplemental['request_id'],h)).fetchone()
            if packet is None:raise ValueError('Frozen supplement is missing')
            result=submit(json.loads(packet[0]))
            return finish('SUPPLEMENT_SAVED_NOT_APPROVED' if result['status']=='SUPPLEMENT_APPLIED'
                          else 'SUPPLEMENT_REVIEW_REQUIRED')
        grant=db.execute('SELECT * FROM product_continuation_grant WHERE run_id=? AND prior_cap<=? AND prior_cap+extra_calls>?',(run_id,used,used)).fetchone()
        if grant:
            if used==grant['prior_cap']:
                q=json.loads(grant['group_payload']);fresh=decisions.fresh_request(db,q)
                # Canonical grant JSON sorts nested schema fields. For newly
                # reviewed multi-run continuations, use the freshly rebuilt
                # equal request so preflight and provider wire order match.
                # Do not change the historical single-run wire contract.
                if reviewed_resume:q=fresh
            else:
                parent=decisions._get(db,grant['group_request'])
                if parent['status']=='RECEIVED':parent=decisions.check_proposal(db,parent['request_id'])
                if parent['status']!='PENDING_REVIEW':return finish('DECISION_REVIEW_REQUIRED')
                from semantic_product_quality import prepare
                q=prepare(db,parent['request_id'])
            submit(q)
            return finish('DECISION_REVIEW_REQUIRED' if q['stage']=='EVENT_GROUP' else 'QUALITY_REVIEW_REQUIRED')

    for q in qs:
        row=db.execute('SELECT status FROM semantic_proposal WHERE request_id=?',(q['request_id'],)).fetchone()
        if row and row[0] in READ_OK:continue
        if row and row[0]=='RECEIVED':r=decisions.check_proposal(db,q['request_id'])
        elif row:return finish('READ_REVIEW_REQUIRED')
        elif blocked():return finish(blocked())
        else:r=submit(q)
        if r['status'] not in READ_OK:return finish('READ_REVIEW_REQUIRED')
    # Only after all packets have a durable disposition. Partial/uncertain
    # reading is visible; valid candidates may still be proposed, never approved.
    for row in db.execute('''SELECT DISTINCT j.request_id FROM semantic_proposal j JOIN semantic_proposal_fact f ON f.request_id=j.request_id JOIN fact_anchor a ON a.fact_id=f.fact_id JOIN anchor x ON x.id=a.anchor_id WHERE x.document_id=? AND j.status='RECEIVED' ''',(h,)).fetchall():
        decisions.check_proposal(db,row[0])
    current=status(db,h)['decision_status']
    group_mode=quality_pilot or db.execute('SELECT 1 FROM product_group_mode WHERE document_id=?',(h,)).fetchone() is not None
    if quality_pilot and current.get('PENDING_REVIEW'):
        from semantic_product_quality import prepare
        pending=db.execute("SELECT DISTINCT j.request_id FROM semantic_proposal j JOIN semantic_proposal_fact f ON f.request_id=j.request_id JOIN fact_anchor a ON a.fact_id=f.fact_id JOIN anchor x ON x.id=a.anchor_id WHERE x.document_id=? AND j.status='PENDING_REVIEW'",(h,)).fetchall()
        if len(pending)!=1:return finish('DECISION_REVIEW_REQUIRED')
        parent=pending[0][0]
        old=db.execute('SELECT j.* FROM product_quality_link l JOIN semantic_proposal j ON j.request_id=l.request_id WHERE l.parent_id=?',(parent,)).fetchone()
        if old:
            if old['status']=='RECEIVED':decisions.check_proposal(db,old['request_id'])
            return finish('QUALITY_REVIEW_REQUIRED')
        if blocked():return finish(blocked())
        submit(prepare(db,parent))
        return finish('QUALITY_REVIEW_REQUIRED')
    # Supplemental reads share the same allowance and run binding, without
    # changing the original plan or its coverage. One bounded request per
    # invocation while the new group path is under real-model validation.
    if any(k not in ('APPLIED','PENDING_REVIEW','SUPERSEDED_TRUNCATED','SUPERSEDED_VALIDATION','SUPERSEDED_GROUP') for k in current):return finish('DECISION_REVIEW_REQUIRED')
    if group_mode:
        if current.get('PENDING_REVIEW'):return finish('DECISION_REVIEW_REQUIRED')
        from semantic_product_supplement import verify_packet,queue_reviewed_parents
        atomization_unplanned.extend(queue_reviewed_parents(db,h))
        for packet in db.execute('SELECT request FROM product_supplement_packet WHERE document_id=? ORDER BY rowid',(h,)).fetchall():
            q=json.loads(packet[0]);verify_packet(db,q)
            old=db.execute('SELECT status FROM semantic_proposal WHERE request_id=?',(q['request_id'],)).fetchone()
            if old and old[0]=='SUPPLEMENT_APPLIED':continue
            if old and old[0]=='RECEIVED':r=decisions.check_proposal(db,q['request_id'])
            elif old:return finish('SUPPLEMENT_REVIEW_REQUIRED')
            elif blocked():return finish(blocked())
            else:r=submit(q)
            return finish('SUPPLEMENT_SAVED_NOT_APPROVED' if r['status']=='SUPPLEMENT_APPLIED' else 'SUPPLEMENT_REVIEW_REQUIRED')

    groups=decisions.plan_document(db,h)
    if groups:
        # Pending proposals use the current registry. Do not pay for another
        # potentially conflicting batch before the prior one has been resolved.
        if current.get('PENDING_REVIEW'):return finish('DECISION_REVIEW_REQUIRED')
        if blocked():return finish(blocked())
        prepare=p.prepare_group_batch if decisions.catalog_group(db,h) else p.prepare_batch
        q=prepare(db,groups[0])
        if group_mode:
            from semantic_group_plan import journal_request,V1,V2,V4
            q=journal_request(q,V2 if revision else V4 if quality_pilot else V1)
        r=submit(q)
        if r['status']!='PENDING_REVIEW' or len(groups)>1:return finish('DECISION_REVIEW_REQUIRED')
    return finish('PROPOSALS_SAVED_NOT_APPROVED')

def export(db,root,h,target):
    """Return exact original, frozen plan, dispositions and all document receipts.
    No secrets or full database; immutable output name chosen by caller."""
    original=_original(root,db,h);source=_source(db,h);qs=_plan(db,h)
    rows=[dict(r) for r in db.execute('''SELECT j.* FROM semantic_proposal j WHERE j.request_id IN (SELECT request_id FROM product_read_packet WHERE document_id=? UNION SELECT request_id FROM product_supplement_packet WHERE document_id=? UNION SELECT f.request_id FROM semantic_proposal_fact f JOIN fact_anchor a ON a.fact_id=f.fact_id JOIN anchor x ON x.id=a.anchor_id WHERE x.document_id=?) ORDER BY rowid''',(h,h,h))]
    quality_rows=[dict(r) for r in db.execute('SELECT j.* FROM product_quality_link l JOIN semantic_proposal j ON j.request_id=l.request_id WHERE l.document_id=? ORDER BY j.rowid',(h,))]
    # Keep chronological journal order even if a reviewed batch later advances.
    rows=sorted(rows+quality_rows,key=lambda x:db.execute('SELECT rowid FROM semantic_proposal WHERE request_id=?',(x['request_id'],)).fetchone()[0])
    cards=[json.loads(r[0]) for r in db.execute('''SELECT DISTINCT o.payload FROM candidate_observation o JOIN fact_anchor a ON a.fact_id=o.fact_id JOIN anchor x ON x.id=a.anchor_id WHERE x.document_id=?''',(h,))]
    dispositions=[json.loads(r[0]) for r in db.execute('SELECT payload FROM product_read_disposition WHERE document_id=? ORDER BY block_id',(h,))]
    runs=[dict(r) for r in db.execute('SELECT s.* FROM semantic_run s JOIN product_document_run d ON d.run_id=s.id WHERE d.document_id=?',(h,))]
    supplements=[dict(r) for r in db.execute('SELECT p.*,r.payload AS result FROM product_supplement_packet p LEFT JOIN product_supplement_result r ON r.request_id=p.request_id WHERE p.document_id=?',(h,))]
    derivatives=[dict(r) for r in db.execute('SELECT * FROM product_group_derivative WHERE request_id IN ('+','.join('?' for _ in rows)+')',tuple(r['request_id'] for r in rows))] if rows else []
    reviews=[dict(v) for d in derivatives for v in db.execute('SELECT * FROM semantic_review WHERE request_id=?',(d['batch_id'],))]
    with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as z:
        z.write(original,original.name)
        extra=[dict(g) for g in decisions.supplement_grants(db,document_id=h)]
        if extra:z.writestr('supplement_grants.json',json.dumps(extra,ensure_ascii=False,indent=2))
        source_reviews=[dict(x) for x in db.execute("""SELECT * FROM semantic_review WHERE target=?
            AND stage IN ('READ_EXTRA_SLOT_REVIEW','READ_PARTIAL_SOURCE_HOLD','SUPPLEMENT_OVERLAP_HOLD') ORDER BY request_id""",(h,))]
        if source_reviews:z.writestr('read_source_reviews.json',json.dumps(source_reviews,ensure_ascii=False,indent=2))
        from semantic_group_span_review import audit_for
        span_reviews=[a for d in derivatives if (a:=audit_for(db,d['request_id'])) is not None]
        if span_reviews:z.writestr('group_span_reviews.json',json.dumps(span_reviews,ensure_ascii=False,indent=2))
        # Aggregate only, not a full database export or a formal research sample.
        z.writestr('product_metrics.json',json.dumps(dict(scope='AI',population='ACCEPTED_PRODUCT_REGISTRY',all=p.product_metrics(db),by_bank={b:p.product_metrics(db,b) for b in ('Bank_of_America','Citi','US_Bancorp','Wells_Fargo')}),ensure_ascii=False,indent=2))
        for name,value in [('source_index',source),('read_plan',qs),('status',status(db,h)),('journal',rows),('cards',cards),('dispositions',dispositions),('authorizations',runs),('continuation_grants',[dict(x) for x in db.execute('SELECT * FROM product_continuation_grant WHERE document_id=? ORDER BY prior_cap',(h,))]),('supplements',supplements),('group_derivatives',derivatives),('group_reference_audits',[dict(x) for d in derivatives for x in db.execute('SELECT * FROM product_group_reference_audit WHERE request_id=?',(d['request_id'],))]),('group_reviews',reviews),('identity_revision',[dict(x) for x in db.execute('SELECT * FROM product_identity_revision WHERE document_id=?',(h,))]),('quality_links',[dict(x) for x in db.execute('SELECT * FROM product_quality_link WHERE document_id=?',(h,))]),('quality_binding_audits',[dict(x) for x in db.execute('SELECT a.* FROM product_quality_binding_audit a JOIN product_quality_link l ON l.request_id=a.request_id WHERE l.document_id=?',(h,))]),('quality_pilot',bool(quality_rows or db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(h,)).fetchone()))]:z.writestr(name+'.json',json.dumps(value,ensure_ascii=False,indent=2))
    return str(target)

def prepare_workspace(db,root):
    """Shared CLI/UI guard, under the canonical worker lock. No dispatch."""
    root=Path(root).resolve()
    if not db.execute('SELECT 1 FROM reviewed_migration').fetchone():raise ValueError('Migrate reviewed baseline before reading')
    # Old incomplete dispatches cannot silently be abandoned by switching engines.
    # Import completed legacy workspace evidence before checking for unresolved runs.
    if not p.documents.database(root).is_file():raise ValueError('Verified historical workspace missing')
    p.sync_workspace(db,root)
    known={r[0] for r in db.execute('SELECT id FROM document')}
    for folder in (root/p.documents.AREA/'runs').glob('*'):
        if folder.is_dir() and folder.name not in known:raise ValueError('Unresolved legacy run; preserve/reconcile receipts before switching')
    import sqlite3
    with closing(sqlite3.connect(p.documents.database(root).resolve().as_uri()+'?mode=ro',uri=True)) as legacy:
        pending={r[0] for r in legacy.execute('SELECT document_sha FROM pending_review')}
    for folder in (root/p.documents.AREA/'pending').glob('*'):
        if folder.is_dir() and folder.name not in pending:raise ValueError('Unresolved legacy comparison; preserve/reconcile receipts before switching')


def main():
    from dotenv import load_dotenv
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a.add_argument('--file',type=Path);a.add_argument('--bank');a.add_argument('--model');a.add_argument('--published');a.add_argument('--url');a.add_argument('--document-sha');a.add_argument('--run-id');a.add_argument('--max-calls',type=int);a.add_argument('--export',type=Path);a.add_argument('--replan-truncated',metavar='REQUEST_ID');a.add_argument('--replan-invalid-schema',metavar='REQUEST_ID');a.add_argument('--replan-event-group',metavar='REQUEST_ID');a.add_argument('--supplement-block',action='append');a.add_argument('--supplement-parent');a.add_argument('--stop-at',type=int);a.add_argument('--replan-identity',nargs=2,metavar=('GROUP_REQUEST','COVERAGE_PREDECESSOR'));a.add_argument('--recover-packet-aliases',metavar='REQUEST_ID');a.add_argument('--quality-pilot',action='store_true',help='Freeze new document into bounded identity/group and independent quality trial');args=a.parse_args();root=args.root.resolve()
    if args.quality_pilot and (not args.file or args.run_id):a.error('Quality pilot must be registered without dispatch first')
    if bool(args.file)==bool(args.document_sha):a.error('Choose --file or --document-sha')
    if sum(bool(x) for x in (args.replan_truncated,args.replan_invalid_schema,args.replan_event_group,args.replan_identity,args.recover_packet_aliases))>1:a.error('Choose one replan action')
    if (args.replan_event_group or args.replan_identity or args.recover_packet_aliases or args.supplement_block) and (args.run_id or args.file):a.error('Prepare requires document SHA, no execution in same command')
    if args.supplement_parent and not args.supplement_block:a.error('Parent requires source blocks')
    if (args.replan_truncated or args.replan_invalid_schema) and (args.run_id or args.file):a.error('Replan requires --document-sha only; no execution in the same command')
    if args.stop_at is not None and not args.run_id:a.error('--stop-at requires execution')
    if bool(args.run_id)!=(args.max_calls is not None):a.error('Execution requires --run-id and --max-calls; otherwise only plan/status')
    if not (root/p.AREA).is_file():a.error('Build and migrate the canonical product store first')
    load_dotenv(root/'.env')
    with worker_lock(root/p.AREA),closing(p.open_product(root/p.AREA)) as db:
        prepare_workspace(db,root)
        if args.file:
            if not args.bank or not args.model:a.error('--file requires --bank and --model')
            h=register(db,root,args.file,args.bank,args.model,args.published,args.url,quality_pilot=args.quality_pilot)
        else:h=args.document_sha
        if args.replan_truncated:
            row=decisions.release_truncated(db,args.replan_truncated,h)
            print(json.dumps(dict(replanned_request=row['request_id'],status=row['status'],next_batch_sizes=[len(g) for g in decisions.plan_document(db,h)],paid_calls=0),indent=2))
        if args.replan_invalid_schema:
            row=decisions.release_invalid_schema(db,args.replan_invalid_schema,h)
            print(json.dumps(dict(replanned_request=row['request_id'],status=row['status'],next_batch_sizes=[len(g) for g in decisions.plan_document(db,h)],paid_calls=0),indent=2))
        if args.replan_event_group:
            row=decisions.release_group_revision(db,args.replan_event_group,h)
            print(json.dumps(dict(status=row['status'],paid_calls=0)))
        if args.replan_identity:
            print(json.dumps(dict(decisions.release_identity_revision(db,args.replan_identity[0],h,args.replan_identity[1]),paid_calls=0)))
        if args.recover_packet_aliases:
            row=decisions.recover_packet_aliases(db,args.recover_packet_aliases,h)
            print(json.dumps(dict(request_id=row['request_id'],status=row['status'],paid_calls=0)))
        if args.supplement_block:
            if not (db.execute('SELECT 1 FROM product_group_mode WHERE document_id=?',(h,)).fetchone() or db.execute('SELECT 1 FROM product_quality_pilot WHERE document_id=?',(h,)).fetchone()):raise ValueError('Enable reviewed group revision or quality pilot first')
            from semantic_product_supplement import prepare
            q=prepare(db,h,args.supplement_block,args.supplement_parent)
            print(json.dumps(dict(supplement_request=q['request_id'],paid_calls=0)))
        result=advance(db,root,h,args.run_id,args.max_calls,stop_at=args.stop_at) if args.run_id else status(db,h)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if args.export:print(export(db,root,h,args.export))

if __name__=='__main__':main()
