"""Targeted supplemental reading using the common read evaluator and journal.
Joined text exists only in a frozen request; all persisted claim anchors refer
back to original blocks, never to a fabricated page or rewritten source.
"""
import json
import re
import semantic_product_store as p
import semantic_incremental as reader
from semantic_resolution import canonical,digest

POLICY='''Supplemental source reading: read the selected contiguous original passages as one window. The separator newline joins original blocks in order; do not invent missing text. Extract only independently useful source-supported atomic facts, not each phrase or synonym. Preserve original qualifiers, distinguish estimates and intended effects from measured results, and keep timing unknown unless explicit. Separate distinct metrics/populations if actually supported. This task does not decide whether claims duplicate existing product records. Return the usual reading for the single slot with exact claim and scope excerpts from the supplied joined text.'''


def _build(db,h,ids,parent=None):
    from semantic_product_reader import _source
    source=_source(db,h); skip=set(source.get('print_metadata',[]))
    blocks=[b for b in source['blocks'] if b['id'] not in skip]
    order={b['id']:i for i,b in enumerate(blocks)}
    if not 1<=len(ids)<=4 or len(set(ids))!=len(ids) or any(x not in order for x in ids):raise ValueError('Select 1–4 original non-furniture blocks')
    positions=[order[x] for x in ids]
    if positions!=list(range(positions[0],positions[0]+len(ids))):raise ValueError('Supplement blocks must be contiguous in source order')
    selected=[blocks[i] for i in positions]
    if parent:
        actual={x[0] for x in db.execute('SELECT a.block_id FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id WHERE f.fact_id=? AND a.document_id=?',(parent,h))}
        if not actual or not actual<=set(ids):raise ValueError('Parent anchors not covered by selected source')
        # Only a reviewed group atomization hold is eligible. Never auto-replace a parent.
        linked=db.execute('''SELECT v.response,j.request FROM product_group_derivative d JOIN semantic_proposal j ON j.request_id=d.request_id JOIN semantic_review v ON v.request_id=d.batch_id JOIN semantic_proposal_fact f ON f.request_id=j.request_id WHERE f.fact_id=? AND j.status='APPLIED' ''',(parent,)).fetchall()
        if not any(any(x['fact_id']==parent and x['action']=='DEFER' and x['reason'].startswith('NEEDS_ATOMIZATION:') for x in json.loads(r[0])['decisions']) for r in linked):raise ValueError('Parent has no reviewed atomization hold')
    parts=[];texts=[];offset=0
    for b in selected:
        stored=db.execute('SELECT text,locator FROM source_block WHERE document_id=? AND block_id=?',(h,b['id'])).fetchone()
        if not stored or tuple(stored)!=(b['text'],b['locator']):raise ValueError('Frozen original block differs')
        parts.append(dict(block_id=b['id'],start=offset,end=offset+len(b['text']),locator=b['locator'],page=b.get('page')))
        texts.append(b['text']);offset+=len(b['text'])+1
    text='\n'.join(texts)
    if len(text)>12000:raise ValueError('Supplement window too large')
    vid='supplement_'+digest([h,ids]); locator=' | '.join(x['locator'] for x in parts)
    adjacent=[dict(locator=b['locator'],text=b['text'][:650]) for b in blocks[max(0,positions[0]-1):positions[0]]+blocks[positions[-1]+1:positions[-1]+2]]
    q=dict(version='product-supplement1',stage='SUPPLEMENT_READ',issuer=source['bank'],instructions=reader.PRODUCT_READ_PROMPT+'\n'+POLICY,
           payload=dict(document=dict(source=source['source'],publication=reader.public_date(source['publication'])),blocks=[dict(slot=1,locator=locator,text=text,nearby_context=adjacent)]),
           binding=dict(document=h,blocks=[vid],original_blocks=ids,parts=parts,parent_fact=parent),max_output_tokens=10000)
    return dict(q,request_id=digest(q))


def prepare(db,h,ids,parent=None):
    if db.in_transaction:raise ValueError('Prepare requires committed boundary')
    q=_build(db,h,list(ids),parent)
    with p.store.transaction(db):
        if parent and db.execute('SELECT 1 FROM product_supplement_packet WHERE parent_fact=? AND request_id<>?',(parent,q['request_id'])).fetchone():raise ValueError('Parent already has a supplement; inspect before another request')
        # A second request for the exact same window is not a new reading entitlement.
        for row in db.execute('SELECT request_id,request FROM product_supplement_packet WHERE document_id=?',(h,)):
            old=json.loads(row['request'])
            if old['binding']['original_blocks']==q['binding']['original_blocks'] and row['request_id']!=q['request_id']:raise ValueError('Window already planned; inspect existing supplement')
        p.store._put(db,'product_supplement_packet',dict(request_id=q['request_id'],document_id=h,parent_fact=parent,request=canonical(q)))
    return q


def _coverage_build(db,h,predecessor):
    """One bounded diagnostic review of literal gaps in an existing saved read.
    Sentence boundaries are presentation units, NOT a relevance classifier.
    Surrounding complete text is context; only exact selected spans can be claims.
    """
    import semantic_product_decisions as decisions
    row=decisions._get(db,predecessor);old,response,origin=decisions._response(row)
    if (old['version']!='product-supplement1' or old['binding']['document']!=h
        or row['status']!='SUPPLEMENT_APPLIED' or origin!='PROVIDER'):
        raise ValueError('Coverage review requires completed original provider supplement')
    verify_packet(db,old)
    result=db.execute('SELECT payload FROM product_supplement_result WHERE request_id=?',(predecessor,)).fetchone()
    if not result:raise ValueError('Supplement result missing')
    children=json.loads(result[0])['children'];cards=[]
    for fid in children:
        rows=db.execute('SELECT payload FROM candidate_observation WHERE fact_id=?',(fid,)).fetchall()
        if len(rows)!=1:raise ValueError('Coverage candidate source not unique')
        cards.append(json.loads(rows[0][0]))
    audit=audit_source_coverage(old,cards)
    text=old['payload']['blocks'][0]['text'];slots=[];parts=[];ids=[];segments=[]
    for gap in audit['uncovered']:
        # Split at visible sentence punctuation; retain abbreviations/fragment
        # context in full. Do not filter based on topic, metric or vocabulary.
        cuts=[gap['start']]+[gap['start']+m.end() for m in re.finditer(r'[.!?](?:[”\"’])?\s+',gap['text'])]+[gap['end']]
        for a,b in zip(cuts,cuts[1:]):
            while a<b and text[a].isspace():a+=1
            while a<b and text[b-1].isspace():b-=1
            if a>=b:continue
            local=[]
            for part in old['binding']['parts']:
                lo=max(a,part['start']);hi=min(b,part['end'])
                if lo<hi:local.append(dict(part,start=lo-a,end=hi-a,source_start=lo-part['start']))
            if not local:raise ValueError('Gap lacks source mapping')
            bid='coverage_'+digest([predecessor,a,b]);ids.append(bid)
            slots.append(dict(slot=len(slots)+1,locator=' | '.join(x['locator'] for x in local),text=text[a:b],nearby_context=[dict(locator='Full original reading window (context only)',text=text)]))
            parts.append(local);segments.append(dict(block_id=bid,start=a,end=b))
    if not 1<=len(slots)<=8 or sum(len(x['text']) for x in slots)>12000:raise ValueError('Coverage requires bounded nonempty review; inspect manually')
    q=dict(version='product-supplement-coverage2',stage='SUPPLEMENT_READ',issuer=old['issuer'],
           instructions=reader.PRODUCT_READ_PROMPT+'\nReview every numbered passage independently. Give each slot its own explicit disposition and exact basis. The full original window is context only; quote claims and scope snippets from the selected passage. Distinct useful facts remain distinct. Exclude irrelevant text or mark uncertainty; estimates are not measured results.',
           payload=dict(document=old['payload']['document'],blocks=slots),
           binding=dict(document=h,blocks=ids,original_blocks=old['binding']['original_blocks'],parent_fact=None,coverage_predecessor=predecessor,segments=segments,slot_parts=parts,audit_digest=digest(audit)),max_output_tokens=10000)
    if len(canonical(q['payload']))+len(q['instructions'])+len(canonical(reader.s.strict_format(reader.READ)))>reader.s.MAX_CHARS:raise ValueError('Coverage review exceeds source capacity; inspect manually')
    return dict(q,request_id=digest(q))


def prepare_coverage(db,h,predecessor):
    q=_coverage_build(db,h,predecessor)
    # No recursive automatic rereading: one explicit coverage revision per receipt.
    for row in db.execute('SELECT request FROM product_supplement_packet WHERE document_id=?',(h,)):
        old=json.loads(row[0]);b=old['binding']
        if b.get('coverage_predecessor')==predecessor and old!=q:raise ValueError('Coverage already planned differently')
    p.store._put(db,'product_supplement_packet',dict(request_id=q['request_id'],document_id=h,parent_fact=None,request=canonical(q)))
    return q


def verify_packet(db,q):
    b=q['binding'];row=db.execute('SELECT request FROM product_supplement_packet WHERE request_id=? AND document_id=?',(q['request_id'],b['document'])).fetchone()
    expected=_coverage_build(db,b['document'],b['coverage_predecessor']) if q['version']=='product-supplement-coverage2' else _build(db,b['document'],b['original_blocks'],b['parent_fact'])
    if not row or json.loads(row[0])!=q or expected!=q:raise ValueError('Unregistered or modified supplemental request')
    return q


def wire_for(q,model):
    from semantic_intake_pilot import wire_for as read_wire
    return read_wire(dict(q,stage=reader.READ),model)


def apply_read(db,q,response):
    from semantic_product_reader import _source
    import semantic_product_decisions as decisions
    h=q['binding']['document'];rid=q['request_id'];source=_source(db,h);verify_packet(db,q)
    saved_q,saved_response,origin=decisions._response(decisions._get(db,rid))
    if (saved_q,saved_response)!=(q,response):raise ValueError('Supplement differs from saved receipt')
    virtual=dict(source,blocks=[dict(id=x) for x in q['binding']['blocks']])
    cards,dispositions=reader.evaluate_read(virtual,q,response)
    slots=response.get('blocks') if isinstance(response,dict) else None
    if not isinstance(slots,list) or any(not isinstance(x,dict) or type(x.get('slot')) is not int for x in slots) or sorted(x['slot'] for x in slots)!=list(range(1,len(q['binding']['blocks'])+1)):raise ValueError('Unexpected supplemental slots')
    # Atomization must not recreate the overlapping SPLIT failure. Preserve raw
    # output and quarantine all conflicting claims, rather than guessing a winner.
    conflicts=set()
    for ix,a in enumerate(cards):
        for b in cards[ix+1:]:
            if any(x['block_id']==y['block_id'] and x['start']<y['end'] and y['start']<x['end'] for x in a['evidence'] for y in b['evidence']):conflicts.update((a['id'],b['id']))
    if conflicts:
        for row in dispositions:
            row['status']='PARTIAL';row['errors'].append('Overlapping supplemental claims require source review');row['claim_ids']=[x for x in row['claim_ids'] if x not in conflicts]
        cards=[c for c in cards if c['id'] not in conflicts]
    # All anchors are exact fragments of the original source blocks, including
    # both sides of a cross-page quote. Never store the joined block as a source.
    aid=digest(['product_read',h,digest(source)]);children=[]
    with p.store.transaction(db):
        row=decisions._get(db,rid)
        if row['status'] in ('SUPPLEMENT_APPLIED','SUPPLEMENT_WITH_ISSUES'):return row
        if row['status'] not in ('RECEIVED','VALIDATION_FAILED'):raise ValueError('Supplement receipt not eligible')
        for c in cards:
            anchors=[]; original_evidence=[]
            for ev in c['evidence']:
                binding=q['binding'];ix=binding['blocks'].index(ev['block_id'])
                mapping=binding['slot_parts'][ix] if 'slot_parts' in binding else binding['parts']
                for part in mapping:
                    lo=max(ev['start'],part['start']);hi=min(ev['end'],part['end'])
                    if lo>=hi:continue
                    quote=ev['context'][lo:hi]
                    if not quote.strip():continue
                    original_lo=lo-part['start']+part.get('source_start',0);original_hi=hi-part['start']+part.get('source_start',0)
                    a=p.store.context_anchor(db,h,part['block_id'],original_lo,original_hi)
                    if p.store._row(db,'anchor',a)['quote']!=quote:raise ValueError('Cross-block span differs')
                    anchors.append(a);original_evidence.append(dict(document=h,block_id=part['block_id'],locator=part['locator'],page=part['page'],start=original_lo,end=original_hi,quote=quote,anchor_id=a))
            if not anchors:raise ValueError('No original source span')
            fid='supplement_'+digest([rid,c['id']]);c=dict(c,id=fid,evidence=original_evidence,joined_evidence=c['evidence'],parent_fact=q['binding']['parent_fact'])
            payload=dict(c['detail'],fact_id=fid,issuer_id=c['bank'],initiative_id=None,anchor_ids=anchors,initiative=c['name'],feature=c['feature'],scope=c['scope'],scope_support=c['scope_support'],request_id=rid,claim_requires_all_anchors=True)
            p.store._put(db,'raw_fact',dict(id=fid,issuer=c['bank'],payload=canonical(payload),raw_identity_id=None))
            p.store._put(db,'batch_fact',dict(batch_id=aid,fact_id=fid))
            for a in anchors:p.store._put(db,'fact_anchor',dict(fact_id=fid,anchor_id=a))
            p.store._put(db,'candidate_input',dict(fact_id=fid,origin='COMMON_SUPPLEMENT',input_status='PROPOSED',provenance=canonical(dict(artifact=aid,request_id=rid,response_origin=origin,parent_fact=q['binding']['parent_fact']))))
            p.store._put(db,'candidate_observation',dict(id=digest([rid,fid]),fact_id=fid,payload=canonical(c)))
            children.append(fid)
        issues=any(d['status'] in ('PARTIAL','UNRESOLVED','UNCERTAIN') for d in dispositions)
        p.store._put(db,'product_supplement_result',dict(request_id=rid,payload=canonical(dict(dispositions=dispositions,children=children,parent_fact=q['binding']['parent_fact'],**({'coverage_predecessor':q['binding']['coverage_predecessor'],'segments':q['binding']['segments']} if 'coverage_predecessor' in q['binding'] else {})))))
        db.execute('UPDATE semantic_proposal SET status=?,error=? WHERE request_id=?',('SUPPLEMENT_WITH_ISSUES' if issues else 'SUPPLEMENT_APPLIED','Supplement requires source review' if issues else None,rid))
    return decisions._get(db,rid)


def review_overlapping_claims(db,root,rid,*,reviewer,reason):
    """Hold the quarantined overlaps after checking the original source."""
    from semantic_product_reader import _original
    import semantic_product_decisions as decisions
    if not reviewer.strip() or not reason.strip():
        raise ValueError('Explicit source review required')
    decisions._idle(db)
    with p.store.transaction(db):
        row=decisions._get(db,rid)
        q,_,origin=decisions._response(row)
        if q['stage']!='SUPPLEMENT_READ' or origin!='PROVIDER' or row['status']!='SUPPLEMENT_WITH_ISSUES':
            raise ValueError('No provider supplement awaiting source review')
        h=q['binding']['document']
        _original(root,db,h)
        verify_packet(db,q)
        result=db.execute('SELECT payload FROM product_supplement_result WHERE request_id=?',(rid,)).fetchone()
        if not result:
            raise ValueError('Missing evaluated supplement')
        saved=json.loads(result[0])
        disputed=[d for d in saved['dispositions'] if d['status']=='PARTIAL']
        if not disputed or any(d['errors']!=['Overlapping supplemental claims require source review'] for d in disputed) or any(
            d['status'] not in ('KEEP','EXCLUDE','PARTIAL') for d in saved['dispositions']
        ):
            raise ValueError('Supplement contains other unresolved issues')
        p.store._put(db,'semantic_review',dict(request_id=rid,stage='SUPPLEMENT_OVERLAP_HOLD',
            target=h,request=canonical(q),response=canonical(dict(disputed=disputed,reason=reason,
            receipt_sha=digest(row['receipt']))),reviewer=reviewer))
        db.execute("UPDATE semantic_proposal SET status='SUPPLEMENT_APPLIED',error=NULL WHERE request_id=?",(rid,))


def reviewed_windows(db,h):
    """Read-only preview of original windows needed by reviewed atomization holds."""
    from semantic_product_reader import _source
    source=_source(db,h);skip=set(source.get('print_metadata',[]));ids=[x['id'] for x in source['blocks'] if x['id'] not in skip];positions={b:i for i,b in enumerate(ids)}
    pending=[]
    for row in db.execute("SELECT v.response FROM product_group_derivative d JOIN semantic_proposal j ON j.request_id=d.request_id JOIN semantic_review v ON v.request_id=d.batch_id WHERE j.status='APPLIED'"):
        for decision in json.loads(row[0])['decisions']:
            if decision['action']=='DEFER' and decision['reason'].startswith('NEEDS_ATOMIZATION:'):pending.append(decision['fact_id'])
    plans=[];skipped=[]
    for fid in sorted(set(pending)):
        # A later explicit original-source split/review can resolve an old hold.
        # Its earlier immutable model review remains historical evidence.
        current=db.execute('SELECT status FROM integration_decision WHERE fact_id=?',(fid,)).fetchone()
        if current and current[0] in ('ACCEPTED','EXCLUDED'):continue
        if db.execute('SELECT 1 FROM product_supplement_packet WHERE parent_fact=?',(fid,)).fetchone():continue
        anchors={r[0] for r in db.execute('SELECT a.block_id FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id WHERE f.fact_id=? AND a.document_id=?',(fid,h))}
        if not anchors:continue
        if not anchors<=positions.keys():skipped.append(dict(fact_id=fid,reason='Original anchor window unavailable'));continue
        lo=min(positions[x] for x in anchors);hi=max(positions[x] for x in anchors)
        try:plans.append(_build(db,h,ids[lo:hi+1],fid))
        except ValueError as exc:skipped.append(dict(fact_id=fid,reason=str(exc)))
    return plans,skipped


def continuation_work(db,h,*,reviewed_resume=False):
    """One read-only scheduling decision for App, grants and local operators.

    A previously reviewed atomization hold may stay pending while unrelated
    original candidates are grouped on a verified multi-run lineage. A saved
    supplemental packet is different: it must be resolved under its own
    authorization. Never turn a hold into approval, clear source/visual issues,
    or give a supplemental read permission to spend a group/quality slot.
    """
    import semantic_product_decisions as decisions
    saved=db.execute("""SELECT p.request_id,j.status FROM product_supplement_packet p
        LEFT JOIN semantic_proposal j ON j.request_id=p.request_id
        WHERE p.document_id=? AND COALESCE(j.status,'PLANNED')!='SUPPLEMENT_APPLIED'
        ORDER BY j.status IS NULL,p.rowid LIMIT 1""",(h,)).fetchone()
    plans,unplanned=reviewed_windows(db,h)
    parent_ids=sorted({q['binding']['parent_fact'] for q in plans}|
                      {x['fact_id'] for x in unplanned})
    group=None if saved or (parent_ids and not reviewed_resume) else decisions.next_quality_group(db,h)
    # A queued/failed supplemental request is not an unscheduled hold.
    # Only the already-reviewed multi-run text path may defer unscheduled
    # windows. A group must not reintroduce a held parent as a fresh fact.
    independent=bool(group and parent_ids and not set(parent_ids)&set(group['fact_ids']))
    deferred=bool(reviewed_resume and saved is None and independent)
    return dict(saved=dict(saved) if saved else None, plans=plans,unplanned=unplanned,
                parent_ids=parent_ids,group=group,deferred=deferred,
                blocks_group=bool(saved or (parent_ids and not deferred)))


def queue_reviewed_parents(db,h):
    """Persist reviewed source windows without consuming authorization."""
    plans,skipped=reviewed_windows(db,h)
    for q in plans:
        binding=q['binding']
        try:prepare(db,h,binding['original_blocks'],binding['parent_fact'])
        except ValueError as exc:skipped.append(dict(fact_id=binding['parent_fact'],reason=str(exc)))
    return skipped


def audit_source_coverage(q, cards):
    """Offline span coverage, not a relevance classifier or new provider request.

    A successful read disposition is not proof of complete semantic discovery.
    Report literal uncovered intervals in the exact frozen window. Whitespace
    separators do not create source anchors. A gap may be irrelevant or repeat
    a fact already discovered elsewhere; only source review can decide that.
    """
    if q.get('stage')!='SUPPLEMENT_READ' or q.get('request_id')!=digest({k:v for k,v in q.items() if k!='request_id'}):
        raise ValueError('Invalid frozen supplemental window')
    text=q['payload']['blocks'][0]['text']; binding=q['binding']; rid=q['request_id']
    if len(q['payload']['blocks'])!=1 or len(binding['blocks'])!=1:raise ValueError('Expected one frozen supplemental window')
    spans=[]
    for c in cards:
        if c.get('request_id')!=rid:raise ValueError('Candidate outside supplemental request')
        for ev in c['joined_evidence']:
            lo,hi=ev['start'],ev['end']
            if (type(lo) is not int or type(hi) is not int or not 0<=lo<hi<=len(text)
                or ev['context']!=text or ev['quote']!=text[lo:hi] or ev['block_id']!=binding['blocks'][0]
                or ev['document']!=binding['document']):raise ValueError('Supplement evidence differs from frozen source')
            spans.append((lo,hi))
    merged=[]
    for lo,hi in sorted(spans):
        if merged and lo<=merged[-1][1]:merged[-1][1]=max(merged[-1][1],hi)
        else:merged.append([lo,hi])
    gaps=[];end=0
    for lo,hi in merged+[[len(text),len(text)]]:
        if end<lo and text[end:lo].strip():
            parts=[]
            for part in binding['parts']:
                a,b=max(end,part['start']),min(lo,part['end'])
                if a<b and text[a:b].strip():parts.append(dict(block_id=part['block_id'],page=part['page'],locator=part['locator'],start=a-part['start'],end=b-part['start'],quote=text[a:b]))
            gaps.append(dict(start=end,end=lo,text=text[end:lo],parts=parts))
        end=hi
    return dict(request_id=rid,window_chars=len(text),covered_chars=sum(b-a for a,b in merged),uncovered=gaps,interpretation='Literal span coverage only; gaps require semantic/source review, not automatic new claims or dispatch.')
