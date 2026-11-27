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
        ev=[evidence(item['quote'],'anchor'),evidence(group['context'],'block')]
        initiative=dict(item['initiative'])
        if 'name' in initiative:initiative['evidence']=ev
        out.append(dict(fact_id=item['fact_id'],action='NEW_DETAIL',reason=item['reason'],evidence=ev,initiative=initiative,feature=None,detail=item['detail']))
    return dict(request_id=q['request_id'],decisions=out)


def apply(db,root,review):
    if review['status']!='EXPLICIT_PRODUCT_REVIEW_NOT_FORMAL_RESEARCH':raise ValueError('Invalid reviewed input')
    before=p.product_metrics(db);added=0;results=[]
    with p.store.transaction(db):
        for g in review['groups']:
            h=g['document'];doc=p.store._row(db,'document',h)
            if doc['issuer']!=g['issuer']:raise ValueError('Review issuer differs')
            source=p.relative_artifact(Path(root).resolve(),doc['path'])
            if p.sha_file(source)!=h:raise ValueError('Reviewed original hash differs')
            ids=[i['fact_id'] for i in g['items']]
            rows=[db.execute('SELECT * FROM integration_decision WHERE fact_id=?',(f,)).fetchone() for f in ids]
            if any(rows):
                if not all(rows) or len({r['request_id'] for r in rows})!=1 or any(r['status']!='ACCEPTED' or r['origin']!='EXPLICIT_REVIEW' for r in rows):raise ValueError('Existing decision differs; do not replace')
                old=db.execute('SELECT * FROM semantic_review WHERE request_id=?',(rows[0]['request_id'],)).fetchone()
                if not old:raise ValueError('Missing prior reviewed transaction')
                q=json.loads(old['request']);ans=response(q,g)
                if old['response']!=canonical(ans) or old['reviewer']!=review['reviewer']:raise ValueError('Existing review differs')
                results.append('ALREADY_APPLIED');continue
            if not set(ids)<=set(p.pending_facts(db,g['issuer'])):raise ValueError('Candidate is not in pending queue')
            q=p.prepare_batch(db,ids)
            # Explicit reviewed source data, not a name classifier. Refuse a new
            # initiative if a matching canonical name appeared since review.
            for item in g['items']:
                i=item['initiative']
                if 'name' in i and any(x['name'].casefold()==i['name'].casefold() for x in q['registry']['initiatives']):raise ValueError('Reviewed new identity already exists; reconcile')
            result=p.apply_reviewed_batch(db,q,response(q,g),reviewer=review['reviewer']);added+=len(result);results.extend(result)
        if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Foreign key check failed')
    return dict(status=review['status'],added=added,before=before,after=p.product_metrics(db),results=results,paid_calls=0)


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
