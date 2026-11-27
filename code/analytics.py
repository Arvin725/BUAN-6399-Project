"""BankAI analytics — consolidated production module."""
from __future__ import annotations

# --- Research Dataset ---
import argparse,csv,io,json,sqlite3,uuid
from collections import Counter,defaultdict
from contextlib import closing
from datetime import date,datetime,timezone
from pathlib import Path
from tracking import DEFAULT_DB, _readonly, _id, _json
from tracking import build_snapshot, _load_decisions, assess
from evaluation import require, exact_fields, digest, source_inventory
from jobs import _bank_identity
from integrity import write_json

ROOT=Path(__file__).resolve().parents[1]
VERSION='m3-1'
FIELDS={'specificity':(0,1,2),'success_metric':(0,1),'timeframe':(0,1,2),'rollout':('PILOT','PHASED','FULL','UNCLEAR'),'governance':(0,1),'tracking':(0,1)}
CODEBOOK={
 'specificity':'0 vague aspiration; 1 identifiable intended action; 2 explicit deliverable or measurable target. Review only original commitment.',
 'success_metric':'1 explicit prospective success metric/target; 0 not stated in reviewed commitment. Historical KPI is not a prospective target.',
 'timeframe':'0 no delivery window; 1 broad window; 2 specific dated period. Publication date is not delivery date.',
 'rollout':'PILOT / PHASED / FULL only when explicitly stated; UNCLEAR when not stated. Null if not assessable.',
 'governance':'1 explicitly stated governance/control mechanism for commitment; 0 not stated.',
 'tracking':'1 explicit monitoring/reporting plan for commitment; 0 not stated.'}
DDL='''CREATE TABLE IF NOT EXISTS app_m3_research_reviews (
 review_id TEXT PRIMARY KEY, report_id TEXT NOT NULL, reviewer TEXT NOT NULL,
 review_json TEXT NOT NULL, created_at TEXT NOT NULL)'''

def _report(con,cutoff):
    s,_=build_snapshot(con); c,l,ids=_load_decisions(con,s['snapshot_id']);return assess(s,c,l,cutoff,ids)

def _anchor_id(a):return _id('m3anchor',a)
def _text(v,label):
    require(isinstance(v,str) and bool(v.strip()),label+' required');return v.strip()

def _known_date(a,cutoff):
    try:return date.fromisoformat(a['publication_date'])<=date.fromisoformat(cutoff)
    except (TypeError,ValueError):return False

def eligibility(row,cutoff):
    reasons=[]
    if row['grouping_status']!='CONFIRMED_GROUPING':reasons.append('GROUPING_NOT_CONFIRMED')
    if not row['bank'] or not row['initiative'] or not row['source_anchors'] or any(a['source_flags'] for a in row['source_anchors']):reasons.append('SOURCE_OR_IDENTITY_UNRESOLVED')
    def full(anchor): return anchor.get('analysis_scope')!='FOCUSED_EXPLORATORY'
    if row['source_anchors'] and not any(full(a) for a in row['source_anchors']): reasons.append('FOCUSED_ANALYSIS_NOT_VALIDATED')
    # A later full re-analysis can supersede an exploratory duplicate without
    # deleting history. Each linked observation still needs a full-mode pair.
    if any(l.get('pairs') and not any(full(p.get('earlier_anchor',{})) and full(p.get('later_anchor',{}).get('document',{})) for p in l['pairs']) for l in row.get('links',[])): reasons.append('FOCUSED_FOLLOWUP_NOT_VALIDATED')
    if not all(_known_date(a,cutoff) for a in row['source_anchors']):reasons.append('ORIGINAL_PUBLICATION_DATE_UNRESOLVED_OR_AFTER_CUTOFF')
    return reasons

def template(report):
    references=[]
    for r in report['rows']:
        anchors=[{'anchor_id':_anchor_id(a),**a} for a in r['source_anchors']]
        references.append({'commitment_id':r['commitment_id'],'row_sha256':digest(r),'bank':r['bank'],'initiative':r['initiative'],
            'statement':r['statement'],'scope_hint':r['research_scope_hint'],'eligibility_blockers':eligibility(r,report['as_of']),
            'anchors':anchors,'tracking':{k:r[k] for k in ('outcome_signal','coverage','links','review_status','flags','grouping_review')}})
    return {'plan':{'report_id':report['report_id'],'as_of':report['as_of'],'reviewer':'','decisions':[]},
            'codebook':CODEBOOK,'references':references,'warning':'Human review only. Do not copy preliminary coding without independent source inspection.'}

def validate_plan(report,plan):
    exact_fields(plan,{'report_id','as_of','reviewer','decisions'},'Plan')
    require(plan['report_id']==report['report_id'] and plan['as_of']==report['as_of'],'Stale report/cutoff; regenerate packet')
    reviewer=_text(plan['reviewer'],'Reviewer'); rows={r['commitment_id']:r for r in report['rows']};seen=set();out=[]
    require(isinstance(plan['decisions'],list) and bool(plan['decisions']),'Explicit decisions required')
    for d in plan['decisions']:
        exact_fields(d,{'commitment_id','row_sha256','decision','reason','research_scope','scope_reason','coding','outcome_attestation'},'Decision')
        cid=d['commitment_id'];require(isinstance(cid,str) and cid in rows and cid not in seen,'Unknown/duplicate commitment');seen.add(cid);r=rows[cid]
        require(d['row_sha256']==digest(r),'Stale commitment row');_text(d['reason'],'Decision rationale')
        require(d['decision'] in ('APPROVE','EXCLUDE','DEFER'),'Invalid decision')
        if d['decision']!='APPROVE':
            require(all(d[k] is None for k in ('research_scope','scope_reason','coding','outcome_attestation')),'Non-approval cannot set coding/outcome');out.append(d);continue
        require(not eligibility(r,report['as_of']),'Approval blocked: '+', '.join(eligibility(r,report['as_of'])))
        require(d['research_scope'] in ('AI','DIGITAL','UNDETERMINED'),'Invalid research scope');_text(d['scope_reason'],'Source-based scope rationale (include source locator)')
        # Reviewer attests classification from original documents; retain exact source anchors.
        exact_fields(d['coding'],FIELDS,'Coding');anchors={_anchor_id(a):a for a in r['source_anchors'] if a.get('analysis_scope')!='FOCUSED_EXPLORATORY'}
        for key,allowed in FIELDS.items():
            c=d['coding'][key];exact_fields(c,{'value','rationale','anchor_ids'},key)
            v=c['value'];require(v is None or (type(v) is type(allowed[0]) and v in allowed),f'Invalid {key} code')
            _text(c['rationale'],key+' rationale')
            ids=c['anchor_ids'];require(isinstance(ids,list) and bool(ids) and all(isinstance(i,str) and i in anchors for i in ids) and len(ids)==len(set(ids)),key+' must cite original commitment anchors')
        o=d['outcome_attestation'];exact_fields(o,{'reviewed','rationale'},'Outcome attestation');require(type(o['reviewed']) is bool,'Explicit outcome review boolean required');_text(o['rationale'],'Outcome rationale')
        # Attestation does not override M2-B outcome classification or link decisions.
        out.append(d)
    return {**plan,'reviewer':reviewer,'decisions':out}

def _latest(con,report):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_m3_research_reviews'").fetchone():return {}
    latest={}
    for row in con.execute('SELECT * FROM app_m3_research_reviews WHERE report_id=? ORDER BY created_at,rowid',(report['report_id'],)):
        plan=validate_plan(report,json.loads(row['review_json']))
        for d in plan['decisions']:latest[d['commitment_id']]={**d,'review_id':row['review_id'],'reviewer':row['reviewer'],'reviewed_at':row['created_at']}
    return latest

def corpus_inventory(report,root):
    available=source_inventory(root); hashes={d['file_sha256'] for d in report['documents']}
    full={d['file_sha256'] for d in report['documents'] if d.get('analysis_scope')!='FOCUSED_EXPLORATORY'}
    return {'distinct_original_documents':len(available),'distinct_analyzed_documents':len(hashes),
            'analyzed_original_documents':len(hashes&set(available)),
            'not_analyzed_original_documents':len(set(available)-hashes),
            'focused_only_original_documents':len((hashes-full)&set(available)),
            'full_mode_original_documents':len(full&set(available)),
            'awaiting_full_mode_original_documents':len(set(available)-full),
            'missing_analyzed_hashes':sorted(hashes-set(available)),
            'original_documents':[{'sha256':h,'path':v['path'],'analyzed_in_current_workbench':h in hashes} for h,v in sorted(available.items())]}

def apply_review(db,root,plan):
    """Only explicit operator-provided decisions; current report and sources checked.
    All writes append to a dedicated M3 table in one transaction."""
    from integrity import source_traceability
    with closing(sqlite3.connect(Path(db).resolve(strict=True),timeout=30)) as con,con:
        con.row_factory=sqlite3.Row;con.execute('PRAGMA foreign_keys=ON');con.execute('BEGIN IMMEDIATE')
        report=_report(con,plan['as_of']);clean=validate_plan(report,plan)
        require(source_traceability(root,db,report)['passed'],'Original-source traceability failed; no review saved')
        con.execute(DDL);rid='m3review_'+uuid.uuid4().hex
        con.execute('INSERT INTO app_m3_research_reviews VALUES (?,?,?,?,?)',(rid,report['report_id'],clean['reviewer'],_json(clean),datetime.now(timezone.utc).isoformat()))
    return {'review_id':rid,'report_id':report['report_id'],'decisions':len(clean['decisions'])}

def _outcome(row,review):
    if not review or not review['outcome_attestation']['reviewed']:return None,'OUTCOME_NOT_REVIEWED'
    state=row['outcome_signal']
    if state=='FOUND' and row['candidate_count']>0 and row['supported_link_count']==row['candidate_count']:
        return 1,'REVIEWED_DISCLOSURE_PRESENT'
    if state=='SEARCHED_NO_PUBLIC_SIGNAL' and row['coverage'] and row['coverage']['status']=='REVIEWED_DECLARED_SCOPE':
        return 0,'NO_SIGNAL_IN_REVIEWED_SCOPE'
    return None,state if state!='FOUND' else 'UNRESOLVED_LINK_REVIEW'

def build_dataset(report,reviews,missing_sources=(),corpus=None):
    rows=[];flow=Counter();missing=set(missing_sources)
    for r in report['rows']:
        d=reviews.get(r['commitment_id']);blockers=eligibility(r,report['as_of']);source_missing=bool(missing) # fail closed if current corpus changed
        if source_missing:blockers.append('CURRENT_ORIGINAL_CORPUS_MISSING')
        approval='APPROVED' if d and d['decision']=='APPROVE' and not blockers else ('EXCLUDED' if d and d['decision']=='EXCLUDE' else 'PENDING')
        flow[approval]+=1; coding=d['coding'] if approval=='APPROVED' else None
        observed,reason=_outcome(r,d if approval=='APPROVED' else None)
        # Undetermined scope is retained in approved register but not in AI/digital comparisons.
        row={**r,'report_id':report['report_id'],'registry_id':report['registry_id'],'dataset_version':VERSION,'approval_status':approval,'eligibility_blockers':blockers,'research_review':d,'research_scope':d['research_scope'] if approval=='APPROVED' else None,
            'bank_key':_bank_identity(r['bank']) or None,'coding':coding,
            'public_signal_observed':observed,'public_signal_basis':reason,'formal_research_approved':approval=='APPROVED',
            'success':None,'roi':None}
        rows.append(row)
    body={'dataset_version':VERSION,'report_id':report['report_id'],'as_of':report['as_of'],'registry_id':report['registry_id'],
          'counts':{'tracked':len(rows),'grouping_excluded':len(report['excluded_groupings']),'approved':flow['APPROVED'],'pending':flow['PENDING'],'excluded':flow['EXCLUDED']},
          'rows':rows,'excluded_groupings':report['excluded_groupings'],'missing_source_hashes':sorted(missing), 'source_corpus':corpus, 'codebook':CODEBOOK,
          'limitations':['Approval is a human source/coding attestation, not Gold Dataset validation.', 'Public signal is observed disclosure, not successful implementation. Missing outcomes stay null.', 'Only current report/cutoff reviews apply. A changed corpus or grouping invalidates old reviews.', 'Candidate counts are not a population estimate.']}
    return {'dataset_id':_id('m3dataset',body),**body}

def read_dataset(db=DEFAULT_DB,as_of=None,root=ROOT):
    cutoff=as_of or date.today().isoformat()
    with closing(_readonly(db)) as con:
        con.execute('BEGIN');report=_report(con,cutoff);reviews=_latest(con,report)
    corpus=corpus_inventory(report,root)
    return build_dataset(report,reviews,corpus['missing_analyzed_hashes'],corpus)

def csv_text(rows):
    fields=['report_id','registry_id','dataset_version','commitment_id','bank','bank_key','initiative','statement','scope','research_scope','as_of','approval_status','outcome_signal','public_signal_observed','public_signal_basis','success','roi',*FIELDS,'eligibility_blockers','source_anchors','coverage','links','grouping_review','research_review','coding']
    buf=io.StringIO(newline='');w=csv.DictWriter(buf,fieldnames=fields);w.writeheader()
    for r in rows:
        vals={k:r.get(k) for k in fields};vals.update({k:r['coding'][k]['value'] if r['coding'] else None for k in FIELDS})
        # Prevent spreadsheet formula injection from external source text.
        def cell(x):
            if isinstance(x,(list,dict)):return _json(x)
            if isinstance(x,str) and x.lstrip().startswith(('=','+','-','@','\t','\r')):return "'"+x
            return x
        w.writerow({k:cell(v) for k,v in vals.items()})
    return buf.getvalue()

def dataset_cli(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['packet','review','export']);p.add_argument('--db',type=Path,default=DEFAULT_DB);p.add_argument('--as-of',default=date.today().isoformat());p.add_argument('--out',type=Path,required=True);p.add_argument('--plan',type=Path);a=p.parse_args(argv)
    if a.out.exists():p.error('Choose a new output path')
    if (a.action=='review')!=bool(a.plan):p.error('--plan required only for review')
    a.out.parent.mkdir(parents=True,exist_ok=True)
    if a.action=='packet':
        with closing(_readonly(a.db)) as con:
            con.execute('BEGIN');report=_report(con,a.as_of)
        result=template(report)
    elif a.action=='review':result=apply_review(a.db,ROOT,json.loads(a.plan.read_text(encoding='utf-8-sig')))
    else:
        result=export_bundle(read_dataset(a.db,a.as_of),a.out);print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    write_json(a.out,result);print(json.dumps({'output':str(a.out),'report_id':result.get('report_id',result.get('plan',{}).get('report_id'))},ensure_ascii=False));return 0


# --- Research Statistics ---
from collections import Counter,defaultdict
from datetime import date
from itertools import combinations
from math import sqrt
from pathlib import Path

from integrity import write_json

MIN_ASSOCIATION_N=10  # conservative reporting gate, not a statistical power guarantee

def ratio(n,d):return n/d if d else None

def describe(rows):
    n=len(rows);c=Counter(r['public_signal_observed'] for r in rows);known=c[0]+c[1]
    return {'n':n,'reviewed_disclosure_present':c[1],'no_signal_in_reviewed_scope':c[0],'unresolved':c[None],
        'known_signal_n':known,'observed_disclosure_fraction_all':ratio(c[1],n),
        'observed_disclosure_fraction_known_only':ratio(c[1],known),
        'unknown_fraction':ratio(c[None],n),'tracking_statuses':dict(sorted(Counter(r['outcome_signal'] for r in rows).items())),
        'adverse_disclosure_rows':sum(any(l['review_status']=='SUPPORTED' and l['polarity']=='ADVERSE_DISCLOSURE' for l in r['links']) and r['public_signal_observed']==1 for r in rows)}

def values(row,field):return row['coding'][field]['value']

def by_group(rows,key):
    groups=defaultdict(list)
    for r in rows:groups[key(r)].append(r)
    return [{'group':k,**describe(v)} for k,v in sorted(groups.items(),key=lambda item:str(item[0]))]

def ranks(v):
    order=sorted(range(len(v)),key=lambda i:v[i]);out=[0.]*len(v);i=0
    while i<len(order):
        j=i+1
        while j<len(order) and v[order[j]]==v[order[i]]:j+=1
        for k in order[i:j]:out[k]=(i+1+j)/2
        i=j
    return out

def spearman(x,y):
    if len(x)<2:return None
    a,b=ranks(x),ranks(y);ma=sum(a)/len(a);mb=sum(b)/len(b)
    num=sum((u-ma)*(v-mb) for u,v in zip(a,b));den=sqrt(sum((u-ma)**2 for u in a)*sum((v-mb)**2 for v in b))
    return num/den if den else None

def associations(rows):
    numeric=[k for k in FIELDS if k!='rollout'];out=[]
    for a,b in combinations(numeric,2):
        pairs=[(values(r,a),values(r,b)) for r in rows if values(r,a) is not None and values(r,b) is not None]
        x=[p[0] for p in pairs];y=[p[1] for p in pairs]
        valid=len(pairs)>=MIN_ASSOCIATION_N and len(set(x))>1 and len(set(y))>1
        out.append({'x':a,'y':b,'n':len(pairs),'spearman':spearman(x,y) if valid else None,
                    'status':'DESCRIPTIVE_ONLY' if valid else 'INSUFFICIENT_N_OR_VARIATION'})
    return out

def coverage_key(r):
    """Conservative common-scope screen. Same declared protocol, sources and
    follow-up duration; no claim that this guarantees identical detection.
    """
    c=r['coverage'];obs=r['public_signal_observed']
    if obs is None or not c or c['status']!='REVIEWED_DECLARED_SCOPE' or c['search_end']!=r['as_of']:return None
    if c['not_before'] and c['not_before']>r['as_of']:return None
    dates=[a['publication_date'] for a in r['source_anchors']]
    if not dates or any(not d for d in dates):return None
    if c['search_start']!=min(dates):return None
    if obs==1:
        refs={d['document_ref'] for d in c['documents_reviewed']}
        if not all(any(p['later_anchor']['document']['document_ref'] in refs for p in l['pairs']) for l in r['links'] if l['review_status']=='SUPPORTED'):return None
    return (r['research_scope'],c['scope_description'].strip(),tuple(sorted(c['source_types'])),(date.fromisoformat(c['search_end'])-date.fromisoformat(c['search_start'])).days)

def sensitivity(rows):
    # Not-yet-evaluable units are not members of the evaluation-opportunity cohort.
    cohort=[r for r in rows if r['outcome_signal']!='NOT_YET_EVALUABLE'];d=describe(cohort);n=d['n'];p=d['reviewed_disclosure_present'];u=d['unresolved']
    return {'eligible_for_sensitivity_n':n,'excluded_not_yet_evaluable':len(rows)-n,'known_only_fraction':d['observed_disclosure_fraction_known_only'],
            'hypothetical_missing_all_no_signal':ratio(p,n),'hypothetical_missing_all_signal':ratio(p+u,n),
            'interpretation':'Extreme hypothetical missing-value scenarios for observed disclosure in this reviewed corpus; not a success rate, confidence interval, or population bound. Unknown maturity/coverage remains a limitation.'}

def analyze(dataset):
    approved=[r for r in dataset['rows'] if r['approval_status']=='APPROVED']; scoped=[r for r in approved if r['research_scope'] in ('AI','DIGITAL')]
    cohorts=defaultdict(list)
    for r in scoped:
        key=coverage_key(r)
        if key:cohorts[key].append(r)
    comparable=[]
    for key,rows in sorted(cohorts.items()):
        comparisons=[]; outcome_correlations=[]
        for field in FIELDS:
            cells=by_group(rows,lambda r:values(r,field));comparisons.append({'field':field,'groups':cells})
            if field!='rollout':
                pairs=[(values(r,field),r['public_signal_observed']) for r in rows if values(r,field) is not None]
                x=[p[0] for p in pairs];y=[p[1] for p in pairs];valid=len(pairs)>=MIN_ASSOCIATION_N and len(set(x))>1 and len(set(y))>1
                outcome_correlations.append({'field':field,'n':len(pairs),'spearman':spearman(x,y) if valid else None,'status':'DESCRIPTIVE_ONLY' if valid else 'INSUFFICIENT_N_OR_VARIATION'})
        comparable.append({'research_scope':key[0],'scope_description':key[1],'source_types':list(key[2]),'followup_days':key[3],
                           'summary':describe(rows),'feature_cross_tabs':comparisons,'feature_outcome_correlations':outcome_correlations,'commitment_ids':[r['commitment_id'] for r in rows]})
    scopes=[]
    for scope in ('AI','DIGITAL'):
        rows=[r for r in scoped if r['research_scope']==scope]
        scopes.append({'research_scope':scope,'summary':describe(rows),'by_bank':by_group(rows,lambda r:r['bank_key']),
            'by_feature':[{'field':f,'missing_code_n':sum(values(r,f) is None for r in rows),'groups':by_group(rows,lambda r:values(r,f))} for f in FIELDS],
            'coding_correlations':associations(rows),'sensitivity':sensitivity(rows)})
    return {'dataset_id':dataset['dataset_id'],'as_of':dataset['as_of'],'data_status':'APPROVED_CORPUS_DESCRIPTIVE_ONLY' if approved else 'NO_APPROVED_RESEARCH_SAMPLE',
            'sample_flow':dataset['counts'],'source_corpus':dataset['source_corpus'],'candidate_tracking_counts':dict(sorted(Counter(r['outcome_signal'] for r in dataset['rows']).items())),
            'approved_summary':describe(approved),'approved_banks':len({r['bank_key'] for r in approved}),
            'approved_scope_undetermined':len(approved)-len(scoped),'scope_results':scopes,'common_scope_cohorts':comparable,
            'common_scope_eligible_n':sum(len(v) for v in cohorts.values()),'common_scope_excluded_n':len(scoped)-sum(len(v) for v in cohorts.values()),
            'regression':{'status':'NOT_RUN','reason':'No causal or predictive regression specified/validated; clustered commitments, selected corpus and disclosure missingness require a separate sample-design review.'},
            'min_coding_correlation_n':MIN_ASSOCIATION_N,'limitations':['One row per independently reviewed commitment; banks/products may contribute multiple dependent rows.',
              'Candidate and approved counts are separate. AI and digital analyses are separate; undetermined scope omitted from comparisons.',
              'Known-only denominator may be selected. All fractions describe disclosed signals, not actual success, ROI or causality.',
              'Feature cross-tabs are descriptive. Common-scope comparisons require explicit matched protocol and window; no claim of comparable ascertainment or statistical significance.',
              'Spearman coding correlations are descriptive, pairwise-complete and subject to an explicit minimum-n and variation guard. No p-values.']}

def export_bundle(dataset,out):
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    stats=analyze(dataset);approved=[r for r in dataset['rows'] if r['approval_status']=='APPROVED'];pending=[r for r in dataset['rows'] if r['approval_status']!='APPROVED']
    write_json(out/'research_dataset.json',dataset);write_json(out/'research_statistics.json',stats)
    for name,rows in [('approved_commitments.csv',approved),('pending_or_excluded_commitments.csv',pending)]:
        (out/name).write_text(csv_text(rows),encoding='utf-8-sig')
    return stats


# --- R1 endpoint: independent from the legacy disclosure-presence statistic ---
def r1_outcome(snapshot, commitment_id):
    """Derive a candidate endpoint from an adjudicated R1 snapshot.

    A classification is not an approval: R2/R3 must verify actual source spans,
    independent commitments, identity and the declared source inventory before
    using these endpoints in formal analytics.
    """
    from models import R1ResearchSnapshot
    from calendar import monthrange
    if not isinstance(snapshot, R1ResearchSnapshot):
        raise TypeError('R1 snapshot required; legacy rows cannot be promoted')
    c=next(x for x in snapshot.commitments if x.commitment_id==commitment_id)
    search=next((x for x in snapshot.searches if x.commitment_id==commitment_id),None)
    facts={f.fact_id:f for f in snapshot.facts}
    anchors={a.anchor_id:a for a in snapshot.anchors}
    sources={s.file_sha256:s for s in snapshot.sources}
    def fact_sources(f): return [sources[anchors[i].file_sha256] for i in f.anchor_ids]
    origin=[s for i in c.origin_fact_ids for s in fact_sources(facts[i])]
    origin_latest=max((s.publication.latest for s in origin if s.publication),default=None)
    origin_known=bool(origin) and all(s.publication and s.publication.earliest==s.publication.latest and s.provenance=='VERIFIED' for s in origin)
    def horizon_end(day,months):
        y,m=divmod(day.year*12+day.month-1+months,12)
        return day.replace(year=y,month=m+1,day=min(day.day,monthrange(y,m+1)[1]))
    valid_window=bool(search and origin_known and search.window_start==origin_latest and search.window_end==horizon_end(origin_latest,search.horizon_months))
    complete=bool(valid_window and c.review_status=='CONFIRMED' and
                  search.window_start==origin_latest and search.cutoff>=search.window_end and
                  (not c.delivery_period or c.delivery_period.latest<=search.window_end) and
                  search.reviewer and search.inventory_complete and not search.unresolved_material and
                  set(search.reviewed_source_hashes)==set(search.expected_source_hashes) and
                  all(sources[h].coverage=='COMPLETE' and sources[h].provenance=='VERIFIED' and
                      sources[h].publication and sources[h].publication.earliest>origin_latest and sources[h].publication.latest<=search.window_end
                      for h in search.expected_source_hashes))
    signs=set(); progress=False; secondary=[]; observed=[]; unresolved=[]
    for r in snapshot.relations:
        if r.commitment_id!=commitment_id or r.review=='REJECTED': continue
        f=facts[r.fact_id]
        if r.review=='PENDING': unresolved.append(f.fact_id);continue
        fs=fact_sources(f)
        if not (valid_window and all(s.provenance=='VERIFIED' and s.coverage=='COMPLETE' and s.publication and
                    s.publication.earliest>origin_latest and s.publication.latest<=min(search.cutoff,search.window_end) and
                    s.file_sha256 in search.reviewed_source_hashes for s in fs) and
                    f.event_period and f.event_period.earliest>origin_latest and
                    f.event_period.earliest>=search.window_start and f.event_period.latest<=min(s.publication.earliest for s in fs) and f.event_period.latest<=search.window_end and
                    f.modality=='OBSERVED'):
            unresolved.append(f.fact_id);continue
        if r.attribution=='SUPPORTED_TREND' or r.scope!='DIRECT' or r.attribution!='EXPLICIT':
            secondary.append(f.fact_id);continue
        if f.kind in {'DEPLOYMENT','CAPABILITY','ADOPTION'}: progress=True;observed.append(f.fact_id)
        elif f.kind in {'OPERATIONAL_VALUE','FINANCIAL_VALUE','ADVERSE_EVENT'}:
            if f.value_direction=='UNKNOWN': unresolved.append(f.fact_id);continue
            observed.append(f.fact_id)
            if f.value_direction=='MIXED': signs.update(('POSITIVE','NEGATIVE'))
            else: signs.add(f.value_direction)
    complete=complete and not unresolved
    if {'POSITIVE','NEGATIVE'}<=signs: status='MIXED'
    elif 'POSITIVE' in signs: status='POSITIVE'
    elif 'NEGATIVE' in signs: status='NEGATIVE'
    elif 'NEUTRAL' in signs: status='NEUTRAL'
    elif progress: status='PROGRESS_ONLY'
    elif complete and not secondary: status='NO_PUBLIC_SIGNAL'
    else: status='UNKNOWN'
    # A secondary lead may itself conceal a value result. No negative inference
    # until it has been explicitly ruled out or resolved in the research protocol.
    primary_eligible=bool(complete and not secondary and status not in {'MIXED','UNKNOWN'})
    return {'commitment_id':commitment_id,'outcome_status':status,
            'positive_value_signal':int(status=='POSITIVE') if primary_eligible else None,
            'primary_eligible':primary_eligible,'coverage_complete':bool(complete),
            'supporting_fact_ids':sorted(set(observed)),'secondary_fact_ids':sorted(set(secondary)),
            'unresolved_fact_ids':sorted(set(unresolved)),
            'interpretation':'Publicly disclosed value signal, not causation, ROI, or investment success.'}

# --- R4: reconciled, fixed-window research dataset (separate from legacy SQLite) ---
R4_VERSION='r4.0-fixed-window'
R4_CHANNELS=('SEC','IR','NEWSROOM')
R4_CORE={'FILING','ANNUAL_REPORT','INVESTOR_DECK','EARNINGS_TRANSCRIPT'}


def _r4_months(day,months):
    from calendar import monthrange
    y,m=divmod(day.year*12+day.month-1+months,12)
    return day.replace(year=y,month=m+1,day=min(day.day,monthrange(y,m+1)[1]))


def _r4_unique(rows,key):
    result={}
    for r in rows:
        k=r[key]
        if k in result:raise ValueError('Duplicate review key: '+str(k))
        result[k]=r
    return result


def _r4_named(row):
    return all(isinstance(row.get(k),str) and row[k].strip() for k in ('reviewer','rationale'))


def r4_load_evidence(snapshot, job_roots, cases, registry_root=None, *, candidate_inputs=()):
    """Read R2 persisted plans, original bytes, groups and R3 raw HTTP receipts.

    Checks evidence preservation, not model recall or independent human judgment.
    `job_roots` consists of (project/workspace root, actual R2 job ID) pairs.
    """
    from jobs import _r2_folder,_r2_read_plan,_r2_read,_r2_restore_source
    from models import R1ResearchSnapshot,sha256
    from retrieval import official_url,VERSION as r3_version,javascript_shell
    from sources import r2_parse
    from sources import summarize as page_summary
    from extraction import r2_payload,r2_validate_discovery,R2_CONTEXT_CHARS,token_id
    from jobs import _r2_json
    raw_sources={}; parsed_sources={}; scans={}; job_manifest=[]; original_facts={}; original_anchors={}; original_commitments={}; receipts=defaultdict(set); reports=[]
    for root,jid in job_roots:
        root=Path(root).resolve();folder=_r2_folder(root,jid);plan=_r2_read_plan(folder);state=_r2_read(folder/'state.json')
        if state['status']!='PRELIMINARY':raise ValueError('R2 job not complete: '+jid)
        original=R1ResearchSnapshot.model_validate(_r2_read(folder/'research_snapshot.json',expected_hash=state['snapshot_sha256']))
        audit=_r2_read(folder/'stage_audit.json',expected_hash=state.get('stage_audit_sha256'));job_manifest.append({'job_id':jid,'snapshot_sha256':state['snapshot_sha256'],'plan_sha256':plan['plan_sha256'],'audit_sha256':sha256((folder/'stage_audit.json').read_bytes())}); groups=_r4_unique(audit['groups'],'group_id')
        if not audit['full_target_scan_completed'] or audit['api_attempts']!=state['api_attempts'] or len(groups)!=state['completed_groups']:raise ValueError('Incomplete R2 stage audit')
        original_by_anchor={x.anchor_id:x for x in original.anchors}
        expected_groups=set();fact_ids=[];commitment_ids=[];discovery_files=set()
        def discover(parsed,source,g):
            # Read-only adaptive discovery replay. Acknowledgements alone are
            # not sufficient when model-rejected candidates disappear from facts.
            name=g['group_id']+'.discover.json';discovery_files.add(name)
            cp=_r2_read(folder/'checkpoints'/name)
            signature=sha256(_r2_json([plan['policy_sha256'],plan['model'],'discover',r2_payload('discover',source,g,issuer_name=issuer_name)]))
            if cp.get('request_sha256')!=signature:raise ValueError('R2 discovery request changed')
            if cp.get('kind') in {'RESPONSE','REPLAY'} and cp.get('response_sha256')==sha256(_r2_json(cp.get('response'))):
                if cp['kind']=='REPLAY':
                    seed=_r2_read(folder/'replay_seed.json',expected_hash=plan.get('replay_seed_sha256'))
                    if not plan.get('replay_seed_sha256') or cp.get('seed_sha256')!=plan['replay_seed_sha256'] or seed['groups'][g['group_id']]['discovery']!=cp['response']:raise ValueError('R2 replay discovery differs from bound seed')
                return r2_validate_discovery(parsed,g,cp['response'])
            if cp.get('kind')!='SPLIT' or cp.get('reason') not in {'max_output_tokens','validation_error'} or len(g['targets'])<2:raise ValueError('R2 discovery checkpoint invalid')
            if cp['reason']=='validation_error':
                rejected=_r2_read(folder/'rejected_responses'/f'{cp.get("rejected_attempt")}.json',expected_hash=cp.get('rejected_sha256'))
                if not cp.get('rejected_sha256') or rejected.get('stage')!='discover' or rejected.get('unit_id')!=g['group_id']:raise ValueError('R2 discovery rejection checkpoint invalid')
            target=g['targets'];mid=len(target)//2
            def child(lo,hi):
                before=g['context_before']+target[:lo];after=target[hi:]+g['context_after']
                def bounded(seq):
                    found=[];chars=0
                    for item in seq:
                        if chars+len(item['text'])>R2_CONTEXT_CHARS or len(found)>=24:break
                        found.append(item);chars+=len(item['text'])
                    return found
                return {'group_id':token_id('r2g',g['group_id'],str(lo),str(hi)),'targets':target[lo:hi], 'context_before':list(reversed(bounded(reversed(before)))),'context_after':bounded(after)}
            l,la=discover(parsed,source,child(0,mid));r,ra=discover(parsed,source,child(mid,len(target)))
            return l+r,{**la,**ra}
        for entry in plan['sources']:
            issuer_name=entry.get('issuer_name')
            parsed,source,_,planned=_r2_restore_source(root,folder,entry);h=source.file_sha256
            if h in scans:raise ValueError('Select one R2 revision per source, not duplicate jobs')
            raw=(root/entry['registry']['path']).read_bytes();raw_sources[h]=raw;parsed_sources[h]=parsed
            rejected=[];validation_failures=[]
            for g in planned:
                gid=g['group_id'];expected_groups.add(gid);a=groups.get(gid,{});targets=[s['segment_id'] for s in g['targets']]
                if a.get('file_sha256')!=h or a.get('target_segment_ids')!=targets or a.get('scanned_segment_ids')!=targets:raise ValueError('R2 group coverage mismatch')
                fact_ids+=a['fact_ids'];commitment_ids+=a['commitment_ids']
                validation_failures.extend(a.get('validation_failures',[]))
                if a.get('replay_conflicting_decisions'):validation_failures.append({'stage':'classify','error':'Unresolved conflicting archived decisions','candidate_ids':a['replay_conflicting_decisions']})
                candidates,aa=discover(parsed,source,g);byid=_r4_unique(candidates,'candidate_id');reject=_r4_unique(a['rejected_candidates'],'candidate_id')
                kept={token_id('r2f',cid) for cid in byid if cid not in reject}
                if a['candidate_count']!=len(byid) or not set(reject)<=byid.keys() or kept!=set(a['fact_ids']) or len(kept)+len(reject)!=len(byid):raise ValueError('R2 candidate reconciliation mismatch')
                if any(original_by_anchor.get(k)!=v for k,v in aa.items()):raise ValueError('R2 discovery anchors changed')
                rejected.extend({'candidate_id':cid,'anchor_ids':byid[cid]['anchor_ids'],'model_rationale':v['rationale']} for cid,v in reject.items())
            unresolved=page_summary(parsed.pages)['unresolved_pages'] if parsed.pages else []
            scans[h]={'job_id':jid,'issuer_id':source.issuer_id,'source_type':source.source_type,'visual_pages':sorted(set(parsed.visual_review_pages+parsed.layout_fallback_pages)), 'unresolved_pages':unresolved,'groups':len(planned),'rejected_candidates':rejected,'validation_failures':validation_failures,'original_publication':source.publication.model_dump(mode='json') if source.publication else None}
        if discovery_files!={x.name for x in (folder/'checkpoints').glob('*.discover.json')}:raise ValueError('Unexpected/missing R2 discovery checkpoints')
        if set(groups)!=expected_groups or set(fact_ids)!={f.fact_id for f in original.facts} or len(fact_ids)!=len(set(fact_ids)) or set(commitment_ids)!={c.commitment_id for c in original.commitments} or len(commitment_ids)!=len(set(commitment_ids)):raise ValueError('R2 audit/snapshot mismatch')
        for f in original.facts:
            if f.fact_id in original_facts:raise ValueError('Duplicate R2 fact across jobs')
            original_facts[f.fact_id]=f
        original_anchors.update({a.anchor_id:a for a in original.anchors});original_commitments.update({c.commitment_id:c for c in original.commitments})
    # Compact inputs have native replay audits, never fabricated legacy R2 certificates.
    # Only complete technical accounting permits the existing named source review.
    for key,manifest,original,raw,parsed in candidate_inputs:
        for source in original.sources:
            h=source.file_sha256
            if h in scans:raise ValueError('Duplicate candidate/R2 source')
            if sha256(raw[h])!=h or parsed[h].file_sha256!=h:raise ValueError('Candidate source bytes or parser identity changed')
            raw_sources[h]=raw[h];parsed_sources[h]=parsed[h]
            report=manifest['lineage'].get('compact_audits',{}).get(h)
            scans[h]={'job_id':key,'issuer_id':source.issuer_id,'source_type':source.source_type,
                      'visual_pages':sorted(set(parsed[h].visual_review_pages+parsed[h].layout_fallback_pages)),
                      'unresolved_pages':page_summary(parsed[h].pages)['unresolved_pages'] if parsed[h].pages else [], 'groups':None,'rejected_candidates':[],
                      'validation_failures':[{'stage':'intake','error':'Compact/archived source audit qualification pending'}],
                      'candidate_intake':True,'candidate_intake_pending':True,'original_publication':source.publication.model_dump(mode='json') if source.publication else None}
            if report:
                if not report.get('technical_replay_verified') or (report['source_sha256'],report['issuer_id'],report['source_type'])!=(h,source.issuer_id,source.source_type):raise ValueError('Native audit attribution mismatch')
                scans[h].update({k:report[k] for k in ('groups','dispatched_groups','accounted_groups','unresolved_groups','validation_failures','visual_pages','unresolved_pages','rejected_candidates','original_publication','pending_classification','discovery_errors','coding_errors')})
                scans[h]['compact_audit_verified']=True
                scans[h]['candidate_intake_pending']=bool(report['unresolved_groups'] or report['accounted_groups']!=report['groups'] or report['pending_classification'] or report['discovery_errors'])
        for f in original.facts:
            if f.fact_id in original_facts:raise ValueError('Duplicate fact across candidate inputs')
            original_facts[f.fact_id]=f
        original_anchors.update({a.anchor_id:a for a in original.anchors});original_commitments.update({c.commitment_id:c for c in original.commitments})
        job_manifest.append({'job_id':key,'snapshot_sha256':manifest['snapshot_sha256'],'engine':'CANDIDATE_INTAKE','qualification':'SOURCE_REVIEW_REQUIRED','compact_audits':len(manifest['lineage'].get('compact_audits',{}))} if manifest['lineage'].get('compact_audits') else {'job_id':key,'snapshot_sha256':manifest['snapshot_sha256'],'engine':'CANDIDATE_INTAKE','qualification':'PENDING'})
    for path in cases:
        path=Path(path);report=_r2_read(path/'search.json')
        if report.get('version')!=r3_version:raise ValueError('Unknown R3 report version')
        issuer=report['issuer_id']; verified={}
        static_receipts={(e.get('url'),e.get('sha256')) for e in report['http_events'] if e.get('status')=='OK' and e.get('transport')!='browser_rendered_derived'}
        for event in report['http_events']:
            if event.get('status')!='OK':continue
            url=official_url(event['url'],issuer);h=event['sha256']
            if not __import__('re').fullmatch('[0-9a-f]{64}',h):raise ValueError('Invalid HTTP receipt hash')
            raw=(path/'raw'/h).read_bytes()
            if sha256(raw)!=h:raise ValueError('R3 original receipt changed')
            raw_sources.setdefault(h,raw)
            if event.get('transport')=='browser_rendered_derived':
                parent=event.get('static_sha256')
                if (url,parent) not in static_receipts or not isinstance(parent,str) or not __import__('re').fullmatch('[0-9a-f]{64}',parent):raise ValueError('Rendered receipt lacks original static receipt')
                original=(path/'raw'/parent).read_bytes()
                if sha256(original)!=parent or not javascript_shell(original) or event.get('capture_policy')!='visible_dom_sanitized_v1':raise ValueError('Rendered receipt origin mismatch')
            if javascript_shell(raw):continue  # preserve receipt bytes, not evidence or reviewed coverage
            verified.setdefault(url,set()).add(h);receipts[(issuer,url)].add(h)
        reports.append({'path':str(path),'report':report,'verified':verified,'sha256':sha256((path/'search.json').read_bytes())})
    # No dropped evidence: corrections may change semantic interpretation/identity,
    # but original facts and anchors must remain inspectable and every origin represented.
    facts={f.fact_id:f for f in snapshot.facts};anchors={a.anchor_id:a for a in snapshot.anchors}
    if not set(original_facts)<=facts.keys() or any(anchors.get(k)!=v for k,v in original_anchors.items()):raise ValueError('Reviewed snapshot dropped or changed R2 evidence')
    for k,f in original_facts.items():
        if facts[k].issuer_id!=f.issuer_id or not set(f.anchor_ids)<=set(facts[k].anchor_ids):raise ValueError('Reviewed fact lost original attribution/anchors')
    origins={i for c in snapshot.commitments for i in c.origin_fact_ids}
    if not {f.fact_id for f in snapshot.facts if f.kind=='COMMITMENT'}<=origins:raise ValueError('Every commitment fact must be represented in the commitment registry')
    if not {i for c in original_commitments.values() for i in c.origin_fact_ids}<=origins:raise ValueError('R2 commitment origins omitted; retain excluded commitments explicitly')
    if not set(scans)<={s.file_sha256 for s in snapshot.sources}:raise ValueError('Reviewed snapshot omitted a scanned R2 source')
    known={}
    if registry_root is not None:
        from extraction import r2_registry
        for row in r2_registry(Path(registry_root)):
            known[row['file_sha256']]=row['issuer_id']
    for s in snapshot.sources:
        h=s.file_sha256
        if h not in raw_sources:raise ValueError('Missing original bytes for snapshot source: '+h)
        if h not in parsed_sources:
            raw=raw_sources[h];parsed_sources[h]=r2_parse('record.pdf' if raw.startswith(b'%PDF-') else 'record.html',raw)
        if h in scans and (s.issuer_id!=scans[h]['issuer_id'] or s.source_type!=scans[h]['source_type']):raise ValueError('Source attribution/type differs from R2 plan')
    blocks={h:{b.block_id:b for b in p.blocks} for h,p in parsed_sources.items()}
    # Intake verifies each original digest once before passing the immutable
    # in-memory bytes here. Avoid hashing a 20MB annual report for every quote.
    intake_hashes={h for h,v in scans.items() if v.get('candidate_intake')}
    for a in snapshot.anchors:
        b=blocks[a.file_sha256].get(a.block_id)
        if a.file_sha256 in intake_hashes:
            valid=b is not None and sha256(b.text)==a.block_sha256 and b.locator==a.locator and b.text[a.start:a.end]==a.quote
        else:valid=b is not None and a.verify(raw_sources[a.file_sha256],b.text,b.block_id,b.locator)
        if not valid:raise ValueError('Unverified exact source anchor: '+a.anchor_id)
    return {'scans':scans,'receipts':receipts,'reports':reports,'known_sources':known,'raw_sources':raw_sources,'job_manifest':job_manifest}


def _r4_source_ok(source,evidence,reviews,snapshot):
    h=source.file_sha256;scan=evidence['scans'].get(h);r=reviews.get(h,{})
    if not scan or scan.get('candidate_intake_pending') or not _r4_named(r) or source.provenance!='VERIFIED' or source.coverage!='COMPLETE' or not source.publication:return False
    if not source.source_url or h not in evidence['receipts'].get((source.issuer_id,source.source_url),set()):return False
    if scan['unresolved_pages'] or scan.get('validation_failures'):return False
    from extraction import _r2_exact_day
    import re
    anchors={a.anchor_id:a for a in snapshot.anchors};sources={s.file_sha256:s for s in snapshot.sources}
    if source.publication.earliest!=source.publication.latest:return False
    if source.publication_basis=='SOURCE_DATELINE':
        if scan.get('original_publication')!=source.publication.model_dump(mode='json'):return False
    elif source.publication_basis=='OFFICIAL_RECORD':
        day_text=r.get('publication_date_text','')
        if not isinstance(day_text,str) or _r2_exact_day(day_text)!=source.publication.latest:return False
        for aid in source.publication.anchor_ids:
            a=anchors[aid];record=sources[a.file_sha256]
            if record.file_sha256 not in evidence['receipts'].get((source.issuer_id,record.source_url),set()) or day_text not in a.quote or not re.search(r'\b(?:publish(?:ed|ing)?|publication|releas(?:e|ed)|posted|made available)\b',a.quote,re.I):return False
        if source.fiscal_year is not None:
            year=r'\s*'.join(str(source.fiscal_year));match=[anchors[a] for a in source.publication_record_match_anchor_ids]
            if not all(any(a.file_sha256==h and re.search(year,a.quote) and re.search(r'annual\s+report',a.quote,re.I) for a in match) for h in {source.file_sha256,*[anchors[a].file_sha256 for a in source.publication.anchor_ids]}):return False
    else:return False
    rejected=_r4_unique(r.get('rejected_candidate_reviews',[]),'candidate_id')
    required=_r4_unique(scan.get('rejected_candidates',[]),'candidate_id')
    if set(rejected)!=set(required):return False
    facts={f.fact_id:f for f in snapshot.facts}
    for cid,item in rejected.items():
        if not _r4_named(item) or set(item.get('anchor_ids',[]))!=set(required[cid]['anchor_ids']):return False
        if item.get('decision')=='CONFIRM_REJECTED':continue
        f=facts.get(item.get('fact_id'))
        if item.get('decision')!='RESTORED_FACT' or not f or not set(required[cid]['anchor_ids'])<=set(f.anchor_ids):return False
    # A visual review can confirm nothing material was omitted; if material is
    # found, it must be incorporated and the R2 job re-run, not waived here.
    pages=r.get('visual_reviews',[])
    bypage=_r4_unique(pages,'page')
    if set(bypage)!=set(scan['visual_pages']):return False
    return all(p.get('decision')=='NO_ADDITIONAL_MATERIAL' and isinstance(p.get('rationale'),str) and p['rationale'].strip() for p in pages)


def _r4_inventory(snapshot,c,start,end,evidence,spec,source_ok):
    """Independent channel reconciliation; R3 inventory_complete is never trusted."""
    from retrieval import official_url
    from urllib.parse import urlsplit
    from datetime import timedelta
    reasons=[]; in_scope=set(); uncertain=set(); sources={s.file_sha256:s for s in snapshot.sources}
    for s in snapshot.sources:
        if s.issuer_id!=c.issuer_id or s.source_type=='OFFICIAL_METADATA':continue
        p=s.publication
        if p and (p.latest<=start or p.earliest>end):
            if not source_ok.get(s.file_sha256,False):uncertain.add(s.file_sha256)
            continue
        if not p or p.earliest<=start or p.latest>end:uncertain.add(s.file_sha256);continue
        in_scope.add(s.file_sha256)
    missing_known={h for h,i in evidence.get('known_sources',{}).items() if i==c.issuer_id and h not in sources}
    if missing_known:reasons.append('REGISTERED_SOURCE_NOT_IN_SNAPSHOT')
    if uncertain:reasons.append('UNRESOLVED_PUBLICATION_WINDOW')
    if not in_scope:reasons.append('EMPTY_FOLLOWUP_INVENTORY')
    if any(not source_ok.get(h,False) for h in in_scope):reasons.append('UNVERIFIED_OR_UNREVIEWED_SOURCE')
    # Require separately adjudicated SEC, IR and newsroom coverage for this exact
    # window. An attestation must cite successfully fetched archive/index bytes.
    if not _r4_named(spec):reasons.append('NO_INDEPENDENT_INVENTORY_REVIEW')
    channels=_r4_unique(spec.get('channels',[]),'channel'); relevant=[];all_urls=set(); unresolved=set(); official_inventory=set(); successful=defaultdict(set)
    for case in evidence['reports']:
        r=case['report']
        if r['issuer_id']!=c.issuer_id:continue
        for u,hs in case['verified'].items():successful[u].update(hs)
        if 'inventory' not in r:continue
        if date.fromisoformat(r['window_start'])>end or date.fromisoformat(r['window_end'])<start:continue
        relevant.append(case)
        official_inventory.update(r['inventory']);all_urls.update(r['inventory'])
        all_urls.update(r.get('pending_site_links',{}));all_urls.update(r.get('deferred_urls',[]));all_urls.update(r.get('deferred_filing_indexes',[]))
        for f in r.get('filings',[]):all_urls.update((f['url'],f['index_url']))
        for err in r.get('errors',[]):
            # Exact failing URL may be recovered by another case; generic inventory
            # errors cannot be silently ignored.
            u=next((u for u in sorted(all_urls,key=len,reverse=True) if err.startswith(u+': ')),None)
            if u:all_urls.add(u)
            else:reasons.append('UNRESOLVED_ACQUISITION_ERROR')
    through=start-timedelta(days=1)
    intervals=sorted((date.fromisoformat(x['report']['window_start']),date.fromisoformat(x['report']['window_end'])) for x in relevant)
    for lo,hi in intervals:
        if lo<=through+timedelta(days=1):through=max(through,hi)
    if through<end:reasons.append('R3_WINDOW_CASE_COVERAGE_GAP')
    from retrieval import ISSUERS
    cik=ISSUERS.get(c.issuer_id,(None,(),()))[0]
    if not cik:
        reasons.append('ISSUER_SEC_IDENTITY_UNVERIFIED')
        return {'expected_source_hashes':sorted(in_scope),'unresolved_source_hashes':sorted(uncertain|missing_known),'unresolved_urls':[],'case_sha256':[],'replayed_sec_primary_urls':[],'reasons':sorted(set(reasons)),'complete':False}
    sec_index='https://data.sec.gov/submissions/CIK'+cik+'.json'
    if not successful.get(sec_index):reasons.append('SEC_SUBMISSIONS_INVENTORY_MISSING')
    all_urls.add(sec_index)
    for channel in R4_CHANNELS:
        r=channels.get(channel,{})
        if not _r4_named(r) or r.get('window_start')!=str(start) or r.get('window_end')!=str(end) or not r.get('archive_urls'):
            reasons.append('CHANNEL_UNREVIEWED:'+channel);continue
        for url in r['archive_urls']:
            official_url(url,c.issuer_id);host=urlsplit(url).hostname
            if not successful.get(url) or (channel=='SEC')!=(host in {'sec.gov','www.sec.gov','data.sec.gov'}):reasons.append('CHANNEL_RECEIPT_MISSING:'+channel)
            all_urls.add(url)
    dispositions=_r4_unique(spec.get('url_reviews',[]),'url')
    # Rebuild the SEC filing inventory from actual cached response bytes, rather
    # than trusting the possibly partial R3 list or a reviewer checkbox.
    from retrieval import sec_inventory,filing_exhibits,site_links,_artifact_type
    class ReceiptClient:
        def get(self,url):
            h=dispositions.get(url,{}).get('sha256')
            if h not in successful.get(url,set()):raise ValueError('SEC receipt not adjudicated: '+url)
            return evidence['raw_sources'][h],{'url':url,'sha256':h,'status':'OK'}
    primary_urls=set();sec_index_urls=set()
    try:
        filings,records,errors=sec_inventory(ReceiptClient(),c.issuer_id,start,end)
        sec_index_urls.update(x['url'] for x in records);all_urls.update(sec_index_urls)
        if errors:reasons.append('SEC_HISTORY_INCOMPLETE')
        for f in filings:
            primary_urls.add(f['url']);all_urls.update((f['url'],f['index_url']))
            raw,_=ReceiptClient().get(f['index_url'])
            exhibits=filing_exhibits(raw,f,c.issuer_id);all_urls.update(exhibits);primary_urls.update(exhibits)
    except Exception:
        reasons.append('SEC_INVENTORY_REPLAY_INCOMPLETE')
    # Replay static official archive links from the actual received navigation
    # pages too. A reviewed archive with a newly discovered link is incomplete
    # until the link is acquired and dispositioned, even if R3 omitted it.
    archive_urls={u for ch in channels.values() for u in ch.get('archive_urls',[]) if urlsplit(u).hostname not in {'sec.gov','www.sec.gov','data.sec.gov'}}
    visited=set();queue=sorted(archive_urls)
    while queue:
        url=queue.pop(0)
        if url in visited:continue
        visited.add(url);r=dispositions.get(url,{});h=r.get('sha256')
        if h not in successful.get(url,set()):continue
        raw=evidence['raw_sources'][h]
        try:
            if _artifact_type(raw,url)!='html':raise ValueError('Archive must be HTML')
            links=site_links(raw,url,c.issuer_id);all_urls.update(links)
            queue.extend(u for u in links if u not in visited and dispositions.get(u,{}).get('decision')=='INVENTORY_ONLY' and urlsplit(u).hostname not in {'sec.gov','www.sec.gov','data.sec.gov'})
        except ValueError:reasons.append('OFFICIAL_ARCHIVE_REPLAY_INCOMPLETE')
    # Every known URL must have an actual received artifact and disposition.
    # An archive/navigation URL cannot stand in for a missing filing document.
    for url in sorted(all_urls):
        official_url(url,c.issuer_id);r=dispositions.get(url,{});h=r.get('sha256')
        if not _r4_named(r) or h not in successful.get(url,set()):unresolved.add(url);continue
        status=r.get('decision');s=sources.get(h)
        if status=='RESEARCH_SOURCE':
            if h not in in_scope or not source_ok.get(h,False):unresolved.add(url)
        elif status=='OUTSIDE_WINDOW':
            if not s or s.issuer_id!=c.issuer_id or not source_ok.get(h,False) or not s.publication or not (s.publication.latest<=start or s.publication.earliest>end):unresolved.add(url)
        elif status=='INVENTORY_ONLY':
            if h in in_scope or h in uncertain or url in primary_urls or evidence['raw_sources'][h].startswith(b'%PDF-') or any(url==f['url'] for case in relevant for f in case['report'].get('filings',[])):unresolved.add(url)
        elif status=='NON_RESEARCH_CONTENT':
            # Explicit human content review, never a keyword rejection. An already
            # identified in-window research source cannot be waived.
            if h in in_scope or h in uncertain or url in primary_urls or url in sec_index_urls or any(url==f['url'] for case in relevant for f in case['report'].get('filings',[])):unresolved.add(url)
        else:unresolved.add(url)
    if unresolved:reasons.append('UNRECONCILED_OFFICIAL_URLS')
    return {'expected_source_hashes':sorted(in_scope),'unresolved_source_hashes':sorted(uncertain|missing_known),'unresolved_urls':sorted(unresolved),'case_sha256':[x['sha256'] for x in relevant],'replayed_sec_primary_urls':sorted(primary_urls),'reasons':sorted(set(reasons)),'complete':not reasons}


def _r4_outcome(snapshot,c,horizon,cutoff,evidence,review,source_ok):
    facts={f.fact_id:f for f in snapshot.facts};anchors={a.anchor_id:a for a in snapshot.anchors};sources={s.file_sha256:s for s in snapshot.sources}
    def fs(ids):return {anchors[a].file_sha256 for a in ids}
    origins=fs([a for i in c.origin_fact_ids for a in facts[i].anchor_ids]);pub=[sources[h].publication for h in origins]
    start=pub[0].latest if len(pub)==1 and pub[0] and pub[0].earliest==pub[0].latest else None
    end=_r4_months(start,horizon) if start else None
    reasons=[];maturity='UNKNOWN';inventory={'expected_source_hashes':[],'unresolved_source_hashes':[],'unresolved_urls':[],'case_sha256':[],'reasons':[],'complete':False}
    if c.review_status!='CONFIRMED' or not _r4_named(review.get('commitment_reviews',{}).get(c.commitment_id,{})):reasons.append('COMMITMENT_NOT_ADJUDICATED')
    baseline_hashes=fs(c.baseline_anchor_ids)
    if not all(source_ok.get(h,False) for h in baseline_hashes):reasons.append('BASELINE_NOT_VERIFIED')
    baseline_eligible=not reasons
    primary_source_eligible=all(sources[h].source_type in R4_CORE for h in baseline_hashes)
    if not start:reasons.append('ORIGIN_DATE_UNRESOLVED')
    else:
        if c.delivery_timeframe and not c.delivery_period:maturity='UNKNOWN';reasons.append('DELIVERY_DATE_UNRESOLVED')
        elif cutoff<end or (c.delivery_period and (c.delivery_period.latest>end or c.delivery_period.latest>cutoff)):maturity='NOT_YET_EVALUABLE';reasons.append('WINDOW_OR_DELIVERY_NOT_MATURE')
        else:maturity='MATURE'
        spec=review.get('inventory_reviews',{}).get((c.commitment_id,horizon),{})
        inventory=_r4_inventory(snapshot,c,start,end,evidence,spec,source_ok);reasons+=inventory['reasons']
    relations={(r.commitment_id,r.fact_id):r for r in snapshot.relations};adjudications=review.get('relation_reviews',{})
    signs=set();trend_signs=set();core_signs=set();progress=False;adoption=False;core_progress=False;secondary=[];support=[];pending=[];trend=[]
    if start:
        for f in snapshot.facts:
            if f.issuer_id!=c.issuer_id or f.fact_id in c.origin_fact_ids:continue
            hashes=fs(f.anchor_ids);ps=[sources[h].publication for h in hashes]
            if all(p and (p.latest<=start or p.earliest>end) for p in ps):continue
            r=relations.get((c.commitment_id,f.fact_id));a=adjudications.get((c.commitment_id,f.fact_id),{})
            if not r or r.review=='PENDING' or not _r4_named(a) or a.get('decision')!=r.review or not set(r.anchor_ids)&set(c.baseline_anchor_ids) or not set(r.anchor_ids)&set(f.anchor_ids):pending.append(f.fact_id);continue
            if r.review=='REJECTED':continue
            if not all(source_ok.get(h,False) and sources[h].publication.earliest>start and sources[h].publication.latest<=min(end,cutoff) for h in hashes) or not f.event_period or f.event_period.earliest<=start or f.event_period.latest>min(end,cutoff,min(p.earliest for p in ps if p)) or f.modality!='OBSERVED':pending.append(f.fact_id);continue
            direct=r.identity=='SAME' and r.scope=='DIRECT' and r.attribution=='EXPLICIT'
            if not direct:
                if r.attribution=='SUPPORTED_TREND' and f.kind in {'OPERATIONAL_VALUE','FINANCIAL_VALUE'} and f.value_direction!='UNKNOWN':trend.append(f.fact_id);trend_signs.update(('POSITIVE','NEGATIVE') if f.value_direction=='MIXED' else (f.value_direction,))
                else:secondary.append(f.fact_id)
                continue
            if f.kind in {'DEPLOYMENT','CAPABILITY','ADOPTION'}:
                progress=True;adoption|=f.kind=='ADOPTION';core_progress|=all(sources[h].source_type in R4_CORE for h in hashes);support.append(f.fact_id)
            elif f.kind in {'OPERATIONAL_VALUE','FINANCIAL_VALUE','ADVERSE_EVENT'} and f.value_direction!='UNKNOWN':
                sg={'POSITIVE','NEGATIVE'} if f.value_direction=='MIXED' else {f.value_direction};signs.update(sg);support.append(f.fact_id)
                if all(sources[h].source_type in R4_CORE for h in hashes):core_signs.update(sg)
            else:pending.append(f.fact_id)
    if pending:reasons.append('UNADJUDICATED_OR_UNRESOLVED_FACTS')
    if secondary:reasons.append('UNRESOLVED_SECONDARY_EVIDENCE')
    # Separate descriptive evidence state and binary eligibility. A complete
    # observed scope is needed for both positive and non-positive denominators.
    def status(s,p,complete):
        if {'POSITIVE','NEGATIVE'}<=s:return 'MIXED'
        for d in ('POSITIVE','NEGATIVE','NEUTRAL'):
            if d in s:return d
        return 'PROGRESS_ONLY' if p else 'NO_PUBLIC_SIGNAL' if complete else 'UNKNOWN'
    ready=not reasons;direct_ready=ready and not trend
    result=status(signs,progress,direct_ready);core=status(core_signs,core_progress,direct_ready);broad=status(signs|trend_signs,progress,ready)
    investor_followup=any(sources[h].source_type in R4_CORE for h in inventory['expected_source_hashes'])
    primary_ready=direct_ready and primary_source_eligible and investor_followup
    if not investor_followup and not core_signs and not core_progress:core='UNKNOWN'
    def binary(s,ok,mixed=None):return (mixed if s=='MIXED' else int(s=='POSITIVE')) if ok and s!='UNKNOWN' else None
    return {'commitment_id':c.commitment_id,'issuer_id':c.issuer_id,'initiative_id':c.initiative_id,'origin_fact_ids':c.origin_fact_ids,'baseline_anchor_ids':c.baseline_anchor_ids,'investment_type':c.investment_type,'stated_goal':c.stated_goal,'delivery_timeframe':c.delivery_timeframe,'scope_type':c.scope_type,'review_status':c.review_status,'horizon_months':horizon,'cutoff':str(cutoff),'window_start':str(start) if start else None,'window_end':str(end) if end else None,'maturity':maturity,'outcome_status':result,'primary_outcome_status':core,'baseline_eligible':baseline_eligible,'primary_source_eligible':primary_source_eligible,'investor_followup_available':investor_followup,'coverage_complete':bool(inventory['complete'] and not pending and not secondary),'search_status':'NOT_YET_EVALUABLE' if maturity=='NOT_YET_EVALUABLE' else 'COMPLETE_DECLARED_SCOPE' if inventory['complete'] and not pending and not secondary else 'SEARCH_INCOMPLETE','primary_eligible':binary(core,primary_ready) is not None,'positive_value_signal':binary(core,primary_ready),'mixed_as_positive':binary(core,primary_ready,1),'mixed_as_nonpositive':binary(core,primary_ready,0),'direct_or_supported_trend':binary(broad,ready),'broader_source_signal':binary(result,direct_ready),'adoption_or_positive_value':int(adoption or 'POSITIVE' in signs) if direct_ready and result!='MIXED' else None,'coding':{k:v.value for k,v in c.coding.items()},'coding_status':{k:v.status for k,v in c.coding.items()},'supporting_fact_ids':sorted(support),'trend_fact_ids':sorted(trend),'secondary_fact_ids':sorted(secondary),'unresolved_fact_ids':sorted(pending),'exclusion_reasons':sorted(set(reasons+(['SUPPORTED_TREND_ONLY_SENSITIVITY'] if trend else [])+(['MIXED_OUTCOME'] if core=='MIXED' else [])+(['SUPPLEMENTARY_BASELINE_ONLY'] if not primary_source_eligible else [])+(['NO_INVESTOR_FOLLOWUP_SOURCE'] if not investor_followup else []))),'inventory':inventory}


def r4_build(snapshot,evidence,spec,cutoff):
    """Versioned review-bound dataset; no automatic research approvals."""
    from models import R1ResearchSnapshot
    if not isinstance(snapshot,R1ResearchSnapshot) or not isinstance(cutoff,date):raise TypeError('R1 snapshot and fixed cutoff required')
    from models import sha256
    from jobs import _r2_json
    if spec.get('version')!=R4_VERSION:raise ValueError('Unknown R4 review protocol')
    if spec.get('snapshot_sha256')!=sha256(_r2_json(snapshot.model_dump(mode='json'))):raise ValueError('R4 review is not bound to this exact snapshot')
    if cutoff>date.today() or spec.get('cutoff')!=str(cutoff):raise ValueError('R4 cutoff must be frozen in review and not in the future')
    reviews=_r4_unique(spec.get('source_reviews',[]),'file_sha256')
    def pairs(rows,keys):
        out={}
        for r in rows:
            k=tuple(r[x] for x in keys)
            if k in out:raise ValueError('Duplicate review pair')
            out[k]=r
        return out
    review={'commitment_reviews':_r4_unique(spec.get('commitment_reviews',[]),'commitment_id'),'relation_reviews':pairs(spec.get('relation_reviews',[]),('commitment_id','fact_id')),'inventory_reviews':pairs(spec.get('inventory_reviews',[]),('commitment_id','horizon_months'))}
    source_ok={s.file_sha256:_r4_source_ok(s,evidence,reviews,snapshot) for s in snapshot.sources}
    rows=[_r4_outcome(snapshot,c,h,cutoff,evidence,review,source_ok) for h in (12,24) for c in snapshot.commitments]
    cohort=evidence.get('cohort_issuers')
    if cohort is not None:
        for row in rows:row['included_in_study_scope']=row['issuer_id'] in cohort
    known={h:i for h,i in evidence.get('known_sources',{}).items() if cohort is None or i in cohort}; qualified_scans={h for h,v in evidence['scans'].items() if not v.get('candidate_intake_pending')}; missing=sorted(set(known)-qualified_scans);reviewed=sum(bool(source_ok.get(h)) for h in known)
    coverage={'registered_originals':len(known),'scanned_originals':len(set(known)&qualified_scans),'reviewed_originals':reviewed,'registered_issuers':len(set(known.values())) if cohort is None else len(cohort),'scanned_issuers':len({known[h] for h in known if h in qualified_scans}),'cohort_originals_complete':bool(known) and reviewed==len(known) and (cohort is None or set(cohort)<=set(known.values()))}
    return {'version':R4_VERSION,'cutoff':str(cutoff),'rows':rows,'source_checks':source_ok,'original_source_coverage':coverage,'unscanned_original_hashes':missing,'snapshot_sha256':spec['snapshot_sha256'],'review_sha256':sha256(_r2_json(spec)),'r2_jobs':evidence.get('job_manifest',[]),'r3_case_sha256':[x['sha256'] for x in evidence['reports']],'api_calls':0,'formal_approvals_created':0,'interpretation':'Human-adjudicated public disclosure signals within a declared scope; not success, ROI or causation.'}


def _r4_stats(rows,endpoint):
    from models import R1_CODING_VALUES
    eligible=[r for r in rows if r[endpoint] is not None];out=[]
    for f,levels in R1_CODING_VALUES.items():
        cells=[];used=[r for r in eligible if r['coding'][f] is not None]
        for level in levels:
            cell=[r for r in used if r['coding'][f]==level];n=len(cell);p=sum(r[endpoint] for r in cell)
            cells.append({'level':level,'n':n,'positive_n':p,'rate':ratio(p,n)})
        sufficient=len(used)>=MIN_ASSOCIATION_N and len({r['issuer_id'] for r in used})>=2
        x=[r['coding'][f] for r in used];y=[r[endpoint] for r in used];valid=sufficient and len(set(x))>1 and len(set(y))>1
        diffs=[]
        for i,a in enumerate(cells):
            for b in cells[i+1:]:
                if sufficient and a['n']>=5 and b['n']>=5:diffs.append({'from':a['level'],'to':b['level'],'risk_difference':b['rate']-a['rate']})
        out.append({'feature':f,'n':len(used),'missing_code_n':len(eligible)-len(used),'cells':cells,'spearman':spearman(x,y) if valid and f!='rollout' else None,'risk_differences':diffs,'method':'NOMINAL_CATEGORY_CONTRASTS' if f=='rollout' else 'ORDINAL_OR_BINARY_SPEARMAN_AND_CONTRASTS','status':'DESCRIPTIVE_ONLY' if valid else 'INSUFFICIENT_N_OR_VARIATION'})
    # Missing outcomes: bound only the mature, confirmed opportunity cohort;
    # candidates and unknown maturity never become hypothetical negatives.
    mature=[r for r in rows if r['maturity']=='MATURE' and r['baseline_eligible'] and (r['primary_source_eligible'] or endpoint not in {'positive_value_signal','mixed_as_positive','mixed_as_nonpositive'})];known=[r for r in mature if r[endpoint] is not None];p=sum(r[endpoint] for r in known);u=len(mature)-len(known)
    return {'n':len(rows),'eligible_n':len(eligible),'positive_n':sum(r[endpoint] for r in eligible),'rate':ratio(sum(r[endpoint] for r in eligible),len(eligible)),'issuer_count':len({r['issuer_id'] for r in eligible}),'features':out,'mature_missing_sensitivity':{'n':len(mature),'unknown_n':u,'all_unknown_nonpositive':ratio(p,len(mature)),'all_unknown_positive':ratio(p+u,len(mature))}}


def r4_analyze(dataset):
    rows=[r for r in dataset['rows'] if r.get('included_in_study_scope',True)];primary=[r for r in rows if r['horizon_months']==12];long=[r for r in rows if r['horizon_months']==24]
    def flow(rs):return {'commitments':len(rs),'review_status':dict(Counter(r['review_status'] for r in rs)),'maturity':dict(Counter(r['maturity'] for r in rs)),'outcomes':dict(Counter(r['outcome_status'] for r in rs)),'primary_outcomes':dict(Counter(r['primary_outcome_status'] for r in rs)),'exclusion_reasons':dict(Counter(x for r in rs for x in r['exclusion_reasons']))}
    # No issuer identities or individual commitment IDs in aggregate results.
    issuers=sorted({r['issuer_id'] for r in primary});loo=[]
    for issuer in issuers:loo.append(_r4_stats([r for r in primary if r['issuer_id']!=issuer],'positive_value_signal'))
    loo_summary={}
    for f in __import__('models').R1_CODING_VALUES:
        vals=[x['spearman'] for item in loo for x in item['features'] if x['feature']==f and x['spearman'] is not None]
        contrasts=defaultdict(list)
        for item in loo:
            for x in item['features']:
                if x['feature']==f:
                    for d in x['risk_differences']:contrasts[(d['from'],d['to'])].append(d['risk_difference'])
        loo_summary[f]={'valid_runs':len(vals),'min':min(vals) if vals else None,'max':max(vals) if vals else None,'risk_difference_ranges':[{'from':a,'to':b,'valid_runs':len(v),'min':min(v),'max':max(v)} for (a,b),v in contrasts.items()]}
    # Matched 12/24-month cohort prevents window sensitivity from being entirely
    # driven by changes in sample membership.
    common={r['commitment_id'] for r in primary if r['positive_value_signal'] is not None}&{r['commitment_id'] for r in long if r['positive_value_signal'] is not None}
    p=_r4_stats(primary,'positive_value_signal')
    return {'version':R4_VERSION,'cutoff':dataset['cutoff'],'data_status':('DESCRIPTIVE_REVIEWED_SAMPLE' if dataset.get('original_source_coverage',{}).get('cohort_originals_complete') else 'PARTIAL_REVIEWED_SAMPLE') if p['eligible_n'] else 'NO_ELIGIBLE_RESEARCH_SAMPLE','original_source_coverage':dataset.get('original_source_coverage',{}),'sample_flow_12':flow(primary),'sample_flow_24':flow(long),'primary':p,'by_origin_year':{y:_r4_stats([r for r in primary if (r['window_start'] or '')[:4]==y],'positive_value_signal') for y in sorted({r['window_start'][:4] for r in primary if r['window_start']})},'by_scope':{s:_r4_stats([r for r in primary if r['scope_type']==s],'positive_value_signal') for s in ('AI','DIGITAL','BOTH')},'sensitivity':{'24_month':_r4_stats(long,'positive_value_signal'),'matched_horizon_n':len(common),'matched_12':_r4_stats([r for r in primary if r['commitment_id'] in common],'positive_value_signal'),'matched_24':_r4_stats([r for r in long if r['commitment_id'] in common],'positive_value_signal'),**{k:_r4_stats(primary,k) for k in ('mixed_as_positive','mixed_as_nonpositive','direct_or_supported_trend','broader_source_signal','adoption_or_positive_value')},'leave_one_issuer_out':{'runs':len(loo),'spearman_ranges':loo_summary}},'limitations':['Disclosure association only, not actual investment success or causal effect.','Fixed declared scope, not exhaustive public-web absence. Human inventory/content adjudication and model recall are separate requirements.','No p-values or regression; small clustered issuer sample. Rates show denominators; descriptive correlations require n>=10 and at least two issuers; contrasts require five in each cell.','Missing-value extremes are hypothetical, not confidence intervals. Primary uses investor-material baseline and outcome evidence; broader-source and adoption endpoints are alternate disclosure definitions.']}


def r4_export(dataset,out):
    """Never overwrite a research revision. Named rows stay private."""
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    stats=r4_analyze(dataset);write_json(out/'private_dataset.json',dataset);write_json(out/'aggregate_statistics.json',stats)
    def export_csv(path,rows):
        if not rows:return
        with path.open('x',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    private=[]
    for row in dataset['rows']:
        flat={k:(json.dumps(v,ensure_ascii=False,sort_keys=True) if isinstance(v,(dict,list)) else v) for k,v in row.items() if k not in {'coding','coding_status'}}
        for k,v in row['coding'].items():flat[k]=v;flat[k+'_status']=row['coding_status'][k]
        private.append(flat)
    export_csv(out/'private_commitments.csv',private)
    aggregate=[]
    for f in stats['primary']['features']:
        for c in f['cells']:aggregate.append({'feature':f['feature'],**c})
    export_csv(out/'aggregate_primary_rates.csv',aggregate)
    return stats


def r4_review_template(snapshot,evidence,cutoff):
    """Empty review decisions only; no implied consent, approval or completeness."""
    from models import sha256
    from jobs import _r2_json
    blank={'reviewer':'','rationale':''};source_reviews=[];commitment_reviews=[];relation_reviews=[];inventory_reviews=[]
    for s in snapshot.sources:
        if s.source_type=='OFFICIAL_METADATA':continue
        scan=evidence['scans'].get(s.file_sha256,{})
        source_reviews.append({'file_sha256':s.file_sha256,**blank,'publication_date_text':'','visual_reviews':[{'page':p,'decision':None,'rationale':''} for p in scan.get('visual_pages',[])],'rejected_candidate_reviews':[{'candidate_id':c['candidate_id'],'anchor_ids':c['anchor_ids'],'decision':None,**blank} for c in scan.get('rejected_candidates',[])]})
    facts={f.fact_id:f for f in snapshot.facts};anchors={a.anchor_id:a for a in snapshot.anchors};sources={s.file_sha256:s for s in snapshot.sources}
    for c in snapshot.commitments:
        commitment_reviews.append({'commitment_id':c.commitment_id,**blank})
        relation_reviews.extend({'commitment_id':c.commitment_id,'fact_id':f.fact_id,'decision':None,**blank} for f in snapshot.facts if f.issuer_id==c.issuer_id and f.fact_id not in c.origin_fact_ids)
        origins={anchors[a].file_sha256 for i in c.origin_fact_ids for a in facts[i].anchor_ids};pub=[sources[h].publication for h in origins];start=pub[0].latest if len(pub)==1 and pub[0] and pub[0].earliest==pub[0].latest else None
        for h in (12,24):
            end=_r4_months(start,h) if start else None
            # Use the same reconciliation engine to surface the actual unresolved
            # URLs in the draft. Add receipt hashes only after content review.
            r={'commitment_id':c.commitment_id,'horizon_months':h,**blank,'channels':[{'channel':x,'window_start':str(start) if start else None,'window_end':str(end) if end else None,'archive_urls':[],**blank} for x in R4_CHANNELS],'url_reviews':[]}
            if start:
                inv=_r4_inventory(snapshot,c,start,end,evidence,r,{})
                r['url_reviews']=[{'url':u,'sha256':None,'decision':None,**blank} for u in inv['unresolved_urls']]
            inventory_reviews.append(r)
    return {'version':R4_VERSION,'snapshot_sha256':sha256(_r2_json(snapshot.model_dump(mode='json'))),'cutoff':str(cutoff),'source_reviews':source_reviews,'commitment_reviews':commitment_reviews,'relation_reviews':relation_reviews,'inventory_reviews':inventory_reviews}


def r4_cli(argv=None):
    from retrieval import load_snapshot
    p=argparse.ArgumentParser(description='R4 reviewed research dataset and aggregate statistics; no API calls')
    p.add_argument('--snapshot',type=Path,required=True);p.add_argument('--review',type=Path);p.add_argument('--cutoff',type=date.fromisoformat,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--project',type=Path,default=ROOT)
    p.add_argument('--template',action='store_true',help='Generate blank review JSON from input jobs and cases, not research approvals');p.add_argument('--inputs',type=Path,help='JSON listing r2_jobs and r3_cases for template mode')
    a=p.parse_args(argv);s=load_snapshot(a.snapshot)
    if a.template:
        if not a.inputs or a.review:p.error('--template requires --inputs and no --review')
        inputs=json.loads(a.inputs.read_text(encoding='utf8'))
        e=r4_load_evidence(s,[(x['root'],x['job_id']) for x in inputs.get('r2_jobs',[])],inputs.get('r3_cases',[]),registry_root=a.project)
        spec=r4_review_template(s,e,a.cutoff);spec.update(r2_jobs=inputs.get('r2_jobs',[]),r3_cases=inputs.get('r3_cases',[]));write_json(a.out,spec);return 0
    if not a.review or a.inputs:p.error('Dataset construction requires --review, not --inputs')
    spec=json.loads(a.review.read_text(encoding='utf8'));e=r4_load_evidence(s,[(x['root'],x['job_id']) for x in spec.get('r2_jobs',[])],spec.get('r3_cases',[]),registry_root=a.project);d=r4_build(s,e,spec,a.cutoff);stats=r4_export(d,a.out)
    print(json.dumps({'data_status':stats['data_status'],'eligible_n':stats['primary']['eligible_n'],'api_calls':0},ensure_ascii=False));return 0


if __name__=='__main__':
    raise SystemExit(r4_cli())
