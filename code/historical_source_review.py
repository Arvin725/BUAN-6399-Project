"""Apply explicit original-source review data through the existing batch writer.
No model dispatch, automatic research qualification, or guessed identity mapping.
"""
from pathlib import Path
from contextlib import closing
import argparse,json,hashlib
import semantic_product_store as p
from semantic_pilot import worker_lock
from semantic_resolution import canonical


def response(q,group):
    out=[]
    for item,packet in zip(group['items'],q['packets'],strict=True):
        if packet['fact']['id']!=item['fact_id']:raise ValueError('Reviewed fact binding differs')
        def evidence(quote,typ):
            refs=[k for k in dict.fromkeys(packet['refs'].values()) if q['refs'][k]['type']==typ and q['refs'][k]['document_id']==group['document'] and (q['refs'][k]['text']==quote if typ=='anchor' else q['refs'][k]['text'].count(quote)==1)]
            if len(refs)!=1:raise ValueError('Reviewed quote not uniquely bound')
            return dict(ref=refs[0],quote=quote)
        quotes=item.get('quotes',[item['quote']] if 'quote' in item else None)
        if ('quote' in item)==('quotes' in item) or not isinstance(quotes,list) or not quotes or any(
            not isinstance(quote,str) or not quote.strip() for quote in quotes
        ) or len(set(quotes))!=len(quotes):
            raise ValueError('Explicit original claim quotes required')
        ev=[evidence(quote,'anchor') for quote in quotes]
        ev.append(evidence(group['context'],'block'))
        initiative=dict(item['initiative'])
        if 'name' in initiative:initiative['evidence']=ev
        if 'parts' in item:
            if 'detail' in item or len(item['parts'])<2:raise ValueError('Invalid split review')
            parts=[]
            for part in item['parts']:
                matches=[e for e in ev if q['refs'][e['ref']]['type']=='anchor' and e['quote'].count(part['quote'])==1]
                if len(matches)!=1:raise ValueError('Split clause not uniquely bound')
                parts.append(dict(action='NEW_DETAIL',reason=part['reason'],evidence=ev,initiative=initiative,feature=None,detail=part['detail'],claim=[dict(ref=matches[0]['ref'],quote=part['quote'])]))
            out.append(dict(fact_id=item['fact_id'],action='SPLIT',reason=item['reason'],parts=parts))
        else:
            out.append(dict(fact_id=item['fact_id'],action='NEW_DETAIL',reason=item['reason'],evidence=ev,initiative=initiative,feature=None,detail=item['detail']))
    return dict(request_id=q['request_id'],decisions=out)


def apply(db,root,review):
    if review['status']!='EXPLICIT_PRODUCT_REVIEW_NOT_FORMAL_RESEARCH':raise ValueError('Invalid reviewed input')
    before=p.product_metrics(db);added=0;results=[]
    with p.store.transaction(db):
        for g in review['groups']:
            h=g['document'];doc=p.store._row(db,'document',h)
            if doc['issuer']!=g['issuer']:raise ValueError('Review issuer differs')
            p.original_bytes(root,doc['path'],h)
            ids=[i['fact_id'] for i in g['items']]
            for item in g['items']:
                e=item.get('expected')
                if e is None:continue
                fid=item['fact_id'];raw=p.store._row(db,'raw_fact',fid);inp=db.execute('SELECT origin,input_status FROM candidate_input WHERE fact_id=?',(fid,)).fetchone()
                payload=json.loads(raw['payload']);anchors=[r[0] for r in db.execute('SELECT anchor_id FROM fact_anchor WHERE fact_id=?',(fid,))]
                if raw['issuer']!=g['issuer'] or not inp or tuple(inp)!=(e['origin'],e['input_status']) or any(k not in payload or payload[k]!=v for k,v in e['payload'].items()) or sorted(anchors)!=sorted(e['anchor_ids']):raise ValueError('Reviewed historical candidate changed: '+fid)
            rows=[db.execute('SELECT * FROM integration_decision WHERE fact_id=?',(f,)).fetchone() for f in ids]
            if any(rows):
                if not all(rows) or len({r['request_id'] for r in rows})!=1 or any(r['status']!='ACCEPTED' or r['origin']!='EXPLICIT_REVIEW' for r in rows):raise ValueError('Existing decision differs; do not replace')
                old=db.execute('SELECT * FROM semantic_review WHERE request_id=?',(rows[0]['request_id'],)).fetchone()
                if not old:raise ValueError('Missing prior reviewed transaction')
                q=json.loads(old['request']);ans=response(q,g)
                if old['response']!=canonical(ans) or old['reviewer']!=review['reviewer']:raise ValueError('Existing review differs')
                results.append('ALREADY_APPLIED');continue
            if not set(ids)<=set(p.pending_facts(db,g['issuer'])):raise ValueError('Candidate is not in pending queue')
            q=p.prepare_local_review_batch(db,ids)
            # Explicit reviewed source data, not a name classifier. Refuse a new
            # initiative if a matching canonical name appeared since review.
            for item in g['items']:
                i=item['initiative']
                if 'name' in i and any(x['name'].casefold()==i['name'].casefold() for x in q['registry']['initiatives']):raise ValueError('Reviewed new identity already exists; reconcile')
            result=p.apply_reviewed_batch(db,q,response(q,g),reviewer=review['reviewer']);added+=len(result);results.extend(result)
        if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Foreign key check failed')
    return dict(status=review['status'],added=added,before=before,after=p.product_metrics(db),results=results,paid_calls=0)



def register_gap_review(db, root, request, answer, *, reviewer):
    """Register explicit source-gap proposals in the canonical candidate queue.

    No model dispatch or product approval. Bind a single original document,
    the frozen native GAP_SCAN request, and the explicit review response.
    The caller must hold the normal product worker lock for a disk database.
    """
    from semantic_intake import gap_requests, apply_gap_scan, GapReadings
    from semantic_resolution import digest
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError('Explicit reviewer required')
    if request.get('stage') != 'GAP_SCAN' or request.get('version') != 'targeted-gap-1':
        raise ValueError('Native gap request required')
    rid = request['request_id']
    if digest({k: v for k, v in request.items() if k != 'request_id'}) != rid:
        raise ValueError('Modified gap request')
    bindings = request['binding']['blocks']
    keys = [(v['document_id'], v['block_id']) for v in bindings.values()]
    if not keys or len(set(keys)) != len(keys) or len({h for h, _ in keys}) != 1:
        raise ValueError('Unique blocks from one original required')
    h = keys[0][0]
    doc = p.store._row(db, 'document', h)
    if doc['issuer'] != request['issuer']:
        raise ValueError('Gap review issuer differs')
    if db.execute('SELECT 1 FROM product_read_job WHERE document_id=?', (h,)).fetchone():
        raise ValueError('Use the common reader recovery for current reading jobs')
    p.original_bytes(root, doc['path'], h)
    # The source index is already frozen. Recheck the saved text hash rather
    # than trusting an arbitrary replacement block from a review packet.
    for v in bindings.values():
        b = db.execute('SELECT text,block_sha FROM source_block WHERE document_id=? AND block_id=?',
                       (h, v['block_id'])).fetchone()
        if not b or b['block_sha'] != v['block_sha'] or hashlib.sha256(b['text'].encode()).hexdigest() != v['block_sha']:
            raise ValueError('Gap source block changed')
    typed = GapReadings.model_validate(answer)
    slots = [b.slot for b in typed.blocks]
    if sorted(slots) != list(range(1, len(keys)+1)) or any(type(b.get('slot')) is not int for b in answer['blocks']):
        raise ValueError('Gap review requires one decision for every slot')
    expected = sum(len(b.claims) for b in typed.blocks)
    if not expected:
        raise ValueError('No supplemental candidates proposed')
    aid = digest(['explicit_gap_review', rid])
    spec = dict(kind='EXPLICIT_GAP_REVIEW', reviewer=reviewer, request=request, answer=answer)
    with p.store.transaction(db):
        old = db.execute('SELECT payload,path FROM input_artifact WHERE id=?', (aid,)).fetchone()
        if old:
            saved = json.loads(old['payload'])
            if old['path'] != doc['path'] or saved['spec'] != spec:
                raise ValueError('Existing gap review differs')
            facts = saved['facts']
            ids = [f['fact_id'] for f in facts]
            if len(ids) != expected or len(set(ids)) != expected:
                raise ValueError('Saved gap review inventory differs')
            for fact in facts:
                fid = fact['fact_id']
                raw = p.store._row(db, 'raw_fact', fid)
                anchor = p.store._row(db, 'anchor', fact['anchor_id'])
                if (raw['issuer'] != request['issuer'] or json.loads(raw['payload']) != fact['payload'] or
                        p.store.raw_anchors(db, fid) != [fact['anchor_id']] or
                        (anchor['document_id'], anchor['block_id'], anchor['start'], anchor['end']) !=
                        (h, fact['block_id'], fact['start'], fact['end'])):
                    raise ValueError('Saved gap source binding differs')
                block = db.execute('SELECT text,block_sha FROM source_block WHERE document_id=? AND block_id=?', (h,fact['block_id'])).fetchone()
                if anchor['block_sha'] != block['block_sha'] or block['text'][anchor['start']:anchor['end']] != anchor['quote']:
                    raise ValueError('Saved gap source binding differs')
                row = db.execute('SELECT origin,input_status,provenance FROM candidate_input WHERE fact_id=?', (fid,)).fetchone()
                if not row or tuple(row) != ('EXPLICIT_GAP_REVIEW', 'PROPOSED', canonical(dict(artifact=aid, request_id=rid, reviewer=reviewer))):
                    raise ValueError('Saved gap candidate differs')
                observation = db.execute('SELECT payload FROM candidate_observation WHERE id=? AND fact_id=?', (digest([aid,fid]),fid)).fetchone()
                if not observation or json.loads(observation['payload']) != saved['observations'][fid]:
                    raise ValueError('Saved gap observation differs')
            return dict(status='ALREADY_REGISTERED', fact_ids=ids, added=0)
        fresh = gap_requests(db, request['issuer'], extra_blocks=keys, only_extra=True)
        if fresh != [request]:
            raise ValueError('Gap review no longer matches current source coverage')
        result = apply_gap_scan(db, request, answer)
        if (result['rejected'] or len(result['cards']) != expected or
                len(result['supplemental_facts']) != expected or
                any(v['status'] not in ('PROPOSALS','NO_NEW_PROPOSED') for v in result['dispositions'])):
            raise ValueError('Gap review has unresolved or rejected claims: '+str(result['rejected'])[:500])
        ids = [c['fact_id'] for c in result['cards']]
        if len(set(ids)) != expected:
            raise ValueError('Repeated gap candidate identity')
        observations = {}
        for c in result['cards']:
            fid = c['fact_id']
            provenance = dict(artifact=aid, request_id=rid, reviewer=reviewer)
            p.store._put(db, 'candidate_input', dict(fact_id=fid, origin='EXPLICIT_GAP_REVIEW', input_status='PROPOSED', provenance=canonical(provenance)))
            # Use the existing common observation contract: hypotheses, not approvals.
            observation = dict(scope=c['scope'], name=c['initiative'], feature=c['feature'], detail=c['detail'], reason=c['reason'])
            observations[fid] = observation
            p.store._put(db, 'candidate_observation', dict(id=digest([aid,fid]), fact_id=fid, payload=canonical(observation)))
        p.store._put(db, 'input_artifact', dict(id=aid, path=doc['path'], payload=canonical(dict(spec=spec, facts=result['supplemental_facts'], observations=observations))))
        return dict(status='REGISTERED_NOT_APPROVED', fact_ids=ids, added=len(ids))

def main():
    a=argparse.ArgumentParser();a.add_argument('--root',type=Path,required=True);a.add_argument('--review',type=Path,required=True);a.add_argument('--out',type=Path,required=True);a.add_argument('--apply-reviewed',action='store_true');x=a.parse_args();root=x.root.resolve();path=root/p.AREA
    if not x.apply_reviewed:raise ValueError('Explicit product review approval required')
    if not path.is_file() or x.out.exists():raise ValueError('Existing registry and new result path required')
    review=json.loads(x.review.read_text(encoding='utf-8'))
    with worker_lock(path),closing(p.open_product(path)) as db:
        receipts=[tuple(r) for r in db.execute('SELECT request_id,wire,receipt FROM semantic_proposal ORDER BY request_id')]
        result=apply(db,root,review)
        assert receipts==[tuple(r) for r in db.execute('SELECT request_id,wire,receipt FROM semantic_proposal ORDER BY request_id')]
        result['provider_receipts_unchanged']=len(receipts);result['review_sha256']=hashlib.sha256(x.review.read_bytes()).hexdigest()
        result['relations']=db.execute('SELECT COUNT(*) FROM product_relation').fetchone()[0]
    from product_release_audit import audit
    full=audit(root);result['canonical_audit']=full
    with x.out.open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print(json.dumps({**{k:v for k,v in result.items() if k!='canonical_audit'},'canonical_metrics':full['metrics'],'research_exact_accepted_matches':full['research']['exact_accepted_matches'],'formal_rows':full['research']['prior_formal_rows']},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
