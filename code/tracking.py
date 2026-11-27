"""BankAI tracking — consolidated production module."""
from __future__ import annotations

# --- Commitment Registry ---
#!/usr/bin/env python3

import argparse
import hashlib
import json
import re
import sqlite3
import unicodedata
import uuid
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from models import ResearchBatch, audit_batch, OutcomeSignal
from extraction import publication_date
from identity import FUTURE, LAUNCH, FEATURE, classify_scope, prospective_actions

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / 'output' / 'research.sqlite3'
from identity import bank_key, bank_label, resolve, POLICY_VERSION
REGISTRY_VERSION = 'm2.2-2-issuer-identity'


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _id(prefix, value):
    return prefix + '_' + hashlib.sha256(_json(value).encode('utf-8')).hexdigest()[:32]


def _identity(text):
    return ' '.join(unicodedata.normalize('NFKC', text or '').casefold().split())


def _literal(text):
    # Do not case-fold, strip punctuation, or normalize digits in source anchors.
    return ' '.join(text.split())


def _readonly(db):
    path = Path(db).resolve(strict=True)
    con = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    return con


def _read_snapshots(con):
    """All stored latest Workbench results, including blocked batches for review."""
    tables = {r[0] for r in con.execute('SELECT name FROM sqlite_master WHERE type=\'table\'')}
    if not {'app_jobs', 'app_batches'} <= tables:
        raise ValueError('Current Workbench database required; legacy-only DB is not a research input.')
    snapshots = []
    for row in con.execute('SELECT b.job_id,b.batch_json,j.status FROM app_batches b '
                           'JOIN app_jobs j ON j.job_id=b.job_id ORDER BY b.job_id'):
        raw, revision = row['batch_json'], 0
        if 'app_batch_revisions' in tables:
            newer = con.execute('SELECT batch_json,revision FROM app_batch_revisions '
                                'WHERE job_id=? ORDER BY revision DESC LIMIT 1', (row['job_id'],)).fetchone()
            if newer:
                raw, revision = newer['batch_json'], newer['revision']
        snapshots.append((row['job_id'], revision, row['status'], ResearchBatch.model_validate_json(raw),
                          hashlib.sha256(raw.encode('utf-8')).hexdigest()))
    return snapshots


def _scope(text):
    # Advisory only: generic feature wording also includes plural forms. A mixed
    # statement must not be used as a product-launch claim without review.
    feature = bool(FEATURE.search(text) or re.search(
        r'\b(?:debit cards?|credit limits?|transactions?|capabilit(?:y|ies)|functionalit(?:y|ies)|'
        r'account (?:servic\w*|management)|features?|integrat\w*|budgeting|insights?)\b', text, re.I))
    launch = bool(FUTURE.search(text) and LAUNCH.search(text))
    at_launch = bool(re.search(r'\bat launch\b', text, re.I))
    if launch and not feature and not at_launch:
        return 'PRODUCT_ROLLOUT'
    if feature or at_launch:
        return 'FEATURE_OR_CAPABILITY'
    return 'UNDETERMINED'


def _timing(text):
    # Literal hints only, not deadlines or synthesized dates.
    return sorted(set(m.group() for m in re.finditer(
        r'\b(?:next year|this year|(?:in the )?coming months|at launch|'
        r'(?:by|during|throughout|in) (?:the (?:first|second) half of )?20\d{2})\b', text, re.I)))


def _origin_rows(snapshots):
    rows = []
    for job, rev, status, batch, digest in snapshots:
        audit = audit_batch(batch)
        blocked = set(audit.blocked_ids)
        docs = {d.document_id:d for d in batch.documents}
        inits = {i.initiative_id:i for i in batch.initiatives}
        sections = {s.section_id:s for s in batch.source_sections}
        coding = defaultdict(list)
        for c in batch.coding:
            coding[c.evidence_id].append(c.model_dump(mode='json'))
        first_section = {}
        for sec in batch.source_sections:
            first_section.setdefault(sec.document_id, sec.text)
        for ev in batch.evidence:
            if ev.evidence_type.value != 'COMMITMENT':
                continue
            d, i, s = docs[ev.document_id], inits.get(ev.initiative_id), sections[ev.section_id]
            flags = []
            if status != 'PRELIMINARY': flags.append('JOB_NOT_PRELIMINARY')
            if {ev.evidence_id, ev.document_id, ev.initiative_id, batch.batch_id} & blocked:
                flags.append('BLOCKED_SOURCE')
            if ev.verbatim_quote not in s.text or s.source_locator != ev.source_locator:
                flags.append('SOURCE_ANCHOR_NOT_EXACT')
            if not i or not bank_key(i.bank_name) or ev.product_attribution_status.value != 'SUPPORTED':
                flags.append('IDENTITY_NEEDS_REVIEW')
            ev_findings = sorted({f.code for f in audit.findings if f.target_id in
                                  {ev.evidence_id, ev.document_id, ev.initiative_id, batch.batch_id}})
            if 'MULTIPLE_PRODUCTS_IN_QUOTE' in ev_findings: flags.append('MULTIPLE_PRODUCTS')
            date_value = d.publication_date
            date_basis = 'DOCUMENT_METADATA' if date_value else 'UNKNOWN'
            if not date_value and d.file_type.lower().lstrip('.') in {'pdf', 'txt'}:
                date_value = publication_date(b'', '.'+d.file_type.lower().lstrip('.'), first_section[d.document_id])
                if date_value: date_basis = 'SOURCE_DATELINE'
            if ev.publication_date and date_value and ev.publication_date != date_value:
                flags.append('CONFLICTING_PUBLICATION_DATE')
            exact_positions = [m.start() for m in re.finditer(re.escape(ev.verbatim_quote), s.text)]
            if len(exact_positions) != 1:
                flags.append('NONUNIQUE_OR_MISSING_SOURCE_SPAN')
            row = {
                'job_id':job, 'batch_id':batch.batch_id, 'revision':rev, 'batch_sha256':digest,
                'evidence_id':ev.evidence_id, 'document_id':d.document_id, 'file_sha256':d.file_sha256,
                'filename':d.filename, 'source_url':d.source_url, 'section_id':s.section_id,
                'source_locator':s.source_locator, 'section_sha256':hashlib.sha256(s.text.encode()).hexdigest(),
                'original_quote':ev.verbatim_quote, 'original_quote_start_in_section':exact_positions[0] if len(exact_positions)==1 else None,
                'bank':bank_label(i.bank_name) if i else None, 'bank_raw':i.bank_name if i else None,
                'bank_key':bank_key(i.bank_name) if i else '', 'bank_identity_status':resolve(i.bank_name if i else None).status, 'initiative':i.canonical_name if i else None,
                'initiative_id':ev.initiative_id, 'publication_date':str(date_value) if date_value else None,
                'publication_date_basis':date_basis, 'original_evidence_publication_date':str(ev.publication_date) if ev.publication_date else None,
                'event_date':str(ev.event_date) if ev.event_date else None,
                'parser_status':d.parser_status.value, 'source_support_status':ev.source_support_status.value,
                'product_attribution_status':ev.product_attribution_status.value, 'audit_codes':ev_findings,
                'source_flags':sorted(flags), 'coding_references':coding[ev.evidence_id],
                'pipeline_version':ev.pipeline_version, 'model':ev.model,
            }
            if d.analysis_scope: row['analysis_scope']=d.analysis_scope
            rows.append(row)
    return sorted(rows,key=lambda r:(r['job_id'],r['evidence_id']))


def _context(r):
    return (r['file_sha256'], r['source_locator'], bank_key(r['bank']), _identity(r['initiative']))


def _subspan(original, needle):
    """Return exact raw offsets for a whitespace-equivalent passage (if unique)."""
    if not needle: return None
    pattern = r'\s+'.join(re.escape(x) for x in needle.split())
    matches = list(re.finditer(pattern, original))
    return matches[0].span() if len(matches)==1 else None


def _partition(text, available):
    """Unique complete partition into >=2 distinct existing passages.

    Every part must terminate at a sentence boundary. Do not invent splits of
    new compound promises; send them to grouping review instead.
    """
    words = _literal(text)
    # Bound search work; ambiguous/huge inputs remain intact for manual review.
    options = sorted({q for q in available if q != words and len(q)>=15 and q[-1:] in '.!?'},
                     key=lambda q:(-len(q),q))
    if len(options)>250: return None
    solutions = []
    explored = 0
    exhausted = False
    def walk(rest, parts):
        nonlocal explored, exhausted
        explored += 1
        if explored > 10000 or len(parts)>12:
            exhausted = True
            return
        if exhausted or len(solutions)>1: return
        if not rest:
            if len(parts)>=2 and len(parts)==len(set(parts)): solutions.append(parts)
            return
        for q in options:
            if rest == q or rest.startswith(q+' '):
                walk(rest[len(q):].lstrip(), parts+[q])
                if len(solutions)>1: return
    walk(words,[])
    return solutions[0] if len(solutions)==1 and not exhausted else None


def _anchor(row, part):
    span = _subspan(row['original_quote'], part)
    if span is None:
        raise ValueError('Selected commitment must be a unique verbatim/whitespace-equivalent source subspan')
    a,b=span
    anchor = {**row, 'selected_quote':row['original_quote'][a:b], 'quote_start':a, 'quote_end':b,
              'coding_scope':'WHOLE_EVIDENCE' if (a,b)==(0,len(row['original_quote'])) else 'PARENT_ONLY_RECODE_REQUIRED'}
    # The original model coding remains an audit reference only; never transfer
    # scores assigned to a composite to a smaller independent commitment.
    return anchor


def build_registry(snapshots):
    snapshots = sorted(snapshots,key=lambda x:(x[0],x[1]))
    rows = _origin_rows(snapshots)
    # Stable display label for exact unlisted name variants, not a new alias.
    labels={}
    for r in rows:
        if r['bank_key'] and r['bank']:
            labels[r['bank_key']]=min(labels.get(r['bank_key'],r['bank']),r['bank'],key=lambda x:(x.casefold(),x))
    for r in rows:
        if r['bank_key']:r['bank']=labels[r['bank_key']]
    available = defaultdict(set)
    scope_quotes = defaultdict(set)
    for r in rows:
        if not r['source_flags']:
            available[_context(r)].add(_literal(r['original_quote']))
            scope_quotes[(bank_key(r['bank']),_identity(r['initiative']))].add(r['original_quote'])
    grouped = defaultdict(list)
    composites = []
    for r in rows:
        full = _literal(r['original_quote'])
        parts = _partition(full, available[_context(r)]) if not r['source_flags'] else None
        if parts and all(_subspan(r['original_quote'],p) for p in parts):
            composites.append({'job_id':r['job_id'],'revision':r['revision'],'evidence_id':r['evidence_id'],
                               'method':'FULL_EXACT_EXISTING_PASSAGE_PARTITION','part_count':len(parts)})
        else: parts=[full]
        for part in parts:
            # If identity, source, or attribution is unverified, do not merge it
            # into an apparently supported candidate. Retain full evidence.
            key = [*_context(r),part]
            if r['source_flags']: key += [r['job_id'],r['evidence_id']]
            if part == full:
                anchor = {**r,'selected_quote':r['original_quote'],'quote_start':0,
                          'quote_end':len(r['original_quote']),'coding_scope':'WHOLE_EVIDENCE'}
            else: anchor = _anchor(r,part)
            grouped[_id('commitment',key)].append(anchor)
    candidates=[]
    for cid, anchors in sorted(grouped.items()):
        a = anchors[0]; text = _literal(a['selected_quote'])
        flags = sorted(set(f for x in anchors for f in x['source_flags']))
        if len(re.split(r'(?<=[.!?])\s+',text))>1 or re.search(r';|\bincluding\s*:|\band\s+will\b',text,re.I):
            flags.append('POSSIBLE_COMPOUND_REVIEW')
        scope = _scope(text)
        if scope == 'UNDETERMINED': flags.append('SCOPE_NEEDS_REVIEW')
        if len({(x['publication_date'],x['event_date']) for x in anchors})>1:
            flags.append('DATE_METADATA_CONFLICT')
        coding_fields=('specificity','success_metric','timeframe','rollout','governance','tracking')
        codes={tuple(code[k] for k in coding_fields) for x in anchors if x['coding_scope']=='WHOLE_EVIDENCE' for code in x['coding_references']}
        if len(codes)>1: flags.append('CODING_CONFLICT_REVIEW')
        if not codes: flags.append('CODING_REVIEW_REQUIRED')
        if not a['publication_date']: flags.append('PUBLICATION_DATE_UNKNOWN')
        research_scope, basis = classify_scope(a['initiative'] or '', sorted(scope_quotes[(bank_key(a['bank']),_identity(a['initiative']))]))
        candidates.append({'commitment_id':cid,'bank':a['bank'],'initiative':a['initiative'],
                           'statement':text,'scope_hint':scope,'research_scope_hint':research_scope,
                           'research_scope_basis':basis,'timing_text':_timing(text),
                           'status':'NEEDS_GROUPING_REVIEW','flags':sorted(set(flags)),
                           'outcome_signal':OutcomeSignal.SEARCH_INCOMPLETE.value,
                           'outcome_assessment':'NOT_RUN','sources':anchors})
    # A distinct file can restate the same promise or describe another event.
    # Propose review of exact restatements; never auto-merge across documents.
    restatements=defaultdict(list)
    for c in candidates:
        if c['bank'] and c['initiative'] and not any(a['source_flags'] for a in c['sources']):
            restatements[(bank_key(c['bank']),_identity(c['initiative']),c['statement'])].append(c)
    proposals=[]
    for _, cs in sorted(restatements.items()):
        if len({a['file_sha256'] for c in cs for a in c['sources']})>1:
            ids=sorted(c['commitment_id'] for c in cs)
            proposals.append({'proposal_id':_id('restatement',ids),'candidate_ids':ids,
                              'reason':'Exact wording across different source files; verify same event and timing.'})
    by_product=defaultdict(list)
    for c in candidates:
        if c['bank'] and c['initiative'] and not any(a['source_flags'] for a in c['sources']):
            by_product[(bank_key(c['bank']),_identity(c['initiative']))].append(c)
    for cs in by_product.values():
        for pos,c in enumerate(cs):
            for other in cs[pos+1:]:
                left,right=sorted((c['statement'],other['statement']),key=len)
                if len(left)<25 or left==right or not re.search(r'(?<!\w)'+re.escape(left)+r'(?!\w)',right):
                    continue
                ids=sorted([c['commitment_id'],other['commitment_id']])
                proposals.append({'proposal_id':_id('overlap',ids),'candidate_ids':ids,
                                  'reason':'One source passage contains the other; review scope and timing before merging or splitting.'})
    proposals.sort(key=lambda p:p['proposal_id'])
    body={'registry_version':REGISTRY_VERSION,'issuer_identity_policy':POLICY_VERSION,'data_status':'PRELIMINARY_GROUPING_NOT_APPROVED_DATASET',
          'batch_snapshots':[{'job_id':j,'revision':r,'status':s,'batch_id':b.batch_id,'sha256':h} for j,r,s,b,h in snapshots],
          'counts':{'input_commitment_evidence':len(rows),'candidate_commitments':len(candidates),
                    'partitioned_composite_evidence':len(composites),'source_anchor_links':sum(len(c['sources']) for c in candidates),
                    'formal_research_approvals_created':0},
          'composite_partitions':composites,'restatement_proposals':proposals,'candidates':candidates}
    return {'registry_id':_id('registry',body),**body}


def current_registry(db=DEFAULT_DB):
    with closing(_readonly(db)) as con:
        con.execute('BEGIN')
        return build_registry(_read_snapshots(con))


REGISTRY_DDL = (
    'CREATE TABLE IF NOT EXISTS app_commitment_registry_snapshots ('
    'registry_id TEXT PRIMARY KEY, registry_version TEXT NOT NULL, snapshot_json TEXT NOT NULL, created_at TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS app_commitment_grouping_reviews ('
    'review_id TEXT PRIMARY KEY, registry_id TEXT NOT NULL REFERENCES app_commitment_registry_snapshots(registry_id), '
    'reviewer TEXT NOT NULL, review_json TEXT NOT NULL, created_at TEXT NOT NULL)'
)


def _registry_now(): return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _persist(con, registry):
    for sql in REGISTRY_DDL: con.execute(sql)
    con.execute('INSERT OR IGNORE INTO app_commitment_registry_snapshots VALUES (?,?,?,?)',
                (registry['registry_id'],REGISTRY_VERSION,_json(registry),_registry_now()))
    stored=con.execute('SELECT snapshot_json FROM app_commitment_registry_snapshots WHERE registry_id=?',
                       (registry['registry_id'],)).fetchone()[0]
    if stored != _json(registry): raise ValueError('Registry snapshot identity collision')


def persist_registry(db=DEFAULT_DB):
    """Atomic append-only snapshot; no existing application rows modified."""
    path=Path(db).resolve(strict=True)
    with closing(sqlite3.connect(path, timeout=30)) as con, con:
        con.row_factory=sqlite3.Row; con.execute('PRAGMA foreign_keys=ON'); con.execute('BEGIN IMMEDIATE')
        registry=build_registry(_read_snapshots(con)); _persist(con,registry)
    return registry


def review_grouping(registry, plan):
    """Validate an explicit full-snapshot grouping review plan.

    CONFIRM/REJECT/UNCERTAIN single candidate, MERGE same bank+product, SPLIT
    exact contiguous full partition of one candidate. Unmentioned candidates
    remain unreviewed. A grouping review is NOT evidence, coding or outcome approval.
    """
    if not isinstance(plan,dict) or set(plan) != {'registry_id','reviewer','decisions'}:
        raise ValueError('Review requires registry_id, reviewer and decisions')
    if plan['registry_id'] != registry['registry_id']: raise ValueError('Stale registry: rebuild before reviewing')
    if not isinstance(plan['reviewer'],str) or not plan['reviewer'].strip(): raise ValueError('Reviewer required')
    if not isinstance(plan['decisions'],list) or not plan['decisions']: raise ValueError('At least one decision required')
    candidates={c['commitment_id']:c for c in registry['candidates']}; seen=set(); resolved=[]
    for d in plan['decisions']:
        if not isinstance(d,dict) or set(d)-{'action','candidate_ids','rationale','scope','parts'}:
            raise ValueError('Invalid decision fields')
        action=d.get('action'); ids=d.get('candidate_ids'); rationale=d.get('rationale')
        if action not in {'CONFIRM','REJECT','UNCERTAIN','MERGE','SPLIT'} or not isinstance(ids,list) or not ids:
            raise ValueError('Invalid action or empty candidate IDs')
        if not all(isinstance(x,str) and x in candidates for x in ids) or len(set(ids))!=len(ids) or seen.intersection(ids):
            raise ValueError('Unknown, duplicate or conflicting candidate IDs')
        if not isinstance(rationale,str) or not rationale.strip(): raise ValueError('A review rationale is required')
        if (action=='MERGE' and len(ids)<2) or (action!='MERGE' and len(ids)!=1): raise ValueError('Invalid group size')
        cs=[candidates[i] for i in ids]; seen.update(ids)
        if action in {'CONFIRM','MERGE','SPLIT'}:
            if any(a['source_flags'] for c in cs for a in c['sources']):
                raise ValueError('Resolve source/identity flags before confirming grouping')
        entry={'action':action,'candidate_ids':sorted(ids),'rationale':rationale.strip(),'groups':[]}
        if action in {'CONFIRM','MERGE'}:
            scope=d.get('scope')
            if scope not in {'PRODUCT_ROLLOUT','FEATURE_OR_CAPABILITY','IMPLEMENTATION','OTHER'}:
                raise ValueError('A confirmed scope is required')
            if action=='MERGE' and len({(bank_key(c['bank']),_identity(c['initiative'])) for c in cs})!=1:
                raise ValueError('Cannot merge different banks or products')
            entry['groups']=[{'commitment_id':ids[0] if action=='CONFIRM' else _id('curated',sorted(ids)),
                              'scope':scope,'sources':[a for c in cs for a in c['sources']],
                              'statements':[c['statement'] for c in cs]}]
        if action=='SPLIT':
            parts=d.get('parts'); parent=cs[0]
            if not isinstance(parts,list) or len(parts)<2: raise ValueError('Split requires two or more parts')
            for part in parts:
                if not isinstance(part,dict) or set(part)!={'quote','scope'} or not isinstance(part['quote'],str) or not part['quote'].strip() or part['scope'] not in {'PRODUCT_ROLLOUT','FEATURE_OR_CAPABILITY','IMPLEMENTATION','OTHER'}:
                    raise ValueError('Split requires exact quote and confirmed scope for every part')
            quotes=[_literal(p['quote']) for p in parts]
            if ' '.join(quotes)!=parent['statement'] or len(set(quotes))!=len(quotes):
                raise ValueError('Split must preserve the complete parent statement without overlap or omitted text')
            for part,q in zip(parts,quotes):
                anchors=[_anchor(a,q) for a in parent['sources']]
                entry['groups'].append({'commitment_id':_id('curated',[ids[0],q]),'scope':part['scope'],
                                        'sources':anchors,'statements':[q]})
        resolved.append(entry)
    return {'registry_id':registry['registry_id'],'reviewer':plan['reviewer'].strip(),
            'status':'GROUPING_REVIEW_ONLY_NOT_RESEARCH_APPROVAL','decisions':resolved,
            'unreviewed_candidate_ids':sorted(set(candidates)-seen)}


def persist_review(db, plan):
    path=Path(db).resolve(strict=True)
    with closing(sqlite3.connect(path, timeout=30)) as con, con:
        con.row_factory=sqlite3.Row; con.execute('PRAGMA foreign_keys=ON'); con.execute('BEGIN IMMEDIATE')
        registry=build_registry(_read_snapshots(con)); review=review_grouping(registry,plan)
        _persist(con,registry); review['review_id']='group_review_'+uuid.uuid4().hex
        con.execute('INSERT INTO app_commitment_grouping_reviews VALUES (?,?,?,?,?)',
                    (review['review_id'],registry['registry_id'],review['reviewer'],_json(review),_registry_now()))
    return review


def _write_new(path, content):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as f: json.dump(content,f,ensure_ascii=False,indent=2); f.write('\n')


def registry_cli(argv=None):
    p=argparse.ArgumentParser(description='BankAI M2.2 independent commitment candidates (offline)')
    p.add_argument('action',choices=['build','persist','review'])
    p.add_argument('--db',type=Path,default=DEFAULT_DB); p.add_argument('--out',type=Path)
    p.add_argument('--plan',type=Path)
    args=p.parse_args(argv)
    if args.out and args.out.exists(): p.error('--out already exists; choose a new filename')
    if args.action=='review':
        if not args.plan: p.error('--plan required for review')
        result=persist_review(args.db,json.loads(args.plan.read_text(encoding='utf-8-sig')))
        summary={'review_id':result['review_id'],'status':result['status'],'decisions':len(result['decisions'])}
    else:
        result=persist_registry(args.db) if args.action=='persist' else current_registry(args.db)
        summary={'registry_id':result['registry_id'],**result['counts']}
    if args.out: _write_new(args.out,result)
    print(json.dumps(summary,ensure_ascii=False,indent=2)); return 0


# --- Research Tracker ---
#!/usr/bin/env python3

import argparse
import csv
import hashlib
import json
import re
import sqlite3
import uuid
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

persist_registry_rows = _persist
from jobs import _bank_identity, _product_identity, _product_is_named, _time_basis
from models import audit_batch, metric_compatibility, OutcomeSignal
from identity import (evaluate_relation, negative_signal, SEMANTIC_POLICY_VERSION,
                      SCOPE_POLICY_VERSION, product_relationship, assess_scope, prospective_not_observed)
from models import evidence_attribution, SUPPORTED_ATTRIBUTIONS

VERSION = 'fva3.3-scope-screening-1'
FOLLOWUP_TYPES = {'DEPLOYMENT','CAPABILITY','ADOPTION','OPERATIONAL_OUTCOME','FINANCIAL_OUTCOME'}
TRACKING_DDL = (
    'CREATE TABLE IF NOT EXISTS app_tracking_snapshots (snapshot_id TEXT PRIMARY KEY, '
    'registry_id TEXT NOT NULL REFERENCES app_commitment_registry_snapshots(registry_id), '
    'snapshot_json TEXT NOT NULL, created_at TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS app_tracking_reviews (review_id TEXT PRIMARY KEY, '
    'snapshot_id TEXT NOT NULL REFERENCES app_tracking_snapshots(snapshot_id), '
    'reviewer TEXT NOT NULL, review_json TEXT NOT NULL, created_at TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS app_tracking_reports (report_id TEXT PRIMARY KEY, '
    'snapshot_id TEXT NOT NULL REFERENCES app_tracking_snapshots(snapshot_id), '
    'report_json TEXT NOT NULL, created_at TEXT NOT NULL)',
)


def _tracking_now(): return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _table(con, name):
    return bool(con.execute('SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=?',(name,)).fetchone())


def _date(value):
    if not isinstance(value,str): raise ValueError('Expected ISO date YYYY-MM-DD')
    try: result=date.fromisoformat(value)
    except ValueError: raise ValueError('Expected ISO date YYYY-MM-DD') from None
    if result.isoformat()!=value: raise ValueError('Expected ISO date YYYY-MM-DD')
    return result


def _nonempty(value, label):
    if not isinstance(value,str) or not value.strip(): raise ValueError(label+' is required')
    return value.strip()


def _strings(value, label, required=False):
    if not isinstance(value,list) or (required and not value): raise ValueError(label+' must be a list')
    result=[_nonempty(x,label) for x in value]
    if len(result)!=len(set(result)): raise ValueError(label+' contains duplicates')
    return result


def _grouping(con, registry):
    """Latest explicit grouping decisions per registry; conflicting new merge/split
    supersedes all affected older decisions. Unreviewed items stay visible."""
    by_id={c['commitment_id']:c for c in registry['candidates']}
    active=[]
    if _table(con,'app_commitment_grouping_reviews'):
        for row in con.execute('SELECT review_id,review_json FROM app_commitment_grouping_reviews '
                               'WHERE registry_id=? ORDER BY created_at, rowid',(registry['registry_id'],)):
            review=json.loads(row['review_json'])
            for decision in review['decisions']:
                ids=set(decision['candidate_ids'])
                active=[x for x in active if not ids.intersection(x['decision']['candidate_ids'])]
                active.append({'review_id':row['review_id'],'reviewer':review['reviewer'],'decision':decision})
    units=[]; excluded=[]; handled=set()
    for item in active:
        d=item['decision']; ids=d['candidate_ids']; handled.update(ids)
        base=by_id[ids[0]]
        if d['action']=='REJECT':
            excluded.extend({'candidate':by_id[cid],'grouping_review':item} for cid in ids)
        elif d['action']=='UNCERTAIN':
            units.extend({**by_id[cid],'grouping_status':'UNCERTAIN','grouping_review':item,
                          'parent_candidate_ids':[cid]} for cid in ids)
        else:
            for g in d['groups']:
                # Curated group inherits all source anchors, not one arbitrary code.
                flags=sorted({f for cid in ids for f in by_id[cid]['flags']})
                units.append({**base,'commitment_id':g['commitment_id'],'scope_hint':g['scope'],
                              'statement':' | '.join(g['statements']),'sources':g['sources'],
                              'flags':flags,'grouping_status':'CONFIRMED_GROUPING',
                              'grouping_review':item,'parent_candidate_ids':ids})
    units.extend({**c,'grouping_status':'NEEDS_GROUPING_REVIEW','grouping_review':None,
                  'parent_candidate_ids':[cid]} for cid,c in by_id.items() if cid not in handled)
    return sorted(units,key=lambda u:u['commitment_id']),excluded,active


def _document_ref(job, rev, digest, doc, status, audit, batch):
    key=_id('docref',[job,rev,digest,doc.document_id])
    return {'document_ref':key,'job_id':job,'revision':rev,'batch_sha256':digest,
            'batch_id':batch.batch_id,'job_status':status,**doc.model_dump(mode='json'),
            'blocked':bool({doc.document_id,batch.batch_id}&set(audit.blocked_ids)),
            'source_section_count':sum(s.document_id==doc.document_id for s in batch.source_sections)}


def _bounds(year,label,basis):
    if year is None: return None
    if basis in {'PUBLICATION_DATE','SOURCE_DATELINE'}:
        try: d=date.fromisoformat(label[:10]); return (d,d)
        except ValueError: return None
    return (date(year,1,1),date(year,12,31))


def _source_evidence_ok(ev,doc,init,section,audit,batch):
    if {ev.evidence_id,doc.document_id,init.initiative_id,batch.batch_id}&set(audit.blocked_ids): return False
    if ev.source_support_status.value not in {'EXACT','NORMALIZED_WHITESPACE'}: return False
    if ev.product_attribution_status.value!='SUPPORTED': return False
    if ev.verbatim_quote not in section.text or ev.source_locator!=section.source_locator: return False
    if any(f.target_id==ev.evidence_id and f.code in {'MULTIPLE_PRODUCTS_IN_QUOTE','METRIC_NOT_IN_QUOTE','PROSPECTIVE_NOT_OBSERVED'} for f in audit.findings): return False
    return True


def _parent_name(init,batch):
    return next((i.canonical_name for i in batch.initiatives
                 if i.initiative_id==init.parent_initiative_id and bank_key(i.bank_name)==bank_key(init.bank_name)),None)


def _matches_identity(a,b,abatch=None,bbatch=None):
    return product_relationship(a,b,parent_a=_parent_name(a,abatch) if abatch else None,
                                parent_b=_parent_name(b,bbatch) if bbatch else None)=='SAME_PRODUCT'


def _observation_after(later,earlier_end):
    """Publication order alone cannot establish observation order."""
    dates=[v for v in (later.observation_period_start,later.event_date,later.observation_period_end) if v]
    if dates and min(dates)<=earlier_end:return False
    if later.publication_date and any(d>later.publication_date for d in dates):return False
    if not dates and later.evidence_type.value in {'ADOPTION','OPERATIONAL_OUTCOME','FINANCIAL_OUTCOME'}:
        # A historical launch date is not the date of a newly reported usage
        # metric. Retain older observation dates in the remaining clause.
        quote=re.sub(r'\b(?:first )?launched in (?:[A-Za-z]+\s+)?20\d{2}\s*,', '',later.verbatim_quote,flags=re.I)
        years={int(y) for y in re.findall(r'\b(?:in|during|for|throughout|as of)\s+(20\d{2})\b',quote,re.I)}
        if years and min(years)<=earlier_end.year:return False
        period=str(later.metric_period or '').strip()
        # A full source-backed as-of date permits within-year ordering. A
        # period such as Q3 2025 requires its whole interval to be later.
        raw=re.sub(r'^as of\s+','',period,flags=re.I).strip()
        for fmt in ('%Y-%m-%d','%B %d, %Y','%b %d, %Y'):
            try:day=datetime.strptime(raw,fmt).date()
            except ValueError:continue
            return day>earlier_end and (not later.publication_date or day<=later.publication_date)
        quarter=re.fullmatch(r'Q([1-4])\s+(20\d{2})',period,re.I)
        if quarter:return date(int(quarter[2]),3*(int(quarter[1])-1)+1,1)>earlier_end
        if period and any(int(y)<=earlier_end.year for y in re.findall(r'\b20\d{2}\b',period)):return False
    return True


def _disclosure_key(ev,doc,date_label):
    """Exact whitespace-normalized disclosure and metric metadata; keep every anchor.

    Across dates only merge when an explicit absolute observation period is present.
    Relative or missing periods use the source date (or file hash if unknown).
    No paraphrase/fuzzy deduplication; distinct metric populations remain distinct.
    """
    fields=tuple(str(getattr(ev,k,None) or '') for k in ('metric_name','metric_value','metric_unit','metric_qualifier','metric_denominator','metric_population','metric_period','metric_direction','event_date','observation_period_start','observation_period_end'))
    period=str(ev.metric_period or '')
    absolute=bool(period and re.fullmatch(r'(?:Q[1-4]\s+)?20\d{2}',period,re.I) and re.search(r'(?<!\w)'+re.escape(period)+r'(?!\w)',ev.verbatim_quote,re.I))
    # Relative disclosures are not guaranteed to describe the same event.
    relative=re.search(r'\b(?:now|currently|today|this year|last year|year.over.year|to date|since launch|next year)\b',ev.verbatim_quote,re.I)
    temporal='ABSOLUTE_PERIOD' if absolute and not relative else str(doc.publication_date or (date_label[:10] if re.match(r'^20\d{2}-\d{2}-\d{2}',date_label) else doc.file_sha256))
    return (_literal(ev.verbatim_quote),ev.evidence_type.value,fields,temporal)


def build_snapshot(con):
    """Read-only, deterministic input snapshot; no cap on saved batch count."""
    snaps=_read_snapshots(con); registry=build_registry(snaps)
    units,excluded,grouping=_grouping(con,registry)
    index={}; later_by_bank=defaultdict(list); documents=[]
    for job,rev,status,batch,digest in snaps:
        audit=audit_batch(batch)
        docs={d.document_id:d for d in batch.documents}; inits={i.initiative_id:i for i in batch.initiatives}
        sections={s.section_id:s for s in batch.source_sections}
        refs={d.document_id:_document_ref(job,rev,digest,d,status,audit,batch) for d in batch.documents}
        documents.extend(refs.values())
        for ev in batch.evidence:
            doc=docs[ev.document_id]; init=inits.get(ev.initiative_id); sec=sections[ev.section_id]
            rec=(ev,doc,init,sec,audit,batch,refs[doc.document_id])
            index[(job,ev.evidence_id)]=rec
            if init and _bank_identity(init.bank_name) and local_candidate_batch(status,audit) and (ev.evidence_type.value in FOLLOWUP_TYPES or (ev.evidence_type.value in {'CONTEXT','AMBIGUOUS'} and negative_signal(ev.verbatim_quote))):
                later_by_bank[_bank_identity(init.bank_name)].append(rec)
    links=[]; screening=[]
    for unit in units:
        cid=unit['commitment_id']; found={}; rejection=Counter(); considered=0; ambiguous=[]
        for anchor in unit['sources']:
            rec=index.get((anchor['job_id'],anchor['evidence_id']))
            if not rec or (set(anchor['source_flags']) - {'JOB_NOT_PRELIMINARY'}):
                rejection['EARLIER_SOURCE_NEEDS_REVIEW']+=1;continue
            earlier,edoc,ei,esec,eaudit,ebatch,eref=rec
            if anchor['source_flags'] and not local_candidate_batch(eref['job_status'],eaudit):
                rejection['EARLIER_SOURCE_NEEDS_REVIEW']+=1;continue
            selected=anchor['selected_quote']
            if not ei or not _source_evidence_ok(earlier,edoc,ei,esec,eaudit,ebatch):
                rejection['EARLIER_SOURCE_NEEDS_REVIEW']+=1;continue
            # A split subspan may rely on explicitly named product in its parent quote.
            if evidence_attribution(ebatch,earlier,ei,esec) not in SUPPORTED_ATTRIBUTIONS:
                rejection['EARLIER_PRODUCT_NOT_EXPLICIT']+=1;continue
            ey,el,eb=_time_basis(earlier,edoc,ebatch); e_bounds=_bounds(ey,el,eb) if eb in {'PUBLICATION_DATE','SOURCE_DATELINE'} else None
            for later,ldoc,li,lsec,laudit,lbatch,lref in later_by_bank[_bank_identity(ei.bank_name)]:
                if not _matches_identity(ei,li,ebatch,lbatch):
                    # Family and alias candidates remain in discovery, not formal links.
                    continue
                considered+=1
                if edoc.file_sha256==ldoc.file_sha256:
                    rejection['SAME_SOURCE_FILE']+=1;continue
                ly,ll,lb=_time_basis(later,ldoc,lbatch); l_bounds=_bounds(ly,ll,lb)
                if not e_bounds or not l_bounds or e_bounds[1]>=l_bounds[0]:
                    rejection['TIME_ORDER_UNCONFIRMED']+=1
                    if (not e_bounds or not l_bounds or e_bounds[0]<=l_bounds[1]) and evidence_attribution(lbatch,later,li,lsec) in SUPPORTED_ATTRIBUTIONS:
                        ambiguous.append({'document_ref':lref['document_ref'],'evidence_id':later.evidence_id,'reason':'TIME_ORDER_UNCONFIRMED'})
                    continue
                if not _observation_after(later,e_bounds[1]):
                    rejection['OBSERVATION_NOT_AFTER_COMMITMENT']+=1;continue
                if prospective_not_observed(later.verbatim_quote) and not negative_signal(later.verbatim_quote):
                    rejection['PROSPECTIVE_NOT_OBSERVED']+=1;continue
                if evidence_attribution(lbatch,later,li,lsec) not in SUPPORTED_ATTRIBUTIONS or not _source_evidence_ok(later,ldoc,li,lsec,laudit,lbatch):
                    rejection['LATER_SOURCE_OR_ATTRIBUTION_NEEDS_REVIEW']+=1
                    ambiguous.append({'document_ref':lref['document_ref'],'evidence_id':later.evidence_id,'reason':'LATER_SOURCE_OR_ATTRIBUTION_NEEDS_REVIEW'})
                    continue
                relation=evaluate_relation('COMMITMENT',selected,later.evidence_type.value,later.verbatim_quote,
                                           ei.canonical_name,later_metric=later.metric_value,scope_hint=unit['scope_hint'])
                scope=assess_scope(selected,later.verbatim_quote,ei.canonical_name,later.evidence_type.value,
                                   later_metric=later.metric_value,scope_hint=unit['scope_hint'])
                if not scope['strict_scope_eligible']:
                    relation=None  # specific constraints cannot inherit generic product usage
                if scope['strict_scope_eligible'] and scope['strength'] in {'DIRECT_SCOPE','PARTIAL_SCOPE'} and scope['covered_targets']:
                    # Explicit named-market overlap, not a general usage metric.
                    from identity import Relationship
                    relation=Relationship('ROLLOUT_MARKET_FOLLOWUP',scope['basis'])
                if relation is None:
                    rejection['SCOPE_OR_EVIDENCE_TYPE_INCOMPATIBLE']+=1;continue
                key=(_disclosure_key(later,ldoc,ll),relation.category)
                later_anchor={'document':lref,'evidence':later.model_dump(mode='json'),
                              'section_id':lsec.section_id,'section_sha256':hashlib.sha256(lsec.text.encode()).hexdigest(),
                              'source_locator':lsec.source_locator,'original_quote':later.verbatim_quote,
                              'bank_raw':li.bank_name,'bank_key':_bank_identity(li.bank_name),
                              'date_label':ll,'date_basis':lb,'date_upper_bound':l_bounds[1].isoformat(),
                              'audit_codes':sorted({f.code for f in laudit.findings if f.target_id in {later.evidence_id,ldoc.document_id,li.initiative_id,lbatch.batch_id}})}
                pair={'earlier_anchor':anchor,'later_anchor':later_anchor,'earlier_date_label':el,
                      'earlier_date_basis':eb,'metric_comparability':metric_compatibility(earlier,later).value,
                      'scope_assessment':scope}
                if key not in found:
                    found[key]={'commitment_id':cid,'relation_type':relation.category,'basis':relation.explanation,
                                'polarity':'ADVERSE_DISCLOSURE' if relation.category=='ADVERSE_FOLLOWUP' else 'REPORTED_FOLLOWUP',
                                'pairs':[],'scope_assessment':scope,'limitation':'Candidate only. No automatic fulfillment, success, ROI or causal claim.'}
                if pair not in found[key]['pairs']:found[key]['pairs'].append(pair)
        for k,link in sorted(found.items()):
            link['link_id']=_id('tracklink',[VERSION,SEMANTIC_POLICY_VERSION,cid,k,link['pairs']]);links.append(link)
        screening.append({'commitment_id':cid,'considered_pairs':considered,'rejection_counts':dict(sorted(rejection.items())),
                          'unresolved_source_or_time_cues':sorted({_json({**a,'cue_id':_id('cue',[cid,a])}) for a in ambiguous})})
        screening[-1]['unresolved_source_or_time_cues']=[json.loads(x) for x in screening[-1]['unresolved_source_or_time_cues']]
    # Scope-aligned discovery-only evidence must be resolved before a reviewer
    # may assert a complete search with no public signal. This does not turn
    # a discovery lead into a candidate link or an approved outcome.
    lead_rows=[{'commitment_id':u['commitment_id'],'bank':u['bank'],'initiative':u['initiative'],
                'statement':u['statement'],'scope':u['scope_hint'],'source_anchors':u['sources']} for u in units]
    lead_map=discovery_leads(snaps,lead_rows,date.today().isoformat())
    matched={(l['commitment_id'],p['later_anchor']['document']['file_sha256'],p['later_anchor']['original_quote']) for l in links for p in l['pairs']}
    docrefs={(d['job_id'],d['document_id']):d['document_ref'] for d in documents}
    for screen in screening:
        cid=screen['commitment_id'];cues=screen['unresolved_source_or_time_cues']
        for lead in lead_map.get(cid,[]):
            if lead['scope_assessment']['strength'] not in {'DIRECT_SCOPE','PARTIAL_SCOPE'}:continue
            if any((cid,o['file_sha256'],o['quote']) in matched for o in lead['source_occurrences']):continue
            cue={'document_ref':docrefs[(lead['job_id'],lead['document_id'])], 'evidence_id':lead['evidence_id'],
                 'reason':'SCOPE_ALIGNED_DISCOVERY_NEEDS_REVIEW','publication_date':lead['publication_date'],
                 'quote':lead['quote'],'scope_assessment':lead['scope_assessment']}
            cue['cue_id']=_id('cue',[cid,cue]);cues.append(cue)
        screen['unresolved_source_or_time_cues']=sorted(cues,key=lambda x:x['cue_id'])
    body={'tracking_version':VERSION,'semantic_policy_version':SEMANTIC_POLICY_VERSION,'scope_policy_version':SCOPE_POLICY_VERSION,'registry_id':registry['registry_id'],
          'batch_snapshots':registry['batch_snapshots'],'grouping_decisions':grouping,'documents':documents,
          'commitments':units,'excluded_groupings':excluded,'links':sorted(links,key=lambda x:x['link_id']),
          'screening':screening}
    return {'snapshot_id':_id('tracking',body),**body},registry


def _load_decisions(con,snapshot_id):
    coverage={}; links={}; events=[]
    if _table(con,'app_tracking_reviews'):
        for r in con.execute('SELECT review_id,reviewer,review_json,created_at FROM app_tracking_reviews '
                             'WHERE snapshot_id=? ORDER BY created_at,rowid',(snapshot_id,)):
            plan=json.loads(r['review_json']);events.append(r['review_id'])
            meta={'review_id':r['review_id'],'reviewer':r['reviewer'],'reviewed_at':r['created_at']}
            for c in plan['coverage']:coverage[c['commitment_id']]={**c,**meta}
            for l in plan['links']:links[l['link_id']]={**l,**meta}
    return coverage,links,events


def validate_plan(snapshot,plan):
    """Validate explicit bounded-coverage and relationship decisions. Never
    manufacture a review, deadline, or public search from an empty match list."""
    if not isinstance(plan,dict) or set(plan)!={'snapshot_id','reviewer','coverage','links'}:
        raise ValueError('Plan requires snapshot_id, reviewer, coverage, links')
    if plan['snapshot_id']!=snapshot['snapshot_id']:raise ValueError('Stale input/grouping snapshot; regenerate plan')
    reviewer=_nonempty(plan['reviewer'],'Reviewer')
    if not isinstance(plan['coverage'],list) or not isinstance(plan['links'],list) or not (plan['coverage'] or plan['links']):
        raise ValueError('At least one explicit review decision required')
    units={x['commitment_id']:x for x in snapshot['commitments']};docs={x['document_ref']:x for x in snapshot['documents']}
    links={x['link_id']:x for x in snapshot['links']};seen=set();out_cov=[];out_links=[]
    for c in plan['coverage']:
        required={'commitment_id','search_start','search_end','source_types','search_terms','scope_description',
                  'documents_reviewed','missing_sources','status','rationale','not_before','timing_basis','cue_resolutions'}
        if not isinstance(c,dict) or set(c)!=required:raise ValueError('Invalid coverage fields')
        cid=c['commitment_id']
        if cid not in units or cid in seen:raise ValueError('Unknown or duplicate commitment ID')
        seen.add(cid);start,end=_date(c['search_start']),_date(c['search_end'])
        if start>end or end>date.today():raise ValueError('Invalid search period or future cutoff')
        source_types=_strings(c['source_types'],'source_types',True);terms=_strings(c['search_terms'],'search_terms',True)
        missing=_strings(c['missing_sources'],'missing_sources')
        scope=_nonempty(c['scope_description'],'Scope description');rationale=_nonempty(c['rationale'],'Rationale')
        status=c['status']
        if status not in {'INCOMPLETE','REVIEWED_DECLARED_SCOPE'}:raise ValueError('Invalid coverage status')
        reviewed=c['documents_reviewed'];refs=set()
        if not isinstance(reviewed,list):raise ValueError('documents_reviewed must be a list')
        for entry in reviewed:
            if not isinstance(entry,dict) or set(entry)!={'document_ref','publication_date','date_basis','review_note'}:
                raise ValueError('Each reviewed document requires document_ref, publication_date, date_basis, review_note')
            ref=entry['document_ref']
            if ref not in docs or ref in refs:raise ValueError('Unknown or duplicate reviewed document')
            refs.add(ref);d=docs[ref];pub=_date(entry['publication_date']);_nonempty(entry['date_basis'],'Publication date basis')
            _nonempty(entry['review_note'],'Document review note')
            if not start<=pub<=end or (d['publication_date'] and d['publication_date']!=pub.isoformat()):
                raise ValueError('Reviewed publication date conflicts with search range or saved metadata')
            if status=='REVIEWED_DECLARED_SCOPE' and (d['blocked'] or d['job_status']!='PRELIMINARY' or d['parser_status']!='COMPLETE' or d.get('analysis_scope')=='FOCUSED_EXPLORATORY'):
                raise ValueError('Incomplete/blocked parsed documents prevent verified search coverage; repair or keep incomplete')
        u=units[cid]
        cue_ids={x['cue_id'] for screen in snapshot['screening'] if screen['commitment_id']==cid for x in screen['unresolved_source_or_time_cues'] if not x.get('publication_date') or _date(x['publication_date'])<=end}
        resolved=set()
        if not isinstance(c['cue_resolutions'],list):raise ValueError('cue_resolutions must be a list')
        for cue in c['cue_resolutions']:
            if not isinstance(cue,dict) or set(cue)!={'cue_id','decision','rationale'} or cue['cue_id'] not in cue_ids or cue['cue_id'] in resolved:
                raise ValueError('Unknown/duplicate cue or invalid cue resolution')
            if cue['decision'] not in {'NOT_RELEVANT','OUT_OF_DECLARED_SCOPE'}:raise ValueError('Unresolved cues must stay incomplete')
            _nonempty(cue['rationale'],'Cue resolution rationale');resolved.add(cue['cue_id'])
        if status=='REVIEWED_DECLARED_SCOPE' and resolved!=cue_ids:
            raise ValueError('Resolve potential source/time cues before asserting complete search coverage')
        known_dates=[_date(a['publication_date']) for a in u['sources'] if a['publication_date']]
        not_before=c['not_before'];timing=c['timing_basis']
        if not_before is not None:
            maturity=_date(not_before);_nonempty(timing,'Source-backed timing rationale')
            if not known_dates or maturity<max(known_dates):raise ValueError('Maturity must not precede known commitment date')
        elif timing is not None:raise ValueError('Timing basis requires a not_before date')
        if status=='REVIEWED_DECLARED_SCOPE':
            if missing or not reviewed or u['grouping_status']!='CONFIRMED_GROUPING' or any(a['source_flags'] for a in u['sources']):
                raise ValueError('Complete coverage requires confirmed grouping, reviewed documents, and no known missing sources')
            if not known_dates or start>min(known_dates) or end<=max(known_dates):
                raise ValueError('Search range must span original commitment through a strictly later cutoff')
            # Every later reviewed source must be genuinely distinct from original evidence;
            # baseline-only inspection cannot establish absence of follow-up.
            baselines={a['file_sha256'] for a in u['sources']}
            if not any(docs[x['document_ref']]['file_sha256'] not in baselines and _date(x['publication_date'])>max(known_dates) for x in reviewed):
                raise ValueError('At least one distinct later reviewed document required')
        out_cov.append({**c,'source_types':source_types,'search_terms':terms,'missing_sources':missing,
                        'scope_description':scope,'rationale':rationale,'documents_reviewed':reviewed})
    seen=set()
    for l in plan['links']:
        if not isinstance(l,dict) or set(l)!={'link_id','decision','rationale'}:raise ValueError('Invalid link review fields')
        lid=l['link_id']
        if lid not in links or lid in seen:raise ValueError('Unknown or duplicate link ID')
        seen.add(lid)
        if l['decision'] not in {'SUPPORTED','REJECTED','UNCERTAIN'}:raise ValueError('Invalid link decision')
        out_links.append({**l,'rationale':_nonempty(l['rationale'],'Relationship rationale')})
    return {'snapshot_id':snapshot['snapshot_id'],'reviewer':reviewer,'coverage':out_cov,'links':out_links}


def assess(snapshot,coverage,link_decisions,as_of,review_ids=()):
    """Status, disclosure polarity, review, and maturity are separate dimensions."""
    cutoff=_date(as_of)
    if cutoff>date.today():raise ValueError('As-of cutoff cannot be in the future')
    links_by=defaultdict(list)
    for link in snapshot['links']:
        # Known observation year must be over by cutoff. Unknown release date is
        # explicitly retained as a limitation, not treated as a verified release date.
        available=[p for p in link['pairs'] if _date(p['later_anchor']['date_upper_bound'])<=cutoff]
        if available:
            review=link_decisions.get(link['link_id']);links_by[link['commitment_id']].append({**link,'pairs':available,
                          'review':review,'review_status':review['decision'] if review else 'PENDING'})
    screens={x['commitment_id']:x for x in snapshot['screening']};rows=[]
    for u in snapshot['commitments']:
        cid=u['commitment_id'];c=coverage.get(cid); all_links=links_by[cid]
        active=[l for l in all_links if l['review_status']!='REJECTED']
        confirmed=[l for l in active if l['review_status']=='SUPPORTED']
        known_source=bool(u['bank'] and u['initiative'] and not all(a['source_flags'] for a in u['sources']))
        verified_coverage=bool(c and c['status']=='REVIEWED_DECLARED_SCOPE' and c['search_end']==as_of)
        # Search scope is the human-attested bounded corpus, not every public disclosure.
        # A still-unresolved candidate is never silently treated as no signal.
        if active:
            signal='FOUND';reason='Candidate later evidence located; see separate review status.'
        elif not known_source:
            signal='UNKNOWN';reason='Original identity or source requires resolution.'
        elif c and c['not_before'] and cutoff<_date(c['not_before']):
            signal='NOT_YET_EVALUABLE';reason='Reviewer-recorded source-backed evaluation date has not arrived.'
        elif verified_coverage and {x['cue_id'] for x in screens[cid]['unresolved_source_or_time_cues'] if not x.get('publication_date') or _date(x['publication_date'])<=cutoff} == {x['cue_id'] for x in c['cue_resolutions']}:
            signal='SEARCHED_NO_PUBLIC_SIGNAL';reason='No supported or unresolved candidate in the human-reviewed declared search scope at its cutoff.'
        else:
            signal='SEARCH_INCOMPLETE';reason='No candidate found; current search coverage has not been verified for this cutoff.'
        if signal=='FOUND':
            review_status='SUPPORTED_LINK_REVIEW' if len(confirmed)==len(active) else 'PENDING_OR_MIXED_LINK_REVIEW'
        elif signal=='SEARCHED_NO_PUBLIC_SIGNAL':review_status='DECLARED_SCOPE_REVIEWED'
        else:review_status='NOT_RESEARCH_APPROVED'
        rows.append({'commitment_id':cid,'bank':u['bank'],'initiative':u['initiative'],'scope':u['scope_hint'],
                     'statement':u['statement'],'grouping_status':u['grouping_status'],'grouping_review':u['grouping_review'],
                     'flags':u['flags'],'research_scope_hint':u['research_scope_hint'],'timing_text':u['timing_text'],
                     'outcome_signal':OutcomeSignal(signal).value,'reason':reason,'review_status':review_status,
                     'candidate_count':len(active),'supported_link_count':len(confirmed),
                     'disclosure_types':sorted({l['polarity'] for l in active}),
                     'success':None,'roi':None,'as_of':as_of,'coverage':c,'source_anchors':u['sources'],
                     'screening':screens[cid],'links':all_links,'formal_research_approved':False})
    body={'snapshot_id':snapshot['snapshot_id'],'registry_id':snapshot['registry_id'],'as_of':as_of,
          'tracking_version':VERSION,'semantic_policy_version':SEMANTIC_POLICY_VERSION,'review_ids':list(review_ids),
          'counts':{'commitments':len(rows),'excluded_groupings':len(snapshot['excluded_groupings']),
                    'candidate_links':sum(r['candidate_count'] for r in rows),
                    'supported_link_reviews':sum(r['supported_link_count'] for r in rows),
                    'outcome_signals':dict(sorted(Counter(r['outcome_signal'] for r in rows).items())),
                    'formal_research_approvals_created':0},
          'rows':rows,'documents':snapshot['documents'],'batch_snapshots':snapshot['batch_snapshots'],
          'excluded_groupings':snapshot['excluded_groupings'],
          'limitations':['Bounded saved-document corpus only; no automated public-web search.',
                         'Grouping, link and coverage reviews do not independently approve evidence or research coding.',
                         'FOUND includes candidate adverse and positive disclosures, not success; no ROI inferred.',
                         'No-signal requires an explicit human-attested search scope, not an empty match list.',
                         'Older review snapshots are retained but not carried forward after input/grouping changes.',
                         'As-of is a research observation cutoff, not a historical information-availability guarantee; unknown publication dates remain flagged.']}
    return {'report_id':_id('trackingreport',body),**body}


def read_report(db=DEFAULT_DB,as_of=None):
    as_of=as_of or date.today().isoformat()
    with closing(_readonly(db)) as con:
        con.execute('BEGIN');snap,_=build_snapshot(con)
        cov,links,ids=_load_decisions(con,snap['snapshot_id'])
        return assess(snap,cov,links,as_of,ids)


def _insert_snapshot(con,snap,registry):
    persist_registry_rows(con,registry)
    for sql in TRACKING_DDL:con.execute(sql)
    con.execute('INSERT OR IGNORE INTO app_tracking_snapshots VALUES (?,?,?,?)',
                (snap['snapshot_id'],registry['registry_id'],_json(snap),_tracking_now()))
    saved=con.execute('SELECT snapshot_json FROM app_tracking_snapshots WHERE snapshot_id=?',(snap['snapshot_id'],)).fetchone()[0]
    if saved!=_json(snap):raise ValueError('Snapshot hash collision')


def persist(db=DEFAULT_DB,as_of=None,plan=None,*,expected_snapshot_id=None):
    as_of=as_of or date.today().isoformat();_date(as_of)
    with closing(sqlite3.connect(Path(db).resolve(strict=True),timeout=30)) as con,con:
        con.row_factory=sqlite3.Row;con.execute('PRAGMA foreign_keys=ON');con.execute('BEGIN IMMEDIATE')
        snap,registry=build_snapshot(con)
        if expected_snapshot_id and expected_snapshot_id!=snap['snapshot_id']:
            raise ValueError('Input changed during acceptance; rerun with a fresh backup')
        checked=validate_plan(snap,plan) if plan is not None else None
        _insert_snapshot(con,snap,registry)
        if checked is not None:
            con.execute('INSERT INTO app_tracking_reviews VALUES (?,?,?,?,?)',
                        ('trackingreview_'+uuid.uuid4().hex,snap['snapshot_id'],checked['reviewer'],_json(checked),_tracking_now()))
        cov,links,ids=_load_decisions(con,snap['snapshot_id']);report=assess(snap,cov,links,as_of,ids)
        con.execute('INSERT OR IGNORE INTO app_tracking_reports VALUES (?,?,?,?)',
                    (report['report_id'],snap['snapshot_id'],_json(report),_tracking_now()))
        return report


def review_template(db=DEFAULT_DB):
    """Empty decisions, with reference catalog separately; user fills decisions explicitly."""
    with closing(_readonly(db)) as con:
        con.execute('BEGIN');snap,_=build_snapshot(con)
    return {'plan':{'snapshot_id':snap['snapshot_id'],'reviewer':'','coverage':[],'links':[]},
            'references':{'commitments':[{'commitment_id':u['commitment_id'],'bank':u['bank'],'initiative':u['initiative'],
                         'statement':u['statement'],'grouping_status':u['grouping_status'],'timing_text':u['timing_text']} for u in snap['commitments']],
                          'documents':snap['documents'],'links':snap['links']}}


def export_csv(report,path):
    fields=['commitment_id','bank','initiative','scope','statement','grouping_status','outcome_signal','review_status',
            'candidate_count','supported_link_count','as_of','reason','formal_research_approved','source_anchors','coverage','links','screening','disclosure_types','flags','grouping_review']
    with Path(path).open('x',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for row in report['rows']:
            writer.writerow({k:_json(row[k]) if isinstance(row[k],(dict,list)) else row[k] for k in fields})


def tracking_cli(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['preview','persist','template','review'])
    p.add_argument('--db',type=Path,default=DEFAULT_DB);p.add_argument('--as-of',default=date.today().isoformat())
    p.add_argument('--out',type=Path,required=True);p.add_argument('--csv',type=Path);p.add_argument('--plan',type=Path)
    a=p.parse_args(argv)
    if a.out.exists() or (a.csv and a.csv.exists()):p.error('Output already exists; choose a new filename')
    if a.csv and a.csv.resolve()==a.out.resolve():p.error('JSON and CSV outputs must differ')
    if a.action=='review' and not a.plan:p.error('--plan is required for review')
    if a.action!='review' and a.plan:p.error('--plan only applies to review')
    if a.action=='template' and a.csv:p.error('Template cannot be exported as CSV')
    for path in [a.out,a.csv]:
        if path:path.parent.mkdir(parents=True,exist_ok=True)
    if a.action=='template':data=review_template(a.db)
    elif a.action=='preview':data=read_report(a.db,a.as_of)
    else:data=persist(a.db,a.as_of,json.loads(a.plan.read_text(encoding='utf-8-sig')) if a.plan else None)
    with a.out.open('x',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2);f.write('\n')
    if a.csv:export_csv(data,a.csv)
    print(json.dumps({'snapshot_id':data.get('snapshot_id') or data['plan']['snapshot_id'],
                      'report_id':data.get('report_id'),'counts':data.get('counts'),'output':str(a.out)},ensure_ascii=False,indent=2))


# --- Research Discovery ---
from collections import defaultdict, Counter
from contextlib import closing
from datetime import date
import re
from identity import resolve, bank_key, remove_bank_mentions

from models import audit_batch, has_phrase

# Explicit cohort relationship, documented in both supplied Avvance announcements.
# Do not apply this roll-up to legal-entity or product matching.
GROUPS={'usbank':('usbancorp','U.S. Bancorp')}
FOLLOWUP={'DEPLOYMENT','CAPABILITY','ADOPTION','OPERATIONAL_OUTCOME','FINANCIAL_OUTCOME'}
SIGNAL=re.compile(r'\b(?:live|launched|rolled out|deploy\w*|adopt\w*|us(?:e|ed|ing|age)|client sessions|commercial solution|expand\w*|supports?|reduc\w*|increas\w*|million|billion|\d+%)\b',re.I)

def research_group(name):
    r=resolve(name)
    return GROUPS.get(r.key,(r.key,r.label))

def local_candidate_batch(status,audit):
    """Only saved batches with known, strictly record-level blocks may be screened.
    Does not clear the historical job status or permit verified search coverage.
    """
    if status=='PRELIMINARY':return True
    blocks=[f for f in audit.findings if f.severity=='BLOCK']
    return status=='BLOCKED' and bool(blocks) and all(f.target_type=='EVIDENCE' for f in blocks)

def inventory_from_snapshots(snaps):
    docs={};jobs=defaultdict(lambda:{'groups':set(),'unknown_documents':0,'files':[]})
    for job,rev,status,b,digest in snaps:
        ins={i.initiative_id:i for i in b.initiatives}; by_doc=defaultdict(set); kinds=defaultdict(Counter)
        for e in b.evidence:
            i=ins.get(e.initiative_id)
            if i and bank_key(i.bank_name):
                by_doc[e.document_id].add(i.bank_name)
                kinds[e.document_id][e.evidence_type.value]+=1
        for d in b.documents:
            names=sorted(by_doc[d.document_id]); groups={research_group(n) for n in names}; groups.discard((None,None))
            rec=docs.setdefault(d.file_sha256,{'groups':{},'issuers':set(),'filenames':set(),'jobs':set()})
            rec['groups'].update(groups);rec['issuers'].update(names);rec['filenames'].add(d.filename);rec['jobs'].add(job)
            jobs[job]['groups'].update(label for _,label in groups);jobs[job]['unknown_documents']+=not bool(groups)
            jobs[job]['files'].append({'filename':d.filename,'sha256':d.file_sha256,'publication_date':str(d.publication_date) if d.publication_date else None,'issuers':names,'groups':sorted(label for _,label in groups),'evidence_counts':dict(kinds[d.document_id])})
    groups={k:{'label':label,'documents':0,'issuers':set()} for rec in docs.values() for k,label in rec['groups'].items()}
    for rec in docs.values():
        for k in rec['groups']:
            groups[k]['documents']+=1;groups[k]['issuers'].update(n for n in rec['issuers'] if research_group(n)[0]==k)
    return {'groups':{k:{**v,'issuers':sorted(v['issuers'])} for k,v in sorted(groups.items())},
        'documents':{h:{**v,'issuers':sorted(v['issuers']),'filenames':sorted(v['filenames']),'jobs':sorted(v['jobs'])} for h,v in docs.items()},
        'jobs':{j:{**v,'groups':sorted(v['groups'])} for j,v in jobs.items()}}

def source_inventory_summary(db):
    with closing(_readonly(db)) as con:
        con.execute('BEGIN');return inventory_from_snapshots(_read_snapshots(con))

def session_label(job,lang='en'):
    names=job.get('groups',[]);files=job.get('filenames',[]);n=len(files) or len(job.get('source_documents',[]))
    zh=lang=='zh';stamp=job.get('created_at','')[:16].replace('T',' ')
    if n==1:
        filename=files[0] if files else job['source_documents'][0]['filename']
        year=re.search(r'\b(20\d{2})\b',filename.replace('_',' '))
        if re.search(r'annual[ _-]+report',filename,re.I):subject=('年度報告' if zh else 'Annual Report')+(' '+year.group() if year else '')
        else:
            subject=re.sub(r'\.[^.]+$','',filename).replace('_',' ')
            subject=re.sub(r'\s+',' ',subject).strip()
            if len(subject)>78:subject=subject[:75].rstrip()+'…'
        prefix=(names[0]+' — ') if len(names)==1 and not subject.casefold().startswith(names[0].casefold()) else ''
        title=prefix+subject
    elif len(names)>1:
        title=f'{len(names)} 家銀行聯合分析' if zh else f'{len(names)}-bank research batch'
        title+=' — '+', '.join(names[:3])+('…' if len(names)>3 else '')
    elif len(names)==1:title=names[0]+(' — 文件批次分析' if zh else ' — document batch')
    else:title='文件分析' if zh else 'Document analysis'
    desc=(f'{n} 份文件' if zh else f'{n} document'+('s' if n!=1 else ''))
    mode=' · '+('重點分析' if zh else 'Focused') if job.get('analysis_mode')=='focused' else ''
    return title+' · '+desc+mode+(' · '+stamp+' UTC' if stamp else '')

def _day(value):
    try:return date.fromisoformat(str(value))
    except (TypeError,ValueError):return None

def discovery_leads(snaps,rows,cutoff):
    """Recall-oriented evidence retrieval with explicit scope and provenance.

    A lead is never a tracked link or a formal research observation. Existing
    ambiguous/blocked records remain isolated. Exact repeated disclosures are
    grouped, but all original source occurrences remain available.
    """
    from types import SimpleNamespace
    from models import product_attribution, attribution_names
    end=_day(cutoff)
    if end is None:raise ValueError('Valid observation cutoff required')
    by_bank=defaultdict(list); passages=defaultdict(list); origins={}
    for job,rev,status,b,digest in snaps:
        if status not in {'PRELIMINARY','BLOCKED'}:continue
        docs={d.document_id:d for d in b.documents}; ins={i.initiative_id:i for i in b.initiatives}; secs={s.section_id:s for s in b.source_sections};audit=audit_batch(b)
        doc_banks=defaultdict(set);doc_inits=defaultdict(dict); doc_dates={}
        for e in b.evidence:
            i=ins.get(e.initiative_id);k=bank_key(i.bank_name) if i else ''
            d=docs[e.document_id];sec=secs[e.section_id]
            if not k:continue
            doc_banks[d.document_id].add(k);doc_inits[d.document_id][i.initiative_id]=i
            origins[(job,e.evidence_id)]=(i,b)
            year,label,basis=_time_basis(e,d,b)
            pub=_day(label[:10]) if basis in {'PUBLICATION_DATE','SOURCE_DATELINE'} else None
            if pub:doc_dates[d.document_id]=pub
            if e.evidence_type.value not in FOLLOWUP and not negative_signal(e.verbatim_quote):continue
            if e.verbatim_quote not in sec.text or sec.source_locator!=e.source_locator:continue
            codes=sorted({f.code for f in audit.findings if f.target_id in {e.evidence_id,d.document_id,i.initiative_id,b.batch_id}})
            by_bank[k].append((job,rev,d,i,sec,e,codes,status,b,pub))
        for sec in b.source_sections:
            d=docs[sec.document_id];keys=doc_banks[d.document_id]
            if len(keys)==1 and d.document_id in doc_dates:
                for line in sec.text.splitlines():
                    if SIGNAL.search(line):passages[next(iter(keys))].append((job,rev,d,sec,line,status,list(doc_inits[d.document_id].values()),doc_dates[d.document_id]))
    output={}
    for row in rows:
        k=bank_key(row.get('bank'));product=row.get('initiative');anchors=row.get('source_anchors',[])
        days=[_day(a.get('publication_date')) for a in anchors]
        if not k or not product or len(re.sub(r'\W','',product))<3 or not days or any(x is None for x in days):continue
        start=max(days); hashes={a['file_sha256'] for a in anchors}; groups={}; original=str(row.get('statement') or '')
        origin=next((origins[(a['job_id'],a['evidence_id'])] for a in anchors if (a['job_id'],a['evidence_id']) in origins),None)
        origin_init,origin_batch=origin or (SimpleNamespace(bank_name=row.get('bank'),canonical_name=product,aliases=[],parent_initiative_id=None),None)
        def eligible(d,pub):return d.file_sha256 not in hashes and pub is not None and start<pub<=end
        def add(d,sec,quote,kind,status,job,rev,codes,pub,relation,attribution,etype,ev=None):
            if ev and not _observation_after(ev,start):return
            reasons=list(codes)
            if ev and ev.product_attribution_status.value!='SUPPORTED':reasons.append('STORED_ATTRIBUTION_NEEDS_REVIEW')
            if status=='BLOCKED':reasons.append('HISTORICAL_BATCH_BLOCKED')
            if relation!='SAME_PRODUCT':reasons.append('PRODUCT_RELATIONSHIP_NEEDS_REVIEW')
            if attribution not in SUPPORTED_ATTRIBUTIONS:reasons.append('SOURCE_ATTRIBUTION_UNRESOLVED')
            if prospective_not_observed(quote) and not negative_signal(quote):reasons.append('PROSPECTIVE_NOT_OBSERVED')
            scope=assess_scope(original,quote,product,etype,relationship=relation if attribution in SUPPORTED_ATTRIBUTIONS else 'UNRESOLVED',later_metric=ev.metric_value if ev else None,scope_hint=row.get('scope'))
            if not ev and any(int(y)<=start.year for y in re.findall(r'\b(?:in|during|for|throughout|as of)\s+(20\d{2})\b',quote,re.I)):
                scope.update(strength='CONTEXTUAL',strict_scope_eligible=False,basis='Raw passage refers to a potentially earlier observation; review dates.')
                reasons.append('RAW_OBSERVATION_TIME_UNRESOLVED')
            occurrence={'filename':d.filename,'file_sha256':d.file_sha256,'document_id':d.document_id,'publication_date':str(pub),'source_locator':sec.source_locator,'section_id':sec.section_id,'quote':quote,'kind':kind,'job_status':status,'job_id':job,'revision':rev,'audit_codes':codes,'evidence_id':ev.evidence_id if ev else None}
            # Exact same disclosure within one source is one lead. Across files,
            # only merge if date and literal quote agree (or a saved explicit
            # absolute period and all metric fields agree). Never fuzzy-merge.
            key=(relation,_literal(quote),str(pub))
            if ev:
                # Same wording on the same day with different explicit metric
                # population/denominator is not automatically the same observation.
                key=(relation,_disclosure_key(ev,d,str(pub)))
            if not ev:
                existing=next((x for x in groups.values() if x['identity_relation']==relation and any(o['file_sha256']==d.file_sha256 and _literal(o['quote'])==_literal(quote) for o in x['source_occurrences'])),None)
                if existing is not None:
                    if occurrence not in existing['source_occurrences']:existing['source_occurrences'].append(occurrence)
                    return
            if key not in groups:
                groups[key]={**occurrence,'identity_relation':relation,'attribution_basis':attribution,'evidence_type':etype,'scope_assessment':scope,'review_reasons':sorted(set(reasons)),'source_occurrences':[]}
            record=groups[key]
            if occurrence not in record['source_occurrences']:record['source_occurrences'].append(occurrence)
            record['review_reasons']=sorted(set(record['review_reasons']+reasons))
        for job,rev,d,i,sec,e,codes,status,b,pub in by_bank[k]:
            if not eligible(d,pub):continue
            relation=product_relationship(origin_init,i,parent_a=_parent_name(origin_init,origin_batch) if origin_batch else None,parent_b=_parent_name(i,b))
            if relation in {'DIFFERENT_ISSUER','DIFFERENT_PRODUCT','UNRESOLVED'}:continue
            attribution=evidence_attribution(b,e,i,sec)
            add(d,sec,e.verbatim_quote,'SAVED_EVIDENCE_NEEDS_REVIEW',status,job,rev,codes,pub,relation,attribution,e.evidence_type.value,e)
        for job,rev,d,sec,line,status,inits,pub in passages[k]:
            if not eligible(d,pub) or not has_phrase(remove_bank_mentions(line,row.get('bank')),product):continue
            # Source passage only; never assume a longer competing product name
            # is a mention of the parent. The source-local policy handles nesting.
            same=[i for i in inits if product_relationship(origin_init,i)=='SAME_PRODUCT']
            if same:
                own=same[0];others=[i for i in inits if i.initiative_id!=own.initiative_id]
                names,rivals=attribution_names(own,others)
            else:
                names=[product];rivals=[i.canonical_name for i in inits]
            from identity import bank_forms
            attribution=product_attribution(sec.text,line,names,rivals,issuer_names=bank_forms(row.get('bank')))
            add(d,sec,line,'SOURCE_PASSAGE_NEEDS_REVIEW',status,job,rev,[],pub,'SAME_PRODUCT',attribution,'CONTEXT')
        results=list(groups.values())
        if results:
            rank={'DIRECT_SCOPE':0,'PARTIAL_SCOPE':1,'INITIATIVE_LEVEL':2,'CONTEXTUAL':3}
            results.sort(key=lambda x:(rank[x['scope_assessment']['strength']],not bool(re.search(r'\d+(?:[.,]\d+)?\s*(?:%|million|billion)',x['quote'],re.I)),x['kind']!='SOURCE_PASSAGE_NEEDS_REVIEW',x['publication_date'],x['filename'],x['quote']))
            output[row['commitment_id']]=results
    return output

def read_discovery(db,rows,cutoff):
    with closing(_readonly(db)) as con:
        con.execute('BEGIN');return discovery_leads(_read_snapshots(con),rows,cutoff)

def future_classification_cues(batch):
    """Expose future language already classified as capability/deployment/context.
    Never reclassify: capability descriptions, conditional forecasts and vendor
    statements can contain 'will' without being issuer investment commitments.
    """
    docs={d.document_id:d for d in batch.documents};secs={s.section_id:s for s in batch.source_sections}
    out=[]
    for e in batch.evidence:
        if e.evidence_type.value not in {'CAPABILITY','DEPLOYMENT','ADOPTION','OPERATIONAL_OUTCOME','FINANCIAL_OUTCOME','CONTEXT','AMBIGUOUS'} or not prospective_actions(e.verbatim_quote):continue
        s=secs[e.section_id];d=docs[e.document_id]
        if e.verbatim_quote in s.text:
            out.append({'filename':d.filename,'file_sha256':d.file_sha256,'section_id':s.section_id,'source_locator':s.source_locator,'evidence_id':e.evidence_id,'quote':e.verbatim_quote,'current_type':e.evidence_type.value})
    return out
