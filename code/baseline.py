"""Offline baseline-context preparation. Ranking is navigation, never admission or approval.
Read-only candidate snapshot and exact historical source caches; no provider or DB access.
"""
from __future__ import annotations
import argparse, csv, gzip, hashlib, json, math, re, unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from models import R1ResearchSnapshot, R1Anchor

VERSION = 'baseline-context-1'
STOP = frozenset('a an and are as at be been being by can could for from had has have he her here how i in is it its may more of on one or our out over s she so than that the their them there these they this those through to up use used was we were what when where which who will with would you your'.split())

def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode('utf-8')).hexdigest()

def terms(text):
    return [t for t in re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', text).casefold()) if t not in STOP and len(t)>1]

def chronology(origin, candidate):
    """Date leads are deliberately not arguments; publication intervals alone classify chronology."""
    if origin['issuer_id'] != candidate['issuer_id']:
        return 'OTHER_ISSUER'
    if origin['file_sha256'] == candidate['file_sha256']:
        return 'ORIGINAL_DISCLOSURE_CONTEXT'
    a,b=origin.get('publication'),candidate.get('publication')
    if not a or not b:
        return 'UNKNOWN_DATE_QUARANTINE'
    if b['earliest']>a['latest']:
        return 'LATER_DISCLOSURE_EXCLUDED_FROM_BASELINE'
    if b['latest']>=a['earliest']:
        return 'OVERLAP_OR_SAME_DAY_QUARANTINE'
    if any(s['provenance']!='VERIFIED' or s['coverage']!='COMPLETE' for s in (origin,candidate)):
        return 'EARLIER_DATE_PROVENANCE_PENDING'
    return 'EARLIER_SOURCE_ELIGIBLE_FOR_SCOPE_REVIEW'

class SourceIndex:
    def __init__(self, blocks):
        self.blocks=blocks
        self.ids={b['block_id']:i for i,b in enumerate(blocks)}
        if len(self.ids)!=len(blocks): raise ValueError('Duplicate source block IDs')
        self.postings=defaultdict(list);self.length=[]
        for i,b in enumerate(blocks):
            counts=Counter(terms(b['text']));self.length.append(sum(counts.values()))
            for t,n in counts.items(): self.postings[t].append((i,n))
        self.avg=max(1,sum(self.length)/max(1,len(blocks)))
    def rank(self, query):
        """All block IDs returned, including zero scores; ties deterministic."""
        scores=[0.0]*len(self.blocks); n=len(scores)
        for t in sorted(set(terms(query))):
            hits=self.postings.get(t,()); df=len(hits)
            if not df: continue
            idf=math.log(1+(n-df+.5)/(df+.5))
            for i,count in hits:
                scores[i]+=idf*count*2.2/(count+1.2*(.25+.75*self.length[i]/self.avg))
        return sorted(range(n),key=lambda i:(-scores[i],self.blocks[i]['block_id'])),scores


def load_caches(root, sources, anchors):
    """Refuse missing/ambiguous versions. Existing anchor hashes bind the exact text."""
    found=defaultdict(dict)
    for p in sorted(Path(root).rglob('*.json.gz')):
        if p.parent.name!='sources' or p.name[:-8] not in sources: continue
        raw=gzip.decompress(p.read_bytes()); h=p.name[:-8]
        x=json.loads(raw)
        if x['file_sha256']!=h: raise ValueError('Source cache hash/name mismatch: '+str(p))
        found[h][sha(raw)]=x
    selected={}; manifest=[]
    for h in sorted(sources):
        if len(found[h])!=1: raise ValueError(f'Expected one exact cache version for {h}, got {len(found[h])}')
        digest,x=next(iter(found[h].items())); selected[h]=SourceIndex(x['blocks'])
        manifest.append({'file_sha256':h,'cache_payload_sha256':digest,'parser_version':x['parser_version'],'blocks':len(x['blocks']),'visual_review_pages':len(x.get('visual_review_pages',[]))})
    for a in anchors.values():
        idx=selected[a['file_sha256']]; b=idx.blocks[idx.ids[a['block_id']]]
        if sha(b['text'])!=a['block_sha256'] or b['locator']!=a['locator'] or b['text'][a['start']:a['end']]!=a['quote']:
            raise ValueError('Anchor mismatch: '+a['anchor_id'])
    return selected,manifest


def build(snapshot_path,cache_root,review_path,date_leads_path,*,per_source=5):
    if per_source<1: raise ValueError('Positive shortlist size required')
    raw=Path(snapshot_path).read_bytes(); snap=R1ResearchSnapshot.model_validate_json(raw).model_dump(mode='json')
    sources={s['file_sha256']:s for s in snap['sources']}; anchors={a['anchor_id']:a for a in snap['anchors']}; facts={f['fact_id']:f for f in snap['facts']}; initiatives={i['initiative_id']:i for i in snap['initiatives']}
    review_raw=Path(review_path).read_bytes(); reviews={r['fact_id']:r for r in json.loads(review_raw)}
    commit_facts={f['fact_id'] for f in facts.values() if f['kind']=='COMMITMENT'}
    if set(reviews)!=commit_facts: raise ValueError('Review register does not cover exactly the commitment facts')
    date_raw=Path(date_leads_path).read_bytes(); leads={r['sha256']:r for r in csv.DictReader(date_raw.decode('utf-8-sig').splitlines())}
    if not set(leads)<=sources.keys(): raise ValueError('Unknown source date lead')
    idx,manifest=load_caches(cache_root,sources,anchors)
    codes={f:c for c in snap['commitments'] for f in c['origin_fact_ids']}
    block_refs={}; packets=[]; lanes=Counter(); total_search=0
    def block_ref(h,i):
        b=idx[h].blocks[i]; key=h+':'+b['block_id'];block_refs[key]={'file_sha256':h,'block_id':b['block_id'],'block_sha256':sha(b['text']),'locator':b['locator'],'page':b.get('page'),'text':b['text']};return key
    for fid,r in sorted(reviews.items(),key=lambda x:x[1]['review_no']):
        f=facts[fid]; aa=[anchors[a] for a in f['anchor_ids']]; hashes={a['file_sha256'] for a in aa}
        if len(hashes)!=1: raise ValueError('Cannot freeze multi-source original: '+fid)
        h=next(iter(hashes)); origin=sources[h]; label=initiatives.get(f['initiative_id'],{}).get('label',''); query=label+'\n'+'\n'.join(a['quote'] for a in aa)
        original_positions={idx[h].ids[a['block_id']] for a in aa}; nearby=set()
        for i in original_positions:
            for j in range(max(0,i-2),min(len(idx[h].blocks),i+3)):
                if idx[h].blocks[j].get('page')==idx[h].blocks[i].get('page'): nearby.add(j)
        groups=[]
        for k,s in sorted(sources.items()):
            lane=chronology(origin,s)
            if lane=='OTHER_ISSUER':continue
            ranked,scores=idx[k].rank(query); total_search+=len(ranked); lanes[lane]+=1
            excluded=nearby if k==h else set()
            positive=[i for i in ranked if scores[i]>0 and i not in excluded]
            ranks={i:n for n,i in enumerate(ranked,1)}
            suggested=[{'block_ref':block_ref(k,i),'score':round(scores[i],8),'rank':ranks[i]} for i in positive[:per_source]]
            groups.append({'file_sha256':k,'lane':lane,'blocks_searched':len(ranked),'positive_score_blocks_not_in_local_context':len(positive),'shortlist':suggested,'all_blocks_remain_searchable':True,'automatic_coding_admission':False})
        packets.append({'review_no':r['review_no'],'fact_id':fid,'issuer_id':f['issuer_id'],'origin_file_sha256':h,'origin_anchor_ids':f['anchor_ids'],'origin_anchors':aa,'initiative_label':label,'triage':r['ai_review_status'],'triage_reason':r['ai_review_reason'],'query':query,'original_blocks':[block_ref(h,i) for i in sorted(original_positions)],'nearby_same_page_blocks':[block_ref(h,i) for i in sorted(nearby-original_positions)],'existing_commitment_id':codes.get(fid,{}).get('commitment_id'),'existing_coding':codes.get(fid,{}).get('coding'),'source_groups':groups,'review_status':'PENDING','approved_baseline_anchor_ids':[]})
    # Separate review navigation and coding inputs. No cross-source text is passed to coding automatically.
    report={'version':VERSION,'snapshot_sha256':sha(raw),'triage_sha256':sha(review_raw),'date_leads_sha256':sha(date_raw),'source_manifest':manifest,'source_metadata':sources,'date_leads_review_only':leads,'blocks':block_refs,'packets':packets,'summary':{'sources':len(sources),'indexed_blocks':sum(x['blocks'] for x in manifest),'validated_existing_anchors':len(anchors),'commitment_packets':len(packets),'source_query_groups':sum(lanes.values()),'block_query_comparisons':total_search,'chronology_groups':dict(sorted(lanes.items())),'unique_context_blocks':len(block_refs),'formal_approvals':0,'api_calls':0},'limitations':['Lexical ranking is review navigation, not identity, eligibility or recall validation. Shortlists do not exclude other blocks.','Unverified dates and later sources must not feed baseline coding. Original and nearby text still require scope/temporal semantic review.','Source date leads are not publication intervals. Visual coverage and source provenance remain unchanged.']}
    return report


def coding_context(report, fact_id, selections):
    """Assemble an explicit review-selected *candidate* context, not an approval.

    Selections are exact source spans with semantic scope rationales. No ranked
    or unknown-date cross-source block is automatically added. Same-source
    additions still need interpretation as ex-ante evidence, not realized value.
    """
    p=next(p for p in report['packets'] if p['fact_id']==fact_id)
    sources=report['source_metadata']; origin=sources[p['origin_file_sha256']]
    approved=[]; base={a['anchor_id']:a for a in p['origin_anchors']}
    for row in selections:
        if set(row)!={'block_ref','start','end','quote','rationale'} or not isinstance(row['rationale'],str) or not row['rationale'].strip():
            raise ValueError('Explicit span and applicability rationale required')
        b=report['blocks'][row['block_ref']]; lane=chronology(origin,sources[b['file_sha256']])
        if lane not in ('ORIGINAL_DISCLOSURE_CONTEXT','EARLIER_SOURCE_ELIGIBLE_FOR_SCOPE_REVIEW'):
            raise ValueError('Cross-source evidence not temporally eligible: '+lane)
        start,end=row['start'],row['end']; text=b['text']
        if type(start) is not int or type(end) is not int or not 0<=start<end<=len(text) or sha(text)!=b['block_sha256'] or text[start:end]!=row['quote']:
            raise ValueError('Exact source span mismatch')
        ident='baseline_'+sha(json.dumps([b['file_sha256'],b['block_id'],b['block_sha256'],start,end],separators=(',',':')))[:24]
        a=R1Anchor(anchor_id=ident,file_sha256=b['file_sha256'],block_id=b['block_id'],locator=b['locator'],block_sha256=b['block_sha256'],start=start,end=end,quote=row['quote']).model_dump(mode='json')
        base[ident]=a; approved.append({'anchor_id':ident,'scope_rationale':row['rationale']})
    return {'fact_id':fact_id,'review_status':'CANDIDATE_ONLY','source_review_pending':not(origin['provenance']=='VERIFIED' and origin['coverage']=='COMPLETE' and origin.get('publication')),'anchors':list(base.values()),'scope_suggestions':approved,'instructions':'Code only the original prospective commitment. Do not infer monitoring from a historical KPI, governance from generic policy, or rollout from an unrelated product. Preserve UNASSESSABLE for incomplete or ambiguous evidence. No automatic approval.'}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--snapshot',type=Path,required=True);p.add_argument('--cache-root',type=Path,required=True);p.add_argument('--triage',type=Path,required=True);p.add_argument('--date-leads',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--per-source',type=int,default=5);a=p.parse_args()
    report=build(a.snapshot,a.cache_root,a.triage,a.date_leads,per_source=a.per_source);a.out.parent.mkdir(parents=True,exist_ok=True)
    tmp=a.out.with_suffix(a.out.suffix+'.tmp');tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(a.out);print(json.dumps(report['summary'],indent=2))

if __name__=='__main__':main()
