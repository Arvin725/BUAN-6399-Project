"""Analyze-page component. Reuse existing upload and issuer confirmation widgets."""
from pathlib import Path
import os, math
from compact_workspace import CompactWorkspace, estimate_work, progress_metrics, PRICE_AS_OF, PRICE_URL
from jobs import DEFAULT_MODEL

def _amount(value):
    return '—' if value is None else f'US${value:.4f}'


def _metrics(st,lang,cw,h,j,*,active=False,additional_calls=None):
    t=lambda z,e:e if lang=='en' else z
    try:m=progress_metrics(cw.folder(h),j['model'],j['dispatch'],additional_calls=additional_calls)
    except (ValueError,OSError,RuntimeError,KeyError) as e:
        st.warning(t('進度暫不可讀；執行中會自動再次讀取。','Progress temporarily unavailable; active runs will poll again.'));return None
    if m['injected_attempts']:
        st.caption(t('注入式測試資料，不計為付費用量。','Injected test data; not paid usage.'))
    if active:
        st.info(t('分析中','Analyzing'))
        st.progress(m['finalized']/m['budget'] if m['budget'] else 0)
        st.caption(t('本輪已完成請求：','Completed requests this run: ')+f"{m['finalized']} / {m['budget']}")
        eta=m['eta_seconds'];seconds=math.ceil(eta) if eta is not None else None
        a,b=st.columns(2)
        a.metric(t('本輪預估剩餘時間','Estimated time remaining (this run)'),f'{seconds//60:02d}:{seconds%60:02d}' if seconds is not None else (t('整理結果中','Finalizing') if m['finalized']==m['budget'] else t('估算中','Estimating')))
        b.metric(t('本輪預估總費用','Estimated run total'),_amount(m['estimated_run_usd']))
        st.caption(t('依本輪授權額度與近期處理速度估算。','Based on the authorized allowance and recent processing speed.'))
    a,b=st.columns(2)
    a.metric(t('本輪費用估算','Estimated run cost'),_amount(m['current_usd']))
    b.metric(t('文件累計費用估算','Estimated document cost to date'),_amount(m['cumulative_usd']))
    with st.expander(t('分析費用明細','Analysis cost details')):
        st.caption(t('有可計價用量的回應／派送：本輪 ','Priced usage / provider attempts: run ')+f"{m['current_priced']}/{m['provider_current']}"+t('；累計 ','; cumulative ')+f"{m['priced']}/{m['provider_attempts']}"+t('。未回報不等於免費；標準短上下文費率，非帳單或美元上限。','; unreported does not mean free. Standard short-context estimate, not a bill or dollar cap.')+' '+PRICE_AS_OF+' · '+PRICE_URL)
    return m


def render(st,lang,root,upload_widgets):
    t=lambda z,e:e if lang=='en' else z
    cw=CompactWorkspace(root);ws=cw.ws
    st.caption(t('上傳文件 → 準備分析 → 授權執行 → 查看結果','Upload → Prepare → Authorize → Results'))
    upload_widgets(st,lang,ws)
    rows={r['path']:r for r in ws.originals()}
    if rows:
        st.subheader(t('準備分析','Prepare analysis'))
        path=st.selectbox(t('選擇已登錄文件','Select registered document'),list(rows),format_func=lambda p:ws.display_name(rows[p]),key='compact_path')
        model=os.getenv('OPENAI_MODEL',DEFAULT_MODEL)
        st.caption(t('準備分析不收取模型費用。','Preparation incurs no model charges.'))
        if st.button(t('準備分析','Prepare analysis'),key='compact_prepare'):
            try:cw.prepare_source(path,model);st.rerun()
            except (ValueError,OSError,RuntimeError,KeyError) as e:st.error(str(e))
    tasks=cw.list_tasks()
    if not tasks:
        st.caption(t('尚未建立新分析工作。請先選擇已登錄文件並準備分析。','No new analysis tasks yet. Select a registered document and prepare analysis first.'));return
    st.subheader(t('執行與查看結果','Run and view results'))
    byhash={r['file_sha256']:ws.display_name(r) for r in rows.values()}
    h=st.selectbox(t('分析工作','Analysis task'),tasks,format_func=lambda h:byhash.get(h,t('來源待查','Source needs review')),key='compact_task')
    j=cw.status(h);status=j['dispatch'].get('status','PREPARED')
    with st.expander(t('分析工作明細','Analysis task details')):
        st.caption(t('分析模型：','Analysis model: ')+j['model'])
    def counters(value):
        with st.expander(t('處理分組與請求紀錄','Processing groups and requests')):
            left,right=st.columns(2)
            left.metric(t('規劃分組','Planned groups'),value['groups']);right.metric(t('累計分析派送次數','Cumulative analysis attempts'),value['attempts'])
    if status not in {'QUEUED','RUNNING'}:counters(j)
    if status in {'QUEUED','RUNNING'}:
        @st.fragment(run_every=0.5)
        def live_progress():
            latest=cw.status(h)
            if latest['dispatch'].get('status') not in {'QUEUED','RUNNING'}:
                st.rerun();return
            counters(latest)
            _metrics(st,lang,cw,h,latest,active=True)
        live_progress()
    elif status in {'FAILED','BLOCKED'}:
        st.warning(t('工作需要檢查，不會自動重試。','Inspection required; no automatic retry.'))
        _metrics(st,lang,cw,h,j)
    else:
        calls=st.number_input(t('本輪最多分析請求數','Maximum requests this run'),min_value=1,max_value=100,value=10,step=1,key='compact_budget_'+h)
        est=estimate_work(j['model'],j['source_type'],j['groups'],int(calls))
        with st.expander(t('工作量估算明細','Workload estimate details')):
            st.caption(t('完整文件首次 Discovery 需規劃 ','Initial full-document discovery plans ')+str(est['discovery_calls'])+t(' 次；分類與編碼依實際候選數決定。',' calls; classification and coding depend on discovered candidates.'))
        m=_metrics(st,lang,cw,h,j,additional_calls=int(calls))
        if m and m['estimated_next_usd'] is not None:
            st.write(t('本輪額度全用完的預估費用：','Estimated cost if full allowance is used: ')+_amount(m['estimated_next_usd']))
        elif est['estimated_total_calls'] is not None:
            st.write(t('本輪額度全用完的預估費用：','Estimated cost if full allowance is used: ')+f"US${est['estimated_invocation_usd']:.3f}")
        else:st.caption(t('目前無費用估算。','Cost estimate unavailable.'))
        with st.expander(t('歷史費用與估算依據','Historical cost and estimate basis')):
            st.caption(t('未使用的請求額度不會轉移至下一輪。','Unused request allowance does not carry over.'))
            if est['estimated_total_calls'] is not None:
                st.write(t('從零開始的歷史工作量估計','Historical workload from scratch')+f": ~{est['estimated_total_calls']} calls / US${est['estimated_total_usd']:.3f}")
                st.caption(t('同模型及文件類型樣本數：','Same-model/source-type sample: ')+str(est['calibration_documents'])+' · '+PRICE_AS_OF+' · '+PRICE_URL)
        st.caption(t('費用為估算，並非金額上限。','Estimated costs are not a dollar cap.'))
        # A new generation also covers changing a budget and changing it back.
        session_key='compact_consent_revision_'+h
        prior=st.session_state.get(session_key,{})
        basis=(j['dispatch'].get('nonce'),int(calls))
        generation=int(prior.get('generation',0))+(prior.get('basis')!=basis)
        st.session_state[session_key]={'basis':basis,'generation':generation}
        confirmed=st.checkbox(t('同意本輪付費分析（最多上述請求數）。','Authorize paid analysis for this run (up to the request limit above).'),key='compact_confirm_'+h+'_'+str(j['dispatch'].get('nonce','initial'))+'_'+str(int(calls))+'_'+str(generation))
        if st.button(t('執行／續跑','Run / resume'),key='compact_run_'+h,disabled=not confirmed):
            try:cw.launch(h,int(calls),confirmed,expected_nonce=j['dispatch'].get('nonce'));st.rerun()
            except (ValueError,OSError,RuntimeError,KeyError) as e:st.error(str(e))
    if status=='FINISHED':
        s,snap=cw.result(h)
        st.subheader(t('分析結果','Analysis results'))
        left,right=st.columns(2)
        left.metric(t('已辨識計畫細節','Identified Initiative Details'),s['facts'])
        right.metric(t('已整理承諾','Organized commitments'),s['coded_candidates'])
        if s['accounted_groups']!=s['total_document_groups']:
            st.info(t(f"部分內容尚未完成分析。",f"Some content has not been fully analyzed."))
        with st.expander(t('分析結果明細','Analysis result details')):
            st.write(t('完整回應分組','Response-accounted groups')+f": {s['accounted_groups']} / {s['total_document_groups']}")
            st.caption(t('自動擷取結果，尚未完成研究審查。','Automated extraction results; research review pending.'))
        if s['injected_attempts']:st.warning(t('測試資料，非實際研究。','Injected test data, not research.'))
        from research_archive import render_candidate_quotes
        render_candidate_quotes(st,lang,snap,'compact_quotes_'+h,cw=cw,h=h,summary=s)
        st.download_button(t('匯出分析結果 CSV','Export analysis results CSV'),cw.csv(h),file_name='candidate_facts.csv',mime='text/csv',key='compact_export_'+h)


def render_route(st,lang,db,root,cutoff=None):
    from ui_pages import _r51_documents, _r5_header
    _r5_header(st,lang,'分析文件','Analyze documents','登錄並分析原始文件。','Register and analyze original documents.')
    return render(st,lang,root,_r51_documents)
