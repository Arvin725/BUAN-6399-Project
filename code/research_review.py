"""Offline coding evidence recovery. Never dispatches a model or approves research.

The frozen extraction engine and its historical request/receipt bytes are not changed.
Recovery is a derived, separately stored candidate-review artifact.
"""
from __future__ import annotations
import argparse, copy, json, re
from pathlib import Path
from pydantic import ValidationError
from analysis_pipeline import load_source, frozen_contract, Ledger
from b2 import baseline_payload, validate_code, parse_reply, digest, bytes_digest, CODE_PROMPT
from extraction import ROOT, ResearchError, extraction_wire_input, MAX_OUTPUT_TOKENS
from models import R1ResearchSnapshot
from jobs import _r2_read, _r2_write


def restore_literal(value, ids, base):
    """Return exact source text; deduplicate physically identical overlapping anchors."""
    if not isinstance(value, str) or not value.strip():
        raise ResearchError('Nonempty literal baseline field required')
    if not isinstance(ids,list) or not ids or any(x not in base for x in ids):
        raise ResearchError('Missing or unknown baseline field reference')
    if any(value in base[x].quote for x in ids):
        return value, None
    pattern = r'\s+'.join(re.escape(p) for p in value.split())
    matches = {}
    for x in ids:
        a=base[x]
        for m in re.finditer('(?=('+pattern+'))',a.quote):
            lo,hi=m.span(1)
            matches[(a.file_sha256,a.block_id,a.start+lo,a.start+hi)] = (m.group(1),x)
    if len(matches)!=1:
        raise ResearchError('Not uniquely whitespace-equivalent in cited source positions')
    return next(iter(matches.values()))


def recover(root, analysis, destination):
    root=Path(root).resolve(); analysis=Path(analysis).resolve(); destination=Path(destination).resolve()
    if destination.is_relative_to(analysis) and destination!=analysis/'coding_review.json':
        raise ResearchError('Review must not overwrite frozen analysis artifacts')
    env=_r2_read(analysis/'plan.json'); plan=env['plan']
    if env['sha256']!=digest(plan) or plan['contract']!=frozen_contract():raise ResearchError('Frozen analysis plan mismatch')
    # Ledger validates all request/receipt checksums. Require complete original
    # receipts first: Ledger must not reconcile an uncertain debit in this reader.
    state=_r2_read(analysis/'state.json')
    for a in state['attempts']:
        if not a.get('receipt_sha256') or not (analysis/'receipts'/f'{a["attempt"]}.json').is_file():raise ResearchError('Unresolved original receipt; no recovery')
    ledger=Ledger(analysis,plan['model'],0,None)
    if ledger.blocked:raise ResearchError('Unresolved original ledger')
    summary=_r2_read(analysis/'summary.json');sp=analysis/'candidate_snapshot.json'
    if bytes_digest(sp)!=summary['candidate_snapshot_sha256']:raise ResearchError('Candidate snapshot checksum mismatch')
    snap=R1ResearchSnapshot.model_validate(_r2_read(sp)); old,entry,parsed,source,pub,groups=load_source(root,plan['source_job'])
    if old['plan_sha256']!=plan['source_plan_sha256'] or len(snap.sources)!=1 or snap.sources[0].file_sha256!=source.file_sha256:raise ResearchError('Source plan mismatch')
    anchors={a.anchor_id:a for a in snap.anchors};blocks={b.block_id:b for b in parsed.blocks};raw=(root/entry['registry']['path']).read_bytes()
    def verify(a):
        return a.block_id in blocks and a.verify(raw,blocks[a.block_id].text,a.block_id,blocks[a.block_id].locator)
    if not all(verify(a) for a in anchors.values()):raise ResearchError('Candidate anchor mismatch')
    facts={f.fact_id:f for f in snap.facts};origins={fid:r['group'] for r in _r2_read(analysis/'candidate_records.json') for fid in r['fact_ids']};records=[];supporting={}
    for a in ledger.attempts:
        if not a['key'].endswith(':code'):continue
        i=a['attempt'];fid=a['key'].split(':')[0];f=facts[fid];q=_r2_read(analysis/'requests'/f'{i}.json');r=_r2_read(analysis/'receipts'/f'{i}.json');payload,base=baseline_payload(f,anchors,parsed,groups[origins[fid]-1]);
        if q!={'model':plan['model'],'instructions':CODE_PROMPT,'input':extraction_wire_input(payload),'max_output_tokens':MAX_OUTPUT_TOKENS,'store':False} or not all(verify(v) for v in base.values()):raise ResearchError('Original coding request or evidence mismatch')
        result={'attempt':i,'fact_id':fid,'request_sha256':a['request_sha256'],'receipt_sha256':a['receipt_sha256'],'changes':[],'issues':[],'status':'UNRESOLVED'}
        try:
            if r['status']!='completed':raise ResearchError('Original coding response not completed')
            reply=copy.deepcopy(parse_reply(r['raw']))
            if set(reply)!={'commitments'} or len(reply['commitments'])!=1 or reply['commitments'][0]['fact_id']!=fid:raise ResearchError('Invalid coding envelope')
            item=reply['commitments'][0]
            for field in ('investment_type','stated_goal','delivery_timeframe'):
                v=item[field]
                if v is None:continue
                try:literal,aid=restore_literal(v,item['field_anchor_ids'].get(field,[]),base)
                except ResearchError as exc:result['issues'].append({'field':field,'reason':str(exc),'value':v});continue
                if aid is not None:item[field]=literal;result['changes'].append({'field':field,'original':v,'restored':literal,'anchor_id':aid})
            if not result['issues']:
                c,aa=validate_code(f,base,reply);result['status']='RECOVERED_PENDING_SEMANTIC_REVIEW' if result['changes'] else 'VALID_PENDING_SEMANTIC_REVIEW';result['commitment']=c.model_dump(mode='json');supporting.update({v.anchor_id:v for v in aa})
        except (ResearchError,ValidationError,ValueError,TypeError,KeyError,AttributeError,IndexError) as exc:result['issues'].append({'reason':str(exc)[:700]})
        records.append(result)
    report={'status':'CANDIDATE_REVIEW_ONLY','analysis_plan_sha256':env['sha256'],'source_snapshot_sha256':summary['candidate_snapshot_sha256'],'provider_attempts':sum(a['execution_kind']=='PROVIDER' for a in ledger.attempts),'injected_attempts':sum(a['execution_kind']=='INJECTED_TEST' for a in ledger.attempts),'verified_anchors':len(anchors),'records':records,'supporting_anchors':[a.model_dump(mode='json') for a in supporting.values()],'formal_approvals':0,'new_api_calls':0,'limitations':['No semantic approval, absence inference or change to original job. Physical source identity is not initiative identity.']}
    destination.parent.mkdir(parents=True,exist_ok=True);_r2_write(destination,report);return report


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--analysis',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();r=recover(ROOT,a.analysis,a.out);print(json.dumps({'records':len(r['records']),'recovered':sum(x['status']=='RECOVERED_PENDING_SEMANTIC_REVIEW' for x in r['records']),'formal_approvals':0,'new_api_calls':0}))
if __name__=='__main__':main()
