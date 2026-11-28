"""Read-only bridge from verified paid relationship history to canonical product.
No new extraction, semantic inference, approval, or provider calls.  Exact IDs
and current endpoint spans only; a historical judgment is never a new link.
"""
from __future__ import annotations
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import semantic_evidence as historical
import semantic_product_store as p
from semantic_intake import _normalized_spans


def endpoint(db, detail):
    evidence=[]
    for a in detail['evidence']:
        block=db.execute('SELECT text FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',
                         (a['document_id'],a['block_id'],a['block_sha'])).fetchone()
        if not block or block[0][a['start']:a['end']]!=a['quote']:
            raise ValueError('Canonical endpoint source span differs')
        window=p.store._publication_window(db,a['document_id'])
        evidence.append(dict(anchor_id=a['id'],document_id=a['document_id'],locator=a['locator'],quote=a['quote'],
                             context=block[0],report_fiscal_year=p.store._annual_year(db,a['document_id']),
                             source_publication_window=list(window) if window else None))
    return dict(id=detail['id'],initiative_id=detail['initiative_id'],kind=detail['kind'],modality=detail['modality'],
                statement=detail['statement'],timing={k:detail[k] for k in ('event_start','event_end','measurement_start','measurement_end','observation_start','observation_end')},
                measure={k:detail[k] for k in ('measurement_basis','measurement_grain','measurement_origin','metric','metric_definition','unit','value','population')},evidence=evidence)


def report_order(left,right):
    """Conservative report-order hint, not event ordering or a semantic verdict.
    Mixed annual/publication bases or overlapping windows stay unresolved.
    """
    le,re=left['evidence'],right['evidence']
    if not le or not re:return 'UNRESOLVED'
    for key in ('source_publication_window','report_fiscal_year'):
        a=[x.get(key) for x in le];b=[x.get(key) for x in re]
        if any(x is None for x in a+b):continue
        if key=='report_fiscal_year':a=[(x,x) for x in a];b=[(x,x) for x in b]
        if max(x[1] for x in a)<min(x[0] for x in b):return 'EARLIER_REPORT_FIRST'
        if max(x[1] for x in b)<min(x[0] for x in a):return 'LATER_REPORT_FIRST'
        return 'OVERLAPPING_REPORT_WINDOWS'
    return 'UNRESOLVED'


def audit(db, prior):
    records=p.product_records(db); ends={d['id']:endpoint(db,d) for i in records for d in i['details']}
    existing={(x['earlier_id'],x['later_id']):x for i in records for x in i['links']}
    planned={(q['earlier_id'],q['later_id']) for i in records for q in p.prepare_followups(db,i['id'])['pairs']}
    rows=[]
    for key,pair in prior['pairs'].items():
        a,b=pair['left'],pair['right']
        if a not in ends or b not in ends:continue
        left,right=ends[a],ends[b];raw=prior['raw'][key];evaluated=prior['decisions'][key]
        same=left['initiative_id']==right['initiative_id']
        refs={side:[ev['anchor_id'] for ev in obj['evidence'] if _normalized_spans(ev['quote'],raw[side+'_quote'])]
              for side,obj in [('left',left),('right',right)]}
        relation=existing.get((a,b))
        if relation and not same:raise ValueError('Cross-initiative stored relation')
        rows.append(dict(candidate_id=key,left_id=a,right_id=b,same_canonical_initiative=same,
                         planned_now=(a,b) in planned,reverse_planned_now=(b,a) in planned,
                         current_relation=relation['relation'] if relation else None,
                         paid_provenance=prior['provenance'][key],raw_judgment=raw,
                         historical_evaluation=evaluated,canonical_quote_refs=refs,
                         both_quotes_bound=all(refs.values()),
                         status='REVIEW_INPUT_ONLY'))
    exact_planned={(x['left_id'],x['right_id']) for x in rows if x['planned_now']}
    plan_rows=[dict(earlier_id=a,later_id=b,report_order_hint=report_order(ends[a],ends[b]),exact_historical_direction=(a,b) in exact_planned) for a,b in sorted(planned)]
    return dict(status='READ_ONLY_REVIEW_INPUT_NOT_APPROVAL',metrics=p.product_metrics(db),
                by_bank={bank:p.product_metrics(db,bank) for bank in sorted({r[0] for r in db.execute('SELECT DISTINCT issuer FROM document')})},
                historical_pair_count=len(prior['pairs']),historical_receipt_count=len(prior['attempts']),
                matched_endpoint_pairs=len(rows),same_initiative_pairs=sum(x['same_canonical_initiative'] for x in rows),
                matched_current_planned_pairs=len(exact_planned),current_planned_pairs=len(planned),
                current_pairs_without_exact_historical_direction=len(planned-exact_planned),
                historical_evaluation_counts=dict(Counter(x['historical_evaluation'].get('relation',x['historical_evaluation']['status']) for x in rows)),
                both_quotes_bound=sum(x['both_quotes_bound'] for x in rows),
                report_order_hints=dict(Counter(x['report_order_hint'] for x in plan_rows)),
                details_without_any_start=sum(not any(d['timing'][k] for k in ('event_start','measurement_start','observation_start')) for d in ends.values()),
                endpoints=ends,paid_pairs=rows,planned_pairs=plan_rows)


def read_only(root):
    path=(root/p.AREA).resolve()
    if not path.is_file():raise ValueError('Existing product registry required')
    prior=historical.replay(root)
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN')
        return audit(db,prior)


# A reviewed evidence packet is an explicit developer adjudication, not a model
# prompt or automatic classification rule. Preserve the original detail decision.
def apply_source_review(db, root, packet, *, reviewer):
    from semantic_contract import Detail
    from semantic_resolution import digest, canonical
    if packet.get('version')!='source-tracking-review-1' or packet.get('status')!='EXPLICIT_SOURCE_REVIEW_NOT_FORMAL_RESEARCH':
        raise ValueError('Unsupported source-review packet')
    if set(packet)!={'version','status','audit_sha256','endpoints','enrichments','links','qualification_notes'}:
        raise ValueError('Unknown packet fields')
    if not reviewer.strip():raise ValueError('Explicit reviewer required')
    if not db.in_transaction:raise ValueError('Explicit write transaction required')
    records={d['id']:d for i in p.product_records(db) for d in i['details']}
    reviewed=packet['endpoints']; enrich=packet['enrichments']; links=packet['links']
    if len({x['detail_id'] for x in enrich})!=len(enrich) or len({(x['earlier_id'],x['later_id']) for x in links})!=len(links):
        raise ValueError('Duplicate review target')
    fields={'event_start','event_end','measurement_start','measurement_end','observation_start','observation_end','measurement_basis','measurement_grain','measurement_origin','metric','metric_definition','unit','value','population'}
    amendments={x['detail_id']:x['set'] for x in enrich}
    used=set(amendments)|{y for x in links for y in (x['earlier_id'],x['later_id'])}
    if used!=set(reviewed) or not used<=set(records):raise ValueError('Missing or unknown review endpoints')
    hashes=set()
    for ident in sorted(used):
        if db.execute("""SELECT 1 FROM detail_evidence e LEFT JOIN integration_decision s ON s.fact_id=e.fact_id
               WHERE e.detail_id=? AND (s.status IS NULL OR s.status<>'ACCEPTED')""",(ident,)).fetchone():
            raise ValueError('Unaccepted endpoint evidence')
        expected=reviewed[ident]; current=endpoint(db,records[ident]); updated=json.loads(canonical(expected))
        patch=amendments.get(ident,{})
        if not set(patch)<=fields or any(v is None or not isinstance(v,str) or not v.strip() for v in patch.values()):raise ValueError('Invalid reviewed fields')
        for k,v in patch.items():
            group='timing' if k in expected['timing'] else 'measure'
            if expected[group][k] is not None:raise ValueError('Cannot replace existing metadata')
            updated[group][k]=v
        if current not in (expected,updated):raise ValueError('Endpoint changed since review')
        for e in current['evidence']:
            h=e['document_id']
            if h not in hashes:
                p.original_bytes(root,p.store._row(db,'document',h)['path'],h)
                hashes.add(h)
    before=p.product_metrics(db); added=0; amended=0
    with p.store.transaction(db):
        db.execute('''CREATE TABLE IF NOT EXISTS product_detail_enrichment(
            detail_id TEXT PRIMARY KEY REFERENCES detail(id), review_sha TEXT NOT NULL,
            decision_id TEXT NOT NULL REFERENCES decision(id), payload TEXT NOT NULL)''')
        for item in enrich:
            if set(item)!={'detail_id','set','reason'}:raise ValueError('Invalid enrichment fields')
            ident=item['detail_id']; patch=item['set']; old=reviewed[ident]; row=records[ident]
            if not patch or not item['reason'].strip():raise ValueError('Empty review')
            payload=dict(before=old,amendment=item,source_audit=packet['audit_sha256'])
            key=digest(payload); prior=db.execute('SELECT * FROM product_detail_enrichment WHERE detail_id=?',(ident,)).fetchone()
            if prior:
                if prior['review_sha']!=key or prior['payload']!=canonical(payload) or any(row[k]!=v for k,v in patch.items()):raise ValueError('Conflicting enrichment')
                continue
            if any(row[k] is not None for k in patch):raise ValueError('Metadata exists without this review record')
            merged={k:row[k] for k in ('kind','modality','statement',*fields)}; merged.update(patch)
            Detail.model_validate(merged)
            issuer=p.store._row(db,'initiative',row['initiative_id'])['issuer']
            evidence=[e['anchor_id'] for e in old['evidence']]
            did=p.store._decision(db,'detail-enrichment:'+ident+':'+key,issuer,reviewer,item['reason'],evidence)
            cols=sorted(patch);db.execute('UPDATE detail SET '+','.join(k+'=?' for k in cols)+' WHERE id=?',[patch[k] for k in cols]+[ident])
            db.execute('INSERT INTO product_detail_enrichment VALUES(?,?,?,?)',(ident,key,did,canonical(payload)));amended+=1
        for item in links:
            required={'earlier_id','later_id','kind','time_basis','reason','scope_reason','population_reason'}
            if not required<=set(item) or set(item)-required-{'relative_sequence'}:raise ValueError('Unknown link review fields')
            a,b=item['earlier_id'],item['later_id']; evidence=[e['anchor_id'] for k in (a,b) for e in reviewed[k]['evidence']]
            old=db.execute('SELECT origin FROM product_relation WHERE earlier_id=? AND later_id=?',(a,b)).fetchone()
            if old and old[0]!='STRICT_FOLLOWUP':raise ValueError('Do not replace migrated relation without revision')
            if db.execute('SELECT 1 FROM product_relation WHERE earlier_id=? AND later_id=?',(b,a)).fetchone():raise ValueError('Reverse relation already exists')
            p.store.add_followup(db,a,b,item['kind'],actor=reviewer,reason=item['reason'],evidence=evidence,time_basis=item['time_basis'],
                scope_verified=True,scope_reason=item['scope_reason'],population_verified=True,population_relation='SAME',population_reason=item['population_reason'],relative_sequence=item.get('relative_sequence'))
            added+=not bool(old)
        if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Foreign key violation')
    return dict(status='EXPLICIT_PRODUCT_REVIEW_NOT_FORMAL_RESEARCH',metadata_added=amended,relations_added=added,source_hashes_verified=len(hashes),before=before,after=p.product_metrics(db),paid_calls=0)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);ap.add_argument('--out',type=Path,required=True);ap.add_argument('--review-packet',type=Path);ap.add_argument('--apply-reviewed',action='store_true');x=ap.parse_args()
    root=x.root.resolve();review=None
    if x.out.exists():raise ValueError('Output already exists')
    if x.apply_reviewed != bool(x.review_packet):raise ValueError('Explicit review packet and apply flag must be supplied together')
    if x.apply_reviewed:
        packet=json.loads(x.review_packet.read_text(encoding='utf-8'))
        path=(root/p.AREA).resolve()
        if not path.is_file():raise ValueError('Existing product registry required')
        with closing(p.open_product(path)) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                ledger=list(db.execute('SELECT request_id,wire_sha,provider_id,receipt FROM semantic_proposal ORDER BY request_id'))
                review=apply_source_review(db,root,packet,reviewer='Developer explicit source review 2026-11-27')
                if ledger!=list(db.execute('SELECT request_id,wire_sha,provider_id,receipt FROM semantic_proposal ORDER BY request_id')):raise ValueError('Paid receipts changed')
                review['provider_receipts_unchanged']=len(ledger)
                review['total_relations']=db.execute('SELECT COUNT(*) FROM product_relation').fetchone()[0]
                review['strict_relations']=db.execute('SELECT COUNT(*) FROM followup').fetchone()[0]
                review['metadata_review_count']=db.execute('SELECT COUNT(*) FROM product_detail_enrichment').fetchone()[0]
                review['review_packet_sha256']=p.sha_file(x.review_packet)
                db.commit()
            except BaseException:
                db.rollback();raise
    data=read_only(root)
    if review is not None:data['source_review']=review;data['status']='EXPLICIT_PRODUCT_REVIEW_NOT_FORMAL_RESEARCH'
    from semantic_product_preview import registry_project, counts
    v=registry_project(root);data['registry_preview']={bank:counts(v,bank) for bank in ['ALL',*data['by_bank']]}
    for bank,m in [('ALL',data['metrics']),*data['by_bank'].items()]:
        expected={k:m[z] for k,z in [('documents','source_documents'),('programs','initiatives'),('followed_programs','followed_initiatives'),('details','details'),('followed_details','followed_details'),('analyzed','imported_documents')]}
        if data['registry_preview'][bank]!=expected:raise ValueError('Tracking and registry preview snapshots differ; close concurrent writers and retry free audit')
    x.out.parent.mkdir(parents=True,exist_ok=True)
    with x.out.open('x',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
    print(json.dumps({k:v for k,v in data.items() if k not in ('endpoints','paid_pairs','planned_pairs')},ensure_ascii=False,indent=2))
    print('RETURN_THIS_FILE: '+str(x.out.resolve()))

if __name__=='__main__':main()
