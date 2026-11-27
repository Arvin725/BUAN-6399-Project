"""BankAI evaluation — consolidated production module."""
from __future__ import annotations

# --- Research Gold ---
import argparse
import hashlib
import json
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any
from models import EvidenceType, OutcomeSignal, Rollout, audit_batch
from extraction import prepare
from tracking import _readonly, _read_snapshots
from tracking import read_report
from integrity import inventory, write_json
from jobs import _bank_identity

ROOT=Path(__file__).resolve().parents[1]
VERSION='m2c-gold-1'
META=('event_date','observation_period_start','observation_period_end','metric_value','metric_unit',
      'metric_qualifier','metric_denominator','metric_population','metric_period')
CODE=('specificity','success_metric','timeframe','rollout','governance','tracking')
RELATIONS={'PRODUCT_LAUNCH_TO_ADOPTION','PRODUCT_LAUNCH_TO_DEPLOYMENT','FEATURE_SPECIFIC_FOLLOWUP','ADVERSE_FOLLOWUP'}
SCOPE='All in-scope text-layer evidence in the selected original files; review every page/region. No visual-only/OCR claims. One independently identifiable fact per label; include relevant adverse/ambiguous disclosures, not unrelated banking facts.'


def sha(raw):return hashlib.sha256(raw).hexdigest()
def canonical(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(x):return sha(canonical(x).encode('utf-8'))
def literal(x):return ' '.join(str(x or '').split())
def norm(x):return literal(x).casefold()
def load(path):return json.loads(Path(path).read_text(encoding='utf-8'))

def require(ok,message):
    if not ok:raise ValueError(message)

def exact_fields(row, fields, name):
    require(isinstance(row,dict) and set(row)==set(fields),f'{name}: expected fields {sorted(fields)}')

def source_inventory(root):
    """Prefer original documents, hash duplicates instead of trusting filenames."""
    out={}
    for item in inventory(root)['source_files']:
        if item['category']=='uploads':continue
        out.setdefault(item['sha256'],item)
    return out


def source_file(root,item):
    p=(root/item['path']).resolve();require(p.is_relative_to(root.resolve()),'Source outside project')
    raw=p.read_bytes();require(sha(raw)==item['sha256'],f'Source changed: {item["path"]}')
    return p,raw


def source_bundle(root, hashes):
    inv=source_inventory(root); docs=[]; text={}
    for h in sorted(hashes):
        require(h in inv,f'Original source missing: {h}')
        p,raw=source_file(root,inv[h]); prep=prepare([(p.name,raw)]); doc=prep.documents[0]
        details=prep.pdf_diagnostics.get(doc.document_id)
        require(doc.parser_status.value=='COMPLETE',f'Unresolved text coverage: {p.name}; resolve before exhaustive scoring')
        sections=[{'section_id':s.section_id,'locator':s.source_locator,'text_sha256':sha(s.text.encode())} for s in prep.sections]
        docs.append({'sha256':h,'path':inv[h]['path'],'sections':sections,
                     'text_coverage':{'text_pages':details['text_pages'],'blank_pages':details['blank_visible_pages']} if details else None})
        text.update({s.section_id:s.text for s in prep.sections})
    return docs,text


def tracking_inputs(report):
    # No predicted candidate links, predicted status or result summary in reviewer packet.
    return {'snapshot_id':report['snapshot_id'],'as_of':report['as_of'],'review_ids':report['review_ids'],
            'commitments':[{'commitment_id':r['commitment_id'],'bank':r['bank'],'initiative':r['initiative'],
                            'scope':r['scope'],'statement':r['statement'],'grouping_status':r['grouping_status'],
                            'source_anchors':[{k:a[k] for k in ('file_sha256','section_id','source_locator','selected_quote')} for a in r['source_anchors']],
                            'coverage_input':r['coverage']} for r in report['rows']]}


def build_scope(root,db,hashes=None,as_of=None,purpose='DEVELOPMENT'):
    report=read_report(db,as_of)
    saved_hashes={d['file_sha256'] for d in report['documents']}
    chosen=set(hashes) if hashes is not None else saved_hashes
    require(bool(chosen),'No scope documents selected')
    docs,text=source_bundle(root,chosen)
    body={'version':VERSION,'purpose':purpose,'scope':SCOPE,'documents':docs,
          'tracking':tracking_inputs(report) if saved_hashes==chosen else None}
    return {'manifest_id':digest(body),**body},text


def verify_scope(root,scope):
    require(scope['version']==VERSION and scope['manifest_id']==digest({k:v for k,v in scope.items() if k!='manifest_id'}),'Scope hash or version mismatch')
    require(scope['scope']==SCOPE and scope['purpose'] in {'DEVELOPMENT','HELD_OUT_USER_DECLARED'},'Invalid scoring scope')
    hashes=[d['sha256'] for d in scope['documents']];require(len(hashes)==len(set(hashes)) and hashes,'Duplicate/empty scope')
    actual,text=source_bundle(root,hashes)
    # Path may change (e.g. Unicode ZIP names); identity, locator, content must not.
    strip=lambda docs:[{k:v for k,v in d.items() if k!='path'} for d in docs]
    require(strip(actual)==strip(scope['documents']),'Original source text or coverage differs from frozen manifest')
    return text


def empty_review(scope):
    return {'manifest_id':scope['manifest_id'],'reviewer_id':'','independent_source_review':False,
            'documents':[{'document_sha256':d['sha256'],'all_text_reviewed':False,'notes':'','labels':[]} for d in scope['documents']],
            'tracking_reviewed':False,'tracking':[{'commitment_id':c['commitment_id'],'outcome_signal':None,'links':[], 'notes':''} for c in (scope['tracking'] or {}).get('commitments',[])]}


def prepare_packet(root,db,out,hashes=None,as_of=None,purpose='DEVELOPMENT'):
    scope,text=build_scope(root,db,hashes,as_of,purpose)
    out.mkdir(parents=True,exist_ok=False);write_json(out/'scope.json',scope)
    (out/'sources').mkdir()
    for doc in scope['documents']:
        # Source-only locator index for copying exact anchors; original files still authoritative.
        (out/'sources'/f"{doc['sha256'][:16]}.txt").write_text(doc['path']+'\n\n'+'\n\n'.join(
            f"=== {s['section_id']} | {s['locator']} ===\n{text[s['section_id']]}" for s in doc['sections']),encoding='utf-8')
    for name in ('reviewer_A.json','reviewer_B.json'):write_json(out/name,empty_review(scope))
    return scope


def section_map(scope):return {s['section_id']:d['sha256'] for d in scope['documents'] for s in d['sections']}


def verify_anchor(item,text,sections,expected_doc=None):
    sid=item['section_id'];q=item['quote'];h=item['document_sha256']
    require(isinstance(q,str) and len(literal(q))>=5,'Source quote too short')
    require(sid in sections and sections[sid]==h and (expected_doc is None or h==expected_doc),'Invalid source section/document identity')
    require(literal(q) in literal(text[sid]),'Quote not found at declared original locator')


def validate_label(row,text,sections,h):
    exact_fields(row,('section_id','quote','bank','initiative','bank_aliases','initiative_aliases','evidence_type','metadata','coding','notes'),'Evidence label')
    verify_anchor({**row,'document_sha256':h},text,sections,h)
    for f in ('bank','initiative'):
        require(row[f] is None or isinstance(row[f],str) and bool(row[f].strip()),f'Invalid {f}')
    for f,base in [('bank_aliases','bank'),('initiative_aliases','initiative')]:
        require(isinstance(row[f],list) and all(isinstance(x,str) and x.strip() for x in row[f]) and (row[base] is not None or not row[f]),f'Invalid {f}')
    require(row['evidence_type'] in EvidenceType._value2member_map_,'Unknown evidence type')
    exact_fields(row['metadata'],META,'Metadata')
    for f,v in row['metadata'].items():
        require(v is None or isinstance(v,str) and bool(v.strip()),f'Invalid metadata {f}')
        if v is not None and f in META[:3]:require(date.fromisoformat(v).isoformat()==v,'Use ISO date YYYY-MM-DD')
    m=row['metadata'];require(not(m['observation_period_start'] and m['observation_period_end']) or m['observation_period_start']<=m['observation_period_end'],'Reversed observation period')
    if row['evidence_type']=='COMMITMENT':
        exact_fields(row['coding'],CODE,'Commitment coding')
        for k,limit in [('specificity',2),('success_metric',1),('timeframe',2),('governance',1),('tracking',1)]:
            require(type(row['coding'][k]) is int and 0<=row['coding'][k]<=limit,f'Invalid coding {k}')
        require(row['coding']['rollout'] in Rollout._value2member_map_,'Invalid rollout')
    else:require(row['coding'] is None,'Only commitment labels have coding')
    require(isinstance(row['notes'],str) and row['notes'].strip(),'Label rationale required')


def label_key(row):return (row['section_id'],literal(row['quote']),norm(row['bank']),norm(row['initiative']),row['evidence_type'])
def link_key(row):return (row['document_sha256'],row['section_id'],literal(row['quote']),row['relation_type'])


def validate_review(review,scope,text,*,adjudicated=False):
    exact_fields(review,empty_review(scope).keys(),'Review')
    require(review['manifest_id']==scope['manifest_id'],'Review scope mismatch')
    require(isinstance(review['reviewer_id'],str) and review['reviewer_id'].strip(),'Reviewer identity required')
    require(review['independent_source_review'] is True,'Source review attestation required')
    require(isinstance(review['documents'],list),'Documents must be a list')
    hashes={d['sha256'] for d in scope['documents']};sections=section_map(scope)
    require(len(review['documents'])==len(hashes) and {d['document_sha256'] for d in review['documents']}==hashes,'Review every frozen document exactly once')
    for doc in review['documents']:
        exact_fields(doc,('document_sha256','all_text_reviewed','notes','labels'),'Document review')
        require(doc['all_text_reviewed'] is True and isinstance(doc['notes'],str) and doc['notes'].strip(),'Full document review and notes required (even for zero labels)')
        require(isinstance(doc['labels'],list),'Labels must be list')
        for label in doc['labels']:validate_label(label,text,sections,doc['document_sha256'])
        keys=[label_key(x) for x in doc['labels']];require(len(keys)==len(set(keys)),'Duplicate label at same anchor/identity/type')
    require(type(review['tracking_reviewed']) is bool,'Tracking attestation must be boolean')
    require(isinstance(review['tracking'],list),'Tracking must be a list')
    ids={c['commitment_id'] for c in (scope['tracking'] or {}).get('commitments',[])}
    require(len(review['tracking'])==len(ids) and {r['commitment_id'] for r in review['tracking']}==ids,'Tracking IDs must match fixed registry')
    if review['tracking_reviewed']:
        require(bool(scope['tracking']),'No tracking scope')
        for row in review['tracking']:
            exact_fields(row,('commitment_id','outcome_signal','links','notes'),'Tracking review')
            require(row['outcome_signal'] in OutcomeSignal._value2member_map_ and isinstance(row['notes'],str) and row['notes'].strip(),'Explicit outcome and rationale required')
            require(isinstance(row['links'],list),'Expected links must be list')
            for link in row['links']:
                exact_fields(link,('document_sha256','section_id','quote','relation_type'),'Expected link')
                verify_anchor(link,text,sections);require(link['relation_type'] in RELATIONS,'Unknown relation type')
                earlier={a['file_sha256'] for c in scope['tracking']['commitments'] if c['commitment_id']==row['commitment_id'] for a in c['source_anchors']}
                require(link['document_sha256'] not in earlier,'Cross-document link requires a different source file')
            keys=[link_key(x) for x in row['links']];require(len(keys)==len(set(keys)),'Duplicate expected link')
            require(bool(row['links'])==(row['outcome_signal']=='FOUND'),'FOUND requires expected evidence; non-FOUND cannot have active expected links')
    else:
        require(all(x['outcome_signal'] is None and not x['links'] for x in review['tracking']),'Unattested tracking labels cannot be scored')
    return review


def _without_notes(row):return {k:v for k,v in row.items() if k!='notes'}
def _set_labels(rows):return {canonical(_without_notes(x)) for x in rows}


def draft_adjudication(scope,text,a,b):
    validate_review(a,scope,text);validate_review(b,scope,text)
    require(norm(a['reviewer_id'])!=norm(b['reviewer_id']),'Two distinct reviewers required')
    require(a['tracking_reviewed']==b['tracking_reviewed'],'Both reviewers must complete or both omit tracking')
    final=empty_review(scope);diffs=[]
    aa={d['document_sha256']:d for d in a['documents']};bb={d['document_sha256']:d for d in b['documents']}
    for doc in final['documents']:
        h=doc['document_sha256'];left=aa[h]['labels'];right=bb[h]['labels'];common=_set_labels(left)&_set_labels(right)
        doc['labels']=[x for x in left if canonical(_without_notes(x)) in common]
        if _set_labels(left)!=_set_labels(right):diffs.append('doc:'+h)
    if a['tracking_reviewed']:
        left={r['commitment_id']:r for r in a['tracking']};right={r['commitment_id']:r for r in b['tracking']}
        for i,r in enumerate(final['tracking']):
            cid=r['commitment_id']
            if _without_notes(left[cid])==_without_notes(right[cid]):final['tracking'][i]=left[cid]
            else:diffs.append('tracking:'+cid)
    return {'version':VERSION,'manifest_id':scope['manifest_id'],'review_hashes':[digest(a),digest(b)],
            'adjudicated':False,'disagreement_keys':diffs,'resolution_notes':{},'final':final}


def validate_adjudication(scope,text,a,b,gold):
    draft=draft_adjudication(scope,text,a,b)
    exact_fields(gold,draft.keys(),'Adjudication')
    for key in ('version','manifest_id','review_hashes','disagreement_keys'):
        require(gold[key]==draft[key],f'Adjudication {key} mismatch')
    require(gold['adjudicated'] is True,'Adjudicator has not confirmed final labels')
    final=validate_review(gold['final'],scope,text,adjudicated=True)
    require(norm(final['reviewer_id']) not in {norm(a['reviewer_id']),norm(b['reviewer_id'])},'Independent third adjudicator required')
    require(final['tracking_reviewed']==a['tracking_reviewed'],'Adjudication cannot add/omit unreviewed tracking scope')
    notes=gold['resolution_notes'];require(isinstance(notes,dict),'Resolution notes required')
    required=set(draft['disagreement_keys'])
    pre={x['document_sha256']:x for x in draft['final']['documents']}
    for d in final['documents']:
        if _set_labels(d['labels'])!=_set_labels(pre[d['document_sha256']]['labels']):required.add('doc:'+d['document_sha256'])
    if final['tracking_reviewed']:
        pre={x['commitment_id']:x for x in draft['final']['tracking']}
        for r in final['tracking']:
            if _without_notes(r)!=_without_notes(pre[r['commitment_id']]):required.add('tracking:'+r['commitment_id'])
    require(all(isinstance(notes.get(k),str) and notes[k].strip() for k in required),'Every disagreement or adjudicator change needs a written rationale')
    return final


def metrics(tp,fp,fn):
    p=tp/(tp+fp) if tp+fp else None;r=tp/(tp+fn) if tp+fn else None
    f=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None
    return {'tp':tp,'fp':fp,'fn':fn,'precision':p,'recall':r,'f1':f}


def maximum_pairs(gold,pred,compatible):
    """Deterministic maximum-cardinality bipartite assignment; no double credit."""
    edges=[[j for j,p in enumerate(pred) if compatible(g,p)] for g in gold]
    assigned={}
    def visit(i,seen):
        for j in edges[i]:
            if j in seen:continue
            seen.add(j)
            if j not in assigned or visit(assigned[j],seen):assigned[j]=i;return True
        return False
    for i in sorted(range(len(gold)),key=lambda k:(len(edges[k]),k)):visit(i,set())
    return sorted((i,j) for j,i in assigned.items())


def evidence_compatible(g,p):
    # Anchor must be a literal, contiguous source substring, no semantic/fuzzy credit.
    def identity(field):
        options=[g[field],*g[field+'_aliases']]
        normalizer=(lambda x:_bank_identity(x) or norm(x)) if field=='bank' else norm
        return normalizer(p[field]) in {normalizer(x) for x in options}
    return (p['eligible'] and g['section_id']==p['section_id'] and literal(g['quote']) in literal(p['quote'])
            and g['evidence_type']==p['evidence_type'] and identity('bank') and identity('initiative'))


def score_evidence(gold,pred):
    pairs=maximum_pairs(gold,pred,evidence_compatible);mg={i for i,j in pairs};mp={j for i,j in pairs}
    field={k:{'matched':0,'correct':0,'non_null_reference':0,'non_null_correct':0} for k in META}
    coding={k:{'matched':0,'correct':0} for k in CODE}
    for i,j in pairs:
        g,p=gold[i],pred[j]
        for k in META:
            v,w=g['metadata'][k],p['metadata'][k];correct=norm(v)==norm(w)
            field[k]['matched']+=1;field[k]['correct']+=int(correct)
            if v is not None:field[k]['non_null_reference']+=1;field[k]['non_null_correct']+=int(correct)
        if g['coding'] is not None:
            for k in CODE:
                coding[k]['matched']+=1;coding[k]['correct']+=int(p['coding'] is not None and g['coding'][k]==p['coding'][k])
    for v in field.values():
        v['accuracy']=v['correct']/v['matched'] if v['matched'] else None
        v['non_null_accuracy']=v['non_null_correct']/v['non_null_reference'] if v['non_null_reference'] else None
    for v in coding.values():v['accuracy']=v['correct']/v['matched'] if v['matched'] else None
    return {'metrics':metrics(len(pairs),len(pred)-len(mp),len(gold)-len(mg)),
            'matched':[{'gold_index':i,'prediction_id':pred[j]['evidence_id']} for i,j in pairs],
            'unmatched_gold':[gold[i] for i in range(len(gold)) if i not in mg],
            'unmatched_predictions':[pred[j] for j in range(len(pred)) if j not in mp],
            'metadata_conditional_on_matched_evidence':field,'coding_conditional_on_matched_evidence':coding}


def prediction_rows(db,scope,text,job_ids=None):
    selected={d['sha256'] for d in scope['documents']};actual={};warnings=[]
    with closing(_readonly(db)) as con:
        con.execute('BEGIN');snaps=_read_snapshots(con)
        if job_ids:require(set(job_ids)<={s[0] for s in snaps},'Requested job not present')
        for job,rev,status,batch,digest_ in snaps:
            if job_ids and job not in job_ids:continue
            docmap={d.document_id:d for d in batch.documents};initmap={i.initiative_id:i for i in batch.initiatives}
            secmap={s.section_id:s for s in batch.source_sections};coding={c.evidence_id:c for c in batch.coding};audit=audit_batch(batch)
            for doc in batch.documents:
                h=doc.file_sha256
                if h not in selected:continue
                require(h not in actual,'Multiple completed analyses for a selected source; specify exactly one job per document using --job-id')
                jobrow=con.execute('SELECT total_chunks,completed_chunks FROM app_jobs WHERE job_id=?',(job,)).fetchone()
                chunks=con.execute('SELECT chunk_number FROM app_chunks WHERE job_id=? ORDER BY chunk_number',(job,)).fetchall()
                require(status in {'PRELIMINARY','BLOCKED'} and jobrow[0]>0 and jobrow[0]==jobrow[1] and [r[0] for r in chunks]==list(range(1,jobrow[0]+1)),'Not a fully attempted saved job')
                expected={s['section_id']:text[s['section_id']] for d in scope['documents'] if d['sha256']==h for s in d['sections']}
                stored={s.section_id:s.text for s in batch.source_sections if s.document_id==doc.document_id}
                require(stored==expected,'Stored source text differs from frozen source; do not score incomparable parser outputs')
                if doc.parser_status.value!='COMPLETE':warnings.append({'document_sha256':h,'stored_status':doc.parser_status.value,'note':'Current original-source recheck has complete text-layer coverage; historical status was not changed.'})
                rows=[]
                for e in batch.evidence:
                    if e.document_id!=doc.document_id:continue
                    init=initmap.get(e.initiative_id);sec=secmap[e.section_id];c=coding.get(e.evidence_id)
                    blocked=bool({batch.batch_id,doc.document_id,e.evidence_id,e.initiative_id}&set(audit.blocked_ids))
                    eligible=(not blocked and e.source_locator==sec.source_locator and literal(e.verbatim_quote) in literal(expected[e.section_id]) and e.source_support_status.value in {'EXACT','NORMALIZED_WHITESPACE'} and (init is None or e.product_attribution_status.value=='SUPPORTED'))
                    values=e.model_dump(mode='json')
                    rows.append({'evidence_id':e.evidence_id,'section_id':e.section_id,'quote':e.verbatim_quote,'bank':init.bank_name if init else None,'initiative':init.canonical_name if init else None,'evidence_type':e.evidence_type.value,'eligible':eligible,
                                 'metadata':{k:values[k] for k in META},'coding':{k:c.model_dump(mode='json')[k] for k in CODE} if c else None})
                actual[h]={'job_id':job,'revision':rev,'batch_sha256':digest_,'predictions':rows}
    require(set(actual)==selected,'Some scoped documents have no completed Workbench output; not attempted is not a false negative')
    return actual,warnings


def score_tracking(final,scope,report):
    if not final['tracking_reviewed']:return {'status':'NOT_REVIEWED'}
    require(tracking_inputs(report)==scope['tracking'],'Tracking snapshot, cutoff or human inputs changed; re-freeze the reference')
    gold=[];pred=[];outcomes=[]
    for r in final['tracking']:
        for link in r['links']:gold.append({'commitment_id':r['commitment_id'],**link})
    for row in report['rows']:
        for link in row['links']:
            if link['review_status']=='REJECTED':continue
            # One link is one predicted record, even if multiple earlier anchors support it.
            anchors=[p['later_anchor'] for p in link['pairs']]
            pred.append({'commitment_id':row['commitment_id'],'link_id':link['link_id'],'relation_type':link['relation_type'],
                         'anchors':[{'document_sha256':a['document']['file_sha256'],'section_id':a['section_id'],'quote':a['original_quote']} for a in anchors]})
    def compatible(g,p):return g['commitment_id']==p['commitment_id'] and g['relation_type']==p['relation_type'] and any(g['document_sha256']==a['document_sha256'] and g['section_id']==a['section_id'] and literal(g['quote']) in literal(a['quote']) for a in p['anchors'])
    pairs=maximum_pairs(gold,pred,compatible);gi={i for i,j in pairs};pi={j for i,j in pairs}
    actual={r['commitment_id']:r['outcome_signal'] for r in report['rows']}
    for r in final['tracking']:outcomes.append({'commitment_id':r['commitment_id'],'expected':r['outcome_signal'],'actual':actual[r['commitment_id']]})
    n=len(outcomes);correct=sum(r['expected']==r['actual'] for r in outcomes)
    return {'status':'ADJUDICATED_FIXED_REGISTRY_ONLY','link_metrics':metrics(len(pairs),len(pred)-len(pi),len(gold)-len(gi)),
            'unmatched_expected_links':[g for i,g in enumerate(gold) if i not in gi],'unmatched_candidate_links':[p for j,p in enumerate(pred) if j not in pi],
            'outcome_status_accuracy':correct/n if n else None,'outcome_status_cases':outcomes,'confusion':[{'expected':k[0],'actual':k[1],'count':v} for k,v in sorted(Counter((r['expected'],r['actual']) for r in outcomes).items())],
            'limitation':'Conditional on fixed candidate commitments, recorded coverage, and bounded corpus. Not end-to-end discovery recall, not project success.'}


def evaluate_gold(root,db,scope,a,b,gold,job_ids=None):
    text=verify_scope(root,scope);final=validate_adjudication(scope,text,a,b,gold)
    actual,warnings=prediction_rows(db,scope,text,job_ids);per_doc={}
    for d in final['documents']:
        h=d['document_sha256'];per_doc[h]=score_evidence(d['labels'],actual[h]['predictions'])
    sums=[sum(x['metrics'][k] for x in per_doc.values()) for k in ('tp','fp','fn')]
    tracking=score_tracking(final,scope,read_report(db,scope['tracking']['as_of'])) if scope['tracking'] and final['tracking_reviewed'] else {'status':'NOT_REVIEWED'}
    return {'version':VERSION,'manifest_id':scope['manifest_id'],'gold_sha256':digest(gold),'purpose':scope['purpose'],'reference_status':'HUMAN_ATTESTED_ADJUDICATED_BOUNDED_TEXT_SCOPE',
            'evidence_metrics':metrics(*sums),'per_document':per_doc,'tracking':tracking,'historical_coverage_notes':warnings,
            'batch_selection':{h:{k:v for k,v in x.items() if k!='predictions'} for h,x in actual.items()},'formal_research_approvals_created':0,'api_calls':0,
            'limitations':['Strict source/identity/type evidence-record matching; one-to-one, no fuzzy credit; metadata and coding accuracy conditional on matched evidence.',
                           'Review attestations are human declarations, not identity authentication. Scope is bounded text, not all public disclosures or visual-only content.',
                           'Development set cannot demonstrate generalization; reserve an independently labeled untouched corpus before model tuning.']}


def compare_reports(old,new):
    for k in ('version','manifest_id','gold_sha256','purpose'):require(old[k]==new[k],f'Cannot compare different {k}')
    require(set(old['per_document'])==set(new['per_document']),'Different document sets')
    delta=lambda a,b: None if a is None or b is None else b-a
    return {'comparison':'SAME_FROZEN_GOLD','purpose':old['purpose'],'evidence_metric_deltas':{k:delta(old['evidence_metrics'][k],new['evidence_metrics'][k]) for k in ('precision','recall','f1')},
            'per_document':{h:{'baseline':old['per_document'][h]['metrics'],'candidate':new['per_document'][h]['metrics']} for h in old['per_document']},
            'automatic_model_change_authorized':False,'note':'Review false positives/negatives, conditional fields, cost and latency before changing pipeline. Held-out must not be reused to tune.'}


def gold_cli(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=('prepare','adjudicate','evaluate','compare'))
    p.add_argument('--db',type=Path,default=ROOT/'output'/'research.sqlite3');p.add_argument('--out',type=Path,required=True)
    p.add_argument('--packet',type=Path);p.add_argument('--gold',type=Path);p.add_argument('--document-sha',action='append');p.add_argument('--job-id',action='append');p.add_argument('--as-of');p.add_argument('--purpose',choices=('DEVELOPMENT','HELD_OUT_USER_DECLARED'),default='DEVELOPMENT');p.add_argument('--baseline',type=Path);p.add_argument('--candidate',type=Path)
    a=p.parse_args(argv)
    if a.action=='prepare':
        s=prepare_packet(ROOT,a.db,a.out,a.document_sha,a.as_of,a.purpose);print(json.dumps({'manifest_id':s['manifest_id'],'documents':len(s['documents']),'reference_status':'AWAITING_INDEPENDENT_HUMAN_REVIEW'},indent=2));return 0
    if a.action=='compare':answer=compare_reports(load(a.baseline),load(a.candidate))
    else:
        require(a.packet is not None,'--packet is required');scope=load(a.packet/'scope.json');text=verify_scope(ROOT,scope);left=load(a.packet/'reviewer_A.json');right=load(a.packet/'reviewer_B.json')
        if a.action=='adjudicate':answer=draft_adjudication(scope,text,left,right)
        else:require(a.gold is not None,'--gold is required');answer=evaluate_gold(ROOT,a.db,scope,left,right,load(a.gold),a.job_id)
    a.out.parent.mkdir(parents=True,exist_ok=True);write_json(a.out,answer)
    print(json.dumps({'saved':str(a.out),'status':answer.get('reference_status',answer.get('comparison','ADJUDICATION_DRAFT')),'evidence_metrics':answer.get('evidence_metrics')},ensure_ascii=False,indent=2));return 0


# --- Research Eval ---
#!/usr/bin/env python3

import argparse
import hashlib
import json
import re
import sqlite3
from difflib import SequenceMatcher
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from models import ResearchBatch, EvidenceType, audit_batch

# The selection labels are deliberately strict; do not infer ground truth from AI output.
VALID_STATUS = {"DRAFT", "SOURCE_CHECKED_PILOT", "ADJUDICATED"}
VALID_DECISIONS = {"REQUIRED", "FORBIDDEN_ATTRIBUTION"}


def pilot_norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def _document_digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _check_cases(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not isinstance(raw.get("cases"), list):
        raise ValueError("Evaluation data must be an object containing cases[]")
    if not raw.get("protocol_version"):
        raise ValueError("protocol_version is required")
    if not isinstance(raw.get("documents"), list) or not raw["documents"]:
        raise ValueError("documents[] is required")
    indexed = {}
    for doc in raw["documents"]:
        if not isinstance(doc, dict) or not re.fullmatch(r"[a-f0-9]{64}", str(doc.get("sha256", ""))):
            raise ValueError("Each reference document requires a valid SHA256 hash")
        if not isinstance(doc.get("relative_path"), str) or not doc["relative_path"].strip():
            raise ValueError("Each reference document requires relative_path")
        indexed[doc["sha256"]] = doc
    if len(indexed) != len(raw["documents"]):
        raise ValueError("Duplicate document SHA256 in evaluation catalog")
    ids = set()
    for c in raw["cases"]:
        if not isinstance(c, dict):
            raise ValueError("Every case must be an object")
        case_id = c.get("case_id")
        if not case_id or case_id in ids:
            raise ValueError("Case ID is missing or duplicated")
        ids.add(case_id)
        if c.get("document_sha256") not in indexed:
            raise ValueError(f"{case_id}: unknown source document SHA256")
        if not isinstance(c.get("page"), int) or c["page"] < 1:
            raise ValueError(f"{case_id}: invalid page")
        if len(str(c.get("quote_anchor", "")).strip()) < 25:
            raise ValueError(f"{case_id}: quote_anchor must be >=25 characters")
        if c.get("decision") not in VALID_DECISIONS:
            raise ValueError(f"{case_id}: invalid decision")
        if c.get("annotation_status") not in VALID_STATUS:
            raise ValueError(f"{case_id}: invalid annotation status")
        if not c.get("rationale"):
            raise ValueError(f"{case_id}: missing rationale")
        if c["annotation_status"] == "ADJUDICATED":
            reviewers = c.get("independent_reviewers")
            if (not isinstance(reviewers, list) or len(set(reviewers)) < 2 or
                    not all(str(r).strip() for r in reviewers) or not c.get("adjudicator")):
                raise ValueError(f"{case_id}: independent second review and adjudicator required")
        if c["decision"] == "REQUIRED":
            types = c.get("accepted_types")
            if not isinstance(types, list) or not types or any(t not in EvidenceType._value2member_map_ for t in types):
                raise ValueError(f"{case_id}: accepted_types must be EvidenceType names")
            if not c.get("initiative"):
                raise ValueError(f"{case_id}: initiative is required")
        if c["decision"] == "FORBIDDEN_ATTRIBUTION" and not c.get("forbidden_initiative"):
            raise ValueError(f"{case_id}: forbidden_initiative is required")
    if raw.get("exhaustive_annotation"):
        if any(d.get("coverage") != "FULL_IN_SCOPE" for d in raw["documents"]):
            raise ValueError("Exhaustive annotation requires FULL_IN_SCOPE coverage for every document")
        if any(c["annotation_status"] != "ADJUDICATED" for c in raw["cases"]):
            raise ValueError("Exhaustive annotation requires adjudicated cases")
    return raw


def read_cases(path: str | Path) -> dict[str, Any]:
    return _check_cases(json.loads(Path(path).read_text(encoding="utf-8")))


def reference_path(source_root: Path, relative_path: str) -> Path | None:
    """Resolve literal paths or ZIP's #Uxxxx Unicode escape names; never search loosely.

    Callers must still verify SHA-256 before using the source bytes.
    """
    root = source_root.resolve()
    relative = Path(relative_path)
    if relative.is_absolute() or '..' in relative.parts:
        return None
    escaped = ''.join(c if ord(c) < 128 else f'#U{ord(c):04X}' for c in relative_path)
    escaped_lower = ''.join(c if ord(c) < 128 else f'#U{ord(c):04x}' for c in relative_path)
    for name in (relative_path, escaped, escaped_lower):
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            return None
        if path.is_file():
            return path
    return None


def verify_source_anchors(catalog: dict[str, Any], source_root: Path) -> dict[str, Any]:
    """Independently confirm each reference excerpt exists on claimed PDF page or HTML text.

    No OCR and no silent fallback when page extraction fails. HTML references have page=1.
    """
    import pymupdf as fitz
    from bs4 import BeautifulSoup
    doc_contents = {}
    failures = []
    root = source_root.resolve()
    for d in catalog["documents"]:
        path = reference_path(root, d["relative_path"])
        if path is None:
            failures.append({"source": d["relative_path"], "reason": "missing or outside root"})
            continue
        content = path.read_bytes()
        if _document_digest(content) != d["sha256"]:
            failures.append({"source": d["relative_path"], "reason": "SHA256 mismatch"})
            continue
        if path.suffix.lower() == ".pdf":
            with fitz.open(stream=content, filetype="pdf") as pdf:
                doc_contents[d["sha256"]] = [pilot_norm(page.get_text()) for page in pdf]
        else:
            from extraction import prepare
            prep = prepare([(path.name, content)])
            doc_contents[d["sha256"]] = [pilot_norm(" ".join(s.text for s in prep.sections))]
    for case in catalog["cases"]:
        pages = doc_contents.get(case["document_sha256"])
        if not pages:
            continue
        p = case["page"]
        if p > len(pages) or pilot_norm(case["quote_anchor"]) not in pages[p-1]:
            failures.append({"case_id": case["case_id"], "reason": "anchor not on declared page"})
    return {"checked_cases": len(catalog["cases"]), "source_documents_present": len(doc_contents),
            "failures": failures, "passed": not failures}


def _models_from_batch(batch: ResearchBatch) -> list[dict[str, Any]]:
    docs = {d.document_id: d for d in batch.documents}
    initiatives = {i.initiative_id: i for i in batch.initiatives}
    sections = {s.section_id: s for s in batch.source_sections}
    blocked = set(audit_batch(batch).blocked_ids)
    records = []
    for ev in batch.evidence:
        doc = docs[ev.document_id]
        init = initiatives.get(ev.initiative_id)
        section = sections[ev.section_id]
        records.append({
            "document_sha256": doc.file_sha256,
            "quote": ev.verbatim_quote,
            "evidence_type": ev.evidence_type.value,
            "initiative": init.canonical_name if init else None,
            "aliases": init.aliases if init else [],
            "metric_value": ev.metric_value,
            "metric_unit": ev.metric_unit,
            "source_text": section.text,
            "evidence_id": ev.evidence_id,
            "blocked": ev.evidence_id in blocked,
        })
    return records


def _matched_source(quote_anchor: str, quote: str) -> str | None:
    """Exact match or clearly marked partial/variant overlap from older HTML parsers.

    Never treat a fuzzy hit as exact citation support. Require shared numeric
    anchors AND six ordered consecutive tokens to avoid topic-only matches.
    """
    if pilot_norm(quote_anchor) in pilot_norm(quote):
        return "EXACT_ANCHOR"
    tokenize = lambda s: re.findall(r"[a-z]+|\d+(?:[.,]\d+)*%?", pilot_norm(s))
    want, got = tokenize(quote_anchor), tokenize(quote)
    if len(want) < 8 or len(got) < 8:
        return None
    numbers = lambda words: {w for w in words if re.search(r"\d", w)}
    if not numbers(want).issubset(numbers(got)):
        return None
    blocks = SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks()
    overlap = sum(b.size for b in blocks)
    if max(b.size for b in blocks) < 6 or overlap < 0.6 * min(len(want),len(got)):
        return None
    return "SOURCE_VARIANT_OR_PARTIAL_QUOTE"


def _metric_token_present(token: str | None, row: dict[str, Any]) -> bool:
    if not token:
        return True
    actual = " ".join((row.get("metric_value") or "", row.get("metric_unit") or ""))
    expected = pilot_norm(token)
    if re.fullmatch(r"\d+(?:\.\d+)?", expected):
        return bool(re.search(r"(?<![\d.])" + re.escape(expected) + r"(?![\d.])",actual))
    return expected in pilot_norm(actual)


def _named(model: dict[str, Any], target: str) -> bool:
    return pilot_norm(target) in {pilot_norm(model["initiative"]), *(pilot_norm(a) for a in model["aliases"])}


def evaluate(catalog: dict[str, Any], batches: list[ResearchBatch]) -> dict[str, Any]:
    """Evaluate selected source-anchored cases, NOT population recall or precision.

    Each case is counted at most once even if multiple model rows match the anchor.
    No scoring against an absent document: it is NOT_ATTEMPTED, not a model miss.
    """
    raw_records = [record for b in batches for record in _models_from_batch(b)]
    distinct = {}
    for r in raw_records:
        key = (r["document_sha256"], pilot_norm(r["quote"]), pilot_norm(r["initiative"] or ""),r["evidence_type"])
        distinct.setdefault(key,r)
    records = list(distinct.values())
    available_documents = {d.file_sha256 for b in batches for d in b.documents}
    results = []
    for case in catalog["cases"]:
        case_id = case["case_id"]
        status = case["annotation_status"]
        if case["document_sha256"] not in available_documents:
            results.append({"case_id": case_id, "result": "NOT_ATTEMPTED", "annotation_status": status})
            continue
        matches = [(r, _matched_source(case["quote_anchor"],r["quote"]))
                   for r in records if r["document_sha256"] == case["document_sha256"]]
        matches = [(r, match) for r, match in matches if match]
        exact_matches = [r for r,match in matches if match == "EXACT_ANCHOR"]
        any_matches = [r for r,_ in matches]
        if case["decision"] == "FORBIDDEN_ATTRIBUTION":
            wrong = [m for m in any_matches if _named(m,case["forbidden_initiative"])]
            verdict = "FORBIDDEN_ATTRIBUTION" if wrong else "NO_FORBIDDEN_ATTRIBUTION_FOUND"
            results.append({"case_id":case_id,"result":verdict,"annotation_status":status,
                            "candidate_ids": [m["evidence_id"] for m in wrong[:5]]})
            continue
        if not matches:
            verdict = "ANCHOR_NOT_EXTRACTED"
            kept = []
        else:
            typed = [m for m in any_matches if m["evidence_type"] in case["accepted_types"]]
            named = [m for m in typed if _named(m,case["initiative"])]
            supported = [m for m in named if not m["blocked"] and pilot_norm(m["quote"]) in pilot_norm(m["source_text"])]
            met = [m for m in supported if _metric_token_present(case.get("required_metric_token"),m)]
            if met:
                matched_exact = any(m in exact_matches for m in met)
                verdict, kept = ("MATCHED" if matched_exact else "MATCHED_SOURCE_VARIANT"), met
            elif supported: verdict,kept = "METRIC_NOT_STRUCTURED",supported
            elif named: verdict,kept = "SOURCE_OR_AUDIT_BLOCKED",named
            elif typed: verdict,kept = "WRONG_OR_MISSING_INITIATIVE",typed
            else: verdict,kept = "WRONG_EVIDENCE_TYPE",any_matches
        results.append({"case_id":case_id,"result":verdict,"annotation_status":status,
                        "candidate_ids":[m["evidence_id"] for m in kept[:5]]})
    counts = Counter(r["result"] for r in results)
    positive = [r for r in results if r["result"] != "NOT_ATTEMPTED" and
                next(c for c in catalog["cases"] if c["case_id"]==r["case_id"])["decision"] == "REQUIRED"]
    excluded = [r for r in results if r["result"] != "NOT_ATTEMPTED" and
                next(c for c in catalog["cases"] if c["case_id"]==r["case_id"])["decision"] == "FORBIDDEN_ATTRIBUTION"]
    return {
        "evaluation_protocol":catalog["protocol_version"],
        "reference_status":"SOURCE_CHECKED_PILOT_NOT_GOLD" if any(c["annotation_status"] != "ADJUDICATED" for c in catalog["cases"]) else "ADJUDICATED_SELECTED_CASES_NOT_EXHAUSTIVE",
        "batches":len(batches), "unique_model_records":len(records),
        "case_results":results,"result_counts":dict(sorted(counts.items())),
        "targeted_case_hit_rate":round(sum(x["result"] in {"MATCHED","MATCHED_SOURCE_VARIANT"} for x in positive)/len(positive),4) if positive else None,
        "exact_anchor_hit_rate":round(sum(x["result"] == "MATCHED" for x in positive)/len(positive),4) if positive else None,
        "targeted_required_cases":len(positive),
        "forbidden_attribution_cases_checked":len(excluded),
        "forbidden_attribution_violations":sum(x["result"] == "FORBIDDEN_ATTRIBUTION" for x in excluded),
        "precision":None,"recall":None,"f1":None,
        "warning":"Selected source-checked cases are NOT an independently adjudicated exhaustive gold dataset. Source-variant hits are partial matches requiring human interpretation. Hit rates are NOT recall; Precision/Recall/F1 must not be claimed.",
    }


def compare_evaluations(reference: dict[str, Any], baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """A case-by-case regression gate; not a substitute for a statistical benchmark."""
    old={r["case_id"]:r["result"] for r in baseline["case_results"]}
    new={r["case_id"]:r["result"] for r in candidate["case_results"]}
    score={"MATCHED":2,"MATCHED_SOURCE_VARIANT":1,"METRIC_NOT_STRUCTURED":0,
           "WRONG_EVIDENCE_TYPE":0,"WRONG_OR_MISSING_INITIATIVE":0,
           "SOURCE_OR_AUDIT_BLOCKED":0,"ANCHOR_NOT_EXTRACTED":0,
           "NO_FORBIDDEN_ATTRIBUTION_FOUND":2,"FORBIDDEN_ATTRIBUTION":0}
    deltas=[]
    for case in reference["cases"]:
        cid=case["case_id"]
        a,b=old.get(cid,"NOT_ATTEMPTED"),new.get(cid,"NOT_ATTEMPTED")
        if a not in score or b not in score:
            change="NOT_COMPARABLE"
        else:
            change="IMPROVED" if score[b]>score[a] else "REGRESSED" if score[b]<score[a] else "UNCHANGED"
        deltas.append({"case_id":cid,"baseline":a,"candidate":b,"change":change})
    return {"comparison":"SELECTED_CASE_REGRESSION_ONLY", "case_changes":deltas,
            "change_counts":dict(sorted(Counter(r["change"] for r in deltas).items())),
            "warning":"Selected-case comparison cannot establish overall model quality. A source variant vs exact anchor is a citation-alignment difference, not necessarily a semantic accuracy improvement."}


def load_batches_from_db(db_path: Path, job_ids: list[str] | None = None) -> list[ResearchBatch]:
    """Latest SQLite snapshots only, including revisions; database is opened read-only."""
    if not db_path.is_file():
        raise ValueError(f"SQLite file not found: {db_path}")
    db = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.row_factory = sqlite3.Row
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "app_batches" not in tables:
            return []
        if job_ids:
            rows = db.execute("SELECT job_id,batch_json FROM app_batches WHERE job_id IN (" +
                              ",".join("?" for _ in job_ids) + ")",tuple(job_ids)).fetchall()
        else:
            rows = db.execute("SELECT job_id,batch_json FROM app_batches").fetchall()
        has_rev = "app_batch_revisions" in tables
        batches = []
        for row in rows:
            content = row["batch_json"]
            if has_rev:
                revision = db.execute("SELECT batch_json FROM app_batch_revisions WHERE job_id=? "
                                      "ORDER BY revision DESC LIMIT 1",(row["job_id"],)).fetchone()
                if revision:content = revision["batch_json"]
            batches.append(ResearchBatch.model_validate_json(content))
        if job_ids and len(rows) < len(set(job_ids)):
            raise ValueError("One or more requested jobs have no completed research batch")
        return batches
    finally:
        db.close()


def pilot_cli(argv: list[str] | None = None) -> int:
    p=argparse.ArgumentParser(description="Read-only source-anchored BankAI evaluation")
    p.add_argument("action", choices=("validate","evaluate","compare"))
    p.add_argument("--cases",required=True,type=Path)
    p.add_argument("--source-root",type=Path,default=Path("data"))
    p.add_argument("--batch",action="append",type=Path,default=[])
    p.add_argument("--baseline-batch",type=Path)
    p.add_argument("--candidate-batch",type=Path)
    p.add_argument("--db",type=Path)
    p.add_argument("--job-id",action="append",default=[])
    p.add_argument("--out",type=Path)
    args=p.parse_args(argv)
    catalog=read_cases(args.cases)
    if args.action == "validate":
        answer=verify_source_anchors(catalog,args.source_root)
        print(json.dumps(answer,ensure_ascii=False,indent=2))
        return 0 if answer["passed"] else 2
    if args.action == "compare":
        if not args.baseline_batch or not args.candidate_batch:
            raise ValueError("compare requires --baseline-batch and --candidate-batch")
        load = lambda f: ResearchBatch.model_validate_json(f.read_text(encoding="utf-8"))
        report = compare_evaluations(catalog,evaluate(catalog,[load(args.baseline_batch)]),
                                    evaluate(catalog,[load(args.candidate_batch)]))
        payload=json.dumps(report,ensure_ascii=False,indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True,exist_ok=True)
            tmp=args.out.with_suffix(args.out.suffix+".tmp")
            tmp.write_text(payload+"\n",encoding="utf-8")
            tmp.replace(args.out)
        print(payload)
        return 0
    batches = [ResearchBatch.model_validate_json(f.read_text(encoding="utf-8")) for f in args.batch]
    if args.db: batches.extend(load_batches_from_db(args.db,args.job_id or None))
    if not batches:
        raise ValueError("No completed research batches available for evaluation")
    report=evaluate(catalog,batches)
    payload=json.dumps(report,ensure_ascii=False,indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True,exist_ok=True)
        # Snapshot only: never change source SQLite, model outputs, or reference cases.
        tmp=args.out.with_suffix(args.out.suffix+".tmp")
        tmp.write_text(payload+"\n",encoding="utf-8")
        tmp.replace(args.out)
    print(payload)
    return 0


# --- R1 preregistered acceptance policy (provisional until independent gold) ---
R1_GOLD_POLICY = {
    'version':'r1-gold-1',
    'count_metrics':{
        'commitment_extraction':{'precision':.95,'recall':.90,'min_gold':30},
        'outcome_extraction':{'precision':.95,'recall':.90,'min_gold':30},
        'identity_resolution':{'precision':.95,'recall':.90,'min_gold':20},
        'direct_matching':{'precision':.95,'recall':.90,'min_gold':20},
        'positive_value':{'precision':.95,'recall':.90,'min_gold':10},
        'negative_value':{'precision':.95,'recall':.90,'min_gold':10},
        'progress_only':{'precision':.90,'recall':.90,'min_gold':10},
    },
    'accuracy_metrics':{
        **{f'coding_{k}':{'accuracy':.90,'min_total':30} for k in CODE},
        **{f'field_{k}':{'accuracy':.90,'min_total':30} for k in ('investment_type','stated_goal','delivery_timeframe')},
        'summary_zh':{'accuracy':.95,'min_total':30},'summary_en':{'accuracy':.95,'min_total':30},
    },
    'critical_errors':('fabricated_source','wrong_issuer_or_product','future_as_observed','unsupported_positive','post_origin_coding','false_complete_search'),
}


def r1_gold_gate(*, count_results, accuracy_results, critical_errors, held_out, independent_adjudication,
                 complete_source_review, frozen_comparison):
    """Gate only already independently scored results. Never labels or calls a model.

    Missing strata or support => INSUFFICIENT, not PASS. Gates are proposed
    engineering thresholds, not statistical proof or a substitute for blind review.
    """
    policy=R1_GOLD_POLICY; checks={}
    def check_int(v): return type(v) is int and v>=0
    def count_result(name,p):
        row=count_results.get(name)
        if row is None: return {'status':'INSUFFICIENT','reason':'Missing scored stratum'}
        if set(row)!={'tp','fp','fn'} or not all(check_int(v) for v in row.values()): raise ValueError('Invalid count metric '+name)
        m=metrics(**row); n=row['tp']+row['fn']
        if n<p['min_gold']: status='INSUFFICIENT'
        else: status='PASS' if m['precision'] is not None and m['recall'] is not None and m['precision']>=p['precision'] and m['recall']>=p['recall'] else 'FAIL'
        return {'status':status,'gold_count':n,**m}
    for k,p in policy['count_metrics'].items(): checks[k]=count_result(k,p)
    for k,p in policy['accuracy_metrics'].items():
        row=accuracy_results.get(k)
        if row is None: checks[k]={'status':'INSUFFICIENT','reason':'Missing scored field'};continue
        if set(row)!={'correct','total'} or not all(check_int(v) for v in row.values()) or row['correct']>row['total']: raise ValueError('Invalid accuracy metric '+k)
        accuracy=row['correct']/row['total'] if row['total'] else None
        status='INSUFFICIENT' if row['total']<p['min_total'] else ('PASS' if accuracy>=p['accuracy'] else 'FAIL')
        checks[k]={'status':status,**row,'accuracy':accuracy}
    for k in policy['critical_errors']:
        v=critical_errors.get(k)
        if v is not None and not check_int(v): raise ValueError('Invalid critical error count')
        checks['critical_'+k]={'status':'INSUFFICIENT' if v is None else ('FAIL' if v else 'PASS'),'count':v}
    for k,v in {'held_out':held_out,'independent_adjudication':independent_adjudication,
                'complete_source_review':complete_source_review,'frozen_comparison':frozen_comparison}.items():
        checks[k]={'status':'PASS' if v is True else 'INSUFFICIENT'}
    states={x['status'] for x in checks.values()}
    return {'policy_version':policy['version'],'status':'FAIL' if 'FAIL' in states else ('INSUFFICIENT' if 'INSUFFICIENT' in states else 'PASS'),
            'checks':checks,'note':'Engineering gate only; no claim of population accuracy.'}
