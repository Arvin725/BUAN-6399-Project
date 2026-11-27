import json,sys,copy
from pathlib import Path
sys.path.insert(0,'code')
from study_review import build,read
p=Path('docs/corpus_review_evidence'); plan=read(p/'study_review_plan.json'); ctx=read(p/'baseline_context.json'); packets={x['review_no']:x for x in ctx['packets']}; original=copy.deepcopy(plan)
# Fresh explicit review decisions, not an assertion that lost bytes are recovered.
rows={20:('Scale Global Markets automation',1),21:('Expand algorithmic execution',2),25:('CashPro Search investigation functionality',2),29:('Strengthen regulatory reporting and data remediation',2),53:('Continue AI and automation productivity programme into 2026',1),58:('Strengthen fraud prevention technology',1),65:('Refresh auto-lending decisioning platform',2),64:('Bring digital onboarding into branches',2),68:('Launch Vantage for commercial clients',2),75:('Support Paze rollout and expansion',2),66:('Digitize business lending origination and servicing',2)}
for n,(scope,spec) in rows.items():
 x=packets[n]; ref=x['original_blocks'][0]; b=ctx['blocks'][ref]; fid=x['fact_id']; plan['cases'].append(dict(origin_fact_id=fid,scope=scope,reason='Reconstructed exploratory review of the actual original disclosure; '+scope,selections=[dict(block_ref=ref,start=0,end=len(b['text']),quote=b['text'],rationale='Original disclosure context; distinguish historical statements from prospective scope.')],codes={'specificity':dict(value=spec,rationale='Identifiable action'+(' with specified functional scope.' if spec==2 else '; bounded delivery not established.'),selection_indices=[0])},followups=[],limitations=['Reconstructed proposal, not independently verified; scope and prior origin remain pending.']))
 if n==53: plan['cases'][-1]['codes']['timeframe']=dict(value=2,rationale='Explicit continuation into 2026, not a completion date.',selection_indices=[0])
# Add shared governance and directional indicators to the exact original context.
for c in plan['cases']:
 n=next(k for k,v in packets.items() if v['fact_id']==c['origin_fact_id'])
 if n in [45,46,47,48]:
  assert 'Center of Excellence' in c['selections'][0]['quote']
  c['codes']['governance']=dict(value=1,rationale='Provisional shared AI CoE governance, same disclosed paragraph; not independent mechanisms.',selection_indices=[0])
 if n in [45,46]: c['codes']['success_metric']=dict(value=1,rationale='Explicit prospective directional time/speed indicator, not numeric target.',selection_indices=[0])
# Remove promoted origin from proposed dedup cluster, retain other members.
selected={c['origin_fact_id'] for c in plan['cases']}
for g in plan['groups']:g['fact_ids']=[i for i in g['fact_ids'] if i not in selected]
plan['groups']=[g for g in plan['groups'] if len(g['fact_ids'])>=2]
plan['selection_basis']='Reconstructed review from retained source contexts and historical narrative; not exact recovery or representative sample.'
result=build(p,plan)
for name,obj in [('study_review_reconstructed_plan',plan),('study_review_reconstructed_result',result)]: (p/(name+'.json')).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
print(result['summary']);print([(r['scope'],r['source_date_proxy']) for r in result['rows']])
