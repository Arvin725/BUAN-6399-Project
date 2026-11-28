"""Validate exact candidate lifecycle sets, not just counts. No writes or API calls."""
import json


def need(ok,msg):
    if not ok: raise ValueError(msg)


def candidate_state(db,document,group_id,*,all_ids,previously_applied,reviewing,applied=False):
    import semantic_product_store as p
    import semantic_product_decisions as d
    all_ids=set(all_ids); prior=set(previously_applied); active=set(reviewing)
    need(bool(active) and prior.isdisjoint(active) and prior|active <= all_ids,'Invalid frozen candidate inventory')
    source=set()
    for row in db.execute('SELECT payload FROM product_read_disposition WHERE document_id=?',(document,)):
        source.update(json.loads(row[0])['claim_ids'])
    need(source==all_ids,'READ candidate identity inventory changed')
    doc_ids={r[0] for r in db.execute('SELECT DISTINCT f.fact_id FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id WHERE a.document_id=?',(document,))}
    linked={r[0] for r in db.execute('SELECT fact_id FROM semantic_proposal_fact WHERE request_id=?',(group_id,))}
    need(linked==active,'Active group candidate identity changed')
    resolved=prior|(active if applied else set())
    need({r[0] for r in db.execute('SELECT fact_id FROM integration_decision')}&all_ids==resolved,'Candidate decision identity inventory changed')
    expected_pending=all_ids-resolved
    pending=set(p.pending_facts(db))&doc_ids
    need(pending==expected_pending,'Unresolved candidate identity inventory changed')
    groups=d.plan_document(db,document)
    planned=[fid for group in groups for fid in group]
    expected_plannable=all_ids-prior-active
    need(len(planned)==len(set(planned)) and set(planned)==expected_plannable,'Plannable candidate identity inventory changed')
    return dict(total=len(all_ids),resolved=len(resolved),unresolved=len(pending),in_review=0 if applied else len(active),plannable=len(planned))
