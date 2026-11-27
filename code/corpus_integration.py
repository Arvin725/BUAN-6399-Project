"""Read-only cross-document candidate integration for the R1 research corpus.

The frozen snapshot is never changed. Reviewer identity/alias decisions live in
version-bound data, not a product-name dictionary in the engine. Exact-name
matching proposes membership; semantic/temporal candidate links are not approved
outcomes. Explicit source-reviewed observations are a separate layer.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import re

from baseline import load_caches, sha
from identity import (bank_forms, product_key, evaluate_relation, assess_scope,
                      feature_overlap, prospective_not_observed, explicit_audiences)
from integrity import file_digest
from models import R1ResearchSnapshot

VERSION = 'corpus-integration-1'
REL = Path('docs/corpus_review_evidence')
SNAPSHOT = 'combined_candidate_review.json'
REVIEW = 'corpus_integration_review.json'
QUALIFICATION = 'source_qualification_return.json'
RESULT = 'corpus_integration_result.json'
SCOPES = {'AI', 'DIGITAL', 'UNCERTAIN'}
CONTEXT_KINDS = {'CONTEXT', 'AMBIGUOUS'}
OBSERVED_KINDS = {'DEPLOYMENT', 'CAPABILITY', 'ADOPTION', 'OPERATIONAL_VALUE',
                  'FINANCIAL_VALUE', 'ADVERSE_EVENT'}
PAIR_TYPES = {'FEATURE_PROGRESS', 'DEPLOYMENT_PROGRESS', 'OBSERVED_USAGE',
              'REPORTED_METRIC_SERIES', 'REPORTED_BENEFIT', 'PARTIAL_REPORTED_BENEFIT',
              'ADVERSE_PROGRESS'}
TYPE_MAP = {'OPERATIONAL_VALUE': 'OPERATIONAL_OUTCOME', 'FINANCIAL_VALUE': 'FINANCIAL_OUTCOME'}


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()


def _index(rows, key):
    result = {x[key]: x for x in rows}
    if len(result) != len(rows):
        raise ValueError(f'Duplicate {key}')
    return result


def _alias_spans(text, alias):
    return [(m.start(), m.end()) for m in re.finditer(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', text)]


def literal_candidates(issuer, text, alias_index):
    """Prefer an explicitly longer name only for the *same* mention span.

    A separate mention of parent or sibling is not swallowed by that choice.
    A product name inside the bank name itself (e.g. a surname) is not a hit.
    All matches are issuer-local, token-bounded, and candidates only.
    """
    text = product_key(text)
    bank_names = {product_key(a) for a in bank_forms(issuer.replace('_', ' ')) if product_key(a)}
    bank_spans = [span for a in bank_names for span in _alias_spans(text, a)]
    spans = []
    for alias, gid in alias_index.get(issuer, {}).items():
        for start, end in _alias_spans(text, alias):
            if any(a <= start and end <= b for a, b in bank_spans):
                continue
            spans.append((start, end, gid))
    return sorted({g for a, b, g in spans
                   if not any(c <= a and b <= d and (c, d) != (a, b) for c, d, _ in spans)})


def source_dates(sources, qualification, snapshot_sha):
    if qualification.get('snapshot_sha256') != snapshot_sha:
        raise ValueError('Stale source qualification')
    records = _index(qualification['records'], 'local_sha256')
    result = {}
    for h, src in sources.items():
        pub = src.get('publication')
        rec = records.get(h)
        if rec and (rec['issuer_id'] != src['issuer_id'] or rec['fiscal_year'] != src['fiscal_year']):
            raise ValueError('Source date issuer/year mismatch')
        if (rec and rec['status'] in ('EXACT_BYTES_MATCH', 'DISTINCT_PDF_QUOTE_CHECK_ONLY')
                and rec.get('sec_record', {}).get('filingDate')):
            day = rec['sec_record']['filingDate']
            result[h] = {'earliest': day, 'latest': day, 'basis': 'SEC_FILING_DATE_PROXY'}
        elif pub:
            result[h] = {'earliest': pub['earliest'], 'latest': pub['latest'],
                         'basis': 'SOURCE_DATELINE' if src['publication_basis'] == 'SOURCE_DATELINE' else 'OFFICIAL_RECORD'}
        else:
            result[h] = {'earliest': None, 'latest': None, 'basis': 'UNKNOWN'}
        for key in ('earliest', 'latest'):
            if result[h][key]:
                date.fromisoformat(result[h][key])
    return result


def _verify_ref(ref, issuer, sources, caches):
    h = ref['file_sha256']
    if h not in sources or sources[h]['issuer_id'] != issuer:
        raise ValueError('Cross-issuer or unknown review source')
    idx = caches[h]
    block = idx.blocks[idx.ids[ref['block_id']]]
    a, b = ref['start'], ref['end']
    if (not isinstance(a, int) or not isinstance(b, int) or not 0 <= a < b <= len(block['text'])
            or ref['locator'] != block['locator'] or sha(block['text']) != ref['block_sha256']
            or block['text'][a:b] != ref['quote'] or not ref['quote'].strip()):
        raise ValueError('Review source anchor mismatch')
    return ref


def _strictly_later(a, b, dates):
    # Disclosure order only. A filing date is NOT an event date.
    return (a != b and dates[a]['latest'] is not None and dates[b]['earliest'] is not None
            and dates[a]['latest'] < dates[b]['earliest'])


def _fact_source(f, anchors):
    hashes = {anchors[x]['file_sha256'] for x in f['anchor_ids']}
    if len(hashes) != 1:
        raise ValueError('One atomic detail must have one disclosure source')
    return next(iter(hashes))


def _fact_quote(f, anchors):
    return '\n'.join(anchors[x]['quote'] for x in f['anchor_ids'])


def _candidate_relation(early, later, g, anchors):
    """Conservative semantic screening; only explicit reviews can count evidence.

    No general feature-to-product inheritance. Numeric series are navigation
    leads; they are not comparable trends until period and population review.
    """
    if (early['kind'] in CONTEXT_KINDS or later['kind'] not in OBSERVED_KINDS
            or later['modality'] != 'OBSERVED'):
        return None
    a, b = _fact_quote(early, anchors), _fact_quote(later, anchors)
    if not product_key(a) or product_key(a) == product_key(b):
        return None
    if prospective_not_observed(b) and later['kind'] != 'ADVERSE_EVENT':
        return None
    product = g['label_en']
    lt = TYPE_MAP.get(later['kind'], later['kind'])
    if early['modality'] == 'PROSPECTIVE' and early['kind'] in {'COMMITMENT', 'CAPABILITY', 'DEPLOYMENT'}:
        rel = evaluate_relation('COMMITMENT', a, lt, b, product,
                                later_metric=later['metric_value'])
        scope = assess_scope(a, b, product, lt, later_metric=later['metric_value'])
        if rel and scope['strict_scope_eligible']:
            return rel.category
        return None
    if early['modality'] != 'OBSERVED':
        return None
    if early['kind'] == 'DEPLOYMENT':
        # Do not suggest feature-to-product usage inheritance. A product launch
        # may lead to a usage review only with consistent named audiences.
        scope=assess_scope(a,b,product,lt,later_metric=later['metric_value'])
        aa,bb=explicit_audiences(a),explicit_audiences(b)
        if (aa and not aa <= bb) or (scope['feature_specific'] and not scope['feature_overlap_established']):
            return None
        if later['kind']=='ADOPTION' and not re.search(r'\b(?:launched|introduced|rolled out|went live|commercial solution)\b',a,re.I):
            return None
        rel = evaluate_relation('DEPLOYMENT', a, lt, b, product,
                                later_metric=later['metric_value'])
        if rel:
            return rel.category
    if early['kind'] == later['kind'] and early['kind'] in {'ADOPTION', 'OPERATIONAL_VALUE', 'FINANCIAL_VALUE'}:
        if (early['metric_name'] and later['metric_name'] and early['metric_value'] and later['metric_value']
                and product_key(early['metric_name']) == product_key(later['metric_name'])
                and product_key(early['metric_value']) != product_key(later['metric_value'])
                and (not early['metric_unit'] or not later['metric_unit'] or product_key(early['metric_unit']) == product_key(later['metric_unit']))
                and (not early['metric_population'] or not later['metric_population'] or product_key(early['metric_population']) == product_key(later['metric_population']))):
            return 'METRIC_PERIOD_AND_POPULATION_REVIEW'
    if (early['kind'] == 'CAPABILITY' and later['kind'] in {'CAPABILITY', 'DEPLOYMENT'}
            and feature_overlap(a, b, product)):
        return 'FEATURE_OBSERVATION_REVIEW'
    return None


def build_inventory(snapshot, review, qualification, caches, snapshot_sha):
    """Cover every raw fact and candidate ID, preserving unresolved identities."""
    if (review.get('version') != 'corpus-integration-review-1'
            or review.get('snapshot_sha256') != snapshot_sha
            or review.get('review_status') != 'AI_ASSISTED_SOURCE_REVIEW_NOT_INDEPENDENT'):
        raise ValueError('Stale or unsupported integration review')
    sources = _index(snapshot['sources'], 'file_sha256')
    anchors = _index(snapshot['anchors'], 'anchor_id')
    facts = _index(snapshot['facts'], 'fact_id')
    initiatives = _index(snapshot['initiatives'], 'initiative_id')
    groups = _index(review['groups'], 'group_id')
    alias_index = defaultdict(dict)
    id_map = {}
    for gid, g in groups.items():
        if (g['scope'] not in SCOPES or not g['label_en'].strip() or not g['label_zh'].strip()
                or not g['reason'].strip() or not g['support'] or g['issuer_id'] not in {s['issuer_id'] for s in sources.values()}):
            raise ValueError('Invalid reviewed identity')
        issuer = g['issuer_id']
        for ref in g['support']:
            _verify_ref(ref, issuer, sources, caches)
        for alias in g['aliases']:
            key = product_key(alias)
            if (len(key) < 3 or key in alias_index[issuer]
                    or not any(_alias_spans(product_key(ref['quote']), key) for ref in g['support'])):
                raise ValueError('Conflicting or unsupported literal alias')
            alias_index[issuer][key] = gid
        for iid in g['candidate_ids']:
            if iid in id_map or iid not in initiatives or initiatives[iid]['issuer_id'] != issuer:
                raise ValueError('Conflicting or cross-issuer candidate ID')
            id_map[iid] = gid
    overrides = _index(review['manual_memberships'], 'fact_id')
    for fid, decision in overrides.items():
        if (fid not in facts or decision['group_id'] not in groups
                or facts[fid]['issuer_id'] != groups[decision['group_id']]['issuer_id']
                or not decision['reason'].strip()):
            raise ValueError('Invalid explicit detail membership')
        # Never silently override an original mapping to a *different* reviewed
        # identity. Such conflicts need explicit resolution rather than a join.
        original = id_map.get(facts[fid]['initiative_id'])
        if original and original != decision['group_id']:
            if decision.get('resolves_original_group') != original:
                raise ValueError('Unresolved explicit identity conflict')
    dates = source_dates(sources, qualification, snapshot_sha)
    rows = []
    by_group = defaultdict(list)
    for fid, f in facts.items():
        issuer = f['issuer_id']; h = _fact_source(f, anchors)
        q = _fact_quote(f, anchors)
        explicit = literal_candidates(issuer, q, alias_index)
        # Include only the containing block(s), never other pages or another issuer.
        context = '\n'.join(caches[h].blocks[caches[h].ids[anchors[x]['block_id']]]['text'] for x in f['anchor_ids'])
        contextual = literal_candidates(issuer, context, alias_index)
        original = id_map.get(f['initiative_id'])
        chosen = None
        if fid in overrides:
            chosen = overrides[fid]['group_id']; status = 'REVIEWED_MEMBERSHIP'; reason = overrides[fid]['reason']
        elif len(explicit) > 1 or (original and explicit and original not in explicit):
            status = 'IDENTITY_CONFLICT'; reason = 'Multiple named subjects or original identity conflict; review exact scope.'
        elif original and not groups[original]['aliases']:
            chosen = original; status = 'REVIEWED_ORIGIN'; reason = 'Specific use-case origin in source-backed review registry.'
        elif len(explicit) == 1:
            chosen = explicit[0]; status = 'EXPLICIT_NAME_CANDIDATE'; reason = 'One non-overlapping issuer-local product name in original passage.'
        elif original and contextual == [original]:
            chosen = original; status = 'CONTEXT_NAME_CANDIDATE'; reason = 'Original label and sole named subject in exact containing source block.'
        elif original and not contextual:
            status = 'IDENTITY_UNRESOLVED'; reason = 'Original label not explicitly located in containing block.'
        elif contextual:
            status = 'CONTEXT_REVIEW'; reason = 'Containing block suggests subject(s); detail attribution not established.'
        elif f['kind'] in CONTEXT_KINDS:
            status = 'BACKGROUND_OR_AMBIGUOUS'; reason = 'No specific initiative established; retain original information.'
        else:
            status = 'IDENTITY_UNRESOLVED'; reason = 'No reviewed literal or explicit identity; do not force assignment.'
        # Context/background may be retained with a group, but not treated as a
        # specific initiative detail or an outcome candidate.
        detail = bool(chosen and f['kind'] not in CONTEXT_KINDS)
        row = {'fact_id': fid, 'issuer_id': issuer, 'original_initiative_id': f['initiative_id'],
               'group_id': chosen, 'assignment_status': status, 'reason': reason,
               'explicit_group_candidates': explicit, 'context_group_candidates': contextual,
               'kind': f['kind'], 'modality': f['modality'], 'detail_candidate': detail,
               'file_sha256': h, 'anchor_ids': f['anchor_ids'], 'source_date': dates[h]}
        rows.append(row)
        if detail:
            by_group[chosen].append(fid)
    rows_by_id = _index(rows, 'fact_id')
    name_buckets = defaultdict(list)
    id_rows = []
    for iid, initiative in initiatives.items():
        key = product_key(initiative['label'])
        name_buckets[(initiative['issuer_id'], key)].append(iid)
        linked = [r for r in rows if r['original_initiative_id'] == iid]
        id_rows.append({'initiative_id': iid, 'issuer_id': initiative['issuer_id'],
                        'original_label': initiative['label'], 'normalized_label': key,
                        'reviewed_group_id': id_map.get(iid),
                        'fact_ids': [r['fact_id'] for r in linked],
                        'resolved_fact_group_ids': sorted({r['group_id'] for r in linked if r['group_id']}),
                        'status': 'REVIEWED_IDENTITY_CANDIDATE' if iid in id_map else 'UNRESOLVED_IDENTITY'})
    proposals = []
    screening = Counter()
    for gid, members in sorted(by_group.items()):
        g = groups[gid]
        for e in members:
            for l in members:
                if e == l: continue
                eh, lh = rows_by_id[e]['file_sha256'], rows_by_id[l]['file_sha256']
                if not _strictly_later(eh, lh, dates): continue
                screening['later_same_group_pairs'] += 1
                relation = _candidate_relation(facts[e], facts[l], g, anchors)
                if relation:
                    proposals.append({'group_id': gid, 'earlier_fact_id': e, 'later_fact_id': l,
                                      'relation': relation, 'status': 'PENDING_REVIEW'})
                else:
                    screening['scope_or_type_not_established'] += 1
    # Source-reviewed pairs are explicit analyst decisions, not a by-product of
    # search ranking. Full source/date/order/issuer and membership checks replay.
    reviewed_pairs = []
    seen = set()
    for pair in review['reviewed_pairs']:
        gid, fid = pair['group_id'], pair['earlier_fact_id']
        if (gid not in groups or fid not in facts or rows_by_id[fid]['group_id'] != gid
                or not rows_by_id[fid]['detail_candidate'] or pair['relationship'] not in PAIR_TYPES
                or not pair['reason'].strip() or not pair['later_event_basis'].strip()
                or pair.get('formal_pair') is not False):
            raise ValueError('Invalid reviewed pair')
        if facts[fid]['modality'] not in {'OBSERVED', 'PROSPECTIVE'}:
            raise ValueError('Unclear/conditional origin not admitted to reviewed tracking')
        issuer = groups[gid]['issuer_id']; earlier_h = rows_by_id[fid]['file_sha256']
        ref = _verify_ref(pair['later_anchor'], issuer, sources, caches)
        lh = ref['file_sha256']; lf = pair.get('later_fact_id')
        if not _strictly_later(earlier_h, lh, dates):
            raise ValueError('Reviewed pair lacks later distinct disclosure')
        if lf is not None:
            if (lf not in facts or rows_by_id[lf]['group_id'] != gid or rows_by_id[lf]['file_sha256'] != lh
                    or facts[lf]['modality'] != 'OBSERVED' or facts[lf]['kind'] not in OBSERVED_KINDS
                    or not any(anchors[x]['block_id'] == ref['block_id'] and anchors[x]['start'] <= ref['start'] < ref['end'] <= anchors[x]['end'] for x in facts[lf]['anchor_ids'])):
                raise ValueError('Reviewed observation is not the linked observed detail')
        if (product_key(_fact_quote(facts[fid], anchors)) == product_key(ref['quote'])
                or (prospective_not_observed(ref['quote']) and pair['relationship'] != 'ADVERSE_PROGRESS')):
            raise ValueError('Repeated or prospective disclosure is not actual follow-up')
        k = (fid, lh, ref['block_id'], ref['start'], ref['end'])
        if k in seen:
            raise ValueError('Duplicate reviewed observation')
        seen.add(k)
        reviewed_pairs.append({**pair, 'earlier_source_date': dates[earlier_h], 'later_source_date': dates[lh],
                               'status': 'SOURCE_REVIEWED_EXPLORATORY'})
    reviewed_origin_ids = {p['earlier_fact_id'] for p in reviewed_pairs}
    reviewed_group_ids = {p['group_id'] for p in reviewed_pairs}
    group_rows = []
    for gid, g in sorted(groups.items()):
        members = [r['fact_id'] for r in rows if r['group_id'] == gid]
        group_rows.append({'group_id': gid, 'issuer_id': g['issuer_id'], 'label_en': g['label_en'],
                           'label_zh': g['label_zh'], 'scope': g['scope'], 'status': 'CANDIDATE_IDENTITY',
                           'fact_ids': members, 'detail_ids': sorted(by_group.get(gid, [])),
                           'original_candidate_ids': sorted({rows_by_id[x]['original_initiative_id'] for x in members if rows_by_id[x]['original_initiative_id']}),
                           'source_count': len({rows_by_id[x]['file_sha256'] for x in by_group.get(gid, [])}),
                           'reviewed_followed_detail_ids': sorted(reviewed_origin_ids.intersection(members))})
    def stats(issuer=None):
        rr = [r for r in rows if not issuer or r['issuer_id'] == issuer]
        gg = [g for g in group_rows if g['detail_ids'] and (not issuer or g['issuer_id'] == issuer)]
        pp = [p for p in reviewed_pairs if not issuer or groups[p['group_id']]['issuer_id'] == issuer]
        ai = {g['group_id'] for g in gg if g['scope'] == 'AI'}
        return {'facts_screened': len(rr), 'originally_linked_facts': sum(bool(r['original_initiative_id']) for r in rr),
                'candidate_grouped_facts': sum(bool(r['group_id']) for r in rr),
                'candidate_grouped_details': sum(r['detail_candidate'] for r in rr),
                'newly_grouped_facts': sum(bool(r['group_id']) and not r['original_initiative_id'] for r in rr),
                'unassigned_facts': sum(not r['group_id'] for r in rr),
                'groups_with_details': len(gg), 'ai_candidate_groups': len(ai),
                'cross_document_groups': sum(g['source_count'] > 1 for g in gg),
                'reviewed_followed_groups': len({p['group_id'] for p in pp}),
                'reviewed_followed_ai_groups': len({p['group_id'] for p in pp if p['group_id'] in ai}),
                'reviewed_followed_details': len({p['earlier_fact_id'] for p in pp}),
                'reviewed_evidence_pairs': len(pp),
                'assignment_statuses': dict(sorted(Counter(r['assignment_status'] for r in rr).items()))}
    return {'version': VERSION, 'status': 'CANDIDATE_INTEGRATION_NOT_FORMAL',
            'snapshot_sha256': snapshot_sha, 'sources': len(sources), 'anchors_replayed': len(anchors),
            'original_candidate_ids_screened': len(initiatives), 'normalized_name_buckets': len(name_buckets),
            'original_id_rows': id_rows, 'fact_rows': rows, 'groups': group_rows,
            'candidate_links': proposals, 'reviewed_pairs': reviewed_pairs,
            'pair_screening': dict(sorted(screening.items())),
            'summary': stats(), 'by_issuer': {i: stats(i) for i in sorted({s['issuer_id'] for s in sources.values()})},
            'formal_pairs_added': 0, 'formal_samples_added': 0,
            'limitations': ['Literal matching is a candidate attribution, not independent entity resolution.',
                            'The review catalog is explicit, source-bound and incomplete. Unassigned facts remain available for review.',
                            'Publication/filing order is not event chronology; each reviewed pair records its separate observed-event basis.',
                            'Only source-reviewed actual observations count as followed details in this preview; no automatic approval or effect estimation.']}


def _check_originals(root, sources):
    needed = set(sources); found = {}
    for p in sorted((root/'data').rglob('*')):
        if not p.is_file() or p.is_symlink() or p.suffix.lower() not in {'.pdf', '.html', '.htm', '.mhtml', '.mht', '.txt'}:
            continue
        if p.relative_to(root/'data').parts[0] in {'annotations', 'uploads'}:
            continue
        h = file_digest(p)
        if h in needed:
            found.setdefault(h, p.relative_to(root).as_posix())
    if set(found) != needed:
        raise ValueError('Missing original source bytes for candidate corpus')
    return found


def rebuild(root):
    root = Path(root); p = root/REL
    raw = (p/SNAPSHOT).read_bytes(); snapshot_sha = sha(raw)
    snap = R1ResearchSnapshot.model_validate_json(raw).model_dump(mode='json')
    review_raw = (p/REVIEW).read_bytes(); qual_raw = (p/QUALIFICATION).read_bytes()
    sources = _index(snap['sources'], 'file_sha256'); anchors = _index(snap['anchors'], 'anchor_id')
    originals = _check_originals(root, sources)
    caches, cache_manifest = load_caches(root/'output', sources, anchors)
    result = build_inventory(snap, json.loads(review_raw), json.loads(qual_raw), caches, snapshot_sha)
    result.update(review_sha256=sha(review_raw), qualification_sha256=sha(qual_raw),
                  original_sources=originals, cache_manifest=cache_manifest)
    return {'payload_sha256': sha(canonical(result)), 'result': result}


def load_result(root, snapshot=None):
    """Lightweight, fail-closed viewer load. Full original replay via CLI --check."""
    p = Path(root)/REL
    if not (p/RESULT).is_file():
        return None
    envelope = json.loads((p/RESULT).read_bytes()); result = envelope['result']
    if (result['version'] != VERSION or result['status'] != 'CANDIDATE_INTEGRATION_NOT_FORMAL'
            or envelope['payload_sha256'] != sha(canonical(result))
            or result['snapshot_sha256'] != sha((p/SNAPSHOT).read_bytes())
            or result['review_sha256'] != sha((p/REVIEW).read_bytes())
            or result['qualification_sha256'] != sha((p/QUALIFICATION).read_bytes())
            or result['formal_pairs_added'] != 0 or result['formal_samples_added'] != 0):
        raise ValueError('Stale or damaged integration preview; regenerate and review')
    if snapshot is not None:
        if ({r['fact_id'] for r in result['fact_rows']} != {f.fact_id for f in snapshot.facts}
                or len(result['fact_rows']) != len(snapshot.facts)
                or {r['initiative_id'] for r in result['original_id_rows']} != {i.initiative_id for i in snapshot.initiatives}):
            raise ValueError('Incomplete integration inventory')
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='Rebuild read-only and compare to saved preview')
    mode.add_argument('--output', type=Path, help='Write preview to a new path (no overwrite)')
    args = p.parse_args(argv); output = rebuild(args.root)
    if args.check:
        if output != json.loads((args.root/REL/RESULT).read_bytes()):
            raise ValueError('Saved integration preview does not reproduce')
    else:
        with args.output.open('x', encoding='utf-8') as f:
            json.dump(output, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(output['result']['summary'], ensure_ascii=False, indent=2))
    print('No API calls; no formal research changes.')


if __name__ == '__main__':
    main()
