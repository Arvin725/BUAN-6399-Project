"""Product evidence store, independent of formal research eligibility.

Raw extraction is immutable input. Canonical identities, atomic details and
follow-up links are separately decided, source-bound projections. The old
research snapshot and SQLite database are never written by this module.
No LLM/network access. Semantic decisions are inputs, not inferred by SQL.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3
import unicodedata

from baseline import load_caches, sha
from models import R1ResearchSnapshot

VERSION = 5
SOURCE = Path('docs/corpus_review_evidence/combined_candidate_review.json')
KINDS = {'COMMITMENT', 'DEPLOYMENT', 'CAPABILITY', 'ADOPTION', 'OPERATIONAL_VALUE', 'FINANCIAL_VALUE', 'ADVERSE_EVENT'}
LINK_KINDS = {'DEPLOYMENT_PROGRESS', 'FEATURE_PROGRESS', 'OBSERVED_USAGE', 'REPORTED_METRIC_SERIES', 'REPORTED_BENEFIT', 'ADVERSE_PROGRESS'}
SCHEMA = '''
CREATE TABLE IF NOT EXISTS batch(id TEXT PRIMARY KEY, source TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS document(id TEXT PRIMARY KEY, issuer TEXT NOT NULL, path TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS disclosure(batch_id TEXT REFERENCES batch(id), document_id TEXT REFERENCES document(id), metadata TEXT NOT NULL, PRIMARY KEY(batch_id,document_id));
CREATE TABLE IF NOT EXISTS source_block(document_id TEXT NOT NULL REFERENCES document(id), block_id TEXT NOT NULL, block_sha TEXT NOT NULL, ordinal INTEGER NOT NULL, page INTEGER, kind TEXT, parent_id TEXT, bbox TEXT, locator TEXT NOT NULL, text TEXT NOT NULL, PRIMARY KEY(document_id,block_id,block_sha), UNIQUE(document_id,ordinal));
CREATE TABLE IF NOT EXISTS anchor(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES document(id), block_id TEXT NOT NULL, block_sha TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL, locator TEXT NOT NULL, quote TEXT NOT NULL, CHECK(start>=0 AND end>start), UNIQUE(document_id,block_id,block_sha,start,end));
CREATE TABLE IF NOT EXISTS anchor_alias(raw_id TEXT PRIMARY KEY, anchor_id TEXT NOT NULL REFERENCES anchor(id));
CREATE TABLE IF NOT EXISTS raw_identity(id TEXT PRIMARY KEY, issuer TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS raw_fact(id TEXT PRIMARY KEY, issuer TEXT NOT NULL, payload TEXT NOT NULL, raw_identity_id TEXT REFERENCES raw_identity(id));
CREATE TABLE IF NOT EXISTS batch_fact(batch_id TEXT REFERENCES batch(id), fact_id TEXT REFERENCES raw_fact(id), PRIMARY KEY(batch_id,fact_id));
CREATE TABLE IF NOT EXISTS fact_anchor(fact_id TEXT REFERENCES raw_fact(id), anchor_id TEXT REFERENCES anchor(id), PRIMARY KEY(fact_id,anchor_id));
CREATE TABLE IF NOT EXISTS decision(id TEXT PRIMARY KEY, actor TEXT NOT NULL, method TEXT NOT NULL, reason TEXT NOT NULL, evidence TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS initiative(id TEXT PRIMARY KEY, issuer TEXT NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL, scope TEXT NOT NULL CHECK(scope IN ('AI','DIGITAL')), decision_id TEXT NOT NULL REFERENCES decision(id), UNIQUE(issuer,name_key));
CREATE TABLE IF NOT EXISTS feature(id TEXT PRIMARY KEY, initiative_id TEXT NOT NULL REFERENCES initiative(id), name TEXT NOT NULL, name_key TEXT NOT NULL, decision_id TEXT NOT NULL REFERENCES decision(id), UNIQUE(initiative_id,name_key));
CREATE TABLE IF NOT EXISTS detail(id TEXT PRIMARY KEY, initiative_id TEXT NOT NULL REFERENCES initiative(id), feature_id TEXT REFERENCES feature(id), kind TEXT NOT NULL, modality TEXT NOT NULL CHECK(modality IN ('OBSERVED','PROSPECTIVE')), statement TEXT NOT NULL, event_start TEXT, event_end TEXT, measurement_start TEXT, measurement_end TEXT, observation_start TEXT, observation_end TEXT, measurement_basis TEXT, measurement_origin TEXT, measurement_grain TEXT, population TEXT, metric TEXT, metric_definition TEXT, unit TEXT, value TEXT, decision_id TEXT NOT NULL REFERENCES decision(id), CHECK((event_start IS NULL)=(event_end IS NULL)), CHECK(event_start<=event_end));
CREATE TABLE IF NOT EXISTS detail_evidence(detail_id TEXT REFERENCES detail(id), fact_id TEXT REFERENCES raw_fact(id), anchor_id TEXT REFERENCES anchor(id), PRIMARY KEY(detail_id,fact_id,anchor_id));
CREATE TABLE IF NOT EXISTS followup(earlier_id TEXT REFERENCES detail(id), later_id TEXT REFERENCES detail(id), kind TEXT NOT NULL, time_basis TEXT NOT NULL CHECK(time_basis IN ('EVENT_INTERVAL','REPORTED_SEQUENCE','PRIOR_DISCLOSURE','OBSERVATION_INTERVAL','EVENT_TO_MEASUREMENT','DISCLOSED_PROGRESS','ANNUAL_STATUS_SEQUENCE')), decision_id TEXT NOT NULL REFERENCES decision(id), PRIMARY KEY(earlier_id,later_id), CHECK(earlier_id<>later_id));
'''


def _json(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _key(s):
    return ' '.join(unicodedata.normalize('NFKC', s).casefold().split())


def _required(s):
    if not isinstance(s, str) or not s.strip():
        raise ValueError('A nonempty value is required')
    return s.strip()


def _day(s):
    return date.fromisoformat(s).isoformat() if s is not None else None


def open_store(path=':memory:'):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    version = db.execute('PRAGMA user_version').fetchone()[0]
    # Never open a historical DB as this store, even if user_version happens to be 0.
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    if version not in (0, VERSION) or (tables and (version != VERSION or 'batch' not in tables)):
        db.close()
        raise ValueError('Not an initiative-store database')
    db.executescript(SCHEMA)
    db.execute(f'PRAGMA user_version={VERSION}')
    return db


@contextmanager
def transaction(db):
    """Composable atomic operations; a failed decision cannot leave half a row."""
    db.execute('SAVEPOINT evidence_operation')
    try:
        yield
    except BaseException:
        db.execute('ROLLBACK TO evidence_operation')
        raise
    finally:
        db.execute('RELEASE evidence_operation')


def _put(db, table, row):
    # Only fixed internal table/column names are passed here. No silent overwrite.
    cols = list(row)
    try:
        db.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})", list(row.values()))
    except sqlite3.IntegrityError:
        existing = db.execute(f"SELECT 1 FROM {table} WHERE " + ' AND '.join(f'{c} IS ?' for c in cols), list(row.values())).fetchone()
        if not existing:
            raise


def _row(db, table, key):
    r = db.execute(f'SELECT * FROM {table} WHERE id=?', (key,)).fetchone()
    if not r:
        raise ValueError(f'Unknown {table}: {key}')
    return r


def _anchor(db, a):
    # Different raw IDs for the same verified span are aliases, not new evidence.
    b = db.execute('SELECT text,locator FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',(a['file_sha256'],a['block_id'],a['block_sha256'])).fetchone()
    if not b or b['locator']!=a['locator'] or not 0<=a['start']<a['end']<=len(b['text']) or b['text'][a['start']:a['end']]!=a['quote']:
        raise ValueError('Anchor does not replay against imported block')
    r = db.execute('SELECT id,quote,locator FROM anchor WHERE document_id=? AND block_id=? AND block_sha=? AND start=? AND end=?',
                   (a['file_sha256'], a['block_id'], a['block_sha256'], a['start'], a['end'])).fetchone()
    if r:
        if r['quote'] != a['quote'] or r['locator'] != a['locator']:
            raise ValueError('Conflicting anchor text')
        return r['id']
    aid = 'span_' + sha(_json([a[k] for k in ('file_sha256','block_id','block_sha256','start','end')]))
    _put(db, 'anchor', dict(id=aid,document_id=a['file_sha256'],block_id=a['block_id'],block_sha=a['block_sha256'],start=a['start'],end=a['end'],locator=a['locator'],quote=a['quote']))
    return aid


def import_snapshot(db, root, snapshot_path=SOURCE):
    """Import real R1 data, replay bytes and original anchors. Idempotent by hash.

    Supports an arbitrary R1 snapshot, not just the original four banks. A source
    with an ambiguous parser-cache version fails closed. A revised fact ID with
    different content must be versioned by its producer, not overwritten here.
    """
    root = Path(root).resolve()
    path = (root / snapshot_path).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Snapshot outside project')
    raw = path.read_bytes(); bid = sha(raw)
    snapshot = R1ResearchSnapshot.model_validate_json(raw).model_dump(mode='json')
    sources = {s['file_sha256']: s for s in snapshot['sources']}
    anchors = {a['anchor_id']: a for a in snapshot['anchors']}
    # Content hash, not filename, establishes document identity, including uploads.
    paths = {}
    for p in sorted((root/'data').rglob('*')):
        if p.is_file() and not p.is_symlink() and p.suffix.lower() in {'.pdf','.mhtml','.mht','.html','.htm','.txt'}:
            with p.open('rb') as f:
                h = hashlib.file_digest(f,'sha256').hexdigest()
            if h in sources:
                paths.setdefault(h,p.relative_to(root).as_posix())
    if set(paths)!=set(sources):
        raise ValueError('Missing source bytes')
    caches, manifest = load_caches(root/'output',sources,anchors)
    with transaction(db):
        if not db.execute('SELECT 1 FROM batch WHERE id=?',(bid,)).fetchone():
            _put(db,'batch',dict(id=bid,source=path.relative_to(root).as_posix()))
        for h,s in sources.items():
            old = db.execute('SELECT issuer FROM document WHERE id=?',(h,)).fetchone()
            if old and old['issuer'] != s['issuer_id']:
                raise ValueError('Document issuer conflict')
            if not old:
                _put(db,'document',dict(id=h,issuer=s['issuer_id'],path=paths[h]))
            _put(db,'disclosure',dict(batch_id=bid,document_id=h,metadata=_json(s)))
        for h,ix in caches.items():
            for j,b in enumerate(ix.blocks):
                _put(db,'source_block',dict(document_id=h,block_id=b['block_id'],block_sha=sha(b['text']),ordinal=j,page=b.get('page'),kind=b.get('kind'),parent_id=b.get('parent_id'),bbox=_json(b.get('bbox')),locator=b['locator'],text=b['text']))
        amap={k:_anchor(db,a) for k,a in anchors.items()}
        for k,v in amap.items(): _put(db,'anchor_alias',dict(raw_id=k,anchor_id=v))
        for i in snapshot['initiatives']:
            _put(db,'raw_identity',dict(id=i['initiative_id'],issuer=i['issuer_id'],payload=_json(i)))
        for f in snapshot['facts']:
            fid=f['fact_id']
            _put(db,'raw_fact',dict(id=fid,issuer=f['issuer_id'],payload=_json(f),raw_identity_id=f['initiative_id']))
            _put(db,'batch_fact',dict(batch_id=bid,fact_id=fid))
            for a in f['anchor_ids']:
                _put(db,'fact_anchor',dict(fact_id=fid,anchor_id=amap[a]))
    return {'batch_id':bid,'sources':len(sources),'facts':len(snapshot['facts']),'original_ids':len(snapshot['initiatives']),'anchors_replayed':len(anchors),'cache_manifest':manifest}


def context_anchor(db, document_id, block_id, start=0, end=None):
    """An exact supporting span from a verified parser cache (e.g. heading)."""
    _row(db,'document',document_id)
    b=db.execute('SELECT * FROM source_block WHERE document_id=? AND block_id=?',(document_id,block_id)).fetchone()
    if not b: raise ValueError('Unknown source block')
    text=b['text']
    end=len(text) if end is None else end
    if not 0<=start<end<=len(text) or not text[start:end].strip():
        raise ValueError('Invalid supporting span')
    return _anchor(db,dict(file_sha256=document_id,block_id=block_id,block_sha256=sha(text),start=start,end=end,locator=b['locator'],quote=text[start:end]))


def context_blocks(db,fact_id,window=8):
    """Ordered evidence neighborhood, preserving heading/list/page metadata.
    Retrieval aid only: neighboring text does not prove attribution. No product rules.
    """
    if not isinstance(window,int) or not 0<=window<=100: raise ValueError('Invalid context window')
    _row(db,'raw_fact',fact_id)
    return [dict(r) for r in db.execute("""SELECT DISTINCT b.* FROM fact_anchor f JOIN anchor a ON a.id=f.anchor_id
      JOIN source_block origin ON origin.document_id=a.document_id AND origin.block_id=a.block_id AND origin.block_sha=a.block_sha
      JOIN source_block b ON b.document_id=origin.document_id AND b.ordinal BETWEEN origin.ordinal-? AND origin.ordinal+?
      WHERE f.fact_id=? ORDER BY b.document_id,b.ordinal""",(window,window,fact_id))]


def raw_anchors(db,fact_id):
    return [r[0] for r in db.execute('SELECT anchor_id FROM fact_anchor WHERE fact_id=? ORDER BY anchor_id',(fact_id,))]


def _decision(db, ident, issuer, actor, reason, evidence):
    """Explicit semantic decision. Does not equate exact quotes with truth."""
    evidence=sorted(set(evidence))
    if not evidence: raise ValueError('Decision requires source evidence')
    for a in evidence:
        if _row(db,'document',_row(db,'anchor',a)['document_id'])['issuer']!=issuer:
            raise ValueError('Cross-bank evidence')
    _put(db,'decision',dict(id=ident,actor=_required(actor),method='EXPLICIT_SOURCE_REVIEW',reason=_required(reason),evidence=_json(evidence)))
    return ident


def add_initiative(db, ident, issuer, name, scope, *, actor, reason, evidence):
    with transaction(db):
        d=_decision(db,'initiative:'+ident,issuer,actor,reason,evidence)
        _put(db,'initiative',dict(id=ident,issuer=issuer,name=_required(name),name_key=_key(name),scope=scope,decision_id=d))


def add_feature(db, ident, initiative_id, name, *, actor, reason, evidence):
    with transaction(db):
        i=_row(db,'initiative',initiative_id)
        d=_decision(db,'feature:'+ident,i['issuer'],actor,reason,evidence)
        _put(db,'feature',dict(id=ident,initiative_id=initiative_id,name=_required(name),name_key=_key(name),decision_id=d))


def _claim_spans(db, fact_id, evidence, explicit=None, detail_id=None, *, require_all=False):
    original = [dict(_row(db, 'anchor', a)) for a in raw_anchors(db, fact_id)]
    if explicit is None:
        explicit = set(evidence) & {a['id'] for a in original}
        if require_all and len(explicit)!=len(original):
            raise ValueError('All original cross-block claim anchors required')
        if not explicit: return set()
    elif require_all and not {a['id'] for a in original}<=set(explicit):
        raise ValueError('All original cross-block claim anchors required')
    if not explicit or not set(explicit) <= set(evidence):
        raise ValueError('Missing explicit claim spans')
    for aid in explicit:
        a = _row(db, 'anchor', aid)
        if not any(all(a[k] == b[k] for k in ('document_id','block_id','block_sha')) and b['start'] <= a['start'] < a['end'] <= b['end'] for b in original):
            raise ValueError('Split claim outside original claim')
        if db.execute("""SELECT 1 FROM detail_evidence e JOIN anchor b ON b.id=e.anchor_id
          WHERE b.document_id=? AND b.block_id=? AND b.block_sha=? AND b.start<? AND b.end>? AND e.detail_id<>?""",
          (a['document_id'],a['block_id'],a['block_sha'],a['end'],a['start'],detail_id or '')).fetchone():
            raise ValueError('Claim span already assigned; overlaps an existing detail')
    return set(explicit)


def add_detail(db, ident, initiative_id, kind, modality, statement, fact_ids, *, actor, reason,
               evidence, feature_id=None,event_start=None,event_end=None,population=None,metric=None,unit=None,value=None,classification_correction=None,claim_spans=None,measurement_start=None,measurement_end=None,observation_start=None,observation_end=None,measurement_basis=None,metric_definition=None,measurement_origin=None,measurement_grain=None):
    """One distinct claim/event. Multiple disclosures of the same event attach
    to this ID rather than create new counted details. Never inherit a parent's
    result into its feature. Raw background/unclear facts stay outside metrics.
    """
    if kind not in KINDS or modality not in {'OBSERVED','PROSPECTIVE'} or not fact_ids:
        raise ValueError('Not a concrete detail')
    from semantic_contract import Detail
    Detail(kind=kind,modality=modality,statement=statement,event_start=event_start,event_end=event_end,measurement_start=measurement_start,measurement_end=measurement_end,observation_start=observation_start,observation_end=observation_end,measurement_basis=measurement_basis,measurement_origin=measurement_origin,measurement_grain=measurement_grain,population=population,metric=metric,metric_definition=metric_definition,unit=unit,value=value,classification_correction=classification_correction)
    with transaction(db):
        i=_row(db,'initiative',initiative_id); issuer=i['issuer']
        if feature_id and _row(db,'feature',feature_id)['initiative_id']!=initiative_id:
            raise ValueError('Feature belongs to another initiative')
        if kind=='COMMITMENT' and modality!='PROSPECTIVE': raise ValueError('Commitment is prospective')
        if value is not None and not metric: raise ValueError('Value requires a metric')
        fact_ids=sorted(set(fact_ids)); evidence=set(evidence)
        refs=[]; docs=set()
        for fid in fact_ids:
            f=_row(db,'raw_fact',fid); payload=json.loads(f['payload'])
            if f['issuer']!=issuer:
                raise ValueError('Unsupported raw detail or issuer')
            if payload['kind']!=kind or payload['modality']!=modality:
                if not isinstance(classification_correction,str) or not classification_correction.strip():
                    raise ValueError('Raw classification differs; review correction before promotion')
            # Require a supporting original claim span, not only a heading.
            anchors=_claim_spans(db,fid,evidence,claim_spans.get(fid) if claim_spans is not None else None,ident,
                                 require_all=payload.get('claim_requires_all_anchors',False))
            if not anchors: raise ValueError('Missing original claim evidence')
            for a in anchors:
                refs.append((fid,a)); docs.add(_row(db,'anchor',a)['document_id'])
                other=db.execute('SELECT detail_id FROM detail_evidence WHERE anchor_id=? AND detail_id<>?',(a,ident)).fetchone()
                if other: raise ValueError('Claim span already assigned; resolve or split explicitly')
        if any(_row(db,'anchor',a)['document_id'] not in docs for a in evidence):
            raise ValueError('Context support must be from the claim documents')
        d=_decision(db,'detail:'+ident,issuer,actor,reason+(' | Explicit raw classification correction: '+_required(classification_correction) if classification_correction else ''),evidence)
        _put(db,'detail',dict(id=ident,initiative_id=initiative_id,feature_id=feature_id,kind=kind,modality=modality,statement=_required(statement),event_start=_day(event_start),event_end=_day(event_end),measurement_start=_day(measurement_start),measurement_end=_day(measurement_end),observation_start=_day(observation_start),observation_end=_day(observation_end),measurement_basis=measurement_basis,measurement_origin=measurement_origin,measurement_grain=measurement_grain,population=population,metric=metric,metric_definition=metric_definition,unit=unit,value=value,decision_id=d))
        for fid,a in refs: _put(db,'detail_evidence',dict(detail_id=ident,fact_id=fid,anchor_id=a))


def attach_duplicate_disclosure(db, detail_id, fact_id, *, actor, reason, evidence, classification_correction=None,claim_spans=None):
    """Attach another disclosure of the SAME event, never increment detail count.
    Semantic equivalence must be explicitly reviewed. Original decision remains intact.
    """
    with transaction(db):
        d=_row(db,'detail',detail_id); f=_row(db,'raw_fact',fact_id)
        i=_row(db,'initiative',d['initiative_id']); payload=json.loads(f['payload'])
        if f['issuer']!=i['issuer']:
            raise ValueError('Cross-bank duplicate disclosure')
        if (payload['kind'],payload['modality'])!=(d['kind'],d['modality']) and not classification_correction:
            raise ValueError('Raw classification differs; review correction before promotion')
        e=set(evidence); anchors=_claim_spans(db,fact_id,e,explicit=claim_spans,detail_id=detail_id,
                                              require_all=payload.get('claim_requires_all_anchors',False))
        if not anchors: raise ValueError('Missing original claim evidence')
        docs={_row(db,'anchor',a)['document_id'] for a in anchors}
        if any(_row(db,'anchor',a)['document_id'] not in docs for a in e):
            raise ValueError('Context support must be from the claim documents')
        for a in anchors:
            if db.execute('SELECT 1 FROM detail_evidence WHERE anchor_id=? AND detail_id<>?',(a,detail_id)).fetchone():
                raise ValueError('Claim span already assigned; resolve or split explicitly')
        _decision(db,'duplicate:'+detail_id+':'+fact_id,i['issuer'],actor,
                  reason+(' | Explicit raw classification correction: '+_required(classification_correction) if classification_correction else ''),e)
        for a in anchors: _put(db,'detail_evidence',dict(detail_id=detail_id,fact_id=fact_id,anchor_id=a))


def _publication_window(db,document_id):
    windows=[]
    for r in db.execute('SELECT metadata FROM disclosure WHERE document_id=?',(document_id,)):
        pub=json.loads(r[0]).get('publication')
        if pub:
            ids=pub.get('anchor_ids',[])
            bound=[db.execute('SELECT a.document_id FROM anchor_alias x JOIN anchor a ON a.id=x.anchor_id WHERE x.raw_id=?',(k,)).fetchone() for k in ids]
            if bound and all(x and x[0]==document_id for x in bound):
                windows.append((pub['earliest'],pub['latest']))
    return (min(x[0] for x in windows),max(x[1] for x in windows)) if windows else None


def _annual_year(db,document_id):
    # This is the fiscal year covered by the annual report, NOT its publication date.
    years=set()
    for r in db.execute('SELECT metadata FROM disclosure WHERE document_id=?',(document_id,)):
        m=json.loads(r[0]);y=m.get('fiscal_year')
        if m.get('source_type')=='ANNUAL_REPORT' and type(y) is int:years.add(y)
    return next(iter(years)) if len(years)==1 else None


def add_followup(db, earlier_id,later_id,kind,*,actor,reason,evidence,time_basis='EVENT_INTERVAL',population_relation=None,population_reason=None,population_verified=False,scope_verified=False,scope_reason=None,relative_sequence=None):
    """Both ends concrete and resolved. Require actual event chronology, not
    a later report that repeats an older event. Dates may be bounded intervals.
    A metric series needs matching metric, unit and population; whether values
    really measure the same thing is also a semantic decision.
    """
    with transaction(db):
        a=_row(db,'detail',earlier_id); b=_row(db,'detail',later_id)
        if kind not in LINK_KINDS or a['initiative_id']!=b['initiative_id'] or (a['feature_id']!=b['feature_id'] and not (time_basis=='ANNUAL_STATUS_SEQUENCE' and scope_verified and scope_reason)):
            raise ValueError('Unmatched initiative or feature scope')
        if b['modality']!='OBSERVED':
            raise ValueError('No demonstrated later observed event')
        if relative_sequence is not None and time_basis!='DISCLOSED_PROGRESS':
            raise ValueError('Relative sequence requires qualitative disclosed progress')
        if time_basis=='OBSERVATION_INTERVAL':
            if kind!='REPORTED_METRIC_SERIES' or not a['observation_end'] or not b['observation_start'] or a['observation_end']>=b['observation_start']:
                raise ValueError('No ordered source-supported observation cutoffs')
        elif time_basis=='EVENT_TO_MEASUREMENT':
            later_start=b['measurement_start'] if b['measurement_basis']=='PERIOD' else b['observation_start']
            if kind not in {'OBSERVED_USAGE','REPORTED_BENEFIT'} or not a['event_end'] or not later_start or a['event_end']>=later_start or not b['measurement_basis'] or not b['metric'] or not b['unit'] or not b['value']:
                raise ValueError('No demonstrated later measurement after event')
        elif time_basis=='EVENT_INTERVAL':
            if not a['event_end'] or not b['event_start'] or a['event_end']>=b['event_start']:
                raise ValueError('No demonstrated later observed event')
        elif time_basis=='PRIOR_DISCLOSURE':
            # An observed prior status was true by its source dateline. Do not
            # fabricate the actual launch day. Later event interval is mandatory.
            later_start=b['event_start'] or (b['measurement_start'] if b['measurement_basis']=='PERIOD' else b['observation_start'])
            if not later_start or (a['modality']=='PROSPECTIVE' and kind not in {'DEPLOYMENT_PROGRESS','FEATURE_PROGRESS'}):
                raise ValueError('Prior disclosure requires dated later event; prospective only for stage progress')
            # A scheduled future interval is not an actual earlier event. A
            # dated announcement can precede the actual realization within it.
            if a['modality']=='OBSERVED' and a['event_end'] and a['event_end']>=later_start:
                raise ValueError('Contradictory event chronology')
        elif time_basis=='ANNUAL_STATUS_SEQUENCE':
            # A later annual report may demonstrate a concrete use or stage
            # without establishing its exact date, a comparable metric, or ROI.
            # Require explicit common-use evidence, not just matching names.
            if not scope_verified or not scope_reason or kind not in {'OBSERVED_USAGE','REPORTED_BENEFIT','DEPLOYMENT_PROGRESS','FEATURE_PROGRESS','ADVERSE_PROGRESS'} or a['kind'] not in {'COMMITMENT','CAPABILITY','DEPLOYMENT'}:
                raise ValueError('Annual status sequence needs shared use and concrete stage/status')
            if a['modality']=='OBSERVED' and a['event_start'] and any(b[k] and b[k]<a['event_start'] for k in ('event_end','measurement_end','observation_end')):
                raise ValueError('Reported status predates earlier event')
            reason+=' | Common use scope: '+scope_reason.strip()+' | Reporting years only; exact event/cutoff and causality not established.'
        elif time_basis=='DISCLOSED_PROGRESS':
            # Product tracking: a subsequent disclosure of actual use/value/adverse status
            # after a concrete launch. Not a dated metric comparison or formal outcome.
            if a['kind']!='DEPLOYMENT' or a['modality']!='OBSERVED' or kind not in {'OBSERVED_USAGE','REPORTED_BENEFIT','ADVERSE_PROGRESS'}:
                raise ValueError('Disclosed progress requires observed deployment and actual status')
            if a['event_start'] and any(b[k] and b[k]<a['event_start'] for k in ('event_end','measurement_end','observation_end')):
                raise ValueError('Disclosed status predates deployment')
        elif time_basis=='REPORTED_SEQUENCE':
            # A directly reported transition (e.g. pilot -> commercial launch)
            # can be real even without an exact event date. Not a time-series
            # comparison; requires semantic decision and ordered disclosures.
            if kind not in {'DEPLOYMENT_PROGRESS','FEATURE_PROGRESS'} or (a['event_start'] and b['event_end'] and b['event_end']<a['event_start']):
                raise ValueError('Unsupported or contradictory reported sequence')
        else:
            raise ValueError('Unknown chronology basis')
        # In the new source-evidence tracking path only, the caller verified
        # both exact endpoint population quotations. This is a semantic scope
        # proposal, not permission to compare unequal numerical metrics.
        qualitative_equivalence=(population_verified and population_relation=='SAME' and isinstance(population_reason,str) and bool(population_reason.strip()) and kind!='REPORTED_METRIC_SERIES' and time_basis!='OBSERVATION_INTERVAL')
        if a['population']!=b['population']:
            # Semantic equivalence of labels is not a string-comparison task.
            # Only direct stage progression, not usage/value/metric comparison.
            # This remains a source-backed proposal, never independent approval.
            if not qualitative_equivalence and not (population_relation=='SAME' and isinstance(population_reason,str) and population_reason.strip() and a['population'] and b['population'] and a['feature_id'] and kind in {'DEPLOYMENT_PROGRESS','FEATURE_PROGRESS'} and time_basis in {'PRIOR_DISCLOSURE','REPORTED_SEQUENCE','EVENT_INTERVAL'}):
                raise ValueError('Population mismatch')
            reason+=' | Source-based population equivalence proposal: '+population_reason.strip()
        if kind=='REPORTED_METRIC_SERIES' and (time_basis!='OBSERVATION_INTERVAL' or not all(a[k] and b[k] and a[k]==b[k] for k in ('metric','metric_definition','unit','population','measurement_basis')) or not a['value'] or not b['value'] or (a['measurement_basis']=='CUMULATIVE' and (not a['measurement_origin'] or a['measurement_origin']!=b['measurement_origin'] or a['measurement_start']!=b['measurement_start'])) or (a['measurement_basis']=='PERIOD' and (not a['measurement_grain'] or a['measurement_grain']!=b['measurement_grain'] or not all(d[k] for d in (a,b) for k in ('measurement_start','measurement_end')) or a['measurement_end']>=b['measurement_start']))):
            raise ValueError('Noncomparable metric series')
        if not a['population'] and not b['population'] and time_basis!='REPORTED_SEQUENCE' and not qualitative_equivalence:
            raise ValueError('Unknown population cannot establish comparable scope')
        if kind=='REPORTED_BENEFIT' and b['kind'] not in {'OPERATIONAL_VALUE','FINANCIAL_VALUE'}: raise ValueError('No reported benefit')
        if kind=='ADVERSE_PROGRESS' and b['kind']!='ADVERSE_EVENT': raise ValueError('No adverse event')
        if kind=='OBSERVED_USAGE' and b['kind']!='ADOPTION': raise ValueError('No usage evidence')
        if kind=='DEPLOYMENT_PROGRESS' and b['kind']!='DEPLOYMENT': raise ValueError('No deployment evidence')
        if kind=='FEATURE_PROGRESS' and ((not a['feature_id'] and time_basis!='ANNUAL_STATUS_SEQUENCE') or b['kind'] not in {'CAPABILITY','DEPLOYMENT'}): raise ValueError('No feature evidence')
        # Distinct source disclosures, with explicit anchors from both endpoints.
        e=set(evidence)
        aa={r[0] for r in db.execute('SELECT anchor_id FROM detail_evidence WHERE detail_id=?',(earlier_id,))}
        bb={r[0] for r in db.execute('SELECT anchor_id FROM detail_evidence WHERE detail_id=?',(later_id,))}
        if not (e&aa and e&bb): raise ValueError('Both claims must be cited')
        if not any(_row(db,'anchor',x)['document_id']!=_row(db,'anchor',y)['document_id'] for x in e&aa for y in e&bb):
            raise ValueError('Cross-document follow-up needs distinct disclosures')
        if time_basis=='ANNUAL_STATUS_SEQUENCE':
            ya=[_annual_year(db,_row(db,'anchor',x)['document_id']) for x in e&aa]
            yb=[_annual_year(db,_row(db,'anchor',x)['document_id']) for x in e&bb]
            # Reject ambiguous or overlapping report-year evidence. Earlier
            # years do not become a fabricated publication or event date.
            if not ya or not yb or any(y is None for y in ya+yb) or max(ya)>=min(yb):
                raise ValueError('No ordered distinct annual reporting years')
        if time_basis=='PRIOR_DISCLOSURE':
            windows_a=[_publication_window(db,_row(db,'anchor',x)['document_id']) for x in e&aa]
            if not any(x and x[1]<later_start for x in windows_a):
                raise ValueError('No earlier dated disclosure before later event')
        if time_basis in {'REPORTED_SEQUENCE','DISCLOSED_PROGRESS'}:
            # Dates prove disclosure order only. The explicit semantic decision
            # must establish that the later text reports a new stage.
            windows_a=[_publication_window(db,_row(db,'anchor',x)['document_id']) for x in e&aa]
            windows_b=[_publication_window(db,_row(db,'anchor',x)['document_id']) for x in e&bb]
            ordered=any(x and y and x[1]<y[0] for x in windows_a for y in windows_b)
            if not ordered and time_basis=='DISCLOSED_PROGRESS':
                # Qualitative product tracking only: the later annual report
                # reports actual use/value after a known deployment. Reporting
                # years establish report sequence, not publication/cutoff dates.
                # Do not infer a numerical change, a new event date, or causal ROI.
                ya=[_annual_year(db,_row(db,'anchor',x)['document_id']) for x in e&aa]
                yb=[_annual_year(db,_row(db,'anchor',x)['document_id']) for x in e&bb]
                ordered=bool(a['event_end'] and any(x and y and x<y and int(a['event_end'][:4])<=x for x in ya for y in yb))
            if relative_sequence is not None:
                # An explicit, source-reviewed relative statement can show use
                # after a known launch without an exact measurement cutoff or
                # a publication date for the earlier document. It is NOT a
                # metric series, event-date inference, or automated approval.
                # The later dated publication alone is insufficient: require
                # the exact later claim and a semantic review of its sequence.
                if (not isinstance(relative_sequence,dict) or set(relative_sequence)!={'anchor_id','quote','reason'}
                    or not scope_verified or not isinstance(scope_reason,str) or not scope_reason.strip()
                    or not a['event_end'] or relative_sequence['anchor_id'] not in e&bb
                    or not isinstance(relative_sequence['reason'],str) or not relative_sequence['reason'].strip()):
                    raise ValueError('Explicit relative sequence review required')
                anchor=_row(db,'anchor',relative_sequence['anchor_id'])
                original=db.execute('SELECT text FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',
                    (anchor['document_id'],anchor['block_id'],anchor['block_sha'])).fetchone()
                if not original or original[0][anchor['start']:anchor['end']]!=anchor['quote'] or relative_sequence['quote']!=anchor['quote']:
                    raise ValueError('Relative sequence quote differs from source')
                window=_publication_window(db,anchor['document_id'])
                if not window or a['event_end']>=window[0]:
                    raise ValueError('Relative sequence requires dated later disclosure after known deployment')
                if any(b[k] and b[k]<=a['event_end'] for k in ('event_end','measurement_end','observation_end')):
                    raise ValueError('Relative sequence conflicts with later status bounds')
                ordered=True
                reason+=' | Explicit relative source sequence: '+relative_sequence['reason'].strip()+' | Common use scope: '+scope_reason.strip()+' | Publication is not a measurement cutoff; no comparable metric change or causality established.'
            if not ordered:raise ValueError('No supported disclosure/report sequence')
        if db.execute('''WITH RECURSIVE reachable(id) AS (SELECT later_id FROM followup WHERE earlier_id=? UNION SELECT f.later_id FROM followup f JOIN reachable r ON f.earlier_id=r.id) SELECT 1 FROM reachable WHERE id=?''',(later_id,earlier_id)).fetchone() or earlier_id==later_id:
            raise ValueError('Follow-up cycle')
        d=_decision(db,'followup:'+earlier_id+':'+later_id,_row(db,'initiative',a['initiative_id'])['issuer'],actor,reason,e)
        _put(db,'followup',dict(earlier_id=earlier_id,later_id=later_id,kind=kind,time_basis=time_basis,decision_id=d))


def metrics(db, issuer=None, scope="AI"):
    """Single product metric definition. Both columns use the same selected scope.
    A document is counted as imported/processed here, not guaranteed complete.
    The product UI must distinguish incomplete analysis separately.
    """
    if scope not in {"AI", "DIGITAL"}: raise ValueError("Invalid scope")
    where=' WHERE issuer=?' if issuer is not None else ''; args=(issuer,) if issuer is not None else ()
    docs=db.execute('SELECT COUNT(*) FROM document'+where,args).fetchone()[0]
    suffix=' AND i.issuer=?' if issuer is not None else ''
    args=(scope,)+args
    base=" FROM detail d JOIN initiative i ON d.initiative_id=i.id WHERE i.scope=?"+suffix
    return dict(imported_documents=docs,
                initiatives=db.execute('SELECT COUNT(*) FROM initiative i WHERE i.scope=? AND EXISTS(SELECT 1 FROM detail d WHERE d.initiative_id=i.id)'+suffix,args).fetchone()[0],
                details=db.execute('SELECT COUNT(*)'+base,args).fetchone()[0],
                followed_initiatives=db.execute('SELECT COUNT(DISTINCT d.initiative_id)'+base+' AND EXISTS(SELECT 1 FROM followup f WHERE f.earlier_id=d.id)',args).fetchone()[0],
                followed_details=db.execute('SELECT COUNT(*)'+base+' AND EXISTS(SELECT 1 FROM followup f WHERE f.earlier_id=d.id)',args).fetchone()[0])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]); p.add_argument('--check',action='store_true',required=True)
    a=p.parse_args()
    with closing(open_store()) as db:
        stats=import_snapshot(db,a.root)
        print(_json({k:v for k,v in stats.items() if k!='cache_manifest'}))
        print('Product decisions have not been applied; no production metrics published.')
        print('SQLite integrity:',db.execute('PRAGMA integrity_check').fetchone()[0])


if __name__=='__main__': main()
