"""Immutable candidate inputs for existing review revisions; no automatic R4 approval.
No provider calls. Original bytes and historical parser payloads are checked on read.
"""
from pathlib import Path
import gzip, re
from collections import defaultdict
from models import R1ResearchSnapshot, R1_CODING_VALUES, sha256
from jobs import _r2_read, _r2_write, _r2_json, _worker_lock
from b2 import parse_cache, digest
from extraction import r2_registry

PREFIX='intake|'
VERSION='candidate-intake-1'

def complete_origins(s):
    """Explicit uncoded placeholders; no semantic inference or approval."""
    d=s.model_dump(mode='json'); used={i for c in s.commitments for i in c.origin_fact_ids}
    for f in s.facts:
        if f.kind!='COMMITMENT' or f.fact_id in used:continue
        if not f.initiative_id:raise ValueError('Unresolved commitment initiative; inspect origin')
        d['commitments'].append({'commitment_id':'intake_c_'+sha256(f.fact_id)[:24],'issuer_id':f.issuer_id,'initiative_id':f.initiative_id,'origin_fact_ids':[f.fact_id],'baseline_anchor_ids':f.anchor_ids,'scope_type':'UNDETERMINED','coding':{k:{'value':None,'status':'UNASSESSABLE','rationale':'No validated coding available at intake','anchor_ids':[]} for k in R1_CODING_VALUES},'review_status':'CANDIDATE'})
    return R1ResearchSnapshot.model_validate(d)

class Intake:
    def __init__(self,root):self.root=Path(root).resolve();self.base=self.root/'output/workspace/candidate_inputs'
    def path(self,rel):
        p=(self.root/rel).resolve()
        if not p.is_relative_to(self.root):raise ValueError('Intake path outside root')
        return p
    def folder(self,key):
        if not re.fullmatch(r'intake\|[a-f0-9]{64}',key):raise ValueError('Invalid intake key')
        return self.base/key.split('|')[1]
    def _registered(self):return {r['file_sha256']:r for r in r2_registry(self.root,self.root/'docs/source_registry.json')}
    def _cache_bindings(self,s,expected):
        rows=self._registered();result=[]
        for source in s.sources:
            h=source.file_sha256;r=rows[h]
            if (r['issuer_id'],r['source_type'])!=(source.issuer_id,source.source_type):raise ValueError('Registry attribution changed')
            found=[]
            for p in sorted((self.root/'output/jobs').glob('*/sources/'+h+'.json.gz')):
                if sha256(gzip.decompress(p.read_bytes()))==expected[h]:found.append(p)
            if not found:raise ValueError('Missing exact historical cache: '+h[:12])
            result.append({'source_sha256':h,'original':r['path'],'cache':found[0].relative_to(self.root).as_posix(),'cache_payload_sha256':expected[h]})
        return result
    def _verify(self,s,bindings):
        rows=self._registered();sources={x.file_sha256:x for x in s.sources};raw={};parsed={}
        if len(bindings)!=len(sources) or {b['source_sha256'] for b in bindings}!=set(sources):raise ValueError('Intake source inventory mismatch')
        aa=defaultdict(list)
        for a in s.anchors:aa[a.file_sha256].append(a)
        for b in bindings:
            h=b['source_sha256'];r=rows[h];source=sources[h]
            if (r['path'],r['issuer_id'],r['source_type'])!=(b['original'],source.issuer_id,source.source_type):raise ValueError('Registry attribution changed')
            p=self.path(b['original']);data=p.read_bytes();payload=gzip.decompress(self.path(b['cache']).read_bytes())
            if sha256(data)!=h or sha256(payload)!=b['cache_payload_sha256']:raise ValueError('Intake original/cache changed')
            import json
            obj=json.loads(payload)
            if obj['file_sha256']!=h:raise ValueError('Cache source mismatch')
            q=parse_cache(obj);blocks={x.block_id:x for x in q.blocks}
            for a in aa[h]:
                block=blocks.get(a.block_id)
                if not block or sha256(block.text)!=a.block_sha256 or block.locator!=a.locator or block.text[a.start:a.end]!=a.quote:raise ValueError('Intake anchor changed')
            raw[h]=data;parsed[h]=q
        return raw,parsed
    def _save(self,s,bindings,lineage):
        if any(c.review_status!='CANDIDATE' for c in s.commitments) or s.relations or s.searches or any(x.provenance!='UNVERIFIED' for x in s.sources):raise ValueError('Candidate-only input required')
        self._verify(s,bindings)
        for rel,h in lineage.get('artifacts',{}).items():
            if sha256(self.path(rel).read_bytes())!=h:raise ValueError('Audit artifact changed before intake save')
        snapshot=complete_origins(s);payload=snapshot.model_dump(mode='json');m={'version':VERSION,'snapshot_sha256':sha256(_r2_json(payload)),'original_snapshot_sha256':sha256(_r2_json(s.model_dump(mode='json'))),'bindings':bindings,'lineage':lineage}
        key=PREFIX+digest(m);p=self.folder(key)
        with _worker_lock(self.base/'catalog.sqlite3','intake_catalog'):
            if (p/'manifest.json').exists():self.read(key);return key
            p.mkdir(parents=True,exist_ok=False);_r2_write(p/'original_snapshot.json',s.model_dump(mode='json'));_r2_write(p/'snapshot.json',payload);_r2_write(p/'manifest.json',m)
        return key
    def archive(self,confirmed,*,audit=False):
        if confirmed is not True:raise ValueError('Explicit candidate intake confirmation required')
        from research_archive import load,ROOT_REL
        s,*_=load(self.root);p=self.root/ROOT_REL;prov=_r2_read(p/'baseline_cache_provenance.json');expected={h:v[0][0] for h,v in prov.items()}
        if any(len({x[0] for x in v})!=1 for v in prov.values()):raise ValueError('Ambiguous historical cache')
        lineage={'kind':'ARCHIVE_CANDIDATE','archive_manifest_sha256':sha256((p/'research_archive_manifest.json').read_bytes()),'cache_provenance_sha256':sha256((p/'baseline_cache_provenance.json').read_bytes())}
        if audit:
            from compact_audit import verify,matches_subset
            paths=defaultdict(list);reports={};errors=[];artifacts={}
            for q in sorted((self.root/'output/analysis').rglob('plan.json')):
                # Only match existing archive facts to their native single-source
                # candidate snapshot. Never create or dispatch a new run.
                folder=q.parent
                if not (folder/'candidate_snapshot.json').is_file():continue
                try:
                    local=R1ResearchSnapshot.model_validate(_r2_read(folder/'candidate_snapshot.json'))
                    if len(local.sources)==1 and matches_subset(s,local):paths[local.sources[0].file_sha256].append(folder)
                except (OSError,ValueError,RuntimeError,KeyError):continue
            for h,folders in paths.items():
                if len(folders)!=1:
                    errors.append({'source_sha256':h,'error':'Ambiguous matching native runs'});continue
                try:
                    report,local=verify(self.root,folders[0])
                    if not matches_subset(s,local):raise ValueError('Archive facts changed during audit')
                    artifacts.update(report.pop('artifacts'));reports[h]=report
                except (OSError,ValueError,RuntimeError,KeyError) as exc:errors.append({'source_sha256':h,'error':type(exc).__name__+': '+str(exc)[:240]})
            lineage.update(compact_audits=reports,audit_errors=errors,artifacts=artifacts)
        return self._save(s,self._cache_bindings(s,expected),lineage)
    def task(self,h,confirmed):
        if confirmed is not True:raise ValueError('Explicit candidate intake confirmation required')
        from compact_workspace import CompactWorkspace
        cw=CompactWorkspace(self.root);p=cw.folder(h)
        # The original invocation remains pinned even if a new invocation runs later.
        summary,s=cw.result(h)
        if summary['injected_attempts'] or not summary['provider_attempts']:raise ValueError('Test or zero-provider results cannot enter research intake')
        ticket=cw.status(h)['dispatch'];nonce=ticket['nonce'];rev=p/'app_revisions'/nonce
        if sha256((rev/'candidate_snapshot.json').read_bytes())!=summary['candidate_snapshot_sha256'] or sha256((rev/'summary.json').read_bytes())!=ticket['summary_sha256']:raise ValueError('Invocation changed during intake')
        plan,entry,_,_=cw._plan(h);cache=self.root/'output/jobs'/plan['source_job']/'sources'/f'{h}.json.gz';payload=gzip.decompress(cache.read_bytes())
        state=_r2_read(rev/'state.json');attempts=state['attempts']
        if len(attempts)!=summary['provider_attempts'] or any(a['execution_kind']!='PROVIDER' for a in attempts):raise ValueError('Intake receipt count mismatch')
        # Bind all referenced artifacts, not the mutable live snapshot.
        paths=[rev/n for n in ('candidate_snapshot.json','summary.json','state.json','audit.json')]+[p/'app_invocations'/f'{nonce}.json',p/'plan.json']
        for i,a in enumerate(attempts,1):
            request=p/'requests'/f'{i}.json';receipt=p/'receipts'/f'{i}.json';r=_r2_read(receipt)
            if a['attempt']!=i or digest(_r2_read(request))!=a['request_sha256'] or sha256(receipt.read_bytes())!=a['receipt_sha256'] or r['request_sha256']!=a['request_sha256'] or r['execution_kind']!='PROVIDER' or r['attempt']!=i:raise ValueError('Pinned invocation receipt mismatch')
            paths.extend((request,receipt))
        from compact_audit import verify,matches_subset
        report,local=verify(self.root,p,revision=rev)
        if not matches_subset(s,local):raise ValueError('Replay differs from pinned invocation')
        artifacts=report.pop('artifacts');artifacts.update({x.relative_to(self.root).as_posix():sha256(x.read_bytes()) for x in paths})
        return self._save(s,self._cache_bindings(s,{h:sha256(payload)}),{'kind':'COMPACT_PROVIDER_CANDIDATE','nonce':nonce,'artifacts':artifacts,'compact_audits':{h:report}})
    def read(self,key):
        p=self.folder(key);m=_r2_read(p/'manifest.json')
        if m['version']!=VERSION or PREFIX+digest(m)!=key:raise ValueError('Intake manifest changed')
        original=R1ResearchSnapshot.model_validate(_r2_read(p/'original_snapshot.json',expected_hash=m['original_snapshot_sha256']));s=R1ResearchSnapshot.model_validate(_r2_read(p/'snapshot.json',expected_hash=m['snapshot_sha256']))
        if s!=complete_origins(original):raise ValueError('Intake origin registry changed')
        for rel,h in m['lineage'].get('artifacts',{}).items():
            if sha256(self.path(rel).read_bytes())!=h:raise ValueError('Intake invocation artifact changed')
        raw,parsed=self._verify(s,m['bindings']);return m,s,raw,parsed
    def choices(self):
        out=[]
        for p in sorted(self.base.glob('*/manifest.json')):
            key=PREFIX+p.parent.name
            try:
                m=_r2_read(p);s=R1ResearchSnapshot.model_validate(_r2_read(p.parent/'snapshot.json',expected_hash=m['snapshot_sha256']))
                if PREFIX+digest(m)!=key:continue
                out.append({'key':key,'job_id':p.parent.name,'documents':len(s.sources),'source_hashes':[x.file_sha256 for x in s.sources],'status':'CANDIDATE_INTAKE','kind':m['lineage']['kind']})
            except (OSError,ValueError,RuntimeError,KeyError):continue
        return out
