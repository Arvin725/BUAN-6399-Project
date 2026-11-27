"""Controlled new Analyze route. Production research results are unchanged."""
from pathlib import Path
import hashlib, os, tempfile, zipfile
import semantic_documents as workspace
import semantic_incremental as engine
from issuers import labels


def render(st,lang,root):
    root=Path(root).resolve();t=lambda zh,en:zh if lang=='zh' else en
    st.subheader(t('新版文件分析（試行）','New document analysis (pilot)'))
    st.info(t('本區只保存待核對的分析結果，不會更改正式研究資料或首頁數字。','This pilot saves review proposals without modifying production research or dashboard metrics.'))
    if not workspace.database(root).exists():
        st.warning(t('尚未完成新版工作區安裝。請先執行 START_HERE.md 的安裝核對指令。','Verify the new workspace first using START_HERE.md.'));return
    docs=workspace.list_documents(root)
    def render_relationships(pairs,decisions,nodes,prefix):
        candidates={x['candidate_id']:x for x in pairs}
        positive=[d for d in decisions if d.get('status')=='UNAPPROVED_PROPOSAL' and d.get('verdict') in ('DETAIL_FOLLOWUP','PROGRAM_PROGRESS','PROGRAM_HISTORY')]
        if not positive:
            st.caption(t('目前尚無通過來源檢查的正向關係提案。','No positive relationship proposal has passed source checks yet.'));return
        st.markdown('**'+t('可能的歷史關係（待核對）','Possible historical relationships (unapproved)')+'**')
        for d in positive:
            pair=candidates[d['candidate_id']];st.write(d['reason']);st.caption(t('模型提案，尚未核准','Unapproved model proposal'))
            if st.checkbox(t('查看比較的兩端原文','Show both sources'),key=prefix+str(d['candidate_id'])):
                for k in ('left','right'):
                    n=nodes[pair[k]];st.write(n['statement'])
                    for ev in n['evidence']:
                        st.caption(ev['source']+' · '+ev['locator']);st.write(ev['quote'])
    st.markdown('#### '+t('已保存的分析','Saved analyses'))
    for doc in docs:
        r=doc['report'];pending=doc.get('pending_result');qs=r.get('pending_recovery_requests',[])
        with st.expander(doc['source'],expanded=len(docs)==1):
            for c in r['cards']:
                st.write(c['statement'])
                st.caption(t('AI 提案' if c['scope']=='AI' else '其他／待確認','AI proposal' if c['scope']=='AI' else 'Other / unverified'))
                if st.checkbox(t('查看原文','Show source'),key='src_'+c['id']):
                    for ev in c['evidence']:
                        st.caption(ev['source']+' · '+ev['locator']);st.write(ev['quote'])
            st.caption(t('同一事件可能仍有多筆提案，未核准的關係不計入成果。','Proposals can still include duplicates; unapproved relationships are not counted as outcomes.'))
            nodes={**r.get('historical_endpoints',{}),**{c['id']:c for c in r['cards']}}
            render_relationships(r['pairs'],r['pair_decisions'],nodes,'orig_'+doc['sha'])
            if pending:
                st.write(t('補充比較已保存（待核對）','Additional comparisons saved for review'))
                recheck=doc.get('rechecked')
                if recheck:st.caption(t('已重新核對原文定位；仍為模型提案，未核准。','Source references rechecked; model proposals remain unapproved.'))
                render_relationships(r['pending_recovery_pairs'],(recheck or pending)['pair_decisions'],{**nodes,**r['recovery_historical_endpoints']},'recovery_'+doc['sha'])
                artifact=next((p for p in (root/workspace.AREA/'pending').glob(doc['sha']+'.zip') if p.is_file()),None)
                if artifact:st.download_button(t('下載補充比較結果','Download comparison results'),artifact.read_bytes(),file_name='BankAI_App_Comparison_Results.zip',key='dl_pending_'+doc['sha'])
            elif qs:
                st.caption(t(f'已有原文的補充比較，最多 {len(qs)} 次模型請求；不重新閱讀文件。',f'Compare the existing evidence in up to {len(qs)} requests; no document reread.'))
                if st.button(t('比較恢復出的資訊','Compare recovered information'),key='pending_'+doc['sha']):
                    if not os.getenv('OPENAI_API_KEY'):st.error(t('本機 API 金鑰未設定。','Local API key unavailable.'));return
                    with st.spinner(t('正在比較原文…','Comparing source evidence…')):
                        answer=workspace.review_pending(root,doc['sha'],'gpt-6-luna',len(qs),engine.p.old.dispatch)
                    if answer['status'] in ('SAVED_PROPOSALS','ALREADY_PRESENT'):st.rerun()
                    else:
                        st.warning(t('分析暫停；原始結果已保存，請勿重送。','Comparison stopped; results preserved. Do not resend.'))
                        if answer.get('artifact'):st.download_button(t('下載分析結果','Download results'),Path(answer['artifact']).read_bytes(),file_name='BankAI_App_Comparison_Results.zip')
            if '/runs/' in doc['artifact'].replace('\\','/'):
                st.download_button(t('下載完整分析結果','Download analysis results'),(root/doc['artifact']).read_bytes(),file_name='BankAI_App_New_Document_Results.zip',key='dl_doc_'+doc['sha'])
    from semantic_product_store import AREA as product_area
    if (root/product_area).is_file():
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect((root/product_area).as_uri()+'?mode=ro',uri=True)) as product:
            common_ready=product.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reviewed_migration'").fetchone() and product.execute('SELECT 1 FROM reviewed_migration').fetchone()
        if common_ready:
            st.info(t('新的付費閱讀已收斂至共用流程，目前由 START_HERE.md 的受控驗證入口執行。此處保留歷史紀錄。','New paid reading uses the common controlled entry in START_HERE.md. Historical results remain here.'));return
    st.markdown('#### '+t('上傳新文件','Upload a new document'))
    upload=st.file_uploader(t('選擇 PDF、HTML 或文字文件','Choose a PDF, HTML or text document'),type=['pdf','html','htm','mhtml','mht','txt'],key='new_document_pilot_upload')
    if upload is None:return
    raw=upload.getvalue();h=hashlib.sha256(raw).hexdigest()
    if any(d['sha']==h for d in docs):
        st.success(t('此文件已分析並保存，不需要再次付費。','This document is already saved; no new paid analysis is needed.'));return
    options=labels(root);bank=st.selectbox(t('確認文件所屬銀行','Confirm the issuing bank'),list(options),index=None,format_func=lambda x:options[x],key='new_document_bank')
    day=st.text_input(t('文件發布日（選填，YYYY-MM-DD）','Publication date (optional, YYYY-MM-DD)'),key='new_document_date')
    url=st.text_input(t('原始來源網址（選填）','Source URL (optional)'),key='new_document_url')
    cap=st.number_input(t('本次模型請求上限','Maximum model requests'),min_value=1,max_value=engine.CAP,value=40,step=1,key='new_document_cap')
    st.caption(t('此為試行上限，費用依實際 token 用量。請勿上傳機密資料。若超出上限，保留已取得的結果，不自動重試。','Pilot request cap; cost depends on token usage. Do not upload confidential material. Partial runs are preserved without automatic retries.'))
    if st.button(t('開始新版分析','Start new analysis'),disabled=bank is None,key='new_document_submit'):
        if not os.getenv('OPENAI_API_KEY'):st.error(t('本機 API 金鑰未設定。','Local API key unavailable.'));return
        name=Path(upload.name).name
        if not raw or len(raw)>300*1024*1024 or not name:raise ValueError('Empty or oversized source')
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/name;p.write_bytes(raw)
            with st.spinner(t('正在讀取、篩選及比較歷史資訊…','Reading and comparing historical evidence…')):
                answer=workspace.ingest(root,p,bank,day.strip() or None,url.strip() or None,'gpt-6-luna',int(cap),engine.p.old.dispatch)
        if answer['status']=='SAVED_PROPOSALS':st.rerun()
        elif answer['status']=='ALREADY_PRESENT':st.success(t('文件已存在，未重新付費。','Document already exists; no new paid calls.'))
        else:
            st.warning(t('分析暫停；請保留結果並回傳，不要重新送出。','Analysis stopped. Return the preserved result; do not resend.'))
            if answer.get('artifact'):st.download_button(t('下載分析結果','Download results'),Path(answer['artifact']).read_bytes(),file_name='BankAI_App_New_Document_Results.zip')


def register_common(root, filename, raw, bank, day=None, url=None):
    """Free intake only; identical guard and storage as the common CLI."""
    from contextlib import closing
    from semantic_product_store import AREA, open_product
    from semantic_product_reader import prepare_workspace, register, status
    from semantic_pilot import worker_lock
    root=Path(root).resolve();name=Path(filename.replace('\\','/')).name
    if not name or name in ('.','..') or not 0<len(raw)<=300*1024*1024:
        raise ValueError('Invalid original name or size')
    if not (root/AREA).is_file():raise ValueError('Canonical product registry not installed; do not rebuild')
    h=hashlib.sha256(raw).hexdigest()
    with worker_lock(root/AREA),closing(open_product(root/AREA)) as db:
        prepare_workspace(db,root)
        existing=db.execute('SELECT issuer FROM document WHERE id=?',(h,)).fetchone()
        if existing:
            if existing[0]!=bank:raise ValueError('Original belongs to a different registered bank')
            return dict(status='ALREADY_IMPORTED',document_sha=h,paid_calls=0)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/name;path.write_bytes(raw)
            h=register(db,root,path,bank,'gpt-6-luna',day or None,url or None,quality_pilot=True)
        return dict(status='PLAN_SAVED',paid_calls=0,**{'plan':status(db,h)},document_sha=h)


def _state(row,t):
    read=row['reading']
    if read is None:return t('歷史匯入；完整閱讀未驗證','Historical import; full reading unverified')
    if read['reading_has_issues']:return t('需要來源核對','Source review required')
    if not read['reading_complete']:
        return t('閱讀規劃／未完成','Reading planned / incomplete')
    if row['pending'] and row['accepted_details']:return t('閱讀完成；已有成果，部分候選待確認','Reading complete; accepted evidence and pending candidates')
    if row['pending']:return t('閱讀完成；候選待確認','Reading complete; candidates pending')
    return t('閱讀完成；目前無待確認候選','Reading complete; no pending candidates')


def verified_original(root,row):
    """Retrieve only the actual hash-bound original, not an analysis archive."""
    import zipfile
    root=Path(root).resolve();path=(root/row['path'].replace('\\','/')).resolve()
    if not path.is_relative_to(root) or not path.is_file():raise ValueError('Original source file unavailable')
    if path.suffix.lower()=='.zip':
        with zipfile.ZipFile(path) as z:
            members=[x for x in z.infolist() if x.filename in ('original.pdf','original.html','original.htm','original.mhtml','original.mht','original.txt')]
            if len(members)!=1 or members[0].file_size>300*1024*1024:raise ValueError('Original archive member unavailable or oversized')
            raw=z.read(members[0]);name=row['name']
    else:
        if path.stat().st_size>300*1024*1024:raise ValueError('Original exceeds download limit')
        raw=path.read_bytes();name=path.name
    if hashlib.sha256(raw).hexdigest()!=row['document']:raise ValueError('Original source hash differs')
    return Path(name.replace('\\','/')).name,raw


def render_library(st,lang,root):
    from semantic_product_preview import registry_project,bank_filter,counts,BANK_LABELS
    from ui_pages import action
    t=lambda zh,en:zh if lang=='zh' else en
    v=registry_project(root);bank=bank_filter(st,lang,v);n=counts(v,bank)
    st.caption(t('共用產品資料庫的文件清冊；匯入不等於完成分析。','Shared product document inventory; import does not mean analysis complete.'))
    a,b=st.columns(2)
    a.metric(t('已匯入文件','Imported documents'),n['analyzed']);b.metric(t('支持有效資訊的來源','Sources supporting accepted evidence'),n['documents'])
    rows=[]
    for row in v['catalog']:
        if bank!='ALL' and row['bank']!=bank:continue
        pub=row['publication'] or {};date=pub.get('earliest') or row['fiscal_year'] or t('未確認','Unconfirmed')
        if pub.get('earliest') and pub.get('latest') and pub['earliest']!=pub['latest']:date=f"{pub['earliest']} – {pub['latest']}"
        rows.append({t('銀行','Bank'):BANK_LABELS.get(row['bank'],row['bank']),t('文件','Document'):row['name'],t('揭露日期／年度','Disclosure date / FY'):str(date),t('閱讀狀態','Reading status'):_state(row,t),t('有效細節','Accepted details'):row['accepted_details'],t('待確認候選','Pending candidates'):t('有','Yes') if row['pending'] else t('無','No'),t('來源網址','Source URL'):row['source_url'] or ''})
    st.dataframe(rows,hide_index=True,width='stretch')
    available=[r for r in v['catalog'] if bank=='ALL' or r['bank']==bank]
    if available:
        by={r['document']:r for r in available}
        selected=st.selectbox(t('選擇原始文件','Select original document'),list(by),index=None,format_func=lambda h:by[h]['name'],key='canonical_library_original')
        if selected and st.checkbox(t('核對並準備原始文件下載','Verify and prepare original download'),key='canonical_original_prepare_'+selected):
            try:
                name,raw=verified_original(root,by[selected]);st.download_button(t('下載原始文件','Download original'),raw,file_name=name,key='canonical_original_download_'+selected)
            except (ValueError,OSError,KeyError,zipfile.BadZipFile):st.warning(t('原始檔案目前無法驗證，未提供替代內容。','Original could not be verified; no substitute is offered.'))
    action(st,t('分析新文件','Analyze a new document'),'analyze','canonical_library_analyze',primary=True)


def render_common(st,lang,root):
    from semantic_product_preview import registry_project
    from ui_pages import _r5_header,action
    t=lambda zh,en:zh if lang=='zh' else en
    root=Path(root).resolve()
    _r5_header(st,lang,'分析文件','Analyze documents','登錄文件、受控分析與查看處理進度。','Register documents, run controlled analysis and inspect progress.')
    v=registry_project(root)
    st.info(t('登錄及規劃免費。新文件依每次明確授權的上限執行；結果待審，不會自動核准。既有診斷工作仍由原受控流程管理。','Registration and planning are free. Each confirmed new-document action has an explicit request limit; results remain subject to review. Existing diagnostic jobs stay under their original controls.'))
    for row in v['catalog']:
        read=row['reading']
        if read is None:continue
        with st.expander(row['name']):
            st.write(_state(row,t))
            st.caption(t('閱讀單位已處置：','Reading units disposed: ')+str(read['disposed_units'])+' / '+str(read['source_units']))
            st.caption(t('規劃閱讀批次：','Planned read batches: ')+str(read['planned_read_calls']))
            st.caption(t('已核對細節：','Accepted details: ')+str(row['accepted_details']))
            if row['pending']:st.caption(t('尚待核對的候選不計入有效成果。','Unreviewed candidates are not included in accepted results.'))
            render_run_controls(st,lang,root,row['document'])
    action(st,t('查看完整文件庫','View document library'),'library','canonical_analyze_library')
    upload=st.file_uploader(t('選擇原始文件','Choose original document'),type=['pdf','html','htm','mhtml','mht','txt'],key='canonical_upload')
    if upload is None:return
    raw=upload.getvalue();h=hashlib.sha256(raw).hexdigest()
    if h in v['analyzed_documents']:
        st.success(t('此原始文件已匯入；不會重新分析或收費。','Original already imported; no repeat analysis or charge.'));return
    options=labels(root)
    bank=st.selectbox(t('確認所屬銀行','Confirm bank'),list(options),index=None,format_func=lambda x:options[x],key='canonical_upload_bank')
    day=st.text_input(t('發布日期（選填，YYYY-MM-DD）','Publication date (optional, YYYY-MM-DD)'),key='canonical_upload_date')
    url=st.text_input(t('來源網址（選填）','Source URL (optional)'),key='canonical_upload_url')
    st.caption(t('登錄會保存原始文件及閱讀規劃，不觸發付費。請勿上傳機密資料。','Registration saves the original and plan without paid requests. Do not upload confidential documents.'))
    if st.button(t('免費登錄與規劃','Register and plan for free'),disabled=bank is None,key='canonical_upload_submit'):
        result=register_common(root,upload.name,raw,bank,day.strip(),url.strip())
        st.success(t('文件已保存；沒有派送 API。','Document saved; no API dispatch.'));st.rerun()


def render_run_controls(st,lang,root,h):
    from semantic_app_run import inspect,execute,export_result
    t=lambda zh,en:zh if lang=='zh' else en
    try:s=inspect(root,h)
    except Exception:
        st.warning(t('無法驗證分析狀態；未派送請求。','Analysis state could not be verified; no request sent.'));return
    reasons={'BACKEND_MANAGED':t('由既有受控流程管理','Managed by the existing controlled workflow'),'UNRESOLVED_DISPATCH':t('有未確認的派送，請先核對','Unresolved dispatch; reconcile first'),'SOURCE_REVIEW':t('需要來源核對','Source review required'),'DECISION_REVIEW':t('需要決策核對','Decision review required'),'QUALITY_REVIEW':t('品質審查已保存，待明確核對','Quality review saved; explicit review required'),'BUDGET_EXHAUSTED':t('已達授權上限','Authorization exhausted'),'NO_CANDIDATES':t('目前無可處理候選','No eligible candidates')}
    if s['stage']:
        names={'NEW_DOCUMENT_READ':t('閱讀原文','Read source'),'EVENT_GROUP':t('整合事件','Group events'),'EVENT_QUALITY':t('語意品質審查','Review semantic quality')}
        st.write(t('下一步：','Next step: ')+names[s['stage']])
        st.caption(t(f"首輪累計上限 {s['cap']} 次；已使用 {s['used']} 次。請求數不代表美元費用上限。",f"Initial cumulative cap {s['cap']}; used {s['used']}. Request count is not a dollar cap."))
        limit=1
        if s['stage']=='NEW_DOCUMENT_READ':
            maximum=min(10,s['cap']-2-s['used'])
            if maximum>1:limit=int(st.number_input(t('本次閱讀請求上限','Read requests this action'),min_value=1,max_value=maximum,value=1,step=1,key='app_limit_'+s['ticket']))
        approval_key=s['ticket']+'_'+str(limit)
        ok=st.checkbox(t(f'同意上述累計上限，並授權本次最多 {limit} 次付費請求',f'Accept this cumulative cap and authorize up to {limit} paid requests now'),key='app_grant_'+approval_key)
        if st.button(t('執行下一步','Execute next step'),disabled=not ok,key='app_step_'+approval_key):
            try:
                with st.spinner(t('處理中；請勿重複送出。','Processing; do not resubmit.')):execute(root,h,s['ticket'],confirmed=ok,max_attempts=limit)
            except Exception:
                st.error(t('處理停止。請保留收據並核對狀態，不要重送。','Processing stopped. Preserve receipts and reconcile; do not resend.'))
                return
            st.rerun()
    else:st.caption(reasons.get(s['reason'],t('暫停','Paused')))
    if st.checkbox(t('準備分析紀錄下載（免費）','Prepare analysis record download (free)'),key='app_export_'+h):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)/'result.zip';export_result(root,h,p);raw=p.read_bytes()
            st.download_button(t('下載分析紀錄','Download analysis record'),raw,file_name='BankAI_App_Analysis_'+h[:12]+'.zip',key='app_export_dl_'+h)
        except Exception:st.warning(t('無法匯出；保留本機原始紀錄。','Export unavailable; local records are preserved.'))
