"""Bounded, resumable orchestration of the existing compact pipeline.

All input plans are verified before dispatch. One additional-call budget covers
all documents, not each document. No automatic approval or repeated discovery.
"""
from __future__ import annotations
import argparse, json, time, zipfile
from pathlib import Path
from analysis_pipeline import prepare, run, load_source, frozen_contract
from research_review import recover
from b2 import digest, bytes_digest
from extraction import ROOT, ResearchError, r2_registry
from jobs import r2_create_job, _r2_read, _r2_write, _worker_lock


DISPATCH_POLICY = "zero-reserve-drained-v1"


def dispatch_drained(summary, audit, delta, allowance, groups):
    """Dispatch exhaustion is distinct from research/semantic completeness.

    Caller must run with coding_reserve=0. If budget remains, every planned
    discovery must have a receipt. A full allowance may require another pass.
    """
    if delta >= allowance:
        return False
    rows = [a for a in audit if "group" in a]
    if (summary.get("dispatch_blocked") or len(rows) != groups
            or {a["group"] for a in rows} != set(range(1, groups+1))
            or any(not a.get("discovery_source") or a.get("target_units_sent") != a.get("target_units_planned") for a in rows)):
        raise ResearchError("Unused authorization with undispatched discovery; inspect ledger")
    return True


def attempts(path):
    p=path/'state.json'
    return len(_r2_read(p)['attempts']) if p.is_file() else 0


def export(root,out,archive):
    if archive.is_relative_to(out):raise ResearchError('Archive must be outside batch folder')
    manifest=_r2_read(out/'batch_manifest.json')
    archive.parent.mkdir(parents=True,exist_ok=True);tmp=archive.with_suffix('.partial.zip')
    with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for p in sorted(out.rglob('*')):
            if p.is_file() and '.worker_locks' not in p.parts:z.write(p,'batch/'+p.relative_to(out).as_posix())
        for d in manifest['documents']:
            if not d.get('source_job'):continue
            folder=root/'output/jobs'/d['source_job']
            for p in sorted(folder.rglob('*')):
                if p.is_file() and '.worker_locks' not in p.parts:z.write(p,'source_jobs/'+folder.name+'/'+p.relative_to(folder).as_posix())
    tmp.replace(archive)


def batch(root,selection,out,archive,authorize_calls,resume=False):
    root=Path(root).resolve();out=Path(out).resolve();archive=Path(archive).resolve();selection=Path(selection).resolve()
    spec=_r2_read(selection); selected=spec['documents'];limit=spec['max_additional_calls']
    if type(authorize_calls) is not int or type(limit) is not int or not 0<=authorize_calls<=limit<=400:raise ResearchError('Invalid batch authorization (maximum 400 additional attempts)')
    if not out.is_relative_to(root/'output'/'analysis') or archive.is_relative_to(out):raise ResearchError('Invalid batch/output archive path')
    registry={r['path']:r for r in r2_registry(root)}
    if not selected or len({r['path'] for r in selected})!=len(selected):raise ResearchError('Invalid batch source selection')
    for d in selected:
        if d['path'] not in registry or d['sha256']!=registry[d['path']]['file_sha256'] or bytes_digest(root/d['path'])!=d['sha256']:raise ResearchError('Registered original differs: '+d['path'])
    if not resume:
        out.mkdir(parents=True,exist_ok=False)
        _r2_write(out/'batch_manifest.json',{'selection_sha256':digest(spec),'contract':frozen_contract(),'documents':[{**d,'key':f'document_{i:02d}','source_job':None,'done_under_policy':False} for i,d in enumerate(selected,1)],'invocations':[]})
    with _worker_lock(out/'batch.sqlite3','corpus_analysis'):
        manifest=_r2_read(out/'batch_manifest.json')
        if manifest['selection_sha256']!=digest(spec) or manifest['contract']!=frozen_contract():raise ResearchError('Batch contract changed')
        if any(i.get('status')=='RUNNING' for i in manifest['invocations']):raise ResearchError('Prior invocation interrupted; audit ledger before new dispatch')
        if any(i.get('status')=='FAILED' for i in manifest['invocations']):raise ResearchError('Prior failure requires review before new dispatch')
        before=sum(attempts(out/d['key']) for d in manifest['documents']); invocation={'authorized_additional_calls':authorize_calls,'prior_attempts':before,'status':'RUNNING','new_attempts':0};manifest['invocations'].append(invocation);_r2_write(out/'batch_manifest.json',manifest)
        started=time.perf_counter()
        try:
            # The complete registry was validated once above. The selected subset
            # avoids repeatedly hashing the entire corpus for every source plan.
            subset={'version':'r2-source-registry-1','sources':[registry[d['path']] for d in selected]}
            _r2_write(out/'batch_source_registry.json',subset)
            # Preflight ALL source plans before any provider request.
            for d in manifest['documents']:
                if d['source_job'] is None:
                    job=r2_create_job(root=root,registry=out/'batch_source_registry.json',selected_paths=[d['path']],model=spec['model']);d['source_job']=job['job_id'];_r2_write(out/'batch_manifest.json',manifest)
                    p=prepare(root,d['source_job'],out/d['key'],None);d['groups']=p['total_groups'];_r2_write(out/'batch_manifest.json',manifest)
                else:
                    old,entry,_,_,_,groups=load_source(root,d['source_job']);p=_r2_read(out/d['key']/'plan.json');
                    if p['sha256']!=digest(p['plan']) or p['plan']['source_plan_sha256']!=old['plan_sha256'] or entry['registry']['path']!=d['path'] or p['plan']['contract']!=frozen_contract():raise ResearchError('Existing source plan mismatch')
            for d in manifest['documents']:
                # Older manifests used delta < allowance even when coding reserve
                # prevented discovery. Reopen once under the corrected policy.
                if d['done_under_policy'] and d.get('dispatch_policy')==DISPATCH_POLICY:continue
                d['done_under_policy']=False
                folder=out/d['key']
                while True:
                    used=sum(attempts(out/x['key']) for x in manifest['documents'])-before;remaining=authorize_calls-used
                    if remaining<=0:break
                    allowance=min(100,remaining);old_n=attempts(folder)
                    print(f"{d['key']} {d['path']} — up to {allowance} additional calls; batch remaining {remaining}",flush=True)
                    summary=run(root,folder,allowance,group_limit=d['groups'],coding_reserve=0,repair=False)
                    delta=attempts(folder)-old_n
                    if delta<0 or delta>allowance or summary['new_attempts_this_invocation']!=delta:raise ResearchError('Batch accounting differs from source ledger')
                    d['summary']=summary
                    if summary['dispatch_blocked']:raise ResearchError('Provider dispatch blocked; inspect receipts')
                    review=recover(root,folder,folder/'coding_review.json');d['mechanical_recoveries']=sum(x['status']=='RECOVERED_PENDING_SEMANTIC_REVIEW' for x in review['records'])
                    if dispatch_drained(summary,_r2_read(folder/'audit.json'),delta,allowance,d['groups']):
                        d['done_under_policy']=True;d['dispatch_policy']=DISPATCH_POLICY
                    _r2_write(out/'batch_manifest.json',manifest)
                    if d['done_under_policy']:break
                if sum(attempts(out/x['key']) for x in manifest['documents'])-before>=authorize_calls:break
            invocation['status']='FINISHED'
        except BaseException:
            invocation['status']='FAILED';raise
        finally:
            invocation['new_attempts']=sum(attempts(out/d['key']) for d in manifest['documents'])-before;invocation['wall_seconds']=time.perf_counter()-started
            if invocation['new_attempts']>authorize_calls:invocation['status']='FAILED'
            _r2_write(out/'batch_manifest.json',manifest);export(root,out,archive)
    return manifest


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--plan',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--archive',type=Path,required=True);p.add_argument('--authorize-calls',type=int,required=True);p.add_argument('--resume',action='store_true');a=p.parse_args();m=batch(ROOT,a.plan,a.out,a.archive,a.authorize_calls,a.resume);print(json.dumps(m['invocations'][-1],ensure_ascii=False,indent=2))
if __name__=='__main__':main()
