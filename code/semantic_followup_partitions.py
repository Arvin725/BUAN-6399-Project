"""Native FOLLOWUP bounded planning, excluding every already journaled pair.
No dispatch, approval, heuristic exclusion, or new spending authority here.
"""
from collections import defaultdict

from pydantic import ValidationError

from baseline import sha
from semantic_resolution import (
    RequestCapacityError, _evidence_ref, _finish, _followup_body, canonical, digest,
    select_followup_body,
)
from semantic_contract import PRODUCT_FOLLOWUP_V2, pair_adapter
import semantic_product_decisions as journal


def plan(db, initiative_id, *, model, max_pairs=12, max_wire=200_000):
    if type(max_pairs) is not int or not 1<=max_pairs<=12:raise ValueError('Pair limit must be 1–12')
    if type(max_wire) is not int or not 1<=max_wire<=200_000:raise ValueError('Invalid wire cap')
    body=_followup_body(db,initiative_id,product=True,version=PRODUCT_FOLLOWUP_V2)
    key=lambda x:(x['earlier_id'],x['later_id'])
    old={tuple(r) for r in db.execute('SELECT earlier_id,later_id FROM semantic_proposal_pair')}
    # Explicit prior review is also a disposition. Preserve original decisions
    # even if no provider journal exists. No implied permission to reanalyze.
    reviewed=set()
    import json
    for r in db.execute("SELECT request FROM semantic_review WHERE stage='FOLLOWUP' AND target=?",(initiative_id,)):
        q=json.loads(r[0]);reviewed.update(key(x) for x in q.get('pairs',[]))
    known=old|reviewed
    eligible=[x for x in body['pairs'] if key(x) not in known]
    batches=[];blocked=[];pending=[];last=None
    def packet(items):
        try:q=_finish(select_followup_body(body,items))
        except RequestCapacityError:return None
        w=journal.wire_for(q,model);n=len(canonical(w).encode('utf-8'))
        if n>max_wire:return None
        return dict(request=q,wire=w,wire_bytes=n,wire_sha=digest(w),pair_count=len(items))
    for x in eligible:
        if len(pending)==max_pairs:batches.append(last);pending=[];last=None
        r=packet(pending+[x])
        if r is None and pending:
            batches.append(last);pending=[];last=None;r=packet([x])
        if r is None:blocked.append(dict(pair=x,reason='SINGLE_PAIR_CAPACITY'));continue
        pending.append(x);last=r
    if pending:batches.append(last)
    all_planned=[key(x) for b in batches for x in b['request']['pairs']]+[key(b['pair']) for b in blocked]
    if len(all_planned)!=len(set(all_planned)) or set(all_planned)!={key(x) for x in eligible}:raise ValueError('Incomplete or overlapping partition')
    return dict(initiative=initiative_id,total_pairs=len(body['pairs']),journaled=sum(key(x) in old for x in body['pairs']),prior_reviewed_only=sum(key(x) in reviewed and key(x) not in old for x in body['pairs']),eligible=len(eligible),planned=sum(b['pair_count'] for b in batches),blocked=blocked,batches=batches,authority='NONE')


def _check_reference(db, request, evidence):
    ref, _ = _evidence_ref(request, evidence.model_dump())
    if ref['type'] == 'anchor':
        anchor = db.execute("""
            SELECT a.document_id, a.block_id, a.locator, a.quote, a.start, a.end,
                   b.text, b.block_sha, b.locator AS block_locator
            FROM anchor a JOIN source_block b ON b.document_id=a.document_id
            AND b.block_id=a.block_id AND b.block_sha=a.block_sha WHERE a.id=?
            """, (ref['id'],)).fetchone()
        if not anchor:
            raise ValueError('Original anchor missing')
        original = (anchor['document_id'], anchor['block_id'], anchor['locator'], anchor['quote'])
        frozen = (ref['document_id'], ref['block_id'], ref['locator'], ref['text'])
        start, end, text = anchor['start'], anchor['end'], anchor['text']
        if (original != frozen or anchor['locator'] != anchor['block_locator']
                or not 0 <= start < end <= len(text) or text[start:end] != anchor['quote']
                or sha(text) != anchor['block_sha']):
            raise ValueError('Original anchor quote or binding differs')
    elif ref['type'] == 'block':
        block = db.execute(
            'SELECT locator,text,block_sha FROM source_block WHERE document_id=? AND block_id=?',
            (ref['document_id'], ref['block_id']),
        ).fetchone()
        if (not block or block['locator'] != ref['locator'] or block['text'] != ref['text']
                or sha(block['text']) != block['block_sha']):
            raise ValueError('Original source block differs')
    else:
        raise ValueError('Unknown evidence reference type')


def _check_pair_evidence(db, request, pair, decision):
    refs = {e.ref for e in decision.evidence}
    if not all(refs.intersection(request['claim_refs'][endpoint]) for endpoint in pair):
        raise ValueError('Both endpoint claims must be cited')
    for ev in decision.evidence:
        _check_reference(db, request, ev)
    relative = getattr(decision, 'relative_progress', None)
    if relative:
        for endpoint, ev in zip(pair, (relative.earlier_scope, relative.later_scope), strict=True):
            if ev.ref not in request['scope_refs'][endpoint]:
                raise ValueError('Relative scope evidence outside endpoint')
            _check_reference(db, request, ev)
        if relative.sequence.ref not in request['claim_refs'][pair[1]]:
            raise ValueError('Relative sequence must cite the later claim')
        _check_reference(db, request, relative.sequence)


def inspect_receipt(db, request_id):
    """Separate source-bound proposals from malformed pairs in an old receipt.

    This diagnostic uses the paid request as frozen, independent of subsequent
    registry changes. SOURCE_BOUND is an inspection finding, not a supported
    semantic relation, an approval, or permission to send another request.
    """
    row = journal._get(db, request_id)
    request, response, origin = journal._bound_response(row)
    if (request['stage'] != 'FOLLOWUP'
            or digest({key: value for key, value in request.items() if key != 'request_id'}) != request_id
            or not isinstance(response, dict) or response.get('request_id') != request_id
            or not isinstance(response.get('decisions'), list)):
        raise ValueError('Completed bound FOLLOWUP receipt required')
    expected = [(pair['earlier_id'], pair['later_id']) for pair in request['pairs']]
    reserved = {tuple(pair) for pair in db.execute(
        'SELECT earlier_id,later_id FROM semantic_proposal_pair WHERE request_id=?', (request_id,),
    )}
    if not expected or len(expected) != len(reserved) or set(expected) != reserved:
        raise ValueError('Frozen pairs differ from native reservations')
    records = defaultdict(list)
    unexpected = []
    for index, raw in enumerate(response['decisions']):
        pair = (raw.get('earlier_id'), raw.get('later_id')) if isinstance(raw, dict) else ()
        if len(pair) != 2 or not all(isinstance(endpoint, str) for endpoint in pair):
            unexpected.append(dict(index=index, reason='INVALID_PAIR_IDENTITY'))
        elif pair not in reserved:
            unexpected.append(dict(index=index, reason='UNKNOWN_PAIR'))
        else:
            records[pair].append((index, raw))
    adapter = pair_adapter(request['version'])
    results = []
    for pair in expected:
        matched = records[pair]
        item = dict(earlier_id=pair[0], later_id=pair[1], response_indices=[index for index, _ in matched])
        if not matched:
            item['status'] = 'MISSING'
        elif len(matched) != 1:
            item['status'] = 'DUPLICATE'
        else:
            try:
                decision = adapter.validate_python(matched[0][1])
            except ValidationError as exc:
                item.update(status='INVALID_SCHEMA', issues=exc.errors(
                    include_input=False, include_context=False, include_url=False,
                ))
            else:
                item['action'] = decision.action
                try:
                    _check_pair_evidence(db, request, pair, decision)
                except ValueError as exc:
                    item.update(status='INVALID_EVIDENCE', error=str(exc))
                else:
                    item['status'] = 'SOURCE_BOUND'
        results.append(item)
    return dict(
        request_id=request_id, original_status=row['status'], receipt_origin=origin, pairs=results,
        unbound_responses=unexpected, response_fields_match=set(response) == {'request_id', 'decisions'},
        authority='NONE',
    )
