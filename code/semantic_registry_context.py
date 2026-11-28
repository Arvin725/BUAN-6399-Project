"""Reversible full-registry encoding. No identity filtering or quote truncation."""
from copy import deepcopy
import hashlib
import re
from semantic_resolution import digest,canonical

ENCODING='registry-support-dictionary-1'
GUIDE=' Registry source_support arrays contain keys in source_support_records. In each record, near_claim_context and reporting_sources, when present, are keys in context_values. Resolve those keys to read the complete exact original evidence. All accepted identities, features, details and support records are present; no identity shortlist or truncated excerpts. Compare the full registry before deciding.'

CATALOG='registry-evidence-catalog-1'
CATALOG_POLICY='integration5-catalog'
CATALOG_GUIDE=' Compare all catalog identities, features and details, including alternate names, scope and distinct measures. source_anchor_ids lists immutable historical anchors. retrieved_support contains complete historical records keyed by catalog ID for explicit comparison. Other catalog entries still exist. A missing retrieval never justifies a new identity, a reuse or a duplicate. Use DEFER when exact support needed for a decision is missing or its alternatives remain uncertain. Historical anchors are comparison evidence only and cannot substitute for original member anchors.'
_FIELDS=('initiatives','features','details')


def _terms(value):
    return set(re.findall(r'[^\W\d_]{3,}',value.casefold()))


def catalog(registry, probes=(), *, selected=()):
    """Retain the whole catalog. Rank documents to open, never decide identity."""
    if set(registry)!=set(_FIELDS):raise ValueError('Unexpected full registry shape')
    rows={row['id']:row for field in _FIELDS for row in registry[field]}
    if len(rows)!=sum(map(len,registry.values())):raise ValueError('Ambiguous catalog identity')
    terms={identifier:_terms(' '.join(str(row.get(field) or '') for field in ('name','statement','metric','population'))) for identifier,row in rows.items()}
    required=set(selected)
    if not required<=rows.keys():raise ValueError('Unknown catalog support selection')
    choices=set(required)
    for probe in probes:
        query=_terms(probe)
        def rank(identifier):
            match=query & terms[identifier]
            return (-len(match)**2 / max(len(terms[identifier]),1),identifier)
        for field,limit in zip(_FIELDS,(2,2,3),strict=True):
            matches=[row['id'] for row in registry[field] if query & terms[row['id']]]
            choices.update(sorted(matches,key=rank)[:limit])
    # The selected feature/detail is tied to its actual registered parents.
    for identifier in tuple(choices):
        choices.update(rows[identifier][key] for key in ('initiative_id','feature_id') if rows[identifier].get(key))
    if not choices<=rows.keys():raise ValueError('Missing catalog parent')
    result={field:[dict({k:v for k,v in row.items() if k!='source_support'},source_anchor_ids=[a['id'] for a in row['source_support']]) for row in registry[field]] for field in _FIELDS}
    result.update(encoding=CATALOG,registry_digest=digest(registry),retrieved_support={identifier:rows[identifier]['source_support'] for identifier in sorted(choices) if rows[identifier]['source_support']})
    return result


def selected_ids(proposal):
    ids={row['closest_registry_id'] for row in proposal.get('initiatives',[]) if row['closest_registry_id']}
    ids.update(row['existing_detail_id'] for row in proposal['existing_groups'])
    for row in proposal['new_groups']:
        if not row['initiative_id'].startswith('local:'):ids.add(row['initiative_id'])
        feature=row['feature'] or {}
        identifier=feature.get('existing_id')
        if identifier and not identifier.startswith('local:'):ids.add(identifier)
    return ids


def quality_catalog(db, registry, frozen, proposal):
    if digest(registry)!=frozen['registry_digest']:raise ValueError('Stale historical support catalog')
    selected=selected_ids(proposal)
    if not selected<=frozen['retrieved_support'].keys():raise ValueError('Missing exact historical support; defer group')
    result=catalog(registry,selected=selected | frozen['retrieved_support'].keys())
    verify_original_support(db,result)
    return result


def historical_support(registry):
    encoding=registry.get('encoding')
    if encoding==CATALOG:
        indexed={row['id']:row['source_anchor_ids'] for field in _FIELDS for row in registry[field]}
        for identifier,anchors in registry['retrieved_support'].items():
            if indexed.get(identifier)!=[a['id'] for a in anchors]:raise ValueError('Historical catalog anchor IDs differ')
            yield from anchors
        return
    if encoding is not None:registry=decode(registry)
    for field in _FIELDS:
        for row in registry[field]:yield from row['source_support']


def verify_original_support(db,registry):
    documents=set(); blocks={}
    for anchor in historical_support(registry):
        documents.add(anchor['document_id'])
        binding=(anchor['document_id'],anchor['block_id'],anchor['block_sha'])
        if binding not in blocks:
            block=db.execute('SELECT text FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',binding).fetchone()
            if not block or hashlib.sha256(block[0].encode()).hexdigest()!=anchor['block_sha']:
                raise ValueError('Historical registry source differs')
            blocks[binding]=block[0]
        text=blocks[binding]
        if not 0<=anchor['start']<anchor['end']<=len(text) or text[anchor['start']:anchor['end']]!=anchor['quote']:
            raise ValueError('Historical registry source differs')
    return documents


def check_wire_capacity(wire):
    from semantic_reviewed_pair import MAX_WIRE
    from semantic_resolution import RequestCapacityError
    if len(canonical(wire).encode('utf-8'))>MAX_WIRE:
        raise RequestCapacityError('Request too large; exact historical-support wire exceeds its byte limit')

def encode(registry):
    if set(registry)!={'initiatives','features','details'}:raise ValueError('Unexpected full registry shape')
    result=deepcopy(registry);records={};values={}
    def intern(table,prefix,value):
        k=prefix+digest(value)[:32]
        if k in table and table[k]!=value:raise ValueError('Registry dictionary collision')
        table[k]=value;return k
    for field in ('initiatives','features','details'):
        for row in result[field]:
            support=[]
            for rec in row['source_support']:
                for k in ('near_claim_context','reporting_sources'):
                    if k in rec:rec[k]=intern(values,'C',rec[k])
                support.append(intern(records,'S',rec))
            row['source_support']=support
    result.update(encoding=ENCODING,source_support_records=records,context_values=values)
    if decode(result)!=registry:raise ValueError('Full registry roundtrip differs')
    return result

def decode(registry):
    if registry.get('encoding')!=ENCODING:raise ValueError('Unknown registry dictionary encoding')
    out={k:deepcopy(registry[k]) for k in ('initiatives','features','details')};records=registry['source_support_records'];values=registry['context_values']
    used=set();used_values=set()
    for field in out:
        for row in out[field]:
            support=[]
            for k in row['source_support']:
                rec=deepcopy(records[k]);used.add(k)
                if k!='S'+digest(records[k])[:32]:raise ValueError('Registry support digest differs')
                for f in ('near_claim_context','reporting_sources'):
                    if f in rec:
                        cid=rec[f];value=deepcopy(values[cid]);used_values.add(cid)
                        if cid!='C'+digest(value)[:32]:raise ValueError('Registry context digest differs')
                        rec[f]=value
                support.append(rec)
            row['source_support']=support
    if used!=set(records) or used_values!=set(values):raise ValueError('Unexpected registry dictionary member')
    return out
