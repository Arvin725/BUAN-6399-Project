#!/usr/bin/env python3
"""BUAN 6399 | Local human-review desk. Start with uv run streamlit run demo/app.py."""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"code"))
import review_store as rs
import app_pipeline as pipeline
import research_ai as ai
import document_ai as doc_ai

DB=ROOT/"output"/"research.sqlite3"
st.set_page_config(page_title="Bank AI Research | BUAN 6399",page_icon="📑",layout="wide")


def render_quote(label: str, value: str) -> None:
    if value:
        st.caption(label)
        st.info(value)


def badge_status(status: str) -> str:
    return {"APPROVED":"Approved","REJECTED":"Rejected","PENDING_HUMAN_REVIEW":"Pending"}.get(status,status)


def claim_line(c: dict) -> str:
    text=(c.get("summary") or "").replace("\n"," ")
    return f"{c['claim_id'][:9]} · {c.get('publication_date') or c.get('document_year','?')} · {text[:115]}"


def claim_record(c: dict):
    st.markdown("#### Claim and source evidence")
    st.markdown(f"**Claim ID:** `{c['claim_id']}`  |  **Status:** {badge_status(c['review_status'])}  |  **Initiative:** `{c['initiative_id']}`")
    left,right=st.columns([2,1])
    with left:
        st.markdown(f"**AI summary:** {c.get('summary','') or '(not provided)'}")
        st.markdown(f"**Type:** `{c.get('claim_type','')}`  |  **KPI:** `{c.get('kpi_name','')}` = `{c.get('kpi_value','')}`")
        st.markdown(f"**Timeframe:** {c.get('timeframe','') or '(unspecified)'}")
        render_quote("Verbatim quotation",c.get("verbatim_quote",""))
        with st.expander("Full evidence excerpt (source context)",expanded=True):
            st.write(c.get("evidence_excerpt") or "No evidence excerpt")
            if c.get("evidence_section_heading"):
                st.caption("Section: "+c["evidence_section_heading"])
    with right:
        st.markdown(f"**Bank:** {c.get('bank','')}")
        st.markdown(f"**Document date:** `{c.get('document_date','') or '(year only / unknown)'}`")
        st.markdown(f"**Original evidence:** `{c.get('source_evidence_id','')}`")
        st.markdown(f"**Resolved evidence:** `{c.get('resolved_evidence_id') or '(unresolved)'}`")
        st.markdown(f"**Link method:** `{c.get('link_method','')}`")
        st.caption(c.get("document",""))
        url=c.get("source_url","")
        if url and url.startswith(("https://","http://")):
            st.link_button("Open official source",url)
        flags=rs.risks_for_claim(c)
        if flags:
            st.warning("Review flags: "+", ".join(flags))
        else:
            st.success("Source anchor verified; no automated flags")
    st.caption("Related = same initiative or product, not evidence of causation or financial ROI.")


def show_claims(initiative: str):
    claims=rs.list_claims(DB,None if initiative=="All" else initiative)
    mode=st.radio("Review queue",["Pending","All","Approved","Rejected"],horizontal=True)
    status_filter={"Pending":"PENDING_HUMAN_REVIEW","Approved":"APPROVED","Rejected":"REJECTED"}.get(mode)
    filtered=[c for c in claims if not status_filter or c["review_status"]==status_filter]
    st.caption(f"{len(filtered)} claim(s) in current view. All classifications and numbers must be checked against the quoted source.")
    if filtered:
        overview=[{"ID":c["claim_id"][:9],"Initiative":c["initiative_id"],"Status":badge_status(c["review_status"]),
                   "Type":c.get("claim_type",""),"KPI":c.get("kpi_name",""),"Value":c.get("kpi_value",""),
                   "Flags":", ".join(rs.risks_for_claim(c)),"Summary":c.get("summary","")}
                   for c in filtered]
        st.dataframe(overview,use_container_width=True,hide_index=True)
        selected=st.selectbox("Select a claim to examine",filtered,format_func=claim_line,key="claim_select")
        claim_record(selected)
        st.markdown("#### Review decision")
        old_status=selected["review_status"]
        edit_options=["No change","deployment","commitment","adoption","operational_impact","other"]
        with st.form("claim_review_"+selected["claim_id"]):
            status=st.selectbox("Decision",rs.STATUS,index=rs.STATUS.index(old_status),format_func=badge_status)
            summary=st.text_area("Corrected summary",value=selected.get("summary", ""),height=90)
            claim_type=st.selectbox("Claim type",edit_options[1:],index=(edit_options[1:].index(selected.get("claim_type")) if selected.get("claim_type") in edit_options[1:] else 4))
            c1,c2=st.columns(2)
            with c1:
                kpi_name=st.text_input("KPI name",value=selected.get("kpi_name", ""))
                timeframe=st.text_input("Timeframe",value=selected.get("timeframe", ""))
                scope=st.text_input("Subproduct scope",value=selected.get("product_scope", ""))
            with c2:
                kpi_value=st.text_input("KPI value",value=selected.get("kpi_value", ""))
                kpi_status=st.selectbox("KPI status",["observed","not_applicable","planned","unknown"],
                   index=(["observed","not_applicable","planned","unknown"].index(selected.get("kpi_status"))
                   if selected.get("kpi_status") in ["observed","not_applicable","planned","unknown"] else 3))
            note=st.text_area("Review note / justification",placeholder="Record the source-backed reason for a correction or rejection")
            risk_ack=st.checkbox("I checked the original quote and its product/time scope; I acknowledge the listed risk flags",value=False)
            reopen=st.checkbox("Unlock this already reviewed claim to correct its decision",value=False) if old_status in ("APPROVED","REJECTED") else False
            submitted=st.form_submit_button("Save reviewed claim",type="primary")
        if submitted:
            candidates={"summary":summary,"claim_type":claim_type,"kpi_name":kpi_name,"kpi_value":kpi_value,
                        "timeframe":timeframe,"product_scope":scope,"kpi_status":kpi_status}
            edits={k:v for k,v in candidates.items() if v!=selected.get(k,"")}
            try:
                rs.save_review(DB,"claim",selected["claim_id"],status,edits,note,risk_ack,selected["review_event_id"],reopen)
                st.success("Review saved to SQLite history. Original CSV unchanged.")
                st.rerun()
            except rs.ReviewError as exc:
                st.error(str(exc))
        past=rs.history(DB,"claim",selected["claim_id"])
        if past:
            with st.expander("Decision history"):
                st.dataframe([{"Revision":x["event_id"],"Status":x["review_status"],"When (UTC)":x["reviewed_at"],"Note":x["note"]} for x in past],hide_index=True,use_container_width=True)
    else:
        st.info("No claims match the current filters.")

    with st.expander("Batch review (pending claims only)"):
        pending=[c for c in claims if c["review_status"]=="PENDING_HUMAN_REVIEW"]
        st.caption("Bulk approval is restricted to claims with zero automated risk flags. Each selected claim still requires independent human checking.")
        safe=[c for c in pending if not rs.risks_for_claim(c)]
        selected_ids=st.multiselect("Choose individually verified, low-risk claims",safe,format_func=claim_line,key="batch_claim_ids")
        action=st.radio("Batch decision",["APPROVED","REJECTED"],horizontal=True)
        reason=st.text_input("Batch review reason",placeholder="Required when rejecting")
        checked=st.checkbox("I personally checked the source quote and classification for every selected claim")
        if st.button("Apply batch decision",disabled=not selected_ids or not checked):
            try:
                count=rs.batch_review_claims(DB,{r["claim_id"]:r["review_event_id"] for r in selected_ids},action,reason,True)
                st.success(f"{count} decision(s) saved.")
                st.rerun()
            except rs.ReviewError as exc: st.error(str(exc))


def show_matches(initiative: str):
    matches=rs.list_matches(DB,None if initiative=="All" else initiative)
    if not matches:
        st.info("No Outcome Matches exist yet for this filter. Review Claims first; matching is a separate extraction step.")
        return
    st.dataframe([{"Match":m["match_id"][:10],"Status":badge_status(m["review_status"]),"Initiative":m["initiative_id"],
                  "Relation":m.get("relationship",""),"Chronology":m.get("chronology_check",""),
                  "Baseline":m["baseline"].get("summary", "")[:85],"Follow-up":m["followup"].get("summary", "")[:85]} for m in matches],hide_index=True,use_container_width=True)
    selected=st.selectbox("Choose a match",matches,format_func=lambda m:f"{m['match_id'][:9]} · {m.get('relationship','')} · {badge_status(m['review_status'])}")
    st.markdown(f"**Reason:** {selected.get('reason','')}")
    st.markdown(f"**Chronology:** `{selected.get('chronology_check')}` · **Relationship:** `{selected.get('relationship')}`")
    c1,c2=st.columns(2)
    for col,name,item in ((c1,"Baseline",selected["baseline"]),(c2,"Follow-up",selected["followup"])):
        with col:
            st.markdown(f"#### {name} · {badge_status(item['review_status'])}")
            st.write(item.get("summary", ""))
            render_quote("Original quote",item.get("verbatim_quote", ""))
    st.info("An approved match confirms a relevant chronological link, not causality, ROI, or improvement.")
    with st.form("match_review_"+selected["match_id"]):
        status=st.selectbox("Match decision",rs.STATUS,index=rs.STATUS.index(selected["review_status"]),format_func=badge_status)
        reason=st.text_area("Match rationale",value=selected.get("reason", ""))
        relation=st.selectbox("Relation",["direct","related","uncertain"],index=(["direct","related","uncertain"].index(selected.get("relationship")) if selected.get("relationship") in ["direct","related","uncertain"] else 2))
        note=st.text_area("Review note",placeholder="Required when rejecting")
        reopen=st.checkbox("Unlock previously reviewed match",value=False) if selected["review_status"] in ("APPROVED","REJECTED") else False
        submitted=st.form_submit_button("Save match decision",type="primary")
    if submitted:
        edits={k:v for k,v in {"reason":reason,"relationship":relation}.items() if v!=selected.get(k,"")}
        try:
            rs.save_review(DB,"match",selected["match_id"],status,edits,note,False,selected["review_event_id"],reopen)
            st.success("Match decision saved.")
            st.rerun()
        except rs.ReviewError as exc: st.error(str(exc))


def show_duplicates():
    pairs=rs.list_duplicates(DB)
    st.caption("Potential duplicates are suggestions only. No claim is merged or deleted automatically.")
    if not pairs:
        st.success("No candidate duplicate pairs have been flagged.")
        return
    for i, pair in enumerate(pairs):
        with st.expander(f"Pair {i+1} · {pair['reason']} · {pair['decision']}",expanded=i==0):
            c1,c2=st.columns(2)
            for col,item in ((c1,pair["a"]),(c2,pair["b"])):
                with col:
                    st.markdown(f"**`{item['claim_id']}`**")
                    st.write(item.get("summary",""))
                    st.caption(f"KPI: {item.get('kpi_name','')} · {item.get('kpi_value','')}")
                    render_quote("Original quote",item.get("verbatim_quote",""))
            with st.form("dupe_review_"+pair["claim_a"]+pair["claim_b"]):
                decision=st.radio("Assessment",["NEEDS_REVIEW","DUPLICATE","NOT_DUPLICATE"],index=["NEEDS_REVIEW","DUPLICATE","NOT_DUPLICATE"].index(pair["decision"]),horizontal=True)
                note=st.text_input("Why?",value=pair.get("note",""))
                if st.form_submit_button("Save duplicate assessment"):
                    try:
                        rs.save_duplicate_decision(DB,pair["claim_a"],pair["claim_b"],pair["reason"],decision,note)
                        st.success("Assessment saved; neither record was deleted.")
                        st.rerun()
                    except rs.ReviewError as exc: st.error(str(exc))


def show_exports(initiative: str):
    st.markdown("#### Download reviewed snapshots")
    st.info("These CSV files include effective human decisions. Base output/*.csv and the raw imported rows remain unchanged; use reviewed exports for downstream analysis.")
    specific=None if initiative=="All" else initiative
    c1,c2=st.columns(2)
    with c1:
        st.download_button("Download reviewed Claims CSV",data=rs.export_csv(DB,"claim",specific),
           file_name="reviewed_ai_claims.csv",mime="text/csv",use_container_width=True)
    with c2:
        st.download_button("Download reviewed Matches CSV",data=rs.export_csv(DB,"match",specific),
           file_name="reviewed_ai_matches.csv",mime="text/csv",use_container_width=True)
    st.caption("Export is a snapshot, not a database sync. Do not overwrite original ai_claims.csv / ai_matches.csv unless you intentionally reconcile versions.")



def _metric_date(c):
    return c.get("publication_date") or c.get("document_date") or c.get("document_year") or "Date not established"



def source_explorer(initiative:str):
    st.subheader('Source inventory')
    if initiative == 'All':
        docs = pipeline.all_source_docs(DB)
        total_evidence = sum(int(d['evidence_count']) for d in docs)
        bank_count = len({d['bank'] for d in docs})
        st.caption(f'All Sources · {len(docs)} distinct documents · {total_evidence} evidence candidates · {bank_count} banks')
        st.caption('Sources are counted once even when one document mentions several initiatives. Preliminary evidence is not automatically verified.')
        if docs:
            st.dataframe([{'Bank': d['bank'], 'Document': d['document'],
                           'Publication date': d['publication_date'],
                           'Extraction status': d['extraction_status'],
                           'Evidence count': d['evidence_count'],
                           'Initiatives mentioned': d.get('initiatives') or ''}
                          for d in docs], use_container_width=True, hide_index=True)
        else:
            st.warning('No source documents found in the local database.')
        return

    docs = pipeline.evidence_docs(initiative, DB)
    st.caption(f'Selected initiative: {initiative} · {len(docs)} source document(s) · {sum(int(d["evidence_count"]) for d in docs)} evidence candidates')
    if docs:
        st.dataframe(docs, use_container_width=True, hide_index=True)
    else:
        st.warning('No source documents available for this initiative.')
    claims = rs.list_claims(DB, initiative)
    if claims:
        pending = [c for c in claims if c['review_status'] == 'PENDING_HUMAN_REVIEW']
        if pending:
            st.markdown('#### Preliminary AI findings — not verified')
            st.dataframe([{'Date': _metric_date(c), 'Type': c.get('claim_type', ''),
                          'KPI': c.get('kpi_name', ''), 'Value': c.get('kpi_value', ''),
                          'Summary': c.get('summary', ''), 'Evidence anchored':
                          'Yes' if c.get('resolved_evidence_id') else 'Unresolved'}
                          for c in pending], hide_index=True, use_container_width=True)
            st.warning('These records are awaiting human review and are excluded from the verified dashboard.')



# -----------------------------------------------------------------------------
# Sponsor-facing AI Research App. The existing review desk above remains intact.
# -----------------------------------------------------------------------------

def _label_claim(c:dict)->str:
    return 'Human-approved' if c['review_status']=='APPROVED' else 'Preliminary · needs review'


def _source_link(url:str,key:str):
    if url and url.startswith(('https://','http://')):
        st.link_button('Source '+key[-10:],url)


def _render_findings(initiative:str):
    specific=None if initiative=='All' else initiative
    claims=rs.list_claims(DB,specific)
    verified=[c for c in claims if c['review_status']=='APPROVED']
    preliminary=[c for c in claims if c['review_status']=='PENDING_HUMAN_REVIEW']
    if not claims:
        st.info('No AI claims have been extracted for this scope. Use AI Analyst to analyze the indexed sources.')
        return
    v1,v2,v3=st.columns(3)
    v1.metric('Human-approved claims',len(verified))
    v2.metric('Preliminary findings',len(preliminary))
    v3.metric('Source documents',len({c['document'] for c in claims}))
    st.markdown('#### Key evidence and KPI observations')
    # Only show a KPI as an observation, never as independently verified ROI.
    kp=[c for c in verified if c.get('kpi_name') and c.get('kpi_value')]
    kp=sorted(kp,key=lambda c:(str(c.get('publication_date','')),c.get('kpi_name','')))
    if kp:
        cols=st.columns(min(len(kp),4))
        for n,c in enumerate(kp[:4]):
            cols[n].metric(str(c['kpi_name'])[:42],str(c['kpi_value'])[:26])
        st.caption('Metrics are reported by the companies. They are not automatically comparable across initiatives or evidence of ROI.')
    st.markdown('#### Source-backed research timeline')
    mode=st.radio('Evidence included',['Approved only','Approved + preliminary'],horizontal=True,key='result_visibility')
    selected=verified if mode=='Approved only' else [*verified,*preliminary]
    selected=sorted(selected,key=lambda c:(str(c.get('publication_date') or c.get('document_date') or c.get('document_year') or '9999'),c['claim_id']))
    if not selected:st.info('No results in this verification category.')
    for c in selected:
        date=_metric_date(c)
        header=f"{date}  |  {c['initiative_id']}  |  {_label_claim(c)}  |  {c.get('summary','')[:120]}"
        with st.expander(header):
            st.markdown(f"**{c.get('summary','')}**")
            st.caption(f"Category: {c.get('claim_type') or 'Unspecified'} · KPI: {c.get('kpi_name') or '—'} {c.get('kpi_value') or ''}")
            render_quote('Quoted source text',c.get('verbatim_quote',''))
            _source_link(c.get('source_url',''),key='res_'+c['claim_id'])
            if c['review_status']!='APPROVED':st.warning('Preliminary AI-extracted information. Not yet human verified.')
    st.markdown('#### Earlier disclosure → subsequent evidence')
    approved= [m for m in rs.list_matches(DB,specific) if m['review_status']=='APPROVED'
        and m['baseline']['review_status']=='APPROVED' and m['followup']['review_status']=='APPROVED']
    suggested=ai.get_preliminary_links(DB,specific)
    if not approved and not suggested:st.info('No follow-up links are available for this scope yet.')
    for m in approved:
        with st.expander('Human-approved link · '+m['initiative_id']+' · '+m['baseline'].get('summary','')[:70]):
            left,right=st.columns(2)
            left.caption('Earlier disclosure · verified')
            left.write(m['baseline'].get('summary',''))
            right.caption('Later observation · verified')
            right.write(m['followup'].get('summary',''))
            st.caption('Link rationale: '+m.get('reason',''))
            st.info('A verified chronological link is NOT evidence of causal impact or financial ROI.')
    if suggested:
        lookup={c['claim_id']:c for c in claims}
        st.markdown('**Preliminary AI follow-up suggestions — not human verified**')
        for x in suggested:
            a=lookup.get(x['baseline_claim_id']);b=lookup.get(x['followup_claim_id'])
            if not a or not b:continue
            with st.expander('AI suggestion · '+x['initiative_id']+' · '+str(b.get('summary',''))[:95]):
                l,r=st.columns(2)
                l.caption('Earlier evidence · '+_label_claim(a));l.write(a.get('summary',''))
                r.caption('Later evidence · '+_label_claim(b));r.write(b.get('summary',''))
                st.write('Reason: '+x['reason'])
                st.warning('AI suggestion only; not an approved match and not proof of causality.')


def _analysis_panel(records:list[dict],initiative:str):
    st.subheader('Indexed bank-initiative analysis')
    st.caption('Optional research-database pipeline: process an already identified bank initiative. For any new PDF / HTML, use Document AI instead.')
    choices=[r['initiative_id'] for r in records if r['analyzable']]
    if not choices:
        st.error('No supported initiatives are indexed.');return
    chosen=initiative if initiative in choices else (choices[0] if choices else '')
    chosen=st.selectbox('Choose bank AI initiative',choices,index=choices.index(chosen),key='analysis_iid')
    row=next(x for x in records if x['initiative_id']==chosen)
    st.caption(f"{row['bank']} · {row['documents']} source documents · {row['evidence']} excerpts · {row['claims']} AI claims")
    files=st.file_uploader('Optional: Upload a new official PDF / HTML / MHTML',
            type=['pdf','html','htm','mhtml','mht'],accept_multiple_files=True,key='ai_docs_'+chosen)
    with st.expander('Advanced analysis settings'):
        refresh=st.checkbox('Reprocess existing AI results (additional API usage)',value=False,key='ai_refresh_'+chosen)
        groups=st.number_input('Maximum document groups this run',1,3,2,1,key='ai_groups_'+chosen)
    st.info('Live analysis uses the OpenAI API and may incur charges. Previously processed groups are skipped unless Reprocess is selected. New findings stay Preliminary until reviewed.')
    confirm=st.checkbox('I authorize the API calls for this analysis',key='ai_authorize_'+chosen)
    if st.button('Analyze with AI',type='primary',disabled=not confirm,use_container_width=True):
        st.session_state.pop('analysis_success',None)
        try:
            if files:
                saved=pipeline.ingest_files(chosen,[(f.name,f.getvalue()) for f in files])
                st.caption('Local files saved: '+', '.join(saved))
            with st.status('Analyzing documents and creating a research timeline',expanded=True) as panel:
                st.write('1 / 3 · Reading PDF / HTML / MHTML and extracting source evidence')
                logs=pipeline.process(chosen,refresh=refresh,max_groups=int(groups),parse=True)
                st.write('2 / 3 · AI claim extraction and SQLite synchronization completed')
                try:
                    link_result=ai.suggest_links(DB,chosen)
                    st.write('3 / 3 · '+link_result['message'])
                    extra=''
                except Exception as exc:
                    link_result={'added':0}
                    extra='Automatic follow-up linking did not complete. Existing extracted claims were safely retained. '+str(exc)[:180]
                    st.warning(extra)
                panel.update(label='AI analysis completed',state='complete')
            st.session_state['analysis_success']={'initiative':chosen,'logs':logs[-6500:],'link_result':link_result,'warning':extra}
        except Exception as exc:
            st.error('Analysis was not completed. Check the terminal for the exact error before making another paid API call.')
            st.caption('Error class: '+type(exc).__name__)
            st.info('No records were automatically approved. Check the terminal before attempting another paid run.')
    result=st.session_state.get('analysis_success')
    if result and result['initiative']==chosen:
        st.success('Research data refreshed. Use Research Results to inspect the new preliminary findings.')
        if result.get('warning'):st.warning(result['warning'])
        with st.expander('Execution summary'):
            st.code(result['logs'])
        st.button('Open latest research findings',on_click=lambda: st.session_state.update({'nav_page':'Research Results'}))


def _copilot_panel(initiative:str):
    st.subheader('Ask the research evidence')
    st.caption('The AI answers questions using cited bank-source excerpts, not unrestricted web guesses. It distinguishes reviewed findings from preliminary evidence.')
    include=st.checkbox('Include unreviewed AI findings and raw source excerpts',value=True,
                        help='Disable to use only human-approved claims.',key='copilot_preliminary')
    with st.form('ai_qa_form'):
        question=st.text_area('Research question',height=90,
            placeholder='Example: What evidence supports CashPro Chat adoption, and what are the limitations?',
            key='research_question')
        cask,cbrief=st.columns(2)
        with cask:sent=st.form_submit_button('Ask AI',type='primary',use_container_width=True)
        with cbrief:brief=st.form_submit_button('Generate research brief',use_container_width=True)
    if brief:
        question=("Prepare a concise evidence-backed research brief for the selected bank initiative(s): "
                  "describe announced goals, deployment milestones, observed usage and operational KPIs, "
                  "subsequent chronological disclosures, and important evidence gaps and limitations. "
                  "Separate verified from preliminary evidence. Cite every material fact.")
    if sent or brief:
        try:
            with st.spinner('Retrieving source excerpts and generating a cited answer…'):
                answer=ai.ask_ai(DB,question,initiative,include_preliminary=include)
            st.session_state['latest_answer']=answer
            st.session_state['latest_question']=question
        except (ai.ResearchError,RuntimeError,ValueError) as exc:
            st.error(str(exc)[:250])
        except Exception as exc:
            st.error('The AI service did not complete the request. Check the API model and connection settings. ('+type(exc).__name__+')')
    if 'latest_answer' in st.session_state:
        data=st.session_state['latest_answer']
        st.markdown('#### AI research answer')
        st.write(data['answer'])
        if data['model_called']:
            appendix='\n'.join(f"[{d['citation']}] {d['status']} | {d['document']} | {d.get('url','')}" for d in data['sources'])
            st.download_button('Download research brief / answer',
                data=st.session_state.get('latest_question','')+'\n\n'+data['answer']+'\n\nSources\n'+appendix,
                file_name='bank_ai_research_brief.txt',mime='text/plain')
        if not data['model_called']:
            st.caption('No API call was made because relevant evidence was unavailable.')
        if data['sources']:
            with st.expander('Inspect cited evidence ('+str(len(data['sources']))+' sources)',expanded=True):
                for src in data['sources']:
                    st.markdown(f"**[{src['citation']}] {src['initiative_id']} · {src['status']} · {src['date']}**")
                    st.write((src.get('quote') or src.get('excerpt') or '')[:1200])
                    if src.get('url','').startswith(('http://','https://')):
                        st.link_button('Open source '+src['citation'],src['url'])
                    st.divider()
        st.caption('AI-generated interpretation is not automatically an approved research finding.')


def _comparison_panel(records:list[dict],initiative:str):
    st.subheader('Compare bank initiative evidence')
    st.caption('Compare the kinds of disclosures and verified research findings, without treating incomparable client denominators as the same metric.')
    chosen=[r for r in records if initiative=='All' or r['initiative_id']==initiative]
    data=[]
    for r in chosen:
        claims=rs.list_claims(DB,r['initiative_id'])
        approved=[c for c in claims if c['review_status']=='APPROVED']
        disclosures=sorted({c.get('claim_type') for c in approved if c.get('claim_type')})
        data.append({'Bank':r['bank'].replace('_',' '),'Initiative':r['initiative_id'],
          'Source documents':r['documents'],'Verified findings':len(approved),
          'Pending findings':sum(c['review_status']=='PENDING_HUMAN_REVIEW' for c in claims),
          'Verified disclosure types':', '.join(disclosures) or 'Not yet verified',
          'Research readiness':'Verified evidence available' if approved else ('Preliminary analysis' if claims else 'Not analyzed')})
    st.dataframe(data,hide_index=True,use_container_width=True)
    st.markdown('#### Compare reported findings')
    with st.expander('Show source-backed KPIs across initiatives',expanded=True):
        selection=st.radio('Which evidence?', ['Verified only','Include preliminary'],horizontal=True,key='compare_mode')
        kpis=[]
        for r in chosen:
            for c in rs.list_claims(DB,r['initiative_id']):
                if not c.get('kpi_name') or not c.get('kpi_value') or c['review_status']=='REJECTED':continue
                if selection=='Verified only' and c['review_status']!='APPROVED':continue
                kpis.append({'Bank':r['bank'].replace('_',' '),'Initiative':r['initiative_id'],
                  'Reported metric':c['kpi_name'],'Value':c['kpi_value'],
                  'Time':c.get('timeframe') or _metric_date(c),
                  'Evidence status':_label_claim(c),'Source':c.get('source_url') or c.get('document')})
        if kpis:st.dataframe(kpis,hide_index=True,use_container_width=True)
        else:st.info('No metrics available for this verification level.')
    st.info('These are source-disclosed figures, not a cross-bank success ranking or causal impact evaluation.')



def _uploaded_document_panel():
    """Universal upload -> AI summary -> interactive Q&A; no SQLite writes."""
    st.markdown('### 上傳文件，一鍵取得 AI 摘要')
    st.caption('支援 PDF、HTML、MHTML、TXT；不限銀行、不需要選 Initiative，也不需要先執行任何資料擷取程式。')
    attachments=st.file_uploader('選擇要分析的文件',
        type=['pdf','html','htm','mhtml','mht','txt'],
        accept_multiple_files=True, key='generic_doc_upload')
    items=[(f.name,f.getvalue()) for f in attachments] if attachments else []
    if len(items)>doc_ai.MAX_FILES:
        st.error(f'一次最多 {doc_ai.MAX_FILES} 份文件。')
        return
    signature=doc_ai.file_fingerprint(items) if items else ''
    if st.session_state.get('generic_upload_signature')!=signature:
        st.session_state['generic_upload_signature']=signature
        st.session_state.pop('generic_report',None)
        st.session_state.pop('generic_bundle',None)
        st.session_state.pop('generic_qa',None)
    if items:
        st.caption('準備分析：'+ '、'.join(f'{name}（{len(raw)/1024/1024:.1f} MB）' for name,raw in items))
    st.info('按下 Analyze Document 才會呼叫 OpenAI API，依實際文件長度計費。上傳內容只保留在本次工作階段、不會自動寫入既有銀行研究資料庫；分析時會將文件文字送交 OpenAI API。')
    if st.button('Analyze Document · 立即產生摘要',type='primary',
                 disabled=not items,use_container_width=True,key='generic_analyze_btn'):
        st.session_state.pop('generic_qa',None)
        st.session_state.pop('generic_report',None)
        try:
            bundle=doc_ai.parse_documents(items)
            st.session_state['generic_bundle']=bundle
            with st.status('正在分析上傳文件',expanded=True) as progress_box:
                st.write(f'已擷取 {len(bundle["documents"])} 份文件、{bundle["characters"]:,} 個字元。')
                report=doc_ai.analyze(bundle,progress=lambda message: st.write(message))
                progress_box.update(label='AI 文件摘要已完成',state='complete')
            st.session_state['generic_report']=report
        except doc_ai.DocumentAIError as exc:
            st.error(str(exc))
        except Exception as exc:
            st.error('文件分析尚未完成。請確認 API 設定和網路狀態。')
            st.caption('錯誤類型：'+type(exc).__name__)
    report=st.session_state.get('generic_report')
    bundle=st.session_state.get('generic_bundle')
    if not report or not bundle or bundle.get('fingerprint') != signature:
        if not items:
            st.caption('先上傳一份新文件。分析完成後會直接顯示摘要及可提問區。')
        return
    st.divider()
    st.subheader('AI 文件研究摘要')
    st.caption('這是根據你剛上傳的文件即時產生的初步摘要，並非經過人工審核的事實查核。')
    st.markdown(report['answer'])
    if report.get('invalid_refs') or not report.get('reference_count'):
        st.warning('部分引用未能自動驗證來源定位；請以下方原始段落為準。')
    names=', '.join(d['name'] for d in bundle['documents'])
    st.caption(f'來源：{names} · 涵蓋 {bundle["characters"]:,} 字元 · {report["chunk_count"]} 個 AI 分析區塊')
    st.download_button('下載文件摘要（Markdown）',
        data=report['answer'], file_name='document_ai_summary.md',
        mime='text/markdown',use_container_width=False)
    with st.expander('查看摘要引用的原始頁面／段落'):
        cited=set(__import__('re').findall(r'\[(D\d+-(?:P|S)\d+)\]',report['answer']))
        hits=[s for s in bundle['sections'] if s.ref in cited]
        if not hits:
            st.caption('本次 AI 摘要沒有可辨識的原文定位標記。')
        for section in hits[:35]:
            st.markdown(f'**[{section.ref}] {section.filename} · {section.locator}**')
            st.write(section.text[:3500])
            st.divider()
    st.divider()
    st.subheader('針對剛上傳的文件提問')
    with st.form('generic_qa_form'):
        prompt=st.text_area('你的問題',placeholder='例如：這份文件的三個重點是什麼？有哪些數據或風險？',height=90)
        send=st.form_submit_button('Ask AI · 分析這份文件',type='primary')
    if send:
        if not prompt.strip():
            st.warning('請先輸入問題。')
        else:
            try:
                with st.spinner('正在從上傳文件尋找相關段落並回答…'):
                    result=doc_ai.ask(bundle,prompt,report=report['answer'])
                st.session_state['generic_qa']=result
            except doc_ai.DocumentAIError as exc:st.error(str(exc))
            except Exception as exc:
                st.error('AI 問答未完成。請檢查 API 設定。')
                st.caption('錯誤類型：'+type(exc).__name__)
    qa=st.session_state.get('generic_qa')
    if qa:
        st.markdown('#### AI 回答')
        st.markdown(qa['answer'])
        if qa.get('invalid_refs'):
            st.warning('回答中包含無法驗證的來源標記。')
        with st.expander('查看問答使用的原文'):
            for section in qa['sources']:
                st.markdown(f'**[{section.ref}] {section.filename} · {section.locator}**')
                st.write(section.text[:3500])
                st.divider()


def main():
    # Document AI does NOT initialize, read, or require SQLite.
    pages=['Document AI','Bank AI Research','Research Results','Bank Comparison','Source Library','Review & Audit']
    if st.session_state.get('nav_page') not in pages:
        st.session_state['nav_page']='Document AI'
    db_problem = ''
    records = []
    stats = None
    if st.session_state['nav_page'] != 'Document AI':
        try:
            rs.initialize(DB)
            ai.initialize(DB)
            records=pipeline.inventory(DB)
            stats=rs.summary(DB)
        except Exception as exc:
            db_problem=type(exc).__name__
    with st.sidebar:
        st.markdown('## Document AI')
        st.caption('上傳文件 · AI 摘要 · 文件問答')
        st.divider()
        if records and st.session_state.get('nav_page') != 'Document AI':
            st.markdown('**銀行研究資料庫（進階功能）**')
            initiatives=['All']+[r['initiative_id'] for r in records]
            scope=st.selectbox('Bank research scope',initiatives,index=0)
        else:
            scope='All'
            st.caption('此頁不需要選銀行、Initiative 或資料庫。')
        st.caption('OpenAI API 僅在點選 Analyze / Ask AI 時呼叫。')
    st.title('Document AI · 一鍵文件分析')
    st.caption('Upload → Analyze → Summary & sources → Ask questions')
    chosen=st.radio('Workspace',pages,horizontal=True,key='nav_page',label_visibility='collapsed')
    st.divider()
    if chosen=='Document AI':
        _uploaded_document_panel()
        return
    if db_problem or not records or not stats:
        st.warning('銀行研究資料庫目前無法使用；一般文件分析不受影響。')
        return
    m1,m2,m3,m4=st.columns(4)
    m1.metric('Source documents',len(pipeline.all_source_docs(DB)))
    m2.metric('Initiatives indexed',len(records))
    m3.metric('Verified claims',stats['claim_statuses'].get('APPROVED',0))
    m4.metric('Pending review',stats['claim_statuses'].get('PENDING_HUMAN_REVIEW',0))
    if chosen=='Bank AI Research':
        st.caption('進階：對已建立 Initiative 的銀行公告做資料庫擷取與研究問答。任意新文件請使用 Document AI。')
        left,right=st.columns([1.05,1],gap='large')
        with left:_analysis_panel(records,scope)
        with right:_copilot_panel(scope)
    elif chosen=='Research Results':
        _render_findings(scope)
    elif chosen=='Bank Comparison':
        _comparison_panel(records,scope)
    elif chosen=='Source Library':
        source_explorer(scope)
    elif chosen=='Review & Audit':
        st.caption('選用的品質管制後台；一般文件分析不需要先人工審核。')
        t1,t2,t3,t4=st.tabs(['Claims','Official Matches','Possible Duplicates','Export'])
        with t1:show_claims(scope)
        with t2:show_matches(scope)
        with t3:show_duplicates()
        with t4:show_exports(scope)


if __name__=='__main__':
    main()
