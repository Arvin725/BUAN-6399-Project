"""Current BankAI production views; historical M4 presentation is test-only.

The application retains historical read-only diagnostics and formal research
workflows. The active analysis route uses the compact engine exclusively.
"""
from __future__ import annotations

from pathlib import Path
from contextlib import closing
from datetime import date
from collections import Counter
from html import escape as _escape
from tracking import _readonly, _read_snapshots, read_report
from identity import resolve, alias_review_candidates, POLICY_VERSION
from analytics import ROOT, DEFAULT_DB, read_dataset, analyze
from jobs import list_jobs
from retrieval import configured_sec_contact
from ui_components import kpis, page_heading, section_heading, distribution_html, load_style
from workspace import Workspace
from models import sha256
from issuers import SPONSOR_COHORT

def _valid_sec_contact(value):
    import re
    return bool(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',value or ''))

PAGES={
 'overview':('研究總覽','Dashboard'), 'analyze':('分析文件','Analyze Documents'),
 'results':('研究洞察','Research Insights'), 'library':('文件庫','Document Library'),
 'review':('研究審核','Research Review'), 'diagnostics':('設定與診斷','Settings & Diagnostics')}

MAIN_PAGES=('results','analyze','library')

ADVANCED_PAGES=('review','diagnostics')

def context(db=DEFAULT_DB,root=ROOT,cutoff=None):
    cutoff=cutoff or date.today().isoformat()
    ds=read_dataset(db,cutoff,root)
    return ds,analyze(ds)

def diagnostics(db=DEFAULT_DB,root=ROOT,cutoff=None):
    with closing(_readonly(db)) as con:
        integrity=[r[0] for r in con.execute('PRAGMA integrity_check')]
        fk=len(list(con.execute('PRAGMA foreign_key_check')))
        raw_issuers=Counter(i.bank_name for _,_,_,b,_ in _read_snapshots(con) for i in b.initiatives)
        issuer_inventory=[{'raw_name':name,'issuer_key':resolve(name).key,'canonical_name':resolve(name).label,'status':resolve(name).status,'initiative_records':n} for name,n in sorted(raw_issuers.items(),key=lambda p:str(p[0]))]
    report=read_report(db,cutoff)
    jobs=list_jobs(db=db,limit=1000)
    docs=[{k:d.get(k) for k in ('filename','file_sha256','publication_date','parser_status','job_status','blocked','job_id','revision_id')} for d in report['documents']]
    return {'integrity':integrity,'foreign_key_violations':fk,'job_statuses':dict(Counter(j['status'] for j in jobs)),
            'documents':docs,'snapshot_id':report['snapshot_id'],'report_id':report['report_id'],
            'versions':{'tracking':report['tracking_version'],'semantics':report['semantic_policy_version']},
            'job_count':len(jobs),'jobs':jobs,'issuer_identity':{'policy_version':POLICY_VERSION,'inventory':issuer_inventory,'possible_aliases_for_review':alias_review_candidates(raw_issuers)}}

def tr(lang,zh,en):return en if lang=='en' else zh

def anchors(st,items):
    for a in items:
        st.caption(a['filename']+' · '+a['source_locator']+' · '+str(a.get('publication_date') or 'Unknown'));st.write(a['selected_quote']);st.caption(a['file_sha256']+' · '+a['evidence_id'])
        if a.get('source_flags'):st.warning(str(a['source_flags']))

def go(st,page,**state):
    st.session_state['m4_nav']='results' if page=='overview' else page
    for k,v in state.items():st.session_state[k]=v

def action(st,label,page,key,*,primary=False,**state):
    st.button(label,key=key,on_click=go,args=(st,page),kwargs=state,width='stretch',type='primary' if primary else 'secondary')

def style(st):
    load_style(st)

_R5_LABELS={
 'POSITIVE':('正向價值成果','Positive value'), 'NEGATIVE':('負向成果','Negative value'), 'MIXED':('混合成果','Mixed value'), 'NEUTRAL':('未改善','Neutral'), 'PROGRESS_ONLY':('僅執行進展','Progress only'), 'NO_PUBLIC_SIGNAL':('指定範圍內無公開成果','No public signal in reviewed scope'), 'UNKNOWN':('證據不足','Unknown'), 'NOT_YET_EVALUABLE':('尚未到評估時間','Not yet evaluable'), 'SEARCH_INCOMPLETE':('搜尋未完成','Search incomplete'), 'COMPLETE_DECLARED_SCOPE':('指定範圍搜尋完成','Declared scope complete'), 'MATURE':('觀察期已屆滿','Mature'),
 'COMMITMENT':('原始承諾','Commitment'),'DEPLOYMENT':('部署紀錄','Deployment record'),'CAPABILITY':('功能','Capability'),'ADOPTION':('採用','Adoption'),'OPERATIONAL_VALUE':('營運價值','Operational value'),'FINANCIAL_VALUE':('財務價值','Financial value'),'ADVERSE_EVENT':('不利事件','Adverse event'),'CONTEXT':('背景資訊','Context'),'AMBIGUOUS':('尚待分類','Ambiguous'),
 'PROSPECTIVE':('未來承諾','Prospective'),'OBSERVED':('已觀察','Observed'),'CONDITIONAL':('條件式','Conditional'),'UNCLEAR':('不明','Unclear'),
 'PREPARED':('待授權','Prepared'),'PAUSED':('已暫停','Paused'),'RUNNING':('執行中','Running'),'PRELIMINARY':('擷取完成，待審核','Extraction complete; unreviewed'),'FAILED':('失敗','Failed'),'INVALID':('無效','Invalid'),'QUEUED':('等待執行','Queued'),
 'CANDIDATE':('待核對','Candidate'),'CONFIRMED':('已核對','Confirmed'),'EXCLUDED':('已排除','Excluded'),'PENDING':('待核對','Pending'),'SUPPORTED':('已支持','Supported'),'REJECTED':('已排除','Rejected'),
 'SAME':('同一計畫','Same initiative'),'RELATED':('相關計畫','Related initiative'),'DIFFERENT':('不同計畫','Different initiative'),'UNRESOLVED':('未確認','Unresolved'),'DIRECT':('直接範圍','Direct scope'),'PARTIAL':('部分範圍','Partial scope'),'INITIATIVE':('計畫層級','Initiative-level'),'CONTEXTUAL':('背景關聯','Contextual'),'EXPLICIT':('明確歸因','Explicit attribution'),'SUPPORTED_TREND':('有證據的趨勢','Supported trend'),'CONTEXT_ONLY':('僅背景','Context only'),
 'FILING':('申報文件','Filing'),'ANNUAL_REPORT':('年報','Annual report'),'INVESTOR_DECK':('投資人簡報','Investor presentation'),'EARNINGS_TRANSCRIPT':('財報會議逐字稿','Earnings transcript'),'PRESS_RELEASE':('官方新聞稿','Press release'),'OFFICIAL_METADATA':('官方日期紀錄','Official metadata'),'OTHER':('其他','Other'),
 'specificity':('目標具體程度','Specificity'),'success_metric':('成功衡量指標','Success metric'),'timeframe':('期限明確程度','Timeframe'),'rollout':('推出策略','Rollout'),'governance':('治理機制','Governance'),'tracking':('追蹤機制','Tracking'),
 'RESEARCH_SOURCE':('研究來源','Research source'),'OUTSIDE_WINDOW':('觀察期間外','Outside window'),'INVENTORY_ONLY':('僅清冊','Inventory only'),'NON_RESEARCH_CONTENT':('非研究內容','Non-research content'),
 'PILOT_ONLY':('僅試行','Pilot only'),'PHASED':('分階段','Phased'),'ALL_AT_ONCE':('一次推出','All at once'),'NOT_STATED':('未揭露','Not stated')}

def _r5_label(lang,key):
    if key is None:return tr(lang,'未確認','Unresolved')
    if key in _R5_LABELS:return tr(lang,*_R5_LABELS[key])
    return str(key)

def _r5_fact_label(lang,fact):
    from research_archive import fact_display_label
    return fact_display_label(fact,lang) if fact.kind=='DEPLOYMENT' else _r5_label(lang,fact.kind)


def _r5_go_revision(st,m):
    st.session_state['r5_revision']=m['id'];st.rerun()

def _r5_active(st,ws):
    rows=ws.revisions();ids=[r['id'] for r in rows]
    if not ids:return None
    selected=st.session_state.get('r5_revision')
    if selected not in ids: selected=ids[0];st.session_state['r5_revision']=selected
    return ws.revision(selected)

def _r5_header(st,lang,zh,en,desc_zh,desc_en):
    page_heading(st,tr(lang,zh,en),tr(lang,desc_zh,desc_en),tr(lang,'新版研究工作區','RESEARCH WORKSPACE · R5'))

def _r5_snapshot_picker(st,lang,ws):
    t=lambda z,e:tr(lang,z,e);revisions=ws.revisions()
    if not revisions:return
    by={x['id']:x for x in revisions};ids=list(by);current=st.session_state.get('r5_revision',ids[0]);current=current if current in ids else ids[0]
    choice=st.selectbox(t('研究版本','Research revision'),ids,index=ids.index(current),format_func=lambda x:by[x]['created_at'][:19].replace('T',' ')+' · '+str(by[x]['commitments'])+' '+t('筆承諾','commitments'),key='r5_revision_select_'+current)
    st.session_state['r5_revision']=choice

def _r5_assemble(st,lang,ws,cutoff):
    t=lambda z,e:tr(lang,z,e);complete=[r for r in ws.jobs() if r['status']=='PRELIMINARY'];cases=[r for r in ws.cases() if 'report' in r]
    from candidate_intake import Intake
    intake=Intake(ws.root);complete+=intake.choices()
    if not complete:st.info(t('請先完成至少一個新版分析工作。','Complete at least one new analysis job first.'));return
    def label(row):
        return str(row['documents'])+' '+t('份文件','documents')+' · '+(t('候選待審','Candidate intake') if row.get('kind') else row['job_id'][-8:])
    active=_r5_active(st,ws)
    if active:
        m=active[0];available=[j for j in complete if j['key'] not in m['job_keys'] and not set(j['source_hashes']) & {x.file_sha256 for x in active[1].sources}]
        if available:
            with st.expander(t('加入新完成的補充分析','Add completed supplemental analyses')):
                by={j['key']:j for j in available}
                more=st.multiselect(t('補充分析工作','Additional analysis jobs'),list(by),format_func=lambda k:label(by[k]),key='r5_extend_'+m['id'])
                st.caption(t('保留既有來源及審核，重新檢查受新證據影響的搜尋狀態。','Preserve existing source decisions and reopen searches affected by new evidence.'))
                if st.button(t('加入研究版本','Extend research revision'),key='r5_extend_button',disabled=not more):_r5_go_revision(st,ws.extend(m['id'],more))
    with st.expander(t('建立新版研究版本','Assemble research revision'),expanded=not bool(ws.revisions())):
        by={r['key']:r for r in complete};cb={r['id']:r for r in cases}
        keys=st.multiselect(t('已完成分析（同一文件只選一個版本）','Completed analyses (one revision per source)'),list(by),format_func=lambda k:label(by[k]),key='r5_assembly_jobs')
        cs=st.multiselect(t('搜尋及官方日期紀錄','Search and official date records'),list(cb),format_func=lambda k:ws.issuer_labels().get(cb[k]['report']['issuer_id'],cb[k]['report']['issuer_id'])+' · '+k[-8:],key='r5_assembly_cases')
        cohort=st.multiselect(t('正式研究銀行範圍','Research cohort'),list(ws.issuer_labels()),default=[k for k in SPONSOR_COHORT if k in ws.issuer_labels()],format_func=ws.issuer_labels().get,key='r51_cohort')
        st.caption(t('預設為原四家 Sponsor 研究銀行；可自由選擇其他銀行，研究範圍不限制文件匯入。','Defaults to the four-bank sponsor cohort; select other banks freely. The cohort does not restrict document imports.'))
        st.caption(t('建立新版本不會沿用舊審核。原始證據與歷史版本均保留。','New revisions do not inherit old approvals. Original evidence and earlier revisions remain intact.'))
        if st.button(t('建立研究版本','Create research revision'),key='r5_assemble',disabled=not keys or not cohort,type='primary'):
            _r5_go_revision(st,ws.assemble(keys,cs,date.fromisoformat(cutoff),cohort=cohort))

def _r5_overview(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e);ws=Workspace(root);jobs=ws.jobs();rows=ws.originals();active=_r5_active(st,ws)
    _r5_header(st,lang,'研究總覽','Research overview','追蹤公開承諾、後續價值及研究涵蓋範圍。','Track public commitments, subsequent value and research coverage.')
    covered={h for j in jobs if j['status']=='PRELIMINARY' for h in j.get('source_hashes',[])};original={r['file_sha256'] for r in rows}
    n=len(active[1].commitments) if active else 0;eligible=active[4]['primary']['eligible_n'] if active else 0
    kpis(st,[('blue',t('原始文件','Registered originals'),len(rows),t('原始研究資料','Original research corpus'),'file'),('teal',t('已完成新版擷取','R2 originals scanned'),len(original&covered),t('未代表已正式核對','Not formal approval'),'check'),('purple',t('新版承諾','New commitments'),n,t('所選研究版本','Selected research revision'),'target'),('amber',t('正式統計樣本','Eligible research sample'),eligible,t('12 個月、投資人揭露','12 months · investor disclosure'),'chart')])
    if not active:
        st.info(t('目前尚無新版研究版本。舊版 研究紀錄仍保留於歷史資料，不納入新版統計。','No R1–R4 research revision yet. Historical results are preserved separately and excluded from new statistics.'))
        action(st,t('開始新版文件分析','Analyze documents'),'analyze','r5_overview_start',primary=True);return
    m,s,spec,d,stats=active
    st.caption(t('研究截止日：','Research cutoff: ')+m['cutoff'])
    if 'cohort_issuers' in m:st.caption(t('正式研究範圍：','Research cohort: ')+', '.join(ws.issuer_labels().get(k,k) for k in m['cohort_issuers']))
    if not eligible:st.warning(t('尚無合格研究樣本；不顯示虛構成果比例。','No eligible research sample; no outcome rate is estimated.'))
    else:st.metric(t('正向價值成果揭露比例','Positive value disclosure rate'),f"{stats['primary']['rate']:.1%}",help=t('不是投資成功率。','Not an investment success rate.'))
    a,b=st.columns(2)
    with a:
        st.subheader(t('12 個月成果分布','12-month outcome distribution'))
        counts=stats['sample_flow_12']['outcomes'];chart=distribution_html([(_r5_label(lang,k),v,'teal' if k=='POSITIVE' else 'amber' if k in {'UNKNOWN','MIXED'} else 'slate') for k,v in counts.items()])
        if chart:st.html(chart)
        else:st.info(t('此版本沒有承諾。','No commitments in this revision.'))
    with b:
        st.subheader(t('研究涵蓋範圍','Research coverage'));cov=stats['original_source_coverage']
        for key,label in [('registered_originals',t('原始文件','Registered')),('scanned_originals',t('已納入新版擷取','Scanned')),('reviewed_originals',t('完整來源審核','Reviewed'))]:st.metric(label,cov.get(key,0))
    st.subheader(t('六項執行特徵與成果','Execution characteristics and outcomes'))
    metrics=[]
    for f in stats['primary']['features']:
        for cell in f['cells']:
            metrics.append({t('特徵','Feature'):_r5_label(lang,f['feature']),t('分組','Level'):_r5_label(lang,cell['level']),t('樣本數','N'):cell['n'],t('正向筆數','Positive'):cell['positive_n'],t('正向比例','Rate'):None if cell['rate'] is None else round(cell['rate']*100,2)})
    st.dataframe(metrics,hide_index=True,width='stretch')
    with st.expander(t('敏感度分析','Sensitivity analysis')):
        names={'24_month':t('24 個月','24 months'),'mixed_as_positive':t('混合成果視為正向','Mixed as positive'),'mixed_as_nonpositive':t('混合成果視為非正向','Mixed as nonpositive'),'broader_source_signal':t('納入新聞稿','Broader sources'),'direct_or_supported_trend':t('納入支持趨勢','Supported trend'),'adoption_or_positive_value':t('採用或正向價值','Adoption or positive value'),'matched_12':t('共同樣本 12 個月','Matched 12 months'),'matched_24':t('共同樣本 24 個月','Matched 24 months')}
        st.dataframe([{t('分析','Analysis'):label,t('樣本數','N'):stats['sensitivity'][k]['eligible_n'],t('正向筆數','Positive'):stats['sensitivity'][k]['positive_n'],t('比例 (%)','Rate (%)'):None if stats['sensitivity'][k]['rate'] is None else round(stats['sensitivity'][k]['rate']*100,2)} for k,label in names.items()],hide_index=True,width='stretch')
    st.caption(t('僅描述公開揭露的關聯，不代表因果、投資報酬或真實投資成功。','Descriptive disclosure associations only; no causation, ROI or true investment success.'))
    if st.button(t('重新驗證並準備匿名統計匯出','Reverify and prepare anonymous export'),key='r5_aggregate_prepare'):
        out=ws.export(m['id']);st.session_state['r5_export_dir_'+m['id']]=str(out)
    export=st.session_state.get('r5_export_dir_'+m['id'])
    if export:
        folder=Path(export);st.download_button(t('下載匿名彙總統計','Download anonymous aggregate statistics'),(folder/'aggregate_statistics.json').read_bytes(),'aggregate_statistics.json',key='r5_aggregate_download');st.download_button(t('下載匿名分組統計 CSV','Download anonymous group rates CSV'),(folder/'aggregate_primary_rates.csv').read_bytes(),'aggregate_primary_rates.csv',key='r5_aggregate_csv')

def _r51_document_review(st,lang,ws,proposal,raw,local_path=None):
    t=lambda z,e:tr(lang,z,e);h=proposal['sha256'];prefix='r51_'+('local_' if local_path else 'upload_')+h[:24];labels=ws.issuer_labels()
    with st.container(border=True):
        st.write(proposal['name']);st.caption(t('文件內容辨識建議，並非官方來源認證。','Identity suggestion from the document, not official provenance.'))
        if proposal['candidates']:st.caption(t('可能的銀行：','Possible banks: ')+', '.join(x['name'] for x in proposal['candidates']))
        if proposal.get('cik_hint'):st.caption('CIK: '+proposal['cik_hint'])
        if proposal.get('ticker_hint'):st.caption(t('股票代號：','Ticker: ')+proposal['ticker_hint'])
        with st.expander(t('查看辨識依據','Inspect identity evidence')):st.write(proposal['excerpt'])
        options=['NEW',*labels];candidate=proposal['suggested_issuer'];idx=options.index(candidate) if candidate in options else 0
        issuer=st.selectbox(t('確認文件所屬銀行','Confirm document bank'),options,index=idx,format_func=lambda k:t('新增銀行','Add new bank') if k=='NEW' else labels[k],key=prefix+'_issuer')
        name=st.text_input(t('銀行法定名稱','Legal bank name'),value=proposal['suggested_name'],key=prefix+'_name') if issuer=='NEW' else ''
        kinds=['ANNUAL_REPORT','FILING','PRESS_RELEASE','INVESTOR_DECK','EARNINGS_TRANSCRIPT','OTHER'];kind=st.selectbox(t('文件類型','Document type'),kinds,index=kinds.index(proposal['source_type']),format_func=lambda k:_r5_label(lang,k),key=prefix+'_kind')
        year=st.text_input(t('財務年度（可留空）','Fiscal year (optional)'),value=str(proposal['fiscal_year'] or ''),key=prefix+'_year') if kind=='ANNUAL_REPORT' else ''
        confirmed=st.checkbox(t('我已確認銀行與文件身分','I confirm the bank and document identity'),key=prefix+'_confirm')
        if st.button(t('加入文件庫','Add to document library'),key=prefix+'_add',disabled=not confirmed or (issuer=='NEW' and not name.strip()),type='primary'):
            fiscal=int(year) if year.strip() else None
            if issuer=='NEW':issuer=ws.register_issuer(name,True)
            ws.register_document(proposal['name'],raw,issuer,kind,True,local_path=local_path,fiscal_year=fiscal)
            st.rerun()

def _r51_documents(st,lang,ws):
    t=lambda z,e:tr(lang,z,e);known={r['file_sha256'] for r in ws.originals()}
    with st.expander(t('上傳文件與新增銀行','Upload documents and add banks')):
        uploads=st.file_uploader(t('PDF、HTML 或文字文件（可同時上傳不同銀行）','PDF, HTML or text (multiple banks supported)'),type=['pdf','html','htm','mhtml','mht','txt'],accept_multiple_files=True,key='r51_upload')
        st.caption(t('自動辨識文件內容；確認後存入文件庫，再選擇分析。不會使用付費 API。','Identify documents locally; confirm to add to the library before analysis. No paid API.'))
        st.caption(t('每批最多25份、每份300 MB、合計1,024 MB；支援 PDF、HTML、MHTML、TXT。','Up to 25 files per batch, 300 MB each, 1,024 MB combined; PDF, HTML, MHTML, TXT.'))
        if uploads:
            from sources import validate_upload_sizes, SUPPORTED
            try:
                # BytesIO.getbuffer checks actual bytes without copying the full batch.
                lengths=[]
                for f in uploads:
                    with f.getbuffer() as view: size=view.nbytes
                    if getattr(f,'size',size)!=size or Path(f.name).suffix.lower() not in SUPPORTED:
                        raise ValueError(t('檔案大小或格式不符。','File size or format mismatch.'))
                    lengths.append((f.name,size))
                validate_upload_sizes(lengths,lang=lang)
            except (ValueError,TypeError,OSError) as exc:st.error(str(exc));return
            cache=st.session_state.get('r51_upload_inspections',{});newcache={};seen=set()
            for f in uploads:
                raw=f.getvalue();h=sha256(raw)
                if h in seen:continue
                seen.add(h)
                if h in known:st.caption(f.name+' · '+t('已在文件庫','Already in library'));continue
                try:
                    proposal=cache.get(h) or ws.inspect(f.name,raw);newcache[h]=proposal
                    _r51_document_review(st,lang,ws,proposal,raw)
                except (ValueError,RuntimeError,OSError) as exc:st.error(f.name+': '+str(exc))
            st.session_state['r51_upload_inspections']=newcache
    with st.expander(t('同步伺服器上的研究文件（管理用途）','Sync research files on server (administrative use)')):
        st.caption(t('一般使用者不需要操作伺服器資料夾。','Website users do not need access to server folders.'))
        signature=ws.pending_local_paths()
        force=st.button(t('重新掃描新增文件','Rescan newly added documents'),key='r51_local_scan')
        if force or st.session_state.get('r51_local_signature')!=signature:
            st.session_state['r51_local_pending']=ws.pending_local();st.session_state['r51_local_signature']=signature
        for proposal in st.session_state.get('r51_local_pending',[]):
            if 'error' in proposal:st.warning(proposal['path']+': '+proposal['error']);continue
            if proposal['sha256'] not in known:
                raw=ws._path(proposal['path']).read_bytes()
                if sha256(raw)!=proposal['sha256']:st.warning(t('檔案已變更，請重新掃描。','File changed; rescan required.'));continue
                _r51_document_review(st,lang,ws,proposal,raw,proposal['path'])

def _r5_fact_quote(s,ids):
    anchors={a.anchor_id:a for a in s.anchors};return '\n\n'.join(anchors[a].quote for a in ids)

def _r5_anchors(st,lang,ws,s,ids):
    t=lambda z,e:tr(lang,z,e);by={a.anchor_id:a for a in s.anchors};sources={x.file_sha256:x for x in s.sources}
    for aid in ids:
        a=by[aid];src=sources[a.file_sha256];p=src.publication
        with st.container(border=True):
            st.caption(ws.issuer_labels().get(src.issuer_id,src.issuer_id)+' · '+_r5_label(lang,src.source_type)+' · '+a.locator+' · '+(str(p.latest) if p else t('發布日期未確認','Publication date unresolved')))
            st.write(a.quote)
            if src.source_url:st.caption(src.source_url)

def _r5_results(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e);ws=Workspace(root);active=_r5_active(st,ws)
    _r5_header(st,lang,'研究結果','Research results','原始承諾與後續證據並列，候選關聯不等於研究成果。','Compare commitments and follow-up evidence. Candidate matches are not research findings.')
    if not active:_r5_assemble(st,lang,ws,cutoff or date.today().isoformat());return
    m,s,spec,d,stats=active
    if not s.commitments:st.info(t('此版本沒有擷取到承諾。','No commitments extracted in this revision.'));return
    inits={x.initiative_id:x for x in s.initiatives};rows={r['commitment_id']:r for r in d['rows'] if r['horizon_months']==12}
    display={c.commitment_id:ws.display_summary(s,'COMMITMENT',c.baseline_anchor_ids) for c in s.commitments}
    def display_title(c):
        summary=display[c.commitment_id]
        return summary['title_'+lang] if summary else (c.stated_goal or inits[c.initiative_id].label)[:160]
    bank=st.selectbox(t('銀行','Bank'),['ALL',*ws.issuer_labels()],format_func=lambda k:t('全部銀行','All banks') if k=='ALL' else ws.issuer_labels()[k],key='r5_results_bank');query=st.text_input(t('搜尋計畫或原始引文','Search initiatives or original evidence'),key='r5_results_query').casefold().strip()
    choices=[c for c in s.commitments if (bank=='ALL' or c.issuer_id==bank) and (not query or query in (inits[c.initiative_id].label+' '+display_title(c)+' '+(c.stated_goal or '')+' '+_r5_fact_quote(s,c.baseline_anchor_ids)).casefold())]
    if not choices:st.info(t('沒有符合條件的承諾。','No commitments match these filters.'));return
    ids=[c.commitment_id for c in choices];sel=st.session_state.get('r5_commitment',ids[0]);sel=sel if sel in ids else ids[0];st.session_state['r5_commitment']=sel
    page_count=(len(choices)+11)//12;default_page=ids.index(sel)//12+1;page=int(st.number_input(t('清單頁次','List page'),min_value=1,max_value=max(2,page_count),value=default_page,step=1,key='r5_results_page_'+m['id']+bank+query)) if page_count>1 else 1
    left,right=st.columns([1,2],gap='large')
    with left:
        for c in choices[(page-1)*12:page*12]:
            title=display_title(c);selected=c.commitment_id==sel
            with st.container(key=('bk_commit_selected_' if selected else 'bk_commit_card_')+c.commitment_id,border=True):
                st.html('<div class="bk-commit-meta">'+_escape(ws.issuer_labels().get(c.issuer_id,c.issuer_id)+' · '+inits[c.initiative_id].label[:80]) + ('<span class="r5-selected-tick">✓</span>' if selected else '')+'</div>')
                if st.button(title,key='r5_commit_'+c.commitment_id,width='stretch'):
                    st.session_state['r5_commitment']=c.commitment_id;st.rerun()
                label=_r5_label(lang,rows[c.commitment_id]['outcome_status']) if rows[c.commitment_id]['primary_eligible'] else t('待研究核對','Pending research review')
                st.html('<div class="bk-commit-status'+(' bk-commit-matched' if rows[c.commitment_id]['primary_eligible'] and rows[c.commitment_id]['positive_value_signal']==1 else '')+'">'+_escape(label)+'</div>')
        st.caption(t('未產生雙語摘要時使用原始文字。','Original wording is used when no bilingual summary is available.'))
    c=next(x for x in choices if x.commitment_id==sel);r=rows[sel]
    with right:
        st.subheader(display_title(c));st.caption(ws.issuer_labels().get(c.issuer_id,c.issuer_id)+' · '+inits[c.initiative_id].label)
        if not r.get('included_in_study_scope',True):st.caption(t('此承諾不屬於所選正式研究範圍。','This commitment is outside the selected research cohort.'))
        a,b=st.columns(2)
        with a:st.metric(t('成果狀態','Outcome status'),_r5_label(lang,r['outcome_status']))
        with b:st.metric(t('搜尋狀態','Search status'),_r5_label(lang,r['search_status']))
        section_heading(st,t('原始承諾','Original commitment'),tone='blue');_r5_display_summary(st,lang,ws,s,'COMMITMENT',c.baseline_anchor_ids,sel);_r5_anchors(st,lang,ws,s,c.baseline_anchor_ids)
        section_heading(st,t('後續證據','Follow-up evidence'),tone='teal')
        factby={f.fact_id:f for f in s.facts};supported=[rel for rel in s.relations if rel.commitment_id==sel and rel.review=='SUPPORTED']
        if not supported:st.info(t('尚無經核對的後續證據。這不代表計畫失敗。','No reviewed follow-up evidence. This does not imply failure.'))
        for rel in supported:
            f=factby[rel.fact_id];st.caption(_r5_fact_label(lang,f)+' · '+_r5_label(lang,rel.scope));_r5_display_summary(st,lang,ws,s,f.kind,f.anchor_ids,sel+f.fact_id);_r5_anchors(st,lang,ws,s,f.anchor_ids)
        from retrieval import match_candidates,LocalEmbedding
        with st.expander(t('候選證據檢索','Candidate evidence retrieval')):
            modeldir=st.text_input(t('本機 Embedding 模型資料夾（選填）','Local embedding model directory (optional)'),key='r5_embedding_dir')
            if st.button(t('排列候選證據','Rank candidates'),key='r5_rank_'+sel):
                encoder=LocalEmbedding(modeldir) if modeldir.strip() else None
                st.session_state['r5_ranked_'+m['id']+sel]=match_candidates(s,sel,encoder)
            ranked=st.session_state.get('r5_ranked_'+m['id']+sel)
            if ranked:
                st.caption(t('混合語意檢索','Hybrid semantic retrieval') if ranked['method']=='BM25+COSINE_RRF' else t('BM25 關鍵詞排序（未啟用 Embedding）','BM25 only (embedding not enabled)'))
                options=[x['fact_id'] for x in ranked['candidates']]
                if options:
                    fid=st.selectbox(t('候選證據','Candidate evidence'),options,format_func=lambda k:_r5_fact_label(lang,factby[k])+' · '+_r5_fact_quote(s,factby[k].anchor_ids)[:95],key='r5_rank_fact_'+sel);_r5_anchors(st,lang,ws,s,factby[fid].anchor_ids)
                st.caption(t('所有同銀行候選均保留；排序不是配對判斷。','All same-issuer candidates retained; ranking is not a match decision.'))
        with st.expander(t('自動搜尋外部官方資料','Search official external sources'),expanded=False):
            from datetime import timedelta
            start_default=date.fromisoformat(r['window_start']) if r['window_start'] else date.fromisoformat(m['cutoff'])-timedelta(days=365)
            stop_default=min(date.fromisoformat(r['window_end']),date.fromisoformat(m['cutoff'])) if r['window_end'] else date.fromisoformat(m['cutoff'])
            start=st.date_input(t('搜尋起日','Search start'),value=start_default,key='r5_search_start_'+sel);end=st.date_input(t('搜尋迄日','Search end'),value=stop_default,key='r5_search_end_'+sel)
            email=configured_sec_contact(root=root);req=st.number_input(t('HTTP 請求上限','HTTP request limit'),min_value=1,max_value=500,value=100,key='r5_http_limit');docs=st.number_input(t('下載文件上限','Document limit'),min_value=1,max_value=200,value=30,key='r5_http_docs')
            allow=st.checkbox(t('同意連線官方網站（不呼叫付費 AI）。','Authorize official-site access (no paid AI).'),key='r5_search_consent')
            if not _valid_sec_contact(email):st.info(t('請先在 .env 設定 SEC_CONTACT_EMAIL。','Set SEC_CONTACT_EMAIL in .env before official retrieval.'))
            verified=bool(ws.issuers().get(c.issuer_id,{}).get('cik'))
            if not verified:st.warning(t('請先在設定與診斷查核銀行 SEC 身分。','Verify the bank in Settings & diagnostics before official retrieval.'))
            if st.button(t('搜尋並下載','Search and download'),key='r5_search_'+sel,disabled=not verified or not allow or not _valid_sec_contact(email)):
                case,report=ws.search(m['id'],sel,start,end,email,int(req),int(docs),allow);_r5_go_revision(st,ws.add_cases(m['id'],[case]))
            st.caption(t('下載後可在文件庫準備補充分析；尚未分析的文件不是證據。','Prepare supplemental analysis in the library. Unanalyzed documents are not evidence.'))

def _r5_library(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    from models import sha256
    from jobs import DEFAULT_MODEL
    import os
    t=lambda z,e:tr(lang,z,e);ws=Workspace(root);rows=ws.originals();jobs=ws.jobs();cases=ws.cases();covered={h for j in jobs if j['status']=='PRELIMINARY' for h in j.get('source_hashes',[])}
    _r5_header(st,lang,'文件庫','Document library','管理原始文件、官方搜尋及補充分析。','Manage original documents, official searches and supplemental analyses.')
    kpis(st,[('blue',t('原始文件','Original documents'),len(rows),t('來源清冊','Source registry'),'file'),('teal',t('已新版分析','Scanned originals'),sum(r['file_sha256'] in covered for r in rows),t('新版擷取','R2 extraction'),'check'),('amber',t('搜尋批次','Search cases'),len(cases),t('官方來源紀錄','Official retrieval records'),'link')])
    by={r['path']:r for r in rows};st.dataframe([{t('文件','Document'):ws.display_name(r),t('銀行','Bank'):ws.issuer_labels().get(r['issuer_id'],r['issuer_id']),t('類型','Type'):_r5_label(lang,r['source_type']),t('新版擷取','R2 extraction'):t('完成','Complete') if r['file_sha256'] in covered else t('未分析','Not analyzed')} for r in rows],hide_index=True,width='stretch')
    p=st.selectbox(t('查看原始文件','Original document'),list(by),format_func=lambda p:ws.display_name(by[p]),key='r5_library_original')
    if p:
        f=ws._path(p)
        if st.button(t('準備下載原始文件','Prepare original download'),key='r5_original_download'):
            raw=f.read_bytes()
            if sha256(raw)!=by[p]['file_sha256']:raise ValueError('Original file checksum mismatch')
            st.download_button(t('下載原始文件','Download original'),raw,ws.display_name(by[p]),key='r5_original_file')
    action(st,t('上傳或同步研究文件','Upload or sync documents'),'analyze','r51_library_upload')
    st.subheader(t('官方搜尋與補充文件','Official searches and supplemental files'))
    for case in cases:
        if 'error' in case:st.warning(case['error']);continue
        r=case['report'];cid=case['id'];casepath=ws.case(cid);label=ws.issuer_labels().get(r['issuer_id'],r['issuer_id'])+' · '+str(r.get('window_start',''))+' – '+str(r.get('window_end',''))+' · '+cid[-8:]
        with st.expander(label):
            st.caption(t('HTTP 請求：','HTTP attempts: ')+str(r.get('http_attempts',0)))
            downloaded=r.get('downloaded',[])
            st.write(t('下載文件：','Downloaded documents: ')+str(len(downloaded)))
            if downloaded:st.dataframe([{t('來源網址','Source URL'):x['url'],t('類型','Type'):_r5_label(lang,x['source_type'])} for x in downloaded],hide_index=True,width='stretch')
            if r.get('errors'):st.warning(t('存在未解決的網路或文件取得問題。','Unresolved network or acquisition problems remain.'));st.write(r['errors'])
            if downloaded and not (casepath/'supplement_job.json').exists():
                if st.button(t('準備補充分析','Prepare supplemental analysis'),key='r5_case_prepare_'+cid):ws.prepare_case(cid,os.getenv('OPENAI_MODEL',DEFAULT_MODEL));st.rerun()
            elif (casepath/'supplement_job.json').exists():st.caption(t('已建立工作，請至分析文件執行。','Job prepared. Run it on Analyze documents.'))
    active=_r5_active(st,ws)
    if active:
        m=active[0];available=[x['id'] for x in cases if 'report' in x and x['id'] not in m['case_ids']]
        if available:
            cids=st.multiselect(t('加入搜尋紀錄至所選研究版本','Attach search records to selected revision'),available,key='r5_attach_cases')
            if st.button(t('加入搜尋紀錄','Attach search records'),key='r5_attach',disabled=not cids):_r5_go_revision(st,ws.add_cases(m['id'],cids))
    _r5_assemble(st,lang,ws,cutoff or date.today().isoformat())

def _r5_review_identity(st,lang,ws,m,s):
    t=lambda z,e:tr(lang,z,e);by={x.initiative_id:x for x in s.initiatives}
    if len(by)<2:st.info(t('目前沒有可比較的兩個計畫。','No two initiatives available for comparison.'));return
    left=st.selectbox(t('主要計畫','Primary initiative'),list(by),format_func=lambda i:ws.issuer_labels().get(by[i].issuer_id,by[i].issuer_id)+' · '+by[i].label,key='r5_identity_left')
    options=[i for i in by if i!=left and by[i].issuer_id==by[left].issuer_id]
    if not options:st.info(t('同一銀行沒有其他候選計畫。','No other initiative from this issuer.'));return
    right=st.selectbox(t('比較計畫','Comparison initiative'),options,format_func=lambda i:by[i].label,key='r5_identity_right_'+left)
    a,b=st.columns(2)
    with a:_r5_anchors(st,lang,ws,s,by[left].anchor_ids)
    with b:_r5_anchors(st,lang,ws,s,by[right].anchor_ids)
    decision=st.radio(t('身分關係','Identity relationship'),['SAME','PARENT_CHILD'],format_func=lambda x:_r5_label(lang,x) if x=='SAME' else t('母子計畫（主要 → 比較）','Parent → child'),key='r5_identity_decision')
    st.caption(t('身分修正會建立新版本，受影響的承諾、配對及搜尋需重新核對。','Identity changes create a new revision and reopen affected commitment, relation and search reviews.'))
    reviewer,rationale,confirmed=_r5_attest(st,lang,'identity_'+m['id'])
    if st.button(t('保存身分裁決','Save identity decision'),key='r5_identity_save',disabled=not confirmed):_r5_go_revision(st,ws.identity(m['id'],left,right,decision,reviewer,rationale,confirmed))

def _r5_attest(st,lang,key):
    t=lambda z,e:tr(lang,z,e);reviewer=st.text_input(t('審核者','Reviewer'),key='r5_reviewer_'+key);rationale=st.text_area(t('審核理由','Review rationale'),key='r5_rationale_'+key)
    confirmed=st.checkbox(t('我已核對原始證據，確認此項裁決。','I have reviewed the original evidence and confirm this decision.'),key='r5_confirm_'+key)
    return reviewer,rationale,confirmed and bool(reviewer.strip() and rationale.strip())

def _r5_page_preview(st,raw,page):
    import pymupdf
    with pymupdf.open(stream=raw,filetype='pdf') as doc:
        if not 1<=page<=len(doc):raise ValueError('PDF page outside source')
        pix=doc[page-1].get_pixmap(matrix=pymupdf.Matrix(1.25,1.25),alpha=False);st.image(pix.tobytes('png'))

def _r5_source_review(st,lang,ws,m,s,spec):
    t=lambda z,e:tr(lang,z,e);sources={x.file_sha256:x for x in s.sources if x.source_type!='OFFICIAL_METADATA'}
    if not sources:return
    h=st.selectbox(t('選擇來源','Select source'),list(sources),format_func=lambda h:ws.issuer_labels().get(sources[h].issuer_id,sources[h].issuer_id)+' · '+_r5_label(lang,sources[h].source_type)+' · '+str(sources[h].fiscal_year or (sources[h].publication.latest if sources[h].publication else t('日期未確認','Undated')))+' · '+h[:8],key='r5_review_source')
    source=sources[h];name,raw=ws.raw_source(m['id'],h);st.write(name);st.caption(source.source_url or t('尚未確認官方網址','Official URL not confirmed'))
    st.download_button(t('下載原始來源','Download original source'),raw,name,key='r5_review_source_download')
    review=next((x for x in spec['source_reviews'] if x['file_sha256']==h),None)
    if not review:st.warning(t('此來源沒有對應新版擷取紀錄。','No matching extraction record for this source.'));return
    from candidate_intake import Intake
    for k in m['job_keys']:
        if not k.startswith('intake|'):continue
        manifest=Intake(ws.root).read(k)[0]
        if h not in {b['source_sha256'] for b in manifest['bindings']}:continue
        report=manifest['lineage'].get('compact_audits',{}).get(h)
        if not report:
            st.warning(t('尚未驗證原生擷取稽核紀錄，暫不能正式核准。','Native extraction audit not verified; formal approval unavailable.'));return
        st.caption(t('零付費重播已驗證；回應完整分組：','Zero-budget replay verified; response-accounted groups: ')+f"{report['accounted_groups']} / {report['groups']}")
        if report['unresolved_groups'] or report['accounted_groups']!=report['groups'] or report['pending_classification'] or report['discovery_errors']:
            st.warning(t('仍有擷取例外；來源不能正式核准。','Extraction exceptions remain; source cannot be formally approved.'))
            st.write(t('未解決分組：','Unresolved groups: ')+', '.join(map(str,report['unresolved_groups'])))
            return
        st.caption(t('技術回應完整，不等於研究語意或來源資格已核准。','Technical accounting is complete; semantic and source approval still required.'))
        break
    if not source.publication:
        st.warning(t('請先在「發布日期」完成日期驗證。','Resolve publication date in the Publication date section first.'))
    else:_r5_anchors(st,lang,ws,s,source.publication.anchor_ids)
    candidates=[]
    for case in ws.cases():
        if case['id'] not in m['case_ids'] or 'report' not in case:continue
        r=case['report']
        if r['issuer_id']!=source.issuer_id:continue
        candidates.extend(e['url'] for e in r.get('http_events',[]) if e.get('status')=='OK' and e.get('sha256')==h)
    options=list(dict.fromkeys(candidates));url=st.selectbox(t('已取得且內容完全相同的官方來源','Exact matching official receipt'),options,key='r5_source_url_'+h) if options else None
    if not options:st.warning(t('尚未取得相同雜湊的官方文件。請在診斷頁下載官方來源，再加入研究版本。','No matching official bytes. Fetch the official document in Diagnostics and attach the search case.'))
    # Inspect a single visual page at a time. Persist each explicit decision in
    # session draft; never turn remaining unchecked pages into a blanket approval.
    visual=review.get('visual_reviews',[]);draftkey='r5_visual_'+m['id']+h;draft=st.session_state.setdefault(draftkey,{str(x['page']):x for x in visual if x.get('decision')=='NO_ADDITIONAL_MATERIAL' and x.get('rationale')})
    if visual:
        st.subheader(t('圖片與版面例外','Visual and layout review'));st.caption(f"{len(draft)} / {len(visual)}")
        page=st.selectbox(t('待檢查 PDF 頁碼','PDF page to inspect'),[x['page'] for x in visual],key='r5_visual_page_'+h)
        if raw.startswith(b'%PDF-'):_r5_page_preview(st,raw,page)
        note=st.text_area(t('此頁檢查說明','Page review notes'),key='r5_visual_note_'+h+str(page))
        if st.button(t('確認本頁沒有遺漏重要資訊','Confirm no additional material on this page'),key='r5_visual_confirm_'+h+str(page),disabled=not note.strip()):draft[str(page)]={'page':page,'decision':'NO_ADDITIONAL_MATERIAL','rationale':note.strip()};st.rerun()
        st.caption(t('若存在重要圖表資訊，不能核准此來源；需補充或重新擷取。','If material information is present, do not approve: additional extraction is required.'))
    rejected=review.get('rejected_candidate_reviews',[]);rk='r5_rejected_'+m['id']+h;rdraft=st.session_state.setdefault(rk,{x['candidate_id']:x for x in rejected if x.get('decision')=='CONFIRM_REJECTED' and x.get('reviewer') and x.get('rationale')})
    if rejected:
        st.subheader(t('模型排除的候選','Model-rejected candidates'));st.caption(f"{len(rdraft)} / {len(rejected)}")
        by={x['candidate_id']:x for x in rejected};cid=st.selectbox(t('排除候選','Rejected candidate'),list(by),format_func=lambda k:_r5_fact_quote(s,by[k]['anchor_ids'])[:110],key='r5_rejected_pick_'+h);_r5_anchors(st,lang,ws,s,by[cid]['anchor_ids'])
        actor,note,ok=_r5_attest(st,lang,'rejected_'+cid)
        if st.button(t('確認排除','Confirm rejection'),key='r5_rejected_confirm_'+cid,disabled=not ok):rdraft[cid]={'candidate_id':cid,'anchor_ids':by[cid]['anchor_ids'],'decision':'CONFIRM_REJECTED','reviewer':actor,'rationale':note};st.rerun()
        st.caption(t('若模型錯誤排除重要證據，請勿確認；該來源仍不合格。','Do not confirm an erroneous rejection; the source remains ineligible.'))
    day_text=st.text_input(t('官方發布日期原文（若有獨立日期紀錄）','Exact publication date text (official record only)'),value=review.get('publication_date_text',''),key='r5_source_day_'+h) if source.publication_basis=='OFFICIAL_RECORD' else ''
    actor,note,ok=_r5_attest(st,lang,'source_'+m['id']+h)
    if st.button(t('完成來源核對','Finalize source review'),key='r5_source_save',disabled=not (ok and url and source.publication and len(draft)==len(visual) and len(rdraft)==len(rejected)),type='primary'):
        _r5_go_revision(st,ws.review_source(m['id'],h,url,actor,note,ok,date_text=day_text,visual_reviews=list(draft.values()),rejected_reviews=list(rdraft.values())))

def _r5_commitment_review(st,lang,ws,m,s):
    t=lambda z,e:tr(lang,z,e);by={x.commitment_id:x for x in s.commitments};inits={i.initiative_id:i for i in s.initiatives}
    if not by:st.info(t('沒有候選承諾。','No candidate commitments.'));return
    cid=st.selectbox(t('承諾','Commitment'),list(by),format_func=lambda k:ws.issuer_labels().get(by[k].issuer_id,by[k].issuer_id)+' · '+(by[k].stated_goal or inits[by[k].initiative_id].label)[:120],key='r5_commit_review_pick');c=by[cid]
    _r5_anchors(st,lang,ws,s,c.baseline_anchor_ids)
    st.dataframe([{t('研究特徵','Feature'):_r5_label(lang,k),t('編碼','Code'):_r5_label(lang,v.value),t('理由','Rationale'):v.rationale} for k,v in c.coding.items()],hide_index=True,width='stretch')
    st.caption(t('核對研究單位、範圍、六項編碼及重複承諾。重複承諾應排除並保留原因。','Review the unit, scope, six codes and duplicate commitments. Exclude duplicate announcements with a reason.'))
    with st.expander(t('修正研究編碼','Correct research coding')):
        from models import R1_CODING_VALUES
        k=st.selectbox(t('修正特徵','Feature to correct'),list(R1_CODING_VALUES),format_func=lambda x:_r5_label(lang,x),key='r5_correct_feature')
        status_options=['STATED','NOT_STATED','UNASSESSABLE'];status_labels={'STATED':t('有揭露','Stated'),'NOT_STATED':t('未揭露','Not stated'),'UNASSESSABLE':t('無法判斷','Unassessable')}
        status=st.selectbox(t('證據狀態','Evidence status'),status_options,index=status_options.index(c.coding[k].status),format_func=status_labels.get,key='r5_correct_status_'+m['id']+cid+k)
        if status=='STATED':
            vals=[v for v in R1_CODING_VALUES[k] if v!='NOT_STATED' and (k=='specificity' or v!=0)]
            value=st.selectbox(t('研究編碼','Code'),vals,index=vals.index(c.coding[k].value) if c.coding[k].value in vals else 0,format_func=lambda x:_r5_label(lang,x),key='r5_correct_value_'+m['id']+cid+k)
        else:value=('NOT_STATED' if k=='rollout' else 0) if status=='NOT_STATED' else None
        by_anchor={a.anchor_id:a for a in s.anchors}
        anchor_ids=st.multiselect(t('原始承諾證據','Baseline evidence'),c.baseline_anchor_ids,default=c.coding[k].anchor_ids,format_func=lambda a:by_anchor[a].quote[:140],key='r5_correct_anchor_'+m['id']+cid+k)
        st.caption(t('修正後必須重新核准此承諾，不可引用後續成果。','Correction reopens commitment approval; follow-up evidence is forbidden.'))
        reviewer,reason,confirmed=_r5_attest(st,lang,'correct_'+m['id']+cid+k)
        if st.button(t('保存編碼修正','Save coding correction'),key='r5_correct_save',disabled=not confirmed or not anchor_ids):_r5_go_revision(st,ws.correct_code(m['id'],cid,k,value,status,anchor_ids,reviewer,reason,confirmed))
    decision=st.radio(t('承諾裁決','Commitment decision'),['CONFIRMED','EXCLUDED'],format_func=lambda x:_r5_label(lang,x),key='r5_commit_review_decision')
    actor,note,ok=_r5_attest(st,lang,'commit_'+m['id']+cid)
    if st.button(t('保存承諾裁決','Save commitment decision'),key='r5_commit_review_save',disabled=not ok):_r5_go_revision(st,ws.review_commitment(m['id'],cid,decision,actor,note,ok))

def _r5_relation_review(st,lang,ws,m,s):
    from retrieval import match_candidates,model_assess
    from jobs import DEFAULT_MODEL
    import os
    t=lambda z,e:tr(lang,z,e);by={x.commitment_id:x for x in s.commitments};inits={i.initiative_id:i for i in s.initiatives};facts={f.fact_id:f for f in s.facts}
    if not by:st.info(t('沒有候選承諾。','No candidate commitments.'));return
    cid=st.selectbox(t('原始承諾','Original commitment'),list(by),format_func=lambda k:(by[k].stated_goal or inits[by[k].initiative_id].label)[:120],key='r5_pair_commit');c=by[cid]
    ranked=match_candidates(s,cid);options=[r['fact_id'] for r in ranked['candidates']]
    if not options:st.info(t('尚無候選後續證據。','No follow-up candidates yet.'));return
    fid=st.selectbox(t('候選後續證據','Candidate follow-up'),options,format_func=lambda k:_r5_fact_label(lang,facts[k])+' · '+_r5_fact_quote(s,facts[k].anchor_ids)[:110],key='r5_pair_fact_'+cid);f=facts[fid]
    a,b=st.columns(2)
    with a:section_heading(st,t('原始承諾','Original commitment'),tone='blue');_r5_anchors(st,lang,ws,s,c.baseline_anchor_ids)
    with b:section_heading(st,t('候選證據','Candidate evidence'),tone='teal');_r5_anchors(st,lang,ws,s,f.anchor_ids)
    with st.expander(t('AI 語意評估（選用）','AI semantic assessment (optional)')):
        allow=st.checkbox(t('授權 1 次付費語意評估，不會自動核准。','Authorize one paid semantic assessment; no automatic approval.'),key='r5_pair_ai_allow_'+cid+fid)
        if st.button(t('進行語意評估','Assess pair'),key='r5_pair_ai_'+cid+fid,disabled=not allow):
            result=model_assess(s,cid,fid,model=os.getenv('OPENAI_MODEL',DEFAULT_MODEL),authorize_calls=1,out=ws.base/'assessments');st.session_state['r5_pair_assess_'+m['id']+cid+fid]=result
        result=st.session_state.get('r5_pair_assess_'+m['id']+cid+fid)
        if result:st.write(_r5_label(lang,result['identity'])+' · '+_r5_label(lang,result['scope'])+' · '+_r5_label(lang,result['attribution']));st.write(result['rationale'])
    decision=st.radio(t('配對裁決','Relation decision'),['REJECTED','SUPPORTED'],format_func=lambda x:_r5_label(lang,x),key='r5_pair_decision')
    identity=st.selectbox(t('身分關係','Identity'),['UNRESOLVED','SAME','RELATED','DIFFERENT'],format_func=lambda x:_r5_label(lang,x),key='r5_pair_identity');scope=st.selectbox(t('範圍','Scope'),['UNRESOLVED','DIRECT','PARTIAL','INITIATIVE','CONTEXTUAL'],format_func=lambda x:_r5_label(lang,x),key='r5_pair_scope');attr=st.selectbox(t('歸因強度','Attribution'),['UNRESOLVED','EXPLICIT','SUPPORTED_TREND','CONTEXT_ONLY'],format_func=lambda x:_r5_label(lang,x),key='r5_pair_attr')
    actor,note,ok=_r5_attest(st,lang,'pair_'+m['id']+cid+fid)
    if st.button(t('保存配對裁決','Save relation decision'),key='r5_pair_save',disabled=not ok):_r5_go_revision(st,ws.relation(m['id'],cid,fid,decision,actor,note,ok,identity=identity,scope=scope,attribution=attr))

def _r5_inventory_review(st,lang,ws,m,s,spec,dataset):
    t=lambda z,e:tr(lang,z,e);by={c.commitment_id:c for c in s.commitments};inits={i.initiative_id:i for i in s.initiatives}
    if not by:st.info(t('沒有承諾。','No commitments.'));return
    cid=st.selectbox(t('承諾','Commitment'),list(by),format_func=lambda k:(by[k].stated_goal or inits[by[k].initiative_id].label)[:120],key='r5_inventory_commit');h=int(st.radio(t('觀察期間（月）','Horizon (months)'),[12,24],key='r5_inventory_horizon'));row=next(x for x in dataset['rows'] if x['commitment_id']==cid and x['horizon_months']==h)
    if not row['window_start']:st.warning(t('原始發布日期尚未確認。','Original publication date unresolved.'));return
    st.caption(row['window_start']+' — '+row['window_end']);st.write(_r5_label(lang,row['search_status']))
    receipts={}
    for case in ws.cases():
        if case['id'] not in m['case_ids'] or 'report' not in case or case['report']['issuer_id']!=by[cid].issuer_id:continue
        for ev in case['report'].get('http_events',[]):
            if ev.get('status')=='OK':receipts.setdefault(ev['url'],{})[ev['sha256']]=case['id']
    old=next((x for x in spec['inventory_reviews'] if x['commitment_id']==cid and x['horizon_months']==h),{});draftkey='r5_inventory_draft_'+m['id']+cid+str(h)
    draft=st.session_state.setdefault(draftkey,{x['url']:x for x in old.get('url_reviews',[]) if x.get('decision') and x.get('sha256')});urls=sorted(set(row['inventory']['unresolved_urls'])|set(draft)|{x['url'] for x in old.get('url_reviews',[])})
    st.caption(t('逐一核對實際取得的網址與檔案；缺漏不會被標記為完成。','Adjudicate each actual receipt. Missing records cannot be certified complete.'))
    st.write(t('已裁決網址：','Adjudicated URLs: ')+f'{len(draft)} / {len(urls)}')
    if urls:
        url=st.selectbox(t('待核對網址','URL to review'),urls,key='r5_inv_url_'+cid+str(h));hs=list(receipts.get(url,{}))
        if not hs:st.warning(t('尚未取得此網址的有效資料。','No successful receipt for this URL.'))
        else:
            digest=st.selectbox(t('取得的文件版本','Retrieved document version'),hs,format_func=lambda x:x[:12],key='r5_inv_hash_'+cid+str(h)+url);p=ws.case(receipts[url][digest])/'raw'/digest
            raw=p.read_bytes();from models import sha256
            if sha256(raw)!=digest:raise ValueError('Receipt changed')
            # Never render fetched HTML as active markup; the original is downloadable.
            st.download_button(t('下載實際取得的內容','Download received content'),raw,'receipt.pdf' if raw.startswith(b'%PDF-') else 'receipt.txt',key='r5_inv_download_'+digest)
            decision=st.selectbox(t('網址裁決','URL disposition'),['INVENTORY_ONLY','RESEARCH_SOURCE','OUTSIDE_WINDOW','NON_RESEARCH_CONTENT'],format_func=lambda x:_r5_label(lang,x),key='r5_inv_decision')
            actor,note,ok=_r5_attest(st,lang,'invurl_'+m['id']+digest)
            if st.button(t('記錄網址裁決','Record URL disposition'),key='r5_inv_url_save',disabled=not ok):draft[url]={'url':url,'sha256':digest,'decision':decision,'reviewer':actor,'rationale':note};st.rerun()
    st.subheader(t('指定搜尋管道','Declared search channels'))
    channels=[]
    from urllib.parse import urlsplit
    for channel,label in [('SEC','SEC'),('IR',t('投資人關係','Investor relations')),('NEWSROOM',t('官方新聞中心','Newsroom'))]:
        options=[u for u in receipts if (channel=='SEC')==(urlsplit(u).hostname in {'sec.gov','www.sec.gov','data.sec.gov'})]
        archive=st.multiselect(label,options,key='r5_inv_channel_'+cid+str(h)+channel)
        note=st.text_input(t('管道核對理由','Channel review rationale')+' · '+label,key='r5_channel_note_'+cid+str(h)+channel)
        channels.append({'channel':channel,'window_start':row['window_start'],'window_end':row['window_end'],'archive_urls':archive,'rationale':note,'reviewer':''})
    actor,note,ok=_r5_attest(st,lang,'inventory_'+m['id']+cid+str(h))
    if st.button(t('保存搜尋核對','Save inventory review'),key='r5_inventory_save',disabled=not ok):
        for c in channels:c['reviewer']=actor
        _r5_go_revision(st,ws.inventory_review(m['id'],cid,h,actor,note,ok,channels=channels,url_reviews=list(draft.values())))
    st.caption(t('R4 會重新核對清冊；即使儲存了審核，未取得的資料仍然會阻止成果歸零。','R4 independently replays the inventory. Saved review does not turn missing evidence into zero.'))

def _r5_date_review(st,lang,ws,m,s):
    from sources import r2_parse
    t=lambda z,e:tr(lang,z,e);by={x.file_sha256:x for x in s.sources if not x.publication and x.source_type!='OFFICIAL_METADATA'}
    if not by:st.info(t('此版本沒有待確認發布日期的來源。','No unresolved publication dates in this revision.'));return
    h=st.selectbox(t('待確認日期的來源','Undated source'),list(by),format_func=lambda h:ws.issuer_labels().get(by[h].issuer_id,by[h].issuer_id)+' · '+_r5_label(lang,by[h].source_type)+' · '+str(by[h].fiscal_year or h[:8]),key='r5_date_source')
    records={x['id']:x['report'] for x in ws.cases() if 'report' in x and x['report']['issuer_id']==by[h].issuer_id and x['report'].get('record_sha256') and x['report'].get('anchor_candidates')}
    if not records:st.info(t('請先在設定與診斷取得官方發布紀錄。SEC 申報日期不等於年報發布日期。','Fetch an official publication record in Diagnostics first. SEC filing date is not the annual-report release date.'));return
    case=st.selectbox(t('官方發布紀錄','Official publication record'),list(records),format_func=lambda x:records[x]['record_url'],key='r5_date_record');r=records[case];name,raw=ws.raw_source(m['id'],h)
    # Parse only on explicit request and store small selected anchor choices.
    key='r5_date_blocks_'+m['id']+h
    if st.button(t('讀取原始文件日期比對區塊','Load original report match blocks'),key='r5_date_load'):
        parsed=r2_parse(name,raw);matches=[b for b in parsed.blocks if 'annual report' in b.text.casefold() or 'annual\nreport' in b.text.casefold()]
        if not matches:matches=parsed.blocks[:100]
        st.session_state[key]=[{'block_id':b.block_id,'quote':b.text,'start':0} for b in matches]
    blocks=st.session_state.get(key,[])
    if not blocks:return
    target=st.selectbox(t('原始文件識別引文','Original report identity anchor'),list(range(len(blocks))),format_func=lambda i:blocks[i]['quote'][:140],key='r5_date_target');opts=r['anchor_candidates'];i=st.selectbox(t('官方紀錄識別引文','Official record identity anchor'),list(range(len(opts))),format_func=lambda i:opts[i]['quote'][:140],key='r5_date_match');j=st.selectbox(t('官方發布日期引文','Official publication date anchor'),list(range(len(opts))),format_func=lambda i:opts[i]['quote'][:140],key='r5_date_span');st.write(blocks[target]['quote']);st.write(opts[i]['quote']);st.write(opts[j]['quote'])
    text=st.text_input(t('發布日期原文（逐字）','Exact publication date wording'),key='r5_date_exact');actor,note,ok=_r5_attest(st,lang,'date_'+m['id']+h)
    if st.button(t('驗證並保存發布日期','Verify and save publication date'),key='r5_date_save',disabled=not ok or not text.strip()):_r5_go_revision(st,ws.reviewed_date(m['id'],case,h,r['record_sha256'],r['record_url'],blocks[target],opts[i],opts[j],text,actor,note,ok))

def _r5_review(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e);ws=Workspace(root);active=_r5_active(st,ws)
    _r5_header(st,lang,'研究審核','Research review','進階研究工具：所有核准必須有原始證據及審核理由。','Advanced research tools: decisions require original evidence and reviewer rationale.')
    from candidate_intake import Intake
    from compact_workspace import CompactWorkspace
    from research_archive import ROOT_REL
    intake=Intake(root);cw=CompactWorkspace(root)
    with st.expander(t('接收候選資料','Import candidates for review')):
        st.caption(t('匯入不等於核准。來源資格與掃描審查仍待完成；不觸發付費分析。','Import is not approval. Source and scan qualification remain pending; no paid analysis.'))
        if (Path(root)/ROOT_REL/'research_archive_manifest.json').is_file():
            if st.button(t('匯入既有研究候選','Import archived research candidates'),key='intake_archive'):
                key=intake.archive(True,audit=True);st.success(t('候選已保存；可建立研究版本。','Candidates saved; assemble a review revision.'))
        tasks=cw.list_tasks()
        if tasks:
            labels={r['file_sha256']:ws.display_name(r) for r in ws.originals()}
            h=st.selectbox(t('新分析文件','New analysis document'),tasks,format_func=lambda x:labels.get(x,x[:12]),key='intake_task')
            if st.button(t('匯入新分析候選','Import new analysis candidates'),key='intake_new'):
                intake.task(h,True);st.success(t('候選已保存；可建立研究版本。','Candidates saved; assemble a review revision.'))
    _r5_assemble(st,lang,ws,cutoff or date.today().isoformat())
    if not active:return
    m,s,spec,d,stats=active;sections={'date':t('發布日期','Publication date'),'source':t('來源及圖片','Source and visuals'),'identity':t('計畫身分','Initiative identity'),'commitment':t('承諾及編碼','Commitment and coding'),'relation':t('跨文件配對','Cross-document relations'),'inventory':t('搜尋完整性','Search completeness')}
    section=st.radio(t('審核工作','Review task'),list(sections),format_func=sections.get,key='r5_review_task')
    if section=='date':_r5_date_review(st,lang,ws,m,s)
    elif section=='source':_r5_source_review(st,lang,ws,m,s,spec)
    elif section=='identity':_r5_review_identity(st,lang,ws,m,s)
    elif section=='commitment':_r5_commitment_review(st,lang,ws,m,s)
    elif section=='relation':_r5_relation_review(st,lang,ws,m,s)
    else:_r5_inventory_review(st,lang,ws,m,s,spec,d)

def _r5_diagnostics(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e);ws=Workspace(root);active=_r5_active(st,ws)
    _r5_header(st,lang,'設定與診斷','Settings & diagnostics','檢查研究來源、日期與搜尋缺漏；舊版研究紀錄分開保存。','Inspect source, date and search gaps. Historical research remains separate.')
    newcutoff=st.date_input(t('新研究版本觀察截止日','Cutoff for new revisions'),value=date.fromisoformat(cutoff or date.today().isoformat()),max_value=date.today(),key='r5_new_cutoff');st.session_state['m4_cutoff_saved']=newcutoff
    if active:
        m,s,spec,d,stats=active;st.caption(t('所選版本的截止日固定為：','Selected revision cutoff is frozen: ')+m['cutoff']);kpis(st,[('blue',t('來源','Sources'),len(s.sources),t('所選版本','Selected revision'),'file'),('amber',t('未確認發布日期','Unresolved publication dates'),sum(not x.publication for x in s.sources if x.source_type!='OFFICIAL_METADATA'),t('不可用財務年度代替','Fiscal year is not publication date'),'clock'),('teal',t('完整來源審核','Verified sources'),sum(bool(x) for x in d['source_checks'].values()),t('包含搜尋來源與視覺檢查','Includes provenance and visual checks'),'check')])
        with st.expander(t('未完成的研究條件','Unresolved research requirements')):
            for k,v in stats['sample_flow_12']['exclusion_reasons'].items():st.write(k+' · '+str(v))
    st.subheader(t('銀行身分與官方來源','Bank identity and official sources'))
    issuers=ws.issuers();st.dataframe([{t('銀行','Bank'):v['name'],'CIK':v['cik'],t('官方來源','Official sites'):', '.join(v['domains']),t('狀態','Status'):t('已建立','Configured') if v['cik'] else t('待 SEC 查核','SEC verification pending')} for v in issuers.values()],hide_index=True,width='stretch')
    pending=[k for k,v in issuers.items() if not v['cik']]
    if pending:
        identity=st.selectbox(t('待查核銀行','Bank to verify'),pending,format_func=ws.issuer_labels().get,key='r51_verify_issuer');email=configured_sec_contact(root=root);ok=st.checkbox(t('同意免費 SEC 身分查詢','Authorize free SEC identity lookup'),key='r51_verify_allow')
        if not _valid_sec_contact(email):st.info(t('請先在 .env 設定 SEC_CONTACT_EMAIL。','Set SEC_CONTACT_EMAIL in .env before issuer verification.'))
        if st.button(t('查核並建立官方來源','Verify issuer and configure sources'),key='r51_verify',disabled=not ok or not _valid_sec_contact(email)):ws.verify_issuer(identity,email,ok);st.rerun()
    st.subheader(t('取得官方發布證據','Obtain official publication evidence'))
    issuer=st.selectbox(t('銀行','Bank'),[k for k,v in issuers.items() if v['cik']],format_func=ws.issuer_labels().get,key='r5_date_issuer');contact=configured_sec_contact(root=root);req=st.number_input(t('HTTP 請求上限','HTTP request limit'),min_value=1,max_value=500,value=100,key='r5_date_budget');allow=st.checkbox(t('同意連線官方來源，不使用付費 AI。','Authorize official-source HTTP requests; no paid AI.'),key='r5_date_allow')
    if not _valid_sec_contact(contact):st.info(t('請先在 .env 設定 SEC_CONTACT_EMAIL。','Set SEC_CONTACT_EMAIL in .env before official retrieval.'))
    with st.expander(t('查詢年報 SEC 申報紀錄','Find annual-report SEC filing records')):
        start=st.date_input(t('起日','Start'),value=date(2022,1,1),key='r5_annual_start');end=st.date_input(t('迄日','End'),value=date.today(),max_value=date.today(),key='r5_annual_end')
        if st.button(t('查詢申報紀錄','Find filing records'),key='r5_annual_query',disabled=not allow or not _valid_sec_contact(contact)):cid,r=ws.date_candidates(issuer,start,end,contact,int(req),allow);st.session_state['r5_last_date_case']=cid;st.rerun()
        for case in ws.cases():
            r=case.get('report',{})
            if 'local_reports' in r:st.caption(ws.issuer_labels()[r['issuer_id']]);st.dataframe([{t('申報日（非發布日）','Filing date (not release date)'):x['sec_public_availability_date'],t('原始雜湊相符','Exact hash match'):x['exact_local_hash_match'],t('官方網址','Official URL'):x['source_url']} for x in r.get('date_candidates',[])],hide_index=True,width='stretch')
    with st.expander(t('下載特定官方文件或發布紀錄','Fetch a particular official document or release record')):
        url=st.text_input(t('官方 HTTPS 網址','Official HTTPS URL'),key='r5_record_url')
        if st.button(t('取得官方原始資料','Fetch official source'),key='r5_fetch_record',disabled=not allow or not _valid_sec_contact(contact) or not url.strip()):cid,r=ws.fetch_record(issuer,url,contact,int(req),allow);st.session_state['r5_last_date_case']=cid;st.rerun()
        st.caption(t('取得後請至文件庫加入所選研究版本，或在研究審核使用發布日期引文。','Attach retrieved records in the library or use their publication anchors in Research review.'))
    with st.expander(t('舊版研究紀錄（唯讀）','Historical research (read only)')):
        if Path(db).is_file() and st.checkbox(t('查看歷史研究紀錄','Show historical research records'),key='r5_legacy_show'):
            ds,stats=context(db,root,cutoff);st.write(t('舊版承諾：','Historical commitments: ')+str(ds['counts']['tracked']));st.write(t('舊版核准樣本：','Historical approved sample: ')+str(ds['counts']['approved']));st.caption(t('舊版紀錄不計入新版統計，不在此修改。','Historical records are excluded from new statistics and not editable here.'))
        elif not Path(db).is_file():st.info(t('沒有舊版資料庫。','No historical database.'))

def _r5_display_summary(st,lang,ws,s,kind,ids,key):
    import os
    from jobs import DEFAULT_MODEL
    t=lambda z,e:tr(lang,z,e);summary=ws.display_summary(s,kind,ids)
    if summary:
        st.write(summary['summary_'+lang]);st.caption(t('AI 顯示摘要，原始引文才是研究證據。','AI display summary; only original evidence is used for research.'));return
    with st.expander(t('雙語摘要（選用）','Bilingual display summary (optional)')+' · '+key[-6:]):
        st.caption(t('R2 資料契約未儲存雙語摘要。目前可另行授權生成一次，切換語言不會重新呼叫。','R2 does not store bilingual summaries. Authorize a one-time generation; language switching never calls AI.'))
        ok=st.checkbox(t('授權一次摘要請求','Authorize one summary attempt'),key='r5_display_allow_'+key)
        if st.button(t('產生雙語摘要','Generate bilingual summary'),key='r5_display_generate_'+key,disabled=not ok):
            result=ws.generate_display_summary(s,kind,ids,os.getenv('OPENAI_MODEL',DEFAULT_MODEL),ok)
            if result:st.rerun()
            else:st.warning(t('摘要未通過保守驗證，保留原始引文。','Summary did not pass conservative validation; original evidence retained.'))

def _compact_analyze(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    from semantic_document_ui import render_common
    return render_common(st,lang,root)


R5_ROUTES={'overview':_r5_overview,'analyze':_compact_analyze,'results':_r5_results,'library':_r5_library,'review':_r5_review,'diagnostics':_r5_diagnostics}


def render_page(st,lang,db,root,cutoff,page):
    """Single production dispatcher; legacy overview routes to insights."""
    if page=='overview':page='results'
    if page in ADVANCED_PAGES:
        from semantic_app_run import local_reviewer
        if not local_reviewer():
            st.warning(tr(lang,'此工具需要本機審查者模式。','This tool requires local operator mode.'))
            return
    route=R5_ROUTES[page]
    if page in {'overview','results','library'}:
        from research_archive import render
        return render(st,lang,db,root,cutoff,page,route)
    return route(st,lang,db,root,cutoff)
