"""Controlled new Analyze route. Production research results are unchanged."""
from pathlib import Path
import hashlib, os, sqlite3, tempfile, zipfile, re
import semantic_documents as workspace
import semantic_incremental as engine
from issuers import labels
from bankai_source_verification import records as source_records, eligible as source_eligible, presentation as source_presentation, analysis_state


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
    if analysis_state(row)=='PLANNED':return t('已規劃；尚未開始本輪分析','Planned; current analysis not started')
    if read['reading_has_issues']:return t('閱讀診斷待處理','Reading diagnostics pending')
    if not read['reading_complete']:
        return t('閱讀規劃／未完成','Reading planned / incomplete')
    if row['pending'] and row['accepted_details']:return t('閱讀完成；已有成果，部分候選待確認','Reading complete; accepted evidence and pending candidates')
    if row['pending']:return t('閱讀完成；候選待確認','Reading complete; candidates pending')
    return t('閱讀完成；目前無待確認候選','Reading complete; no pending candidates')


def verified_original(root,row):
    """Retrieve only the actual hash-bound original, not an analysis archive."""
    from semantic_product_store import original_bytes
    path=Path(row['path'].replace('\\','/'))
    name=Path(row['name'].replace('\\','/')).name if path.suffix.lower()=='.zip' else path.name
    return name,original_bytes(root,row['path'],row['document'])


def _safe_source(url,lang):
    from html import escape
    from urllib.parse import urlsplit
    if not url:return ''
    value=str(url)
    try:
        u=urlsplit(value);safe=u.scheme.lower() in ('http','https') and bool(u.netloc) and not any(ord(c)<32 for c in value)
    except ValueError:safe=False
    if not safe:return escape(value)
    return '<a class="sand-source" href="'+escape(value,quote=True)+'" target="_blank" rel="noopener noreferrer">'+('開啟來源' if lang=='zh' else 'Open source')+' ↗</a>'


def _library_date(row,t):
    pub=row['publication'] or {};date=pub.get('earliest') or row['fiscal_year'] or t('未確認','Unconfirmed')
    if pub.get('earliest') and pub.get('latest') and pub['earliest']!=pub['latest']:date=f"{pub['earliest']} – {pub['latest']}"
    return str(date)


def _editorial_library_table(rows,lang,selected=None):
    from html import escape
    e=lambda x:escape(str(x),quote=True)
    t=lambda zh,en:zh if lang=='zh' else en
    label=t('文件清單','Document inventory')
    header=''.join('<th scope="col">'+e(x)+'</th>' for x in (t('文件／銀行','Document / Bank'),t('揭露日期／年度','Disclosure / FY'),t('文件狀態','Document status')))
    body=[]
    for r in rows:
        body.append('<tr'+(' class="sand-selected"' if r['id']==selected else '')+'><td><strong>'+e(r['title'])+'</strong><span class="sand-meta">'+e(r['bank'])+'</span></td><td>'+e(r['date'])+'</td><td>'+e(r['source_state'])+'<span class="sand-meta">'+e(t('已核對細節','Accepted details'))+' '+e(r['accepted'])+' · '+e(t('待確認候選','Pending candidates'))+' '+e(t('有','Yes') if r['pending'] else t('無','No'))+'</span>'+_safe_source(r['url'],lang)+'</td></tr>')
    return '<div class="bankai-library-wrap" tabindex="0" role="region" aria-label="'+label+'"><table class="bankai-library-table" aria-label="'+label+'"><thead><tr>'+header+'</tr></thead><tbody>'+''.join(body)+'</tbody></table></div>'


def _section(st,number,title):
    from html import escape
    st.html('<h2 class="sand-section">'+escape(title)+'</h2>')


def _document_heading(st,title,meta):
    from html import escape
    st.html('<div class="sand-document-header"><div><div class="sand-doc-title">'+escape(title)+'</div><div class="sand-meta">'+escape(meta)+'</div></div></div>')


def _library_metadata(st,row,t,lang):
    from html import escape
    items=[(t('銀行','Bank'),row['bank']),(t('揭露日期／年度','Disclosure / FY'),row['date']),(t('文件狀態','Document status'),row['source_state']),(t('閱讀狀態','Reading status'),row['state']),(t('有效細節','Accepted details'),row['accepted']),(t('待確認候選','Pending candidates'),t('有','Yes') if row['pending'] else t('無','No'))]
    st.html('<dl class="sand-detail-list">'+''.join('<div><dt>'+escape(str(k))+'</dt><dd>'+escape(str(v))+'</dd></div>' for k,v in items)+'</dl>')
    if row['source_note']:st.caption(row['source_note'])
    if row['url']:st.html(_safe_source(row['url'],lang))


def render_library(st,lang,root):
    from semantic_product_preview import registry_project,bank_filter,counts,BANK_LABELS
    from ui_pages import action
    from prism_zh_tw import bank_label,file_label
    t=lambda zh,en:zh if lang=='zh' else en
    v=registry_project(root);audit=source_records(root,{r['document'] for r in v['catalog'] if source_eligible(r)})

    with st.container(key='sand_library_toolbar'):
        c1,c2,c3=st.columns([2.2,1,1.2])
        with c1:query=st.text_input(t('搜尋文件名稱','Search document names'),key='bk_library_query').strip().casefold()
        with c2:bank=bank_filter(st,lang,v)
        with c3:order=st.selectbox(t('排序','Sort'),['default','newest','oldest','name'],format_func=lambda k:{'default':t('原始順序','Original order'),'newest':t('日期：新到舊','Date: newest first'),'oldest':t('日期：舊到新','Date: oldest first'),'name':t('文件名稱','Document name')}[k],key='bk_library_sort')
    n=counts(v,bank)
    available=[r for r in v['catalog'] if (bank=='ALL' or r['bank']==bank) and (not query or query in r['name'].casefold() or query in file_label(r['name'],lang).casefold())]
    rows=[]
    for r in available:
        label,note=source_presentation(r,audit.get(r['document']),t)
        rows.append(dict(id=r['document'],bank=bank_label(r['bank'],BANK_LABELS.get(r['bank'],r['bank']),lang),title=file_label(r['name'],lang),date=_library_date(r,t),state=_state(r,t),source_state=label,source_note=note,accepted=r['accepted_details'],pending=r['pending'],url=r['source_url'] or ''))
    if order in ('newest','oldest'):
        known=[r for r in rows if re.match(r'^[0-9]{4}',r['date'])];unknown=[r for r in rows if r not in known];rows=sorted(known,key=lambda r:r['date'],reverse=order=='newest')+unknown
    elif order=='name':rows.sort(key=lambda r:r['title'].casefold())
    st.caption(t(f"符合篩選 {len(rows)} 份 · 此銀行範圍已匯入 {n['analyzed']} 份 · {n['documents']} 份支持有效證據",f"{len(rows)} matching · {n['analyzed']} imported in bank scope · {n['documents']} sources supporting accepted evidence"))
    if rows:
        by={r['document']:r for r in available};view={r['id']:r for r in rows}
        with st.container(key='sand_library_grid'):
            left,right=st.columns([2.05,1],gap='medium')
            # Choose in the left column, then use the same selected identifier for the preview.
            with left:
                _section(st,'01',t('文件清單','Document inventory'))
                if st.session_state.get('canonical_library_original') not in view and 'canonical_library_original' in st.session_state:del st.session_state['canonical_library_original']
                selected=st.selectbox(t('選擇原始文件','Select original document'),list(view),index=0,format_func=lambda h:view[h]['title'],key='canonical_library_original')
                st.html(_editorial_library_table(rows,lang,selected))
            with right:
                with st.container(key='sand_document_detail'):
                    _section(st,'02',t('文件詳情','Document details'))
                    if selected in by:
                        row=view[selected];_document_heading(st,row['title'],row['bank']);_library_metadata(st,row,t,lang)
                        if st.checkbox(t('核對並準備原始文件下載','Verify and prepare original download'),key='canonical_original_prepare_'+selected):
                            try:
                                name,raw=verified_original(root,by[selected]);st.download_button(t('下載原始文件','Download original'),raw,file_name=name,key='canonical_original_download_'+selected)
                            except (ValueError,OSError,KeyError,zipfile.BadZipFile):st.warning(t('原始檔案目前無法驗證，未提供替代內容。','Original could not be verified; no substitute is offered.'))
    else:st.info(t('沒有符合搜尋條件的文件。','No matching documents.'))
    action(st,t('分析新文件','Analyze a new document'),'analyze','canonical_library_analyze')


def _workflow_html(lang):
    from html import escape
    steps=[('登錄原始文件','保存原件及免費閱讀規劃','Register original','Save original and free reading plan'),('閱讀與辨識','依原文辨識人工智慧資訊','Read and identify','Identify AI disclosures from the source'),('證據配對','與既有資料比較並審查','Compare evidence','Compare existing records and review'),('核對與整合','通過核對後才形成正式成果','Verify and integrate','Only verified results become accepted evidence')]
    return '<div class="sand-workflow">'+''.join(f'<div class="sand-step"><span class="sand-step-number">{i}</span><div><strong>{escape(z if lang=="zh" else e)}</strong><small>{escape(zz if lang=="zh" else ee)}</small></div></div>' for i,(z,zz,e,ee) in enumerate(steps,1))+'</div>'


def _reading_progress_html(read,lang):
    from html import escape
    a,b=read['disposed_units'],read['source_units'];ratio=min(100,max(0,100*a/b)) if b>0 else 0
    title='已處理閱讀單元' if lang=='zh' else 'Reading units processed'
    # This measures reading-unit disposition only, never overall analysis completion.
    if b<=0:return '<div class="sand-meta">'+escape(title)+': '+escape(str(a))+' / '+escape(str(b))+'</div>'
    return f'<div class="sand-progress-copy"><span>{escape(title)}</span><b>{a} / {b}</b></div><div class="sand-progress" role="progressbar" aria-label="{escape(title,quote=True)}" aria-valuenow="{ratio:.2f}" aria-valuemin="0" aria-valuemax="100"><span style="width:{ratio:.2f}%"></span></div>'


def render_common(st,lang,root):
    from semantic_product_preview import registry_project
    from ui_pages import _r5_header,action
    from prism_zh_tw import file_label,bank_label
    t=lambda zh,en:zh if lang=='zh' else en
    root=Path(root).resolve()
    _r5_header(st,lang,'分析文件','Analyze documents','登錄文件、受控分析與查看處理進度。','Register documents, run controlled analysis and inspect progress.')
    v=registry_project(root);audit=source_records(root,{r['document'] for r in v['catalog'] if source_eligible(r)})
    with st.container(key='sand_analysis_grid'):
        work_col,upload_col=st.columns([1.65,1],gap='large')
        with upload_col:
            with st.container(key='sand_upload'):
                _section(st,'',t('登錄新文件','Register a document'))
                st.caption(t('支援 PDF、HTML、MHTML 與文字檔。','PDF, HTML, MHTML and text files.'))
                _render_common_upload(st,lang,root,v)
                st.caption(t('登錄與規劃免費。付費分析須先取得專案擁有人授權。','Registration and planning are free. Paid analysis requires Project Owner approval.'))
                with st.expander(t('分析流程','Analysis workflow')):
                    st.html(_workflow_html(lang))
    with work_col,st.container(key='sand_workspace'):
        _section(st,'',t('文件處理進度','Document progress'))
        work={r['document']:r for r in v['catalog'] if r['reading'] is not None}
        st.caption(t(f'{len(work)} 份文件具有閱讀紀錄；選擇文件查看實際進度及下一步。',f'{len(work)} documents have reading records; select one to see actual progress and next actions.'))
        if work:
            if st.session_state.get('sand_analysis_document') not in work and 'sand_analysis_document' in st.session_state:del st.session_state['sand_analysis_document']
            selected=st.selectbox(t('選擇處理中的文件','Select document'),list(work),format_func=lambda h:file_label(work[h]['name'],lang),key='sand_analysis_document')
            row=work[selected];read=row['reading']
            _document_heading(st,file_label(row['name'],lang),bank_label(row['bank'],row['bank'],lang))
            receipt=audit.get(selected)
            label,note=source_presentation(row,receipt,t)
            st.write(label)
            if note:st.caption(note)
            st.html(_reading_progress_html(read,lang))
            with st.expander(t('閱讀與分析紀錄','Reading and analysis record'),expanded=False):
                st.write(_state(row,t))
                if receipt and receipt.get('visual_note'):
                    st.caption(receipt['visual_note']['zh' if lang=='zh' else 'en'])
                if receipt:st.caption(t('來源核對不代表完整分析或所有候選已審查。','Source verification does not imply full analysis or review of every candidate.'))
            st.caption(t('規劃閱讀批次：','Planned read batches: ')+str(read['planned_read_calls']))
            if read['pages_requiring_visual_check']:
                pages=', '.join(str(page) for page in read['pages_requiring_visual_check'])
                st.warning(t('以下 PDF 頁面未擷取到文字，請核對原件：','Check the original PDF pages without extracted text: ')+pages)
            if read['reviewed_partial_slots']:
                st.caption(t('已保留部分閱讀的未核准主張：','Reviewed reading units with withheld claims: ')+str(read['reviewed_partial_slots']))
            st.caption(t('已核對細節：','Accepted details: ')+str(row['accepted_details']))
            queue=row.get('candidate_queue')
            if queue is not None:
                st.caption(t(f"原始候選 {queue['total']}：已接受 {queue['accepted']}、已排除 {queue['excluded']}、保留待審 {queue['held']}、待規劃 {queue['plannable']}（未確認可派送）、其他尚未決策 {queue['other_unresolved']}。",f"Original candidates {queue['total']}: accepted {queue['accepted']}, excluded {queue['excluded']}, held {queue['held']}, eligible for planning {queue['plannable']} (not dispatch-verified), other unresolved {queue['other_unresolved']}."))
            if row['pending']:st.caption(t('尚待核對的候選不計入有效成果。','Unreviewed candidates are not included in accepted results.'))
            render_run_controls(st,lang,root,row['document'])
    action(st,t('查看完整文件庫','View document library'),'library','canonical_analyze_library')


def _render_common_upload(st,lang,root,v):
    t=lambda zh,en:zh if lang=='zh' else en
    upload=st.file_uploader(t('選擇原始文件','Choose original document'),type=['pdf','html','htm','mhtml','mht','txt'],key='canonical_upload')
    if upload is None:return
    raw=upload.getvalue();h=hashlib.sha256(raw).hexdigest()
    if h in v['analyzed_documents']:
        st.success(t('此原始文件已匯入；不會重新分析或收費。','Original already imported; no repeat analysis or charge.'));return
    from prism_zh_tw import bank_label
    options=labels(root)
    bank=st.selectbox(t('確認所屬銀行','Confirm bank'),list(options),index=None,format_func=lambda x:bank_label(x,options[x],lang),key='canonical_upload_bank')
    day=st.text_input(t('發布日期（選填，YYYY-MM-DD）','Publication date (optional, YYYY-MM-DD)'),key='canonical_upload_date')
    url=st.text_input(t('來源網址（選填）','Source URL (optional)'),key='canonical_upload_url')
    st.caption(t('登錄會保存原始文件及閱讀規劃，不觸發付費。請勿上傳機密資料。','Registration saves the original and plan without paid requests. Do not upload confidential documents.'))
    if st.button(t('免費登錄與規劃','Register and plan for free'),disabled=bank is None,key='canonical_upload_submit'):
        result=register_common(root,upload.name,raw,bank,day.strip(),url.strip())
        st.success(t('文件已保存；沒有派送 API。','Document saved; no API dispatch.'));st.rerun()


def render_run_controls(st,lang,root,h):
    from semantic_app_run import (authorize_next_group, authorize_supplement, execute, export_result, inspect,
                                  local_reviewer, owner_dispatch_allowed, prepare_supplement, recover_receipt)
    t=lambda zh,en:zh if lang=='zh' else en
    try:s=inspect(root,h)
    except Exception:
        st.warning(t('無法驗證分析狀態；未派送請求。','Analysis state could not be verified; no request sent.'));return
    reasons={
        'CONTEXT_LIMIT_REVIEW':t('下一批完整請求超過容量限制；候選及已接受資訊均保留，尚未派送。','The next full request exceeds capacity. Candidates and accepted evidence are retained; no request sent.'),
        'BACKEND_MANAGED':t('由既有受控流程管理','Managed by the existing controlled workflow'),
        'UNRESOLVED_DISPATCH':t('有未確認的派送，請先核對','Unresolved dispatch. Reconcile before continuing.'),
        'SOURCE_REVIEW':t('閱讀流程仍有待處理的診斷；來源核對紀錄另列。','Reading workflow has unresolved diagnostics; source verification is recorded separately.'),
        'DECISION_REVIEW':t('需要決策核對','Decision review required'),
        'QUALITY_REVIEW':t('品質審查已保存，等待原文核對','Quality review saved. Original source review is required.'),
        'SUPPLEMENT_REVIEW':t('有待核對的補充閱讀','Supplemental reading requires review'),
        'BUDGET_EXHAUSTED':t('已達規劃的請求上限','Planned request limit reached'),
        'NO_CANDIDATES':t('目前無可處理候選','No eligible candidates'),
        'COMPLETE':t('目前沒有下一批可處理的候選','No eligible candidate batches remain'),
    }
    if s.get('visual_pending'):
        with st.expander(t('閱讀範圍與限制','Reading scope and limitations'), expanded=False):
            st.caption(t('分析引擎仍保留原始視覺診斷；續跑僅限文字層候選及審查，並不等於完整視覺擷取。', 'The engine retains its original visual diagnostics. Continuation covers text-layer proposals and review only, not full visual extraction.'))
    if s.get('atomization_pending'):
        st.warning(t(f"另有 {s['atomization_pending']} 項候選需要拆分原文。其資訊仍待審，不因其他候選續跑而核准；補讀須另行授權。",
                     f"{s['atomization_pending']} candidates still require source atomization. Other batches do not approve these holds; supplemental reading needs its own authorization."))
    if s['stage']:
        names={'NEW_DOCUMENT_READ':t('閱讀原文','Read source'),'EVENT_GROUP':t('整合事件','Group events'),
               'EVENT_QUALITY':t('語意品質審查','Review semantic quality'),
               'SUPPLEMENT_READ':t('補讀指定原文','Read the frozen supplemental window')}
        st.write(t('下一步：','Next step: ')+names[s['stage']])
        st.caption(t(f"已使用 {s['used']} 次。規劃的累計上限為 {s['cap']} 次請求。",
                     f"Requests used: {s['used']}. Total planned request limit: {s['cap']}."))
        permitted=owner_dispatch_allowed(s)
        if not permitted:
            st.caption(t('這份確切請求仍需專案擁有人核准費用。','Project Owner spending approval is required for this exact request.'))
        ok=st.checkbox(t('確認執行這份已獲費用核准的請求','Confirm this spending-approved request'),
                       disabled=not permitted,key='app_grant_'+s['ticket'])
        if st.button(t('執行下一步','Execute next step'),disabled=not permitted or not ok,key='app_step_'+s['ticket']):
            try:
                    with st.spinner(t('處理中；請勿重複送出。','Processing; do not resubmit.')):execute(root,h,s['ticket'],confirmed=ok)
            except Exception:
                st.error(t('處理停止。請保留收據並核對狀態，不要重送。','Processing stopped. Preserve receipts and reconcile; do not resend.'))
                return
            st.rerun()
    elif s['reason'] in ('RECEIPT_RECOVERY','QUALITY_RECOVERY'):
        if s['reason']=='QUALITY_RECOVERY':
            st.caption(t('品質回應使用了可核對的上一份請求編號。復原後仍須原文審查。',
                         'The quality response used its verified parent reference. Source review follows recovery.'))
        if st.button(t('從已儲存的收據繼續（免費）','Recover saved receipt (free)'), key='app_recover_'+s['ticket']):
            try:
                recover_receipt(root,h,s['ticket'])
            except (ValueError, OSError, RuntimeError, sqlite3.Error):
                st.error(t('復原已停止。請核對已儲存的收據。','Recovery stopped. Check the saved receipt.'))
                return
            st.rerun()
    elif s['reason']=='QUALITY_ERROR':
        message={
            'SCHEMA':t('品質回應的資料格式不符。','The quality response has an invalid data structure.'),
            'REFERENCES':t('品質回應的來源或目標引用無法完整核對。','The quality response has unverified source or target references.'),
            'PROVIDER_STOPPED':t('模型供應者未完成回應。','The provider did not complete the response.'),
        }
        st.warning(message.get(s['issue'],t('品質回應的帳本紀錄需要核對。','The quality journal requires review.')))
    elif s['reason']=='QUALITY_REVIEW' and local_reviewer():
        render_source_review(st,t,root,h,s['ticket'])
    elif s['reason']=='SUPPLEMENT_PREPARE':
        if st.button(t('準備補讀原文（免費）','Prepare supplemental source window (free)'),key='app_prepare_'+s['ticket']):
            try:
                prepare_supplement(root,h,s['ticket'])
            except (ValueError, OSError, RuntimeError, sqlite3.Error):
                st.error(t('補讀上下文需要核對。','The supplemental source context requires review.'))
                return
            st.rerun()
    elif s['reason'] in ('CONTINUATION_AVAILABLE','SUPPLEMENT_AVAILABLE'):
        supplement=s['reason']=='SUPPLEMENT_AVAILABLE'
        st.caption(t('本次只規劃一個已保存的補讀請求。','This plan covers one saved supplemental request.') if supplement
                   else t('下一批包含群組與品質檢查各一次。','The next batch includes one grouping request and one quality check.'))
        st.caption(t('儲存上限只會保留規劃。付費派送仍須經專案擁有人核准。',
                     'Saving the limit records the plan. Paid dispatch still requires Project Owner approval.'))
        text_only=bool(s.get('visual_pending')) and not supplement
        ok=st.checkbox(t('確認僅處理文字層候選及本次請求上限','Confirm text-layer candidates only and this request limit') if text_only else t('確認這份規劃的請求上限','Confirm the request limit for this plan'),
                       key='app_continuation_grant_'+s['ticket'])
        if st.button(t('儲存補讀上限','Save supplement limit') if supplement
                     else t('儲存下一批請求上限','Save next batch request limit'), disabled=not ok,
                     key='app_continuation_'+s['ticket']):
            try:
                action=authorize_supplement if supplement else authorize_next_group
                if supplement:action(root,h,s['ticket'],confirmed=ok)
                else:action(root,h,s['ticket'],confirmed=ok,text_layer_only=text_only)
            except (ValueError, OSError, RuntimeError, sqlite3.Error):
                st.error(t('無法儲存請求上限。請核對目前分析狀態。','The request limit could not be saved. Check the current analysis state.'))
                return
            st.rerun()
    else:st.caption(reasons.get(s['reason'],t('暫停','Paused')))
    if local_reviewer() and st.checkbox(t('準備原始分析紀錄下載（免費）','Prepare raw analysis records (free)'),key='app_export_'+h):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)/'result.zip';export_result(root,h,p);raw=p.read_bytes()
            st.download_button(t('下載分析紀錄','Download analysis record'),raw,file_name='BankAI_App_Analysis_'+h[:12]+'.zip',key='app_export_dl_'+h)
        except Exception:st.warning(t('無法匯出；保留本機原始紀錄。','Export unavailable; local records are preserved.'))


def render_source_review(st,t,root,h,ticket):
    from semantic_app_run import apply_source_review, source_review_packet
    try:
        review=source_review_packet(root,h,ticket)
    except (ValueError, OSError, RuntimeError, sqlite3.Error):
        st.warning(t('原文審查資料無法核對。','The source review packet could not be verified.'))
        return
    with st.expander(t('本機原文審查','Local source review')):
        st.caption(t('請核對原文件、候選範圍及每項品質判斷。原文件可從文件庫下載。',
                     'Check the original document, candidate scope and each quality verdict. The original is available in the Document Library.'))
        for target in review['targets']:
            st.text(f"{target['kind']} / {target['modality']} — {target['statement']}")
            st.text(target['verdict']+' — '+target['reason'])
            if target.get('local_hold'):
                st.warning(t('本機原文審查保留待審：','Local source-review hold: ')+target['local_hold'])
            elif target.get('selected_claims'):
                st.caption(t('此筆事實的精確引用（下方保留完整上下文）','Counted claim excerpts (full context below)'))
                for quote in target['selected_claims']:st.text(quote)
            for source in target['sources']:
                if source['locator']:st.caption(source['locator'])
                st.text(source['quote'])
        if review['requires_adjudication']:
            st.warning(t('有被要求重新判斷的候選，須先裁決。','A held candidate requires separate adjudication.'))
            return
        note=st.text_area(t('記錄原文核對依據','Record the basis of the original-source review'),
                          max_chars=1000,key='app_review_note_'+ticket)
        confirmed=st.checkbox(t('我已核對原件及這份收據的資料範圍','I reviewed the original and the scope of this receipt'),
                              key='app_review_confirm_'+ticket)
        if st.button(t('套用已核對的產品審查','Apply verified product review'),
                     disabled=not confirmed or not note.strip(),key='app_review_apply_'+ticket):
            try:
                apply_source_review(root,h,ticket,review['receipt_sha'],note,confirmed=confirmed)
            except (ValueError, OSError, RuntimeError, sqlite3.Error):
                st.error(t('審查未能套用，請重新核對狀態。','The review could not be applied. Refresh and check its status.'))
                return
            st.rerun()
