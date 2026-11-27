"""Read-only App cutover and research-source crosswalk. No semantic approval."""
from pathlib import Path
from contextlib import closing
from collections import defaultdict,Counter
import argparse,hashlib,json,sqlite3
from semantic_product_preview import registry_project,counts
from semantic_product_store import AREA


def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def research_crosswalk(db,root):
    base=Path(root)/'docs/corpus_review_evidence'
    inputs={n:json.loads((base/n).read_text(encoding='utf-8')) for n in ('commitment_evidence_packets.json','study_review_reconstructed_result.json','eligibility_screen.json')}
    packets=inputs['commitment_evidence_packets.json'];study=inputs['study_review_reconstructed_result.json'];gate=inputs['eligibility_screen.json']
    # Exact source hash AND exact quote AND issuer, no fuzzy classification or
    # inference from an unmatched research lead. Preserve all duplicate matches.
    index=defaultdict(list)
    for r in db.execute('''SELECT f.id,f.issuer,a.document_id,a.quote,a.start,a.end,b.text,c.input_status,c.origin,s.status,e.detail_id
       FROM raw_fact f JOIN candidate_input c ON c.fact_id=f.id JOIN fact_anchor fa ON fa.fact_id=f.id
       JOIN anchor a ON a.id=fa.anchor_id JOIN source_block b ON b.document_id=a.document_id AND b.block_id=a.block_id AND b.block_sha=a.block_sha
       LEFT JOIN integration_decision s ON s.fact_id=f.id LEFT JOIN detail_evidence e ON e.fact_id=f.id AND e.anchor_id=a.id'''):
        fid,issuer,h,q,start,end,text,input_status,origin,decision,detail=r
        if text[start:end]!=q:raise ValueError('Candidate anchor differs from source')
        index[issuer,h,q].append(dict(fact_id=fid,input_status=input_status,origin=origin,decision=decision,detail_id=detail if decision=='ACCEPTED' else None))
    coded={x['origin_fact_id'] for x in study['rows']};dispositions={x['fact_id']:x['status'] for x in study['dispositions']}
    rows=[]
    for row in packets:
        fid=row['fact_id'];matches=index.get((row['issuer'],row['file_sha256'],row['evidence']),[])
        # repeated anchors with identical text are not separate study observations
        matches=list({(x['fact_id'],x['detail_id']):x for x in matches}.values())
        rows.append(dict(research_id=fid,issuer=row['issuer'],statement=row['initiative'],source_sha=row['file_sha256'],locator=row['locator'],quote=row['evidence'],prior_disposition=dispositions.get(fid),exploratory_coded=fid in coded,matches=matches))
    return dict(status='SOURCE_TRACEABILITY_ONLY_NOT_FORMAL_APPROVAL',inputs={n:sha(base/n) for n in inputs},origin_leads=len(rows),exploratory_rows=len(coded),prior_formal_rows=study['summary']['formal_rows'],prior_eligibility_summary=gate['summary'],exact_candidate_matches=sum(bool(r['matches']) for r in rows),exact_accepted_matches=sum(any(x['detail_id'] for x in r['matches']) for r in rows),unmatched=sum(not r['matches'] for r in rows),rows=rows,
        candidate_inventory=[dict(bank=b,input_status=i,decision=s,count=n) for b,i,s,n in db.execute('''SELECT f.issuer,c.input_status,COALESCE(d.status,'UNDECIDED'),COUNT(*) FROM candidate_input c JOIN raw_fact f ON f.id=c.fact_id LEFT JOIN integration_decision d ON d.fact_id=c.fact_id GROUP BY 1,2,3 ORDER BY 1,2,3''')])


def audit(root):
    root=Path(root).resolve();v=registry_project(root)
    with closing(sqlite3.connect((root/AREA).as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('BEGIN');research=research_crosswalk(db,root)
        if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Foreign key check failed')
        receipts=db.execute('SELECT COUNT(*) FROM semantic_proposal WHERE receipt IS NOT NULL').fetchone()[0]
        relations=db.execute('SELECT COUNT(*) FROM product_relation').fetchone()[0]
    return dict(status='CANONICAL_APP_READ_ONLY_NOT_FORMAL_APPROVAL',metrics=counts(v),by_bank={b:counts(v,b) for b in sorted(set(v['analyzed_documents'].values()))},catalog_documents=len(v['catalog']),common_read_jobs=sum(r['reading'] is not None for r in v['catalog']),provider_receipts=receipts,relations=relations,research=research,paid_calls=0)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();v=audit(a.root)
    with a.out.open('x',encoding='utf-8') as f:json.dump(v,f,ensure_ascii=False,indent=2)
    print(json.dumps({**{k:x for k,x in v.items() if k!='research'},'research':{k:x for k,x in v['research'].items() if k not in ('rows','candidate_inventory','prior_eligibility_summary')}},ensure_ascii=False,indent=2))
