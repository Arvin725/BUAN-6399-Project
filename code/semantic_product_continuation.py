"""Local explicit source review and append-only continuation authorization.
No network dispatch. Uses the existing common quality and decision writer.
"""
from contextlib import closing
from pathlib import Path
import argparse
import hashlib
import json
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_product_reader as r
import semantic_product_quality as quality
from semantic_pilot import worker_lock


def apply_verified_review(db,h,run_id,quality_rid,receipt_sha,reviewer):
    """Apply a specifically source-reviewed provider receipt, never self-approve.
    The caller must have actually reviewed the original evidence. The hash
    binds the approval to the exact returned quality response. A name or hash
    alone cannot establish semantic correctness.
    """
    if not isinstance(reviewer,str) or not reviewer.strip():raise ValueError('Explicit source reviewer required')
    row=d._get(db,quality_rid);q,raw,origin=d._response(row)
    if origin!='PROVIDER' or q['stage']!='EVENT_QUALITY' or row['run_id']!=run_id or q['document_id']!=h:raise ValueError('Quality review binding differs')
    if hashlib.sha256(row['receipt'].encode('utf-8')).hexdigest()!=receipt_sha:raise ValueError('Reviewed receipt hash differs')
    parent=d._get(db,q['parent_id']);pq,_,porigin=d._response(parent)
    if porigin!='PROVIDER' or parent['run_id']!=run_id:raise ValueError('Original provider group required')
    quality.verified_review(db,row,q,raw,origin)
    if row['status']=='QUALITY_REVIEW_APPLIED':
        prior=db.execute('SELECT reviewer FROM semantic_review WHERE request_id=?',(pq['batch']['request_id'],)).fetchone()
        if parent['status']!='APPLIED' or not prior or prior[0]!=reviewer+' | quality receipt '+quality_rid:raise ValueError('Previously applied review differs')
        return 'ALREADY_APPLIED'
    return quality.apply_review(db,quality_rid,reviewer=reviewer)


def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a.add_argument('--document-sha',required=True);a.add_argument('--run-id',required=True)
    a.add_argument('--quality-receipt',required=True);a.add_argument('--receipt-sha',required=True);a.add_argument('--reviewer',required=True)
    a.add_argument('--grant-id',required=True);a.add_argument('--previous-cap',required=True,type=int);a.add_argument('--confirm-reviewed-and-authorize-two',action='store_true',required=True)
    x=a.parse_args();root=x.root.resolve();path=root/p.AREA
    if not path.is_file():a.error('Existing product DB required; do not rebuild')
    with worker_lock(path),closing(p.open_product(path)) as db:
        if not db.execute('SELECT 1 FROM reviewed_migration').fetchone():raise ValueError('Reviewed baseline missing')
        r._original(root,db,x.document_sha)
        if db.execute("SELECT 1 FROM semantic_proposal WHERE status IN ('STARTED','UNKNOWN_DISPATCH')").fetchone():raise ValueError('Unresolved dispatch; no review or extension')
        # An old grant is safe to revisit only when the existing explicit review
        # matches. A mismatched cap or reused grant never creates new authority.
        current=d.effective_cap(db,x.run_id)
        old=db.execute('SELECT * FROM product_continuation_grant WHERE id=?',(x.grant_id,)).fetchone()
        if old:
            if (old['run_id'],old['document_id'],old['prior_cap'])!=(x.run_id,x.document_sha,x.previous_cap):raise ValueError('Grant binding differs')
        elif current!=x.previous_cap:raise ValueError('Unexpected previous authorization; no review or extension')
        outcome=apply_verified_review(db,x.document_sha,x.run_id,x.quality_receipt,x.receipt_sha,x.reviewer)
        grant=d.authorize_continuation(db,x.document_sha,x.run_id,x.grant_id,x.previous_cap)
        print(json.dumps(dict(review=str(outcome),grant_id=grant['id'],group_request=grant['group_request'],original_cap=p.store._row(db,'semantic_run',x.run_id)['cap'],authorized_cap=d.effective_cap(db,x.run_id),paid_calls=0,metrics=p.product_metrics(db)),ensure_ascii=False))

if __name__=='__main__':main()
