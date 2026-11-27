"""Zero-budget replay of a native compact ledger, without changing original artifacts.
Technical replay is not semantic review, recall proof, or official-source approval.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
from analysis_pipeline import run, load_source, frozen_contract
from b2 import digest
from jobs import _r2_read
from models import R1ResearchSnapshot
from sources import summarize


def verify(root, folder, *, revision=None):
    root=Path(root).resolve(); folder=Path(folder).resolve(); rev=Path(revision).resolve() if revision else folder
    if not folder.is_relative_to(root) or not rev.is_relative_to(folder):raise ValueError('Audit path outside project')
    artifacts={}
    def pin(p):
        p=p.resolve()
        if not p.is_relative_to(root):raise ValueError('Audit artifact outside project')
        raw=p.read_bytes();artifacts[p.relative_to(root).as_posix()]=hashlib.sha256(raw).hexdigest();return raw
    en=_r2_read(folder/'plan.json');p=en['plan']
    if en['sha256']!=digest(p) or p['contract']!=frozen_contract():raise ValueError('Compact audit contract mismatch')
    old,entry,parsed,source,_,groups=load_source(root,p['source_job'])
    if old['plan_sha256']!=p['source_plan_sha256'] or p['total_groups']!=len(groups):raise ValueError('Compact source plan mismatch')
    job=root/'output/jobs'/p['source_job'];pin(job/'plan.json');pin(job/'sources'/f'{source.file_sha256}.json.gz')
    for ref in p['references']:
        for name in ('plan.json','state.json','research_snapshot.json','stage_audit.json'):pin(root/'output/jobs'/ref['job_id']/name)
    state=_r2_read(rev/'state.json');summary=_r2_read(rev/'summary.json');attempts=state['attempts'];before=len(attempts)
    if not before or summary['provider_attempts']!=before or summary['injected_attempts'] or summary['dispatch_blocked'] or summary['formal_approvals'] or summary['status']!='CANDIDATE_ONLY':raise ValueError('Not a finalized provider-only candidate ledger')
    if any(a['execution_kind']!='PROVIDER' or not a.get('receipt_sha256') for a in attempts):raise ValueError('Uncertain or non-provider receipt')
    snap=R1ResearchSnapshot.model_validate(_r2_read(rev/'candidate_snapshot.json',expected_hash=summary['candidate_snapshot_sha256']))
    if len(snap.sources)!=1 or snap.sources[0].file_sha256!=source.file_sha256:raise ValueError('Candidate source mismatch')
    if summary['active_group_limit']!=state.get('group_limit') or summary['planned_groups']!=len(p['tasks']):raise ValueError('Candidate group limit mismatch')
    prior_audit=_r2_read(rev/'audit.json')
    with TemporaryDirectory(prefix='bankai_audit_') as d:
        out=Path(d)
        def copy(src,name):
            dest=out/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(pin(src))
        copy(folder/'plan.json','plan.json');copy(rev/'state.json','state.json')
        for name in ('summary.json','candidate_snapshot.json','audit.json'):pin(rev/name)
        if p['archive_sha256']:copy(folder/'historical_staged.zip','historical_staged.zip')
        for i,a in enumerate(attempts,1):
            if a['attempt']!=i:raise ValueError('Receipt sequence mismatch')
            for kind in ('requests','receipts'):copy(folder/kind/f'{i}.json',f'{kind}/{i}.json')
        actual=run(root,out,0,group_limit=summary['active_group_limit'])
        if actual['new_attempts_this_invocation'] or actual['provider_attempts']!=before or actual['candidate_snapshot_sha256']!=summary['candidate_snapshot_sha256'] or actual['dispatch_blocked']:raise ValueError('Zero-budget replay failed to reproduce snapshot')
        if _r2_read(out/'state.json')['attempts']!=attempts:raise ValueError('Replay ledger changed')
        audit=_r2_read(out/'audit.json');records=_r2_read(out/'candidate_records.json')
        # Error wording varies by validation-library version; the substantive
        # group accounting and reconstructed snapshot must agree.
        fields=('group','discovery_status','discovery_source','target_units_sent','target_units_planned','discovery_candidates','classified','pending_classification','status')
        def core(rows):return [{k:r.get(k) for k in fields} for r in rows if 'group' in r]
        if core(audit)!=core(prior_audit):raise ValueError('Replay group accounting differs')
        if revision is None and (folder/'candidate_records.json').is_file():
            pin(folder/'candidate_records.json')
            if _r2_read(folder/'candidate_records.json')!=records:raise ValueError('Replay candidate records differ')
    rows={r['group']:r for r in audit if 'group' in r}
    if len(rows)!=len(core(audit)) or set(rows)!=set(p['tasks'][:summary['active_group_limit']]):raise ValueError('Invalid group inventory')
    unresolved=[i for i in range(1,len(groups)+1) if i not in rows or rows[i]['status']!='RESPONSE_ACCOUNTED_NOT_RECALL_PROOF' or not rows[i]['discovery_source'] or rows[i]['target_units_sent']!=rows[i]['target_units_planned']]
    sent=sum(bool(r['discovery_source']) for r in rows.values());accounted=len(groups)-len(unresolved)
    if accounted!=summary['accounted_groups']:raise ValueError('Accounted-group mismatch')
    rejects=[]
    for r in records:
        if r['status']=='MODEL_REJECTED_PENDING_REVIEW':
            if len(r['rejection'])!=1:raise ValueError('Unexpected rejected-candidate shape')
            rejects.append({'candidate_id':r['candidate_id'],'anchor_ids':r['anchor_ids'],'model_rationale':r['rejection'][0]['rationale']})
    failures=[{'stage':'compact_discovery_or_classification','group':i,'error':'Unresolved or undispatched group'} for i in unresolved]
    return {'source_sha256':source.file_sha256,'issuer_id':source.issuer_id,'source_type':source.source_type,'snapshot_sha256':summary['candidate_snapshot_sha256'],'technical_replay_verified':True,'groups':len(groups),'dispatched_groups':sent,'accounted_groups':accounted,'unresolved_groups':unresolved,'validation_failures':failures,'visual_pages':sorted(set(parsed.visual_review_pages+parsed.layout_fallback_pages)),'unresolved_pages':summarize(parsed.pages)['unresolved_pages'] if parsed.pages else [],'rejected_candidates':rejects,'pending_classification':sum(r['status']=='UNCLASSIFIED' for r in records),'discovery_errors':sum(len(r.get('discovery_errors',[])) for r in audit),'coding_errors':sum('coding_error' in r for r in audit),'provider_attempts':before,'historical_provider_receipts_verified':actual['historical_provider_receipts_verified'],'original_publication':source.publication.model_dump(mode='json') if source.publication else None,'artifacts':artifacts},snap


def matches_subset(archive,local):
    """Bind the same extracted facts, not additional recovered coding."""
    h=local.sources[0].file_sha256
    aa={x.anchor_id:x for x in archive.anchors}; src_ids={x.anchor_id for x in archive.anchors if x.file_sha256==h}
    facts={f.fact_id:f for f in archive.facts if set(f.anchor_ids)&src_ids}
    return (facts=={f.fact_id:f for f in local.facts} and all(aa.get(a.anchor_id)==a for a in local.anchors) and any(s.file_sha256==h and s.issuer_id==local.sources[0].issuer_id and s.source_type==local.sources[0].source_type for s in archive.sources))
