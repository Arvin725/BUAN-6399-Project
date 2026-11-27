"""R6: source-blind annotation packets, common-engine scoring and free diagnostics.
No paid model, no implicit download, no research approval or database writes.
"""
from __future__ import annotations
import argparse
from collections import Counter
from contextlib import closing
from datetime import date
from importlib.metadata import version, PackageNotFoundError
import json, math, re, sys
from pathlib import Path
from evaluation import digest, literal, metrics, maximum_pairs, r1_gold_gate, R1_GOLD_POLICY, CODE
from extraction import r2_registry, r2_read_registered, r2_groups, r2_source_record, prepare
from models import R1ResearchSnapshot, R1_CODING_VALUES, audit_batch, sha256
from integrity import write_json
from issuers import labels, entries, context, legal_norm
from jobs import _r2_folder, _r2_read, _r2_write, _r2_read_plan, _r2_restore_source, r2_job_status, r2_attempt_summary
from tracking import _readonly, _read_snapshots

ROOT=Path(__file__).resolve().parents[1]
VERSION='r6-quality-1'
KINDS={'COMMITMENT','DEPLOYMENT','CAPABILITY','ADOPTION','OPERATIONAL_VALUE','FINANCIAL_VALUE','ADVERSE_EVENT','CONTEXT','AMBIGUOUS'}
OUTCOMES=KINDS-{'COMMITMENT','CONTEXT','AMBIGUOUS','CAPABILITY'}
DIRECTIONS={'POSITIVE','NEGATIVE','MIXED','NEUTRAL','UNKNOWN'}
MODALITIES={'PROSPECTIVE','OBSERVED','CONDITIONAL','UNCLEAR'}
FIELDS=('investment_type','stated_goal','delivery_timeframe')

def need(ok,msg):
    if not ok: raise ValueError(msg)

def read(path): return json.loads(Path(path).read_text(encoding='utf-8'))
def fingerprint(value): return {**value,'sha256':digest(value)}
def check_fingerprint(value):
    need(value.get('sha256')==digest({k:v for k,v in value.items() if k!='sha256'}),'Manifest changed')

def norm(s): return literal(s).casefold()
def page_of(s):
    m=re.search(r'(?:第\s*(\d+)\s*頁|(?:PDF\s*)?[Pp]age\s+(\d+))',s or '')
    return int(m.group(1) or m.group(2)) if m else None

def manifest(root,*,historical_hashes,heldout_hashes=None):
    root=Path(root); hist=set(historical_hashes); rows=r2_registry(root)
    known={r['file_sha256'] for r in rows}; need(hist<=known,'Historical file not registered')
    hold=known-hist if heldout_hashes is None else set(heldout_hashes)
    need(hold<=known-hist and bool(hold),'Held-out candidates overlap historical analysis or empty')
    docs=[{'sha256':r['file_sha256'],'path':r['path'],'issuer_id':r['issuer_id'],'source_type':r['source_type'],'fiscal_year':r['fiscal_year'],
        'split':'HELD_OUT_CANDIDATE' if r['file_sha256'] in hold else 'DEVELOPMENT'} for r in rows]
    return fingerprint({'version':VERSION,'policy_version':R1_GOLD_POLICY['version'],'scope':'WHOLE_DOCUMENTS_TEXT_AND_VISUAL_REVIEW','documents':docs,
        'historical_hashes':sorted(hist),'heldout_status':'CANDIDATE_ONLY; freeze before model runs and certify prior exposure independently'})

def selected(man,split):
    check_fingerprint(man);need(man['version']==VERSION,'Wrong quality version')
    need(split in {'DEVELOPMENT','HELD_OUT_CANDIDATE'},'Unknown split')
    docs=[d for d in man['documents'] if d['split']==split];need(bool(docs),'No source documents')
    need(len({d['sha256'] for d in docs})==len(docs),'Duplicate source')
    return docs

def originals(root,man,split):
    root=Path(root); by={r['file_sha256']:r for r in r2_registry(root)};out={}
    for d in selected(man,split):
        r=by.get(d['sha256']);need(r and r['issuer_id']==d['issuer_id'],'Original or issuer changed')
        p=r2_read_registered(root,r);out[d['sha256']]=(r,p)
    return out

def prepare_packet(root,man,split,out):
    """Reviewer packet contains raw-source text only; never prior AI or seed labels."""
    src=originals(root,man,split);out=Path(out);out.mkdir(parents=True,exist_ok=False)
    write_json(out/'scope.json',man);(out/'source_text').mkdir()
    docs=[]
    for h,(row,p) in src.items():
        (out/'source_text'/f'{h}.txt').write_text(row['path']+'\n\n'+'\n\n'.join(f'[{b.locator}] {b.text}' for b in p.blocks),encoding='utf-8')
        docs.append({'document_sha256':h,'text_review_complete':False,'visual_review_complete':False,'reviewed_pages':[],
            'visual_pending_pages':p.visual_review_pages,'layout_pending_pages':p.layout_fallback_pages,'notes':'','facts':[]})
    body={'scope_sha256':man['sha256'],'split':split,'reviewer_id':'','blind_to_predictions':False,'documents':docs,'pairs_review_complete':False,'pairs':[]}
    for name in ('reviewer_A.json','reviewer_B.json'):write_json(out/name,body)
    return {'documents':len(src),'api_calls':0,'status':'ANNOTATION_REQUIRED'}

def locate_snippet(parsed,quote,page):
    # Cross-parser stable whitespace normalization, not fuzzy similarity. A page
    # with multiple occurrences requires a more discriminating source quotation.
    q=literal(quote);need(len(q)>=12,'Use a discriminating source quotation (>=12 chars)')
    blocks=[b for b in parsed.blocks if b.page==page] if page is not None else parsed.blocks
    need(bool(blocks),'Source page missing')
    text=literal(' '.join(b.text for b in blocks))
    need(text.count(q)==1,'Quote not unique and contiguous in declared original page/document')
    return True

def visual_crop(root,row,page,bbox):
    import pymupdf
    need(type(page) is int and page>0 and isinstance(bbox,list) and len(bbox)==4 and all(type(x) in (int,float) and math.isfinite(x) for x in bbox),'Invalid visual crop locator')
    raw=(Path(root)/row['path']).read_bytes();need(sha256(raw)==row['file_sha256'],'Visual source changed')
    with pymupdf.open(stream=raw,filetype='pdf') as pdf:
        need(page<=len(pdf),'Visual page outside source');p=pdf[page-1];r=pymupdf.Rect(bbox)
        need(not r.is_empty and p.rect.contains(r),'Visual crop outside page')
        return p.get_pixmap(dpi=150,clip=r,alpha=False).tobytes('png')


def validate_fact(f,h,row,p,*,root=None):
    need(set(f)=={'id','initiative','aliases','kind','modality','direction','anchors','coding','fields','rationale'},'Invalid gold fact fields')
    need(isinstance(f['id'],str) and f['id'].strip() and f['kind'] in KINDS and f['modality'] in MODALITIES and f['direction'] in DIRECTIONS,'Invalid fact labels')
    need(isinstance(f['initiative'],str) and f['initiative'].strip() and isinstance(f['aliases'],list) and all(isinstance(x,str) and x.strip() for x in f['aliases']),'Initiative needs label (including descriptive unnamed label)')
    need(isinstance(f['anchors'],list) and bool(f['anchors']),'Gold needs source quotes')
    for a in f['anchors']:
        need(((type(a['page']) is int and a['page']>0) if p.pages else a['page'] is None),'Invalid source locator')
        if set(a)=={'page','quote'}:locate_snippet(p,a['quote'],a['page'])
        else:
            need(set(a)=={'page','quote','bbox','render_sha256','kind'} and a['kind']=='VISUAL' and root is not None and p.pages,'Invalid visual anchor')
            need(isinstance(a['quote'],str) and a['quote'].strip(),'Manual visual transcription required')
            png=visual_crop(root,row,a['page'],a['bbox']);need(sha256(png)==a['render_sha256'],'Visual crop receipt changed; review under recorded renderer version')
    need(len({(a['page'],literal(a['quote'])) for a in f['anchors']})==len(f['anchors']),'Duplicate anchor')
    need(isinstance(f['rationale'],str) and f['rationale'].strip(),'Rationale required')
    need(f['kind']!='COMMITMENT' or f['modality'] in {'PROSPECTIVE','CONDITIONAL'},'Commitment cannot be observed')
    need(f['direction']=='UNKNOWN' or (f['modality']=='OBSERVED' and f['kind'] in {'OPERATIONAL_VALUE','FINANCIAL_VALUE','ADVERSE_EVENT'}),'Unsupported value direction')
    if f['kind']=='COMMITMENT':
        need(set(f['coding'])==set(R1_CODING_VALUES) and set(f['fields'])==set(FIELDS),'All baseline fields required')
        for k,v in f['coding'].items():
            need(v is None or (type(v) is type(R1_CODING_VALUES[k][0]) and v in R1_CODING_VALUES[k]),'Invalid code '+k)
        need(all(v is None or isinstance(v,str) and v.strip() for v in f['fields'].values()),'Invalid descriptive field')
    else:need(f['coding'] is None and f['fields'] is None,'Only commitment has baseline coding')
    return {**f,'document_sha256':h,'issuer_id':row['issuer_id']}

def validate_review(root,man,review,*,require_blind=True,source_cache=None):
    split=review['split'];src=source_cache if source_cache is not None else originals(root,man,split)
    need(review['scope_sha256']==man['sha256'] and isinstance(review['reviewer_id'],str) and review['reviewer_id'].strip(),'Review identity/scope missing')
    need(not require_blind or review['blind_to_predictions'] is True,'Blind independent review not attested')
    ds=review['documents'];need(len(ds)==len(src) and {d['document_sha256'] for d in ds}==set(src),'Review every source exactly once')
    facts=[]
    for d in ds:
        h=d['document_sha256'];row,p=src[h];pages=list(range(1,len(p.pages)+1))
        need(d['text_review_complete'] is True and d['visual_review_complete'] is True and d['reviewed_pages']==pages and isinstance(d['notes'],str) and d['notes'].strip(),'Incomplete document review: '+row['path'])
        facts.extend(validate_fact(f,h,row,p,root=root) for f in d['facts'])
    ids={f['id'] for f in facts};need(len(ids)==len(facts),'Duplicate fact IDs')
    factmap={f['id']:f for f in facts};pairs=review['pairs']; seen=set()
    for pair in pairs:
        need(set(pair)=={'origin','followup','identity','direct','rationale'},'Invalid gold pair')
        a,b=pair['origin'],pair['followup'];need(a in ids and b in ids and a!=b and (a,b) not in seen,'Invalid/duplicate pair')
        need(factmap[a]['kind']=='COMMITMENT' and factmap[a]['issuer_id']==factmap[b]['issuer_id'],'Gold pair must be same issuer and commitment-origin')
        need(pair['identity'] in {'SAME','RELATED','DIFFERENT','UNRESOLVED'} and type(pair['direct']) is bool and (not pair['direct'] or pair['identity']=='SAME') and bool(pair['rationale'].strip()),'Invalid identity/direct judgement')
        seen.add((a,b))
    # A negative pair is not inferred merely because it was not reviewed.
    universe={(a['id'],b['id']) for a in facts if a['kind']=='COMMITMENT' for b in facts if a['id']!=b['id'] and a['issuer_id']==b['issuer_id'] and b['kind'] in OUTCOMES and b['modality']=='OBSERVED'}
    need(review['pairs_review_complete'] is True and seen==universe,'Pair review not complete or pair universe differs')
    return facts

def freeze_gold(root,man,a,b,final,*,rationale,heldout_attested):
    need(a['split']==b['split']==final['split'],'Mixed split')
    reviewers=[x['reviewer_id'].strip() for x in (a,b,final)];need(len(set(reviewers))==3,'Two independent reviewers and distinct adjudicator required')
    need(isinstance(rationale,str) and rationale.strip(),'Adjudication rationale required')
    src=originals(root,man,a['split'])
    for x in (a,b,final):validate_review(root,man,x,source_cache=src,require_blind=x is not final)
    need(type(heldout_attested) is bool,'Held-out attestation required')
    # Freeze the independent reviews, not merely a boolean supplied to the scorer.
    return fingerprint({'version':VERSION,'scope_sha256':man['sha256'],'split':a['split'],'review_a':a,'review_b':b,'adjudicated':final,
        'adjudication_rationale':rationale,'heldout_attested':heldout_attested,'api_calls':0})

def fact_compatible(g,p):
    if not p['eligible'] or g['document_sha256']!=p['document_sha256'] or g['issuer_id']!=p['issuer_id'] or g['kind']!=p['kind']:return False
    if norm(p.get('initiative')) not in {norm(x) for x in [g['initiative'],*g['aliases']]}:return False
    # Every minimal gold span must appear in one or more source-grounded prediction spans.
    for a in g['anchors']:
        if a.get('kind')=='VISUAL':
            if not any(b.get('kind')=='VISUAL' and a['page']==b['page'] and a['render_sha256']==b.get('render_sha256') and literal(a['quote']) in literal(b['quote']) for b in p['anchors']):return False
        elif not any(a['page']==b['page'] and literal(a['quote']) in literal(b['quote']) for b in p['anchors']):return False
    return True

def score(gold,pred,*,pair_gold=(),pair_pred=(),judgements=None):
    """Strict one-to-one matches; coding counts every gold commitment, including misses."""
    g=[x for x in gold if x['kind'] not in {'CONTEXT','AMBIGUOUS'}];p=[x for x in pred if x['kind'] not in {'CONTEXT','AMBIGUOUS'}]
    need(len({x['id'] for x in g})==len(g) and len({x['id'] for x in p})==len(p),'Duplicate fact IDs')
    pairs=maximum_pairs(g,p,fact_compatible);by={g[i]['id']:p[j] for i,j in pairs}; reverse={p[j]['id']:g[i]['id'] for i,j in pairs}
    def strata(test):
        gi={i for i,x in enumerate(g) if test(x)};pi={j for j,x in enumerate(p) if test(x)};tp=sum(i in gi and j in pi for i,j in pairs)
        return {'tp':tp,'fp':len(pi)-tp,'fn':len(gi)-tp}
    counts={'commitment_extraction':strata(lambda x:x['kind']=='COMMITMENT'),
            'outcome_extraction':strata(lambda x:x['kind'] in OUTCOMES and x['modality']=='OBSERVED'),
            'positive_value':strata(lambda x:x['direction']=='POSITIVE'),
            'negative_value':strata(lambda x:x['direction']=='NEGATIVE'),
            'progress_only':strata(lambda x:x['kind'] in {'DEPLOYMENT','ADOPTION'} and x['modality']=='OBSERVED')}
    # Score pair decisions against independently adjudicated pairs. Any predicted
    # positive pair outside the reviewed universe is reported, not silently dropped.
    for metric,positive_g,positive_p in [('identity_resolution',lambda x:x['identity']=='SAME',lambda x:x['identity']=='SAME'),('direct_matching',lambda x:x['direct'],lambda x:x['direct'])]:
        gs={(x['origin'],x['followup']) for x in pair_gold if positive_g(x)}
        ps={(reverse.get(x['origin'],'unmatched:'+x['origin']),reverse.get(x['followup'],'unmatched:'+x['followup'])) for x in pair_pred if positive_p(x)}
        counts[metric]={'tp':len(gs&ps),'fp':len(ps-gs),'fn':len(gs-ps)}
    commitments=[x for x in g if x['kind']=='COMMITMENT'];accuracy={}
    for k in CODE:
        accuracy['coding_'+k]={'correct':sum(x['id'] in by and by[x['id']].get('coding') is not None and k in by[x['id']]['coding'] and by[x['id']]['coding'][k]==x['coding'][k] for x in commitments),'total':len(commitments)}
    # Semantic descriptive fields and summaries need independent per-instance
    # judgments. Missing outputs are errors; unreviewed present outputs are unknown.
    judgements=judgements or {};unknown={}
    for k in (*('field_'+f for f in FIELDS),'summary_zh','summary_en'):
        expected=commitments if k.startswith('field_') else g
        correct=0;missing=[];unknown_ids=[]
        for x in expected:
            pred_row=by.get(x['id']);value=(pred_row.get('fields') or {}).get(k[6:]) if pred_row and k.startswith('field_') else (pred_row or {}).get(k)
            expected_value=x['fields'][k[6:]] if k.startswith('field_') else 'summary required'
            if pred_row is None or (value is None and expected_value is not None):missing.append(x['id']);continue
            if k.startswith('field_') and expected_value is None:
                correct+=int(value is None);continue
            j=judgements.get(k,{}).get(x['id'])
            if type(j) is not bool:unknown_ids.append(x['id']);continue
            correct+=int(j)
        if unknown_ids:unknown[k]=unknown_ids
        else:accuracy[k]={'correct':correct,'total':len(expected)}
    return {'count_results':counts,'metrics':{k:metrics(**v) for k,v in counts.items()},'accuracy_results':accuracy,'unreviewed_semantic_fields':unknown,
        'pairs':[{'gold':g[i]['id'],'prediction':p[j]['id']} for i,j in pairs],
        'missed_gold':[x['id'] for i,x in enumerate(g) if i not in {a for a,b in pairs}],
        'extra_predictions':[x['id'] for j,x in enumerate(p) if j not in {b for a,b in pairs}],
        'critical_observations':{'source_anchor_unverified':sum(not x['eligible'] and x.get('source_invalid',False) for x in p)},
        'limitation':'Strict source/identity/type matching; semantic equivalence, critical errors, pair universe and completeness require independent adjudication.'}

def export_legacy(root,man,split,db,job_ids=None):
    src=originals(root,man,split); rows=[];runs=[]; covered=set(); pairs=[]
    issuer_aliases={legal_norm(name):key for key,v in entries(root).items() for name in [v['name'],*v['aliases']]} 
    with _readonly(Path(db)) as c: batches=_read_snapshots(c)
    for job,rev,status,batch,h in batches:
        if job_ids is not None and job not in job_ids:continue
        docs={d.document_id:d for d in batch.documents if d.file_sha256 in src}
        if not docs:continue
        need(not ({d.file_sha256 for d in docs.values()}&covered),'Choose one legacy job per original, not best-of-many results')
        covered.update(d.file_sha256 for d in docs.values() if d.analysis_scope is None)
        runs.append({'job':job,'revision':rev,'status':status,'snapshot_sha256':h})
        ids={i.initiative_id:i for i in batch.initiatives};codes={x.evidence_id:x for x in batch.coding}
        keys=set()
        for e in batch.evidence:
            if e.document_id not in docs:continue
            d=docs[e.document_id];row,p=src[d.file_sha256];i=ids.get(e.initiative_id);page=page_of(e.source_locator)
            kind={'OPERATIONAL_OUTCOME':'OPERATIONAL_VALUE','FINANCIAL_OUTCOME':'FINANCIAL_VALUE'}.get(e.evidence_type.value,e.evidence_type.value)
            text=literal(' '.join(b.text for b in p.blocks if b.page==page))
            valid=bool(text and literal(e.verbatim_quote) in text and (not p.pages or page is not None))
            code=codes.get(e.evidence_id);coding=None
            if code:
                coding={k:getattr(code,k) for k in CODE};coding['rollout']={'PILOT':'PILOT_ONLY','PHASED':'PHASED'}.get(code.rollout.value)
            predicted_issuer=issuer_aliases.get(legal_norm(i.bank_name or ''),'UNRESOLVED') if i else 'UNRESOLVED'
            key=job+':'+e.evidence_id;keys.add(e.evidence_id)
            rows.append(dict(id=key,document_sha256=d.file_sha256,issuer_id=predicted_issuer,source_issuer_id=row['issuer_id'],initiative=i.canonical_name if i else '',kind=kind,
                modality='PROSPECTIVE' if kind=='COMMITMENT' else 'OBSERVED' if kind in OUTCOMES else 'UNCLEAR',direction='UNKNOWN',
                anchors=[{'page':page,'quote':e.verbatim_quote}],coding=coding,fields=None,eligible=valid and predicted_issuer==row['issuer_id'] and e.product_attribution_status.value!='CONTRADICTED',source_invalid=not valid,
                legacy_attribution=e.product_attribution_status.value))
        # Legacy links are advisory and do not provide the R1 identity/direct contract.
    return fingerprint({'engine':'LEGACY','scope_sha256':man['sha256'],'split':split,'runs':runs,'covered_hashes':sorted(covered),'facts':rows,'pairs':pairs,
        'unsupported':['identity_resolution','direct_matching','positive_value','negative_value',*('field_'+f for f in FIELDS),'summary_zh','summary_en'],
        'coverage_verified':False,'note':'Historical snapshots are development diagnostics only; fresh matched-scope legacy runs need their own coverage and configuration receipt.'})


def export_r2(root,man,split,job_ids):
    from analytics import r4_load_evidence
    from retrieval import merge_snapshots
    src={d['sha256']:d for d in selected(man,split)};rows=[];runs=[];covered=set();snapshots=[]
    for job in job_ids:
        folder=_r2_folder(root,job);plan=_r2_read_plan(folder);state=r2_job_status(job,root=root)
        need(state['status']=='PRELIMINARY','R2 job not completed');audit=_r2_read(folder/'stage_audit.json',expected_hash=state.get('stage_audit_sha256'));need(audit['full_target_scan_completed'] is True,'R2 scan incomplete');need(not audit.get('validation_failures'),'R2 has unresolved stage validation failures; use preliminary case report');need(not audit.get('replay_origin'),'Reused development outputs are not eligible for formal benchmark export')
        snap=R1ResearchSnapshot.model_validate(_r2_read(folder/'research_snapshot.json',expected_hash=state['snapshot_sha256']))
        snapshots.append(snap)
        plan_groups={};source_blocks={};raws={}
        for entry in plan['sources']:
            h=entry['registry']['file_sha256'];need(h in src and h not in covered,'R2 scope mismatch or overlapping jobs')
            p,_,_,groups=_r2_restore_source(root,folder,entry);covered.add(h)
            source_blocks[h]={b.block_id:b for b in p.blocks};raws[h]=(Path(root)/entry['registry']['path']).read_bytes()
            for g in groups:plan_groups[g['group_id']]=h
        groups=audit['groups'];need(len(groups)==len(plan_groups) and {g['group_id']:g['file_sha256'] for g in groups}==plan_groups and all(set(g['target_segment_ids'])==set(g['scanned_segment_ids']) for g in groups),'R2 stage coverage mismatch')
        anchors={a.anchor_id:a for a in snap.anchors};initiatives={i.initiative_id:i for i in snap.initiatives};com={}
        for c in snap.commitments:
            for fid in c.origin_fact_ids:com.setdefault(fid,[]).append(c)
        for f in snap.facts:
            aa=[anchors[k] for k in f.anchor_ids];hs={a.file_sha256 for a in aa};need(len(hs)==1 and hs<=covered,'R2 fact source outside plan');h=next(iter(hs));valid=True;spans=[]
            for a in aa:
                b=source_blocks.get(h,{}).get(a.block_id);valid=valid and bool(b and a.verify(raws[h],b.text,b.block_id,b.locator));spans.append({'page':page_of(a.locator),'quote':a.quote})
            i=initiatives.get(f.initiative_id);cs=com.get(f.fact_id,[]);c=cs[0] if len(cs)==1 else None
            rows.append(dict(id=job+':'+f.fact_id,document_sha256=h,issuer_id=f.issuer_id,initiative=i.label if i else '',kind=f.kind,modality=f.modality,direction=f.value_direction,anchors=spans,eligible=valid,source_invalid=not valid,
                coding={k:v.value for k,v in c.coding.items()} if c else None,fields={k:getattr(c,k) for k in FIELDS} if c else None))
        runs.append({'job':job,'snapshot_sha256':state['snapshot_sha256'],'plan_sha256':plan['plan_sha256'],'model':plan.get('model'),'api_attempts':state['api_attempts']})
    need(bool(snapshots),'Select at least one completed R2 job')
    r4_load_evidence(merge_snapshots(snapshots),[(root,j) for j in job_ids],[],registry_root=root)
    return fingerprint({'engine':'R2','scope_sha256':man['sha256'],'split':split,'runs':runs,'covered_hashes':sorted(covered),'facts':rows,'pairs':[],
        'unsupported':['identity_resolution','direct_matching','summary_zh','summary_en'],'coverage_verified':covered==set(src),'note':'R2 model output only; R3 pair judgments and R5 summaries not yet included. No automatic quality pass.'})


def compare(man,gold,legacy,new,review=None):
    for x in (man,gold,legacy,new):check_fingerprint(x)
    need(legacy['engine']=='LEGACY' and new['engine']=='R2','Expected legacy and R2 prediction bundles')
    need(gold['scope_sha256']==legacy['scope_sha256']==new['scope_sha256']==man['sha256'] and gold['split']==legacy['split']==new['split'],'Different evaluation scopes')
    expected={x['sha256'] for x in selected(man,gold['split'])};final=gold['adjudicated'];docs={x['sha256']:x for x in selected(man,gold['split'])}
    facts=[{**f,'document_sha256':d['document_sha256'],'issuer_id':docs[d['document_sha256']]['issuer_id']} for d in final['documents'] for f in d['facts']]
    results={}
    for bundle in (legacy,new):
        name=bundle['engine'];r=score(facts,bundle['facts'],pair_gold=final['pairs'],pair_pred=bundle['pairs'])
        for k in bundle['unsupported']:
            r['count_results'].pop(k,None);r['metrics'].pop(k,None);r['accuracy_results'].pop(k,None)
        r['unsupported']=bundle['unsupported'];r['covered_all']=set(bundle['covered_hashes'])==expected;results[name]=r
    # No independent outcome/summary/pair judgment is supplied by these adapters.
    # No release pass on historical or partial engine output, even if extraction scores look good.
    r=results[new['engine']]
    gate=r1_gold_gate(count_results=r['count_results'],accuracy_results=r['accuracy_results'],critical_errors={},held_out=gold['split']=='HELD_OUT_CANDIDATE' and gold['heldout_attested'],independent_adjudication=True,complete_source_review=True,frozen_comparison=False)
    return {'results':results,'quality_gate':gate,'fair_comparison_ready':False,'api_calls':0,'limitation':'Historical development outputs and R2-only outputs are diagnostic, not a full R1–R5 matched-scope benchmark. Frozen same-model runs, R3/R5 outputs and independent critical-error judgments remain required.'}


def visual_packet(root,index,out):
    import pymupdf
    root=Path(root);out=Path(out);out.mkdir(parents=True,exist_ok=False);rows=[]
    by={r['file_sha256']:r for r in r2_registry(root)}
    from itertools import groupby
    check_fingerprint(index)
    unique={(x['sha256'],x['page']):x for x in [*index['pages'],*index.get('additional_layout_review_pages',[])]}
    for h,group in groupby(sorted(unique.values(),key=lambda x:x['sha256']),key=lambda x:x['sha256']):
        row=by[h];raw=(root/row['path']).read_bytes();need(sha256(raw)==h,'Visual original changed')
        with pymupdf.open(stream=raw,filetype='pdf') as pdf:
            for item in group:
                p=pdf[item['page']-1];png=p.get_pixmap(dpi=150,alpha=False).tobytes('png');name=f'{h[:16]}_p{item["page"]}.png';(out/name).write_bytes(png)
                rows.append({**item,'image':name,'image_sha256':sha256(png),'reviewer':'','decision':'PENDING','rationale':'','additional_evidence':[]})
    write_json(out/'review.json',{'status':'PENDING_REVIEW','pages':rows,'api_calls':0});return {'pages':len(rows),'api_calls':0}


def audit_release(root):
    root=Path(root);man=read(root/'docs/gold_scope.json');check_fingerprint(man);vis=read(root/'docs/visual_triage.json');check_fingerprint(vis);dates=read(root/'docs/publication_date_candidates.json');check_fingerprint(dates)
    reg={r['file_sha256']:r for r in r2_registry(root)}
    need(all(x['sha256'] in reg and reg[x['sha256']]['issuer_id']==x['issuer_id'] for x in man['documents']),'Gold original changed')
    need(all(x['sha256'] in reg and x['status']=='PENDING_FULL_REVIEW' for x in [*vis['pages'],*vis.get('additional_layout_review_pages',[])]),'Visual manifest invalid')
    need(all(x['sha256'] in reg and x['formal_publication_verified'] is False for x in dates['documents']),'Date candidate not verified')
    draft=read(root/'docs/development_annotations.json');check_fingerprint(draft);need(draft['status']=='DRAFT_NOT_GOLD','Draft misclassified');cache={}
    for x in draft['facts']:
        h=x['document_sha256'];need(h in {d['sha256'] for d in selected(man,'DEVELOPMENT')},'Held-out contamination')
        if h not in cache:cache[h]=r2_read_registered(root,reg[h])
        validate_fact({k:v for k,v in x.items() if k not in {'document_sha256','issuer_id'}},h,reg[h],cache[h])
    return {'passed':True,'development_documents':len(selected(man,'DEVELOPMENT')),'heldout_candidates':len(selected(man,'HELD_OUT_CANDIDATE')),'draft_facts':len(draft['facts']),'visual_triage_pages':len(vis['pages']),'additional_layout_review_pages':len(vis.get('additional_layout_review_pages',[])),
        'annual_dates_pending':len(dates['documents']),'sec_date_candidates':sum(x.get('sec_filing_date') is not None for x in dates['documents']),'quality_status':'INSUFFICIENT_NOT_RUN','environment':{'python':sys.version.split()[0],'pymupdf':version('pymupdf')},'api_calls':0}


# The pinned CPU snapshot is intentionally partial: optional ONNX/OpenVINO
# exports, documentation and other repository files are not needed for inference.
EMBEDDING_REPO = 'sentence-transformers/all-MiniLM-L6-v2'
EMBEDDING_REVISION = '94ea1512acaefbfe2e255b2d2ea4bf0d9d7b3dc3'
EMBEDDING_WEIGHT_SHA256 = '53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db'
EMBEDDING_DOWNLOAD_PATTERNS = ('*.json', 'vocab.txt', 'model.safetensors')


def resolve_pinned_embedding(*, download=False):
    """Find the exact cached weight file without requiring a complete Hub repo.

    LocalEmbedding subsequently loads the snapshot directory in local-only mode;
    its real inference smoke test is the check of required model components.
    Do not resolve the weight symlink itself: its parent would be the blob cache.
    """
    if download:
        from huggingface_hub import snapshot_download
        directory = Path(snapshot_download(repo_id=EMBEDDING_REPO,
            revision=EMBEDDING_REVISION, allow_patterns=list(EMBEDDING_DOWNLOAD_PATTERNS), token=False))
    else:
        from huggingface_hub import try_to_load_from_cache
        weight = try_to_load_from_cache(EMBEDDING_REPO, 'model.safetensors',
            revision=EMBEDDING_REVISION)
        need(isinstance(weight, str) and Path(weight).is_file(),
            'Pinned CPU model weights not in local cache; use --r6-live --download-embedding once')
        directory = Path(weight).parent
    need(directory.is_dir(), 'Pinned model snapshot directory missing')
    weights = directory / 'model.safetensors'
    need(weights.is_file(), 'Pinned CPU model weights missing')
    need(sha256(weights.read_bytes()) == EMBEDDING_WEIGHT_SHA256,
        'Pinned model weights differ from reviewed release')
    return directory


def live_probe(root,out,contact,model_dir=None,download=False):
    from retrieval import OfficialClient, collect_annual_date_candidates, site_links, _artifact_type, LocalEmbedding, cosine, get_public_document, article_candidates, check_rendered_article
    from issuers import SPONSOR_COHORT
    root=Path(root);out=Path(out);out.mkdir(parents=True,exist_ok=True);checks=[]
    with context(root):
        for issuer in SPONSOR_COHORT:
            c=OfficialClient(issuer,contact,60,out/'http'/issuer)
            try:
                dates=collect_annual_date_candidates(c,root,issuer,date(2023,1,1),date(2026,4,30))
                write_json(out/f'{issuer}_annual_dates.json',dates)
                # A successful live inventory is not an assertion of coverage or date identity.
                found=dates['date_candidates'];sec={'passed':bool(found) and not dates['errors'] and not dates['deferred_urls'],'annual_pdf_receipts':len(found),
                    'exact_matches':sum(x['exact_local_hash_match'] for x in found),'unresolved_publication_dates':dates['publication_dates_unresolved'],'errors':dates['errors'],'deferred_urls':dates['deferred_urls']}
            except Exception as e:sec={'passed':False,'error':str(e)[:350]}
            sites=[]
            for url in entries(root)[issuer]['indexes']:
                try:
                    raw,rec=get_public_document(c,url);need(_artifact_type(raw,rec['url'])=='html','Not an official HTML index');links=site_links(raw,rec['url'],issuer);need(bool(links),'No official links discovered (possibly dynamic or blocked page)')
                    site={'url':url,'passed':True,'links_discovered':len(links),'receipt':rec}
                    if rec.get('transport')=='browser_rendered_derived':
                        candidates=article_candidates(links);need(bool(candidates),'No article candidates in rendered index')
                        u,title=next(iter(candidates.items()));body,receipt=get_public_document(c,u)
                        site['article_probe']={'receipt':receipt,**check_rendered_article(body,title)}
                        site['article_candidates']=len(candidates)
                    sites.append(site)
                except Exception as e:sites.append({'url':url,'passed':False,'error':str(e)[:350]})
            checks.append({'issuer':issuer,'passed':sec['passed'] and bool(sites) and all(x['passed'] for x in sites),'sec':sec,'official_indexes':sites,'http_attempts':c.attempts})
            write_json(out/f'{issuer}_http_events.json',c.events)
    try:
        if download or not model_dir:
            model_dir=resolve_pinned_embedding(download=download)
        enc=LocalEmbedding(model_dir)
        v=enc.encode(['virtual banking assistant answers account questions','conversational digital banking assistant helps account holders','regulatory capital ratio and bond maturities','virtual banking assistant answers account questions '*300]);near=cosine(v[0],v[1]);far=cosine(v[0],v[2]);need(len(v)==4 and len(v[0])==384 and all(len(x)==384 and all(math.isfinite(z) for z in x) for x in v) and near>far,'Local semantic smoke test failed')
        embedding={'passed':True,'fingerprint':enc.fingerprint,'dimensions':384,'related_similarity':near,'unrelated_similarity':far,'long_input_test':True,'path':str(model_dir)}
    except Exception as e:embedding={'passed':False,'error':str(e)[:350]}
    result={'passed':all(x['passed'] for x in checks) and embedding['passed'],'sec':checks,'embedding':embedding,'api_calls':0,'limitation':'Bounded annual-report acquisition and official-index smoke only; no publication date certification, bank website completeness, or retrieval recall claim.'};write_json(out/'live_report.json',result);return result


def development_reference(root):
    """Existing frozen positive examples; not an exhaustive or independent reference."""
    root=Path(root);ref=read(root/'docs/development_annotations.json');check_fingerprint(ref)
    need(ref['status']=='DRAFT_NOT_GOLD' and bool(ref['facts']),'Expected frozen development draft')
    man=read(root/'docs/gold_scope.json');docs={d['sha256']:d for d in selected(man,'DEVELOPMENT')}
    rows={r['file_sha256']:r for r in r2_registry(root)};by={}
    for f in ref['facts']:
        h=f['document_sha256'];need(h in docs and h in rows and f['issuer_id']==rows[h]['issuer_id'],'Reference outside development scope')
        if h not in by:by[h]=r2_read_registered(root,rows[h])
        validated=validate_fact({k:v for k,v in f.items() if k not in ('document_sha256','issuer_id')},h,rows[h],by[h],root=root)
        need(validated==f,'Reference validation changed fact')
    need(len({f['id'] for f in ref['facts']})==len(ref['facts']),'Duplicate reference IDs')
    need(all(f['kind'] not in ('CONTEXT','AMBIGUOUS') for f in ref['facts']),'Development reference must contain qualifying examples only')
    return ref,man,[docs[h]['path'] for h in docs if h in by]


def development_diagnostic(root, *, model=None, job=None, authorize_calls=0, extractor_factory=None):
    """Run the existing production stages on short, historically exposed documents.

    Draft positive examples are not exhaustive. Unmatched predictions are unreviewed,
    not false positives; no precision, recall, F1 or quality PASS is inferred.
    """
    from jobs import r2_create_job,r2_run_job,STAGE_LIMIT
    from extraction import DEFAULT_MODEL
    import os, shutil
    from datetime import datetime
    root=Path(root).resolve();ref,man,paths=development_reference(root)
    need(type(authorize_calls) is int and 0<=authorize_calls<=STAGE_LIMIT,'Invalid additional call authorization')
    if job is None:
        run=root/'output/quality'/datetime.now().strftime('%Y%m%d_%H%M%S_%f');workspace=run/'workspace';(workspace/'docs').mkdir(parents=True,exist_ok=False)
        rows=[r for r in r2_registry(root) if r['path'] in paths]
        for r in rows:
            target=workspace/r['path'];target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(root/r['path'],target)
            need(sha256(target.read_bytes())==r['file_sha256'],'Diagnostic copy changed')
        write_json(workspace/'docs/source_registry.json',{'version':'r2-source-registry-1','sources':rows})
        plan=r2_create_job(root=workspace,selected_paths=paths,model=model or os.getenv('OPENAI_MODEL') or DEFAULT_MODEL,issuer_names=labels(root))
        job=plan['job_id'];folder=_r2_folder(workspace,job)
        write_json(folder/'diagnostic_reference.json',fingerprint({'reference_sha256':ref['sha256'],'scope_sha256':man['sha256'],'plan_sha256':plan['plan_sha256'],'job_id':job}))
    else:
        need(bool(re.fullmatch(r'job_[0-9a-f]{24}',job)),'Invalid diagnostic job ID')
        candidates=[p for p in (root/'output/quality').glob('*/workspace') if (_r2_folder(p,job)/'diagnostic_reference.json').is_file()]
        need(len(candidates)==1,'Diagnostic workspace missing or ambiguous');workspace=candidates[0];folder=_r2_folder(workspace,job)
    run=workspace.parent
    bound=read(folder/'diagnostic_reference.json');check_fingerprint(bound);plan=_r2_read_plan(folder)
    need(bound['reference_sha256']==ref['sha256'] and bound['scope_sha256']==man['sha256'] and bound['plan_sha256']==plan['plan_sha256'] and bound['job_id']==job,'Diagnostic reference/plan changed')
    need({e['registry']['path'] for e in plan['sources']}==set(paths),'Diagnostic document scope changed')
    need(model is None or model==plan['model'],'Resume must use original model')
    print('Diagnostic job: '+job,flush=True)
    state=r2_run_job(job,root=workspace,authorize_calls=authorize_calls,extractor_factory=extractor_factory)
    result={'status':state['status'],'job_id':job,'workspace':str(workspace),'model':plan['model'],'reference_sha256':ref['sha256'],'reference_facts':len(ref['facts']),'documents':len(paths),'discovery_calls':plan['discovery_calls'],'api_attempts':state['api_attempts'],'authorized_attempts':state['authorized_attempts'],'quality_status':'INSUFFICIENT_NOT_INDEPENDENT','formal_approvals':0,'limitations':['Historically exposed development documents and incomplete AI draft reference; not held-out or human Gold.','Exact source/label matching only; unmatched predictions require review and are not false positives.','Visual completeness, pair matching, coding accuracy, summary fidelity and corpus recall are not evaluated.']}
    if state['status']!='PRELIMINARY':return result
    bundle=export_r2(workspace,man,'DEVELOPMENT',[job]);need(set(bundle['covered_hashes'])=={f['document_sha256'] for f in ref['facts']},'Incomplete diagnostic coverage')
    g=ref['facts'];p=[f for f in bundle['facts'] if f['kind'] not in ('CONTEXT','AMBIGUOUS')]
    pairs=maximum_pairs(g,p,lambda a,b:fact_compatible(a,b) and a['modality']==b['modality'] and a['direction']==b['direction'])
    gi={a for a,b in pairs};pi={b for a,b in pairs}
    kinds=sorted({f['kind'] for f in g});result.update(status='DIAGNOSTIC_COMPLETE',strict_reference_matches=len(pairs),reference_unmatched=len(g)-len(gi),predictions=len(p),predictions_unreviewed=len(p)-len(pi),source_invalid_predictions=sum(not f['eligible'] for f in p),by_kind={k:{'reference':sum(f['kind']==k for f in g),'strict_matches':sum(g[a]['kind']==k for a,b in pairs)} for k in kinds},matches=[{'reference_id':g[a]['id'],'prediction_id':p[b]['id']} for a,b in pairs],unmatched_reference=[f for i,f in enumerate(g) if i not in gi],unreviewed_predictions=[f for j,f in enumerate(p) if j not in pi],prediction_bundle=bundle)
    return result



def prepare_case_replay(root, job):
    """Derive a new, explicitly linked replay seed from an immutable paid job.

    Original request hashes, response/rejection hashes, source bytes, and cache
    bytes are checked. Never copy old checkpoints into a new policy. Only fully
    revalidated discovery partitions and individually valid original decisions
    are reusable; coding is performed by the normal engine. No network calls.
    """
    from extraction import (r2_payload, r2_validate_discovery, r2_validate_classification,
                            token_id, R2_CONTEXT_CHARS, R2_CLASSIFY_BATCH, ResearchError)
    from jobs import _r2_json, _r2_sha
    from workspace import Workspace
    from pydantic import ValidationError
    root=Path(root).resolve();folder=_r2_folder(root,job);plan=_r2_read(folder/'plan.json');state=_r2_read(folder/'state.json')
    need(plan.get('job_id')==job and plan.get('plan_sha256')==_r2_sha(_r2_json({k:v for k,v in plan.items() if k!='plan_sha256'})), 'Original replay plan checksum mismatch')
    need(state['status'] in {'PAUSED','FAILED','PRELIMINARY'},'Original job must be stopped before replay')
    need(0<state['api_attempts']<=state['authorized_attempts'],'Invalid original attempt ledger')
    seed={'origin_job':job,'origin_plan_sha256':plan['plan_sha256'],'origin_attempts':state['api_attempts'],'model':plan['model'],'groups':{},'receipts':{}}
    def load(stage,unit,payload):
        path=folder/'checkpoints'/f'{unit}.{stage}.json'
        if not path.is_file():return None,None
        raw=path.read_bytes();saved=json.loads(raw);key=path.name
        need(saved.get('request_sha256')==_r2_sha(_r2_json([plan['policy_sha256'],plan['model'],stage,payload])),'Archived request mismatch: '+key)
        receipt={'checkpoint_sha256':_r2_sha(raw),'kind':saved.get('kind')};response=None
        if saved.get('kind')=='RESPONSE':
            response=saved['response'];need(saved['response_sha256']==_r2_sha(_r2_json(response)),'Archived response checksum mismatch')
        elif saved.get('kind') in {'SPLIT','INVALID'}:
            if saved.get('reason')!='max_output_tokens':
                a=saved['rejected_attempt'];need(type(a) is int and 1<=a<=state['api_attempts'],'Invalid rejection attempt')
                rp=folder/'rejected_responses'/f'{a}.json';r=_r2_read(rp,expected_hash=saved['rejected_sha256'])
                need(r['stage']==stage and r['unit_id']==unit,'Rejection identity mismatch');response=r.get('response');receipt.update(attempt=a,rejected_sha256=saved['rejected_sha256'])
        else:raise ValueError('Unsupported original checkpoint kind: '+key)
        seed['receipts'][key]=receipt
        return saved['kind'],response
    def child(g,lo,hi):
        target=g['targets'];before=g['context_before']+target[:lo];after=target[hi:]+g['context_after']
        def bounded(seq):
            found=[];chars=0
            for item in seq:
                if chars+len(item['text'])>R2_CONTEXT_CHARS or len(found)>=24:break
                found.append(item);chars+=len(item['text'])
            return found
        return {'group_id':token_id('r2g',g['group_id'],str(lo),str(hi)),'targets':target[lo:hi],'context_before':list(reversed(bounded(reversed(before)))),'context_after':bounded(after)}
    for entry in plan['sources']:
        parsed,source,_,groups=_r2_restore_source(root,folder,entry);issuer=entry.get('issuer_name')
        def discover(g):
            kind,reply=load('discover',g['group_id'],r2_payload('discover',source,g,issuer_name=issuer))
            if kind=='RESPONSE':
                r2_validate_discovery(parsed,g,reply);return reply
            if kind!='SPLIT' or len(g['targets'])<2:return None
            mid=len(g['targets'])//2;l=discover(child(g,0,mid));r=discover(child(g,mid,len(g['targets'])))
            if l is None or r is None:return None
            return {k:l[k]+r[k] for k in ('reviewed_segment_ids','candidates')}
        for group in groups:
            reply=discover(group)
            if reply is None:continue # incomplete discovery never becomes a seed
            cs,aa=r2_validate_discovery(parsed,group,reply);decisions={};decision_receipts={};conflicts=[]
            def classify(batch):
                unit=token_id('r2class',group['group_id'],*[c['candidate_id'] for c in batch]);aids={a for c in batch for a in c['anchor_ids']};local={a:aa[a] for a in sorted(aids)}
                kind,raw=load('classify',unit,r2_payload('classify',source,group,candidates=batch,anchors=local,issuer_name=issuer))
                if kind is None:return
                if isinstance(raw,dict) and isinstance(raw.get('decisions'),list):
                    ds=raw['decisions'];ids=[d.get('candidate_id') for d in ds if isinstance(d,dict)]
                    # Never rescue ambiguous duplicate/unknown candidate IDs.
                    if len(ids)==len(ds) and all(isinstance(x,str) for x in ids) and len(set(ids))==len(ids) and set(ids)<={c['candidate_id'] for c in batch}:
                        by={d['candidate_id']:d for d in ds}
                        for c in batch:
                            cid=c['candidate_id'];d=by.get(cid)
                            if d is None:continue
                            try:r2_validate_classification(parsed,source,group,[c],{a:aa[a] for a in c['anchor_ids']},{'decisions':[d]})
                            except (ResearchError,ValidationError):continue
                            if cid in decisions and decisions[cid]!=d:conflicts.append(cid)
                            # Later child response takes precedence, with conflict recorded.
                            decisions[cid]=d;decision_receipts[cid]=unit+'.classify.json'
                if kind=='SPLIT' and len(batch)>1:
                    mid=len(batch)//2;classify(batch[:mid]);classify(batch[mid:])
            for i in range(0,len(cs),R2_CLASSIFY_BATCH):classify(cs[i:i+R2_CLASSIFY_BATCH])
            seed['groups'][group['group_id']]={'discovery':reply,'decisions':decisions,'decision_receipts':decision_receipts,'conflicting_decisions':sorted(set(conflicts)),'candidate_count':len(cs),'source_hash':source.file_sha256}
    need(seed['groups'],'No fully validated archived discovery partition is reusable')
    # Make repeated invocation idempotent; avoid accidentally creating a second paid job.
    ws=Workspace(root)
    for p in (root/'output/jobs').glob('job_*/replay_seed.json'):
        old=_r2_read(p)
        if old==seed:
            existing=_r2_read_plan(p.parent);need(existing.get('replay_seed_sha256')==_r2_sha(p.read_bytes()),'Replay seed checksum mismatch');return existing['job_id'],seed
    new=ws.prepare([e['registry']['path'] for e in plan['sources']],plan['model']);dest=_r2_folder(root,new['job_id']);newplan=_r2_read_plan(dest)
    need([(e['registry']['file_sha256'],e['group_ids']) for e in newplan['sources']]==[(e['registry']['file_sha256'],e['group_ids']) for e in plan['sources']], 'Current source partitions differ; cannot replay')
    newplan['replay_seed_sha256']=_r2_write(dest/'replay_seed.json',seed);newplan.pop('plan_sha256');newplan['plan_sha256']=_r2_sha(_r2_json(newplan));_r2_write(dest/'plan.json',newplan)
    return new['job_id'],seed


def run_case(root, *, paths=None, model=None, job=None, authorize_calls=0, extractor_factory=None):
    """Small production run visible to the normal App; only candidate outputs.

    No reference answers are passed to the model. No automatic approvals or
    claim of complete coverage. Resume uses the original job and allowance.
    """
    from workspace import Workspace
    from retrieval import match_candidates
    from extraction import DEFAULT_MODEL
    import os, time
    started=time.perf_counter()
    root=Path(root).resolve();ws=Workspace(root)
    need(type(authorize_calls) is int and 0<=authorize_calls<=100,'Invalid authorization')
    if job is None:
        need(paths and len(set(paths))==len(paths),'Select distinct registered sources')
        plan=ws.prepare(paths,model or os.getenv('OPENAI_MODEL') or DEFAULT_MODEL);job=plan['job_id']
    else:
        need(not paths,'Resume with --job only, no new sources')
        need(bool(re.fullmatch(r'job_[0-9a-f]{24}',job)),'Invalid job ID')
        plan=_r2_read_plan(_r2_folder(root,job));need(model is None or model==plan['model'],'Resume must use original model')
    print('Case job: '+job,flush=True)
    key='.|'+job;folder=_r2_folder(root,job)
    try:
        state=ws.run(key,authorize_calls,True,factory=extractor_factory)
    except Exception:
        # Record recoverable location even when a system/network/discovery error stops the job.
        state=r2_job_status(job,root=root)
        path=folder/'case_report.json';_r2_write(path,{**state,'model':plan['model'],'remaining_authorized_attempts':state['authorized_attempts']-state['api_attempts'],'attempt_telemetry':r2_attempt_summary(folder,state['api_attempts']),'invocation_wall_seconds':round(time.perf_counter()-started,6),'formal_approvals':0,'limitations':['Job incomplete; do not treat missing evidence as negative results.']})
        print('REPORT: '+str(path.resolve()),flush=True)
        raise
    report={**state,'model':_r2_read_plan(folder)['model'],'remaining_authorized_attempts':state['authorized_attempts']-state['api_attempts'],'attempt_telemetry':r2_attempt_summary(folder,state['api_attempts']),'formal_approvals':0,
            'limitations':['Candidate extraction and retrieval only; not verified research outcomes or a held-out benchmark.','Ranked candidates are not confirmed matches. No automatic approval.']}
    if plan_seed:=_r2_read_plan(folder).get('replay_seed_sha256'):
        seed=_r2_read(folder/'replay_seed.json',expected_hash=plan_seed);report.update(replay_origin=seed['origin_job'],prior_api_attempts=seed['origin_attempts'],reused_discovery_groups=len(seed['groups']),reused_decisions=sum(len(g['decisions']) for g in seed['groups'].values()),replay_conflicts=sum(len(g['conflicting_decisions']) for g in seed['groups'].values()))
    if state['status']=='PRELIMINARY':
        # Reuse an existing initial revision on a report-only rerun.
        existing=[r for r in ws.revisions() if r['job_keys']==[key] and r.get('event')=='ASSEMBLE']
        revision=existing[0] if existing else ws.assemble([key],[],date.today())
        _,snap,_,dataset,stats=ws.revision(revision['id'])
        by={a.anchor_id:a for a in snap.anchors};src={s.file_sha256:s for s in snap.sources}
        def evidence(ids):
            return [{'quote':by[a].quote,'locator':by[a].locator,'file_sha256':by[a].file_sha256,'source_url':src[by[a].file_sha256].source_url} for a in ids]
        facts={f.fact_id:f for f in snap.facts}
        cases=[]
        for c in snap.commitments:
            ranked=match_candidates(snap,c.commitment_id)
            later=[{**r,'evidence':evidence(facts[r['fact_id']].anchor_ids)} for r in ranked['candidates'] if r['temporal']=='LATER_DISCLOSURE' and r['modality']=='OBSERVED' and r['kind'] in {'DEPLOYMENT','ADOPTION','OPERATIONAL_VALUE','FINANCIAL_VALUE','ADVERSE_EVENT','CAPABILITY'}]
            cases.append({'commitment':c.model_dump(mode='json'),'evidence':evidence(c.baseline_anchor_ids),'later_observed_candidates':later})
        report.update(revision_id=revision['id'],fact_counts=dict(Counter(f.kind for f in snap.facts)),cases=cases,
                      commitments_with_later_candidates=sum(bool(c['later_observed_candidates']) for c in cases),eligible_research_n=stats['primary']['eligible_n'],source_coverage=dataset['original_source_coverage'])
    # Output is a derived report, never the source of UI or formal research data.
    report['invocation_wall_seconds']=round(time.perf_counter()-started,6)
    path=folder/'case_report.json';_r2_write(path,report)
    return report,path

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=ROOT);s=p.add_subparsers(dest='cmd',required=True)
    for cmd in ('prepare','freeze','legacy-export','r2-export','compare','visual','visual-anchor','audit','diagnose','case'):
        a=s.add_parser(cmd);a.add_argument('--out',type=Path,required=cmd not in ('diagnose','case'))
        if cmd in ('diagnose','case'):
            a.add_argument('--job');a.add_argument('--model');a.add_argument('--authorize-calls',type=int,default=0)
        if cmd=='case':
            a.add_argument('--source',action='append');a.add_argument('--reuse-job')
        if cmd in ('prepare','legacy-export','r2-export'):a.add_argument('--split',choices=['DEVELOPMENT','HELD_OUT_CANDIDATE'],required=True)
        if cmd=='visual-anchor':
            a.add_argument('--hash',required=True);a.add_argument('--page',type=int,required=True);a.add_argument('--bbox',type=float,nargs=4,required=True);a.add_argument('--transcription',required=True)
        if cmd=='freeze':
            for x in ('review-a','review-b','adjudicated'):a.add_argument('--'+x,type=Path,required=True)
            a.add_argument('--rationale',required=True);a.add_argument('--heldout-attested',action='store_true')
        if cmd=='legacy-export':a.add_argument('--db',type=Path);a.add_argument('--jobs',nargs='+')
        if cmd=='r2-export':a.add_argument('--jobs',nargs='+',required=True)
        if cmd=='compare':
            for x in ('gold','legacy','new'):a.add_argument('--'+x,type=Path,required=True)
    a=p.parse_args(argv);root=a.root
    if a.cmd=='case':
        if a.out is not None:need(not a.out.exists(),'Output exists')
        if a.reuse_job:
            need(not a.source and not a.job and not a.model,'Use --reuse-job alone; original model and sources are preserved')
            a.job,seed=prepare_case_replay(root,a.reuse_job)
            print('Reused discovery groups: '+str(len(seed['groups']))+'; revalidated decisions: '+str(sum(len(g['decisions']) for g in seed['groups'].values())),flush=True)
        r,path=run_case(root,paths=a.source,model=a.model,job=a.job,authorize_calls=a.authorize_calls)
        if a.out is not None:write_json(a.out,r);path=a.out
        print(json.dumps({k:v for k,v in r.items() if k!='cases'},ensure_ascii=False,indent=2));print('REPORT: '+str(path.resolve()));return
    man=read(root/'docs/gold_scope.json')
    if a.cmd=='diagnose':
        from datetime import datetime
        if a.out is not None:need(not a.out.exists(),'Output exists; choose another report path before running')
        r=development_diagnostic(root,model=a.model,job=a.job,authorize_calls=a.authorize_calls)
        if a.out is None:
            a.out=Path(r['workspace']).parent/'diagnostic_report.json'
            if r['status']!='DIAGNOSTIC_COMPLETE' or a.out.exists():a.out=a.out.parent/('attempt_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.json')
    elif a.cmd=='prepare':r=prepare_packet(root,man,a.split,a.out)
    elif a.cmd=='visual':r=visual_packet(root,read(root/'docs/visual_triage.json'),a.out)
    elif a.cmd=='visual-anchor':
        row=next(r for r in r2_registry(root) if r['file_sha256']==a.hash);png=visual_crop(root,row,a.page,a.bbox);image=a.out.with_suffix('.png');need(not a.out.exists() and not image.exists(),'Visual anchor output exists');a.out.parent.mkdir(parents=True,exist_ok=True);image.write_bytes(png)
        r={'kind':'VISUAL','page':a.page,'quote':a.transcription,'bbox':a.bbox,'render_sha256':sha256(png)}
    elif a.cmd=='freeze':r=freeze_gold(root,man,read(a.review_a),read(a.review_b),read(a.adjudicated),rationale=a.rationale,heldout_attested=a.heldout_attested)
    elif a.cmd=='legacy-export':r=export_legacy(root,man,a.split,a.db or root/'output/research.sqlite3',a.jobs)
    elif a.cmd=='r2-export':r=export_r2(root,man,a.split,a.jobs)
    elif a.cmd=='compare':r=compare(man,read(a.gold),read(a.legacy),read(a.new))
    else:r=audit_release(root)
    if a.cmd not in ('prepare','visual'):
        a.out.parent.mkdir(parents=True,exist_ok=True);need(not a.out.exists(),'Output exists');write_json(a.out,r)
    print(json.dumps({k:v for k,v in r.items() if k not in ('facts','review_a','review_b','adjudicated','prediction_bundle','unmatched_reference','unreviewed_predictions','matches')},ensure_ascii=False,indent=2))

    if a.cmd=='diagnose':print('REPORT: '+str(a.out.resolve()))

if __name__=='__main__':main()
