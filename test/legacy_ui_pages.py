"""Retired M4 views: historical regression only; never imported by the product."""
from __future__ import annotations

# --- M4 Service ---
import json,sqlite3
from pathlib import Path
from contextlib import closing
from datetime import date
from collections import Counter
from tracking import DEFAULT_DB, _readonly, current_registry, persist_review, _read_snapshots
from identity import resolve, alias_review_candidates, POLICY_VERSION
from tracking import read_report, persist, build_snapshot
from analytics import ROOT, read_dataset, template, apply_review
from evaluation import source_inventory, source_file, require, verify_scope, validate_review, empty_review, draft_adjudication, evaluate_gold
from analytics import analyze
from jobs import list_jobs, job_info, list_repairs
from integrity import source_traceability
from retrieval import configured_sec_contact

def _valid_sec_contact(value):
    import re
    return bool(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',value or ''))

PAGES={
 'overview':('研究總覽','Dashboard'), 'analyze':('分析文件','Analyze Documents'),
 'results':('研究結果','Research Results'), 'library':('文件庫','Document Library'),
 'review':('研究審核','Research Review'), 'diagnostics':('設定與診斷','Settings & Diagnostics')}
MAIN_PAGES=('overview','analyze','results','library')
ADVANCED_PAGES=('review','diagnostics')

def context(db=DEFAULT_DB,root=ROOT,cutoff=None):
    cutoff=cutoff or date.today().isoformat()
    ds=read_dataset(db,cutoff,root)
    return ds,analyze(ds)

def snapshot(db=DEFAULT_DB):
    with closing(_readonly(db)) as con:
        con.execute('BEGIN');s,_=build_snapshot(con)
    return s

def originals(root=ROOT):
    return source_inventory(root)

def read_original(sha256,root=ROOT):
    inv=originals(root);require(sha256 in inv,'Original not available in corpus')
    return source_file(root,inv[sha256])

def submit_review(kind,plan,*,db=DEFAULT_DB,root=ROOT,cutoff=None,confirmed=False):
    """Only called on explicit GUI submit. Backend validators still enforce snapshot bindings.
    Source integrity checked before any grouping or tracking write, as well as M3 review.
    """
    require(confirmed is True,'Explicit human confirmation required')
    require(kind in ('grouping','tracking','research'),'Unknown review kind')
    cutoff=cutoff or date.today().isoformat()
    if kind=='research':
        require(plan.get('as_of')==cutoff,'Research review cutoff mismatch')
        return apply_review(db,root,plan)
    report=read_report(db,cutoff)
    require(source_traceability(root,db,report)['passed'],'Original-source traceability failed; no review saved')
    if kind=='grouping':return persist_review(db,plan)
    return persist(db,cutoff,plan)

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

def load_json_bytes(raw):
    require(isinstance(raw,bytes) and len(raw)<=20*1024*1024,'JSON file exceeds 20 MB')
    value=json.loads(raw.decode('utf-8-sig'));require(isinstance(value,dict),'Expected JSON object')
    return value


# --- M4 View ---
import json,sqlite3
from datetime import date
from pathlib import Path

from analytics import ROOT, DEFAULT_DB, FIELDS, CODEBOOK, template
from tracking import read_report
from tracking import current_registry
from evaluation import digest
from ui_components import LABELS
from jobs import job_info, list_repairs
from ui_components import kpis, page_heading, section_heading

SCOPES=['PRODUCT_ROLLOUT','FEATURE_OR_CAPABILITY','IMPLEMENTATION','OTHER']

def tr(lang,zh,en):return en if lang=='en' else zh

def show_title(st,lang,zh,en,subzh='',suben=''):
    st.title(tr(lang,zh,en))
    if subzh:st.caption(tr(lang,subzh,suben))

def download(st,lang,name,body,key):
    st.download_button(tr(lang,'下載 '+name,'Download '+name),json.dumps(body,ensure_ascii=False,indent=2),file_name=name,mime='application/json',key=key)




def anchors(st,items):
    for a in items:
        st.caption(a['filename']+' · '+a['source_locator']+' · '+str(a.get('publication_date') or 'Unknown'));st.write(a['selected_quote']);st.caption(a['file_sha256']+' · '+a['evidence_id'])
        if a.get('source_flags'):st.warning(str(a['source_flags']))

def links(st,row):
    for l in row['links']:
        st.caption(l['relation_type']+' · '+l['review_status']+' · '+l['polarity'])
        for p in l['pairs']:
            a=p['later_anchor'];st.write(a['original_quote']);st.caption(a['document']['filename']+' · '+a['source_locator'])
        if l.get('review'):st.write(l['review'])
    if not row['links']:st.write('—')

def _save(st,lang,kind,plan,db,root,cutoff,confirmed):
    t=lambda z,e:tr(lang,z,e)
    try:
        submit_review(kind,plan,db=db,root=root,cutoff=cutoff,confirmed=confirmed)
    except (ValueError,OSError,sqlite3.Error,KeyError,TypeError) as exc:st.error(str(exc));return
    st.session_state['m4_notice']=t('人工審核已追加保存。請以更新後的版本繼續。','Human review appended. Continue using the refreshed snapshot.')
    st.rerun()

def review_center(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e);cutoff=cutoff or date.today().isoformat()
    page_heading(st,t('研究審核中心','Research review center'),t('依序確認承諾分組、後續證據與搜尋涵蓋，再核准研究納入。','Confirm grouping, review evidence and coverage, then approve research inclusion.'),t('進階工具','ADVANCED TOOLS'))
    st.warning(t('這是本機研究者介面，不是登入驗證系統。每項決策需由實際審核者確認；修改上游快照可能使下游審核失效。','Local researcher interface, not an authentication system. Every decision needs actual human review; upstream changes can invalidate downstream reviews.'))
    if st.session_state.get('m4_notice'):st.success(st.session_state.pop('m4_notice'))
    target=st.session_state.pop('m4_review_target',None)
    if target:
        for k in ('m4_r_cid','m4_t_cid','m4_group_select'):st.session_state[k]=target
    mode=st.radio(t('審核階段','Review stage'),['grouping','tracking','research','gold'],format_func=lambda k:dict(grouping=t('1. 承諾分組','1. Grouping'),tracking=t('2. 證據與搜尋','2. Evidence & coverage'),research=t('3. 研究納入及編碼','3. Research inclusion & coding'),gold=t('4. 獨立品質標註','4. Independent quality labels'))[k],horizontal=True,key='m4_review_stage')
    if mode=='gold':
        render_gold(st,lang,db,root,cutoff);return
    reviewer=st.text_input(t('實際審核者姓名／代號','Actual reviewer name / ID'),key='m4_reviewer')
    if mode=='grouping':grouping_form(st,lang,db,root,cutoff,reviewer)
    elif mode=='tracking':tracking_form(st,lang,db,root,cutoff,reviewer)
    else:research_form(st,lang,db,root,cutoff,reviewer)

def grouping_form(st,lang,db,root,cutoff,reviewer):
    t=lambda z,e:tr(lang,z,e);reg=current_registry(db);report=read_report(db,cutoff);cs={c['commitment_id']:c for c in reg['candidates']};base={'registry_id':reg['registry_id'],'reviewer':reviewer,'decisions':[]}
    if not cs:st.info(t('沒有候選承諾。','No candidate commitments.'));return
    if st.session_state.get('m4_group_select') not in cs:st.session_state.pop('m4_group_select',None)
    action=st.selectbox(t('分組決策','Grouping decision'),['CONFIRM','REJECT','UNCERTAIN','MERGE','SPLIT'],index=2,key='m4_group_action')
    fmt=lambda k:f"{cs[k]['initiative'] or 'Unknown'} · {cs[k]['statement'][:110]}"
    ids=st.multiselect(t('選擇合併承諾','Select commitments to merge'),list(cs),format_func=fmt,key='m4_merge') if action=='MERGE' else [st.selectbox(t('選擇候選承諾','Candidate commitment'),list(cs),format_func=fmt,key='m4_group_select')]
    for cid in ids:
        st.write(cs[cid]['statement']);anchors(st,cs[cid]['sources'])
        matched=[r for r in report['rows'] if r['commitment_id']==cid or (r.get('grouping_review') and cid in r['grouping_review']['decision']['candidate_ids'])]
        for r in matched:st.caption(r['grouping_status'])
    prefix='m4_group_'+digest([reg['registry_id'],report['snapshot_id'],ids,action])[:20]
    d={'action':action,'candidate_ids':ids,'rationale':st.text_area(t('決策理由','Decision rationale'),key=prefix+'reason')}
    if action in ('CONFIRM','MERGE'):d['scope']=st.selectbox(t('確認範圍','Confirmed scope'),SCOPES,key=prefix+'scope')
    if action=='SPLIT':
        n=st.number_input(t('拆分數量','Number of parts'),min_value=2,max_value=8,value=2,key=prefix+'parts_n');d['parts']=[]
        for i in range(n):d['parts'].append({'quote':st.text_area(t('原文片段','Exact quote')+f' {i+1}',key=prefix+f'part_{i}'),'scope':st.selectbox(t('範圍','Scope')+f' {i+1}',SCOPES,key=prefix+f'part_scope_{i}')})
    base['decisions']=[d];ok=st.checkbox(t('我已查閱原始來源並確認這項分組決策。','I reviewed original sources and confirm this grouping decision.'),key=prefix+'attest')
    if st.button(t('保存分組決策','Save grouping decision'),disabled=not(ok and reviewer.strip() and ids),key=prefix+'save'):_save(st,lang,'grouping',base,db,root,cutoff,ok)

def tracking_form(st,lang,db,root,cutoff,reviewer):
    t=lambda z,e:tr(lang,z,e);r=read_report(db,cutoff);rows={x['commitment_id']:x for x in r['rows']}
    if not rows:st.info(t('沒有承諾。','No commitments.'));return
    if st.session_state.get('m4_t_cid') not in rows:st.session_state.pop('m4_t_cid',None)
    cid=st.selectbox(t('選擇承諾','Commitment'),list(rows),format_func=lambda k:rows[k]['statement'][:120],key='m4_t_cid');x=rows[cid];prefix='m4_t_'+digest([r['report_id'],cid])[:20]
    st.write(x['statement']);anchors(st,x['source_anchors']);links(st,x);st.caption(x['outcome_signal']);st.write(x['coverage'] or t('尚無搜尋紀錄','No coverage record'))
    base={'snapshot_id':r['snapshot_id'],'reviewer':reviewer,'coverage':[],'links':[]}
    if x['links'] and st.checkbox(t('審核候選關聯','Review candidate link'),key=prefix+'linkon'):
        ls={l['link_id']:l for l in x['links']};lid=st.selectbox(t('關聯','Link'),list(ls),format_func=lambda k:ls[k]['relation_type']+' · '+k,key=prefix+'lid');base['links']=[{'link_id':lid,'decision':st.selectbox(t('關聯決策','Link decision'),['UNCERTAIN','SUPPORTED','REJECTED'],key=prefix+'ldec'),'rationale':st.text_area(t('關聯理由','Link rationale'),key=prefix+'lr')}]
    if st.checkbox(t('記錄搜尋涵蓋／評估時間','Record search coverage / evaluation timing'),key=prefix+'covon'):
        def lines(key,label):return [v.strip() for v in st.text_area(label,key=prefix+key).splitlines() if v.strip()]
        start=st.text_input(t('搜尋起日 YYYY-MM-DD','Search start YYYY-MM-DD'),key=prefix+'start');end=st.text_input(t('搜尋截止日 YYYY-MM-DD','Search end YYYY-MM-DD'),value=cutoff,key=prefix+'end')
        c={'commitment_id':cid,'search_start':start,'search_end':end,'source_types':lines('types',t('來源種類（每行一項）','Source types (one per line)')),'search_terms':lines('terms',t('搜尋詞（每行一項）','Search terms (one per line)')),'scope_description':st.text_area(t('明確搜尋範圍','Declared search scope'),key=prefix+'scope'),'missing_sources':lines('missing',t('缺少來源（每行一項）','Missing sources (one per line)')),'status':st.selectbox(t('涵蓋狀態','Coverage status'),['INCOMPLETE','REVIEWED_DECLARED_SCOPE'],key=prefix+'status'),'rationale':st.text_area(t('涵蓋判斷理由','Coverage rationale'),key=prefix+'rationale'),'documents_reviewed':[],'not_before':None,'timing_basis':None,'cue_resolutions':[]}
        docs={d['document_ref']:d for d in r['documents']};refs=st.multiselect(t('確實查閱的文件','Actually reviewed documents'),list(docs),format_func=lambda k:docs[k]['filename']+' · '+k,key=prefix+'refs')
        for ref in refs:
            d=docs[ref];st.caption(d['filename']+' · '+d['parser_status']);c['documents_reviewed'].append({'document_ref':ref,'publication_date':st.text_input(t('發布日','Publication date'),value=d['publication_date'] or '',key=prefix+ref+'date'),'date_basis':st.text_input(t('日期依據','Date basis'),key=prefix+ref+'basis'),'review_note':st.text_area(t('查閱紀錄','Review note'),key=prefix+ref+'note')})
        maturity=st.text_input(t('可評估日期（選填 YYYY-MM-DD）','Not-before date (optional YYYY-MM-DD)'),key=prefix+'maturity').strip();c['not_before']=maturity or None
        if maturity:c['timing_basis']=st.text_area(t('原始時間依據','Source-backed timing basis'),key=prefix+'timing')
        for cue in x['screening']['unresolved_source_or_time_cues']:
            st.write(cue);k=cue['cue_id'];choice=st.selectbox(t('線索處理','Cue resolution'),['UNRESOLVED','NOT_RELEVANT','OUT_OF_DECLARED_SCOPE'],key=prefix+k+'decision')
            if choice!='UNRESOLVED':c['cue_resolutions'].append({'cue_id':k,'decision':choice,'rationale':st.text_area(t('線索理由','Cue rationale'),key=prefix+k+'reason')})
        base['coverage']=[c]
    ok=st.checkbox(t('我已查閱原始文件；確認以上是我的人工判斷。','I reviewed the originals and confirm these are my human judgments.'),key=prefix+'attest')
    if st.button(t('保存證據／搜尋審核','Save evidence / coverage review'),disabled=not(ok and reviewer.strip() and (base['coverage'] or base['links'])),key=prefix+'save'):_save(st,lang,'tracking',base,db,root,cutoff,ok)

def research_form(st,lang,db,root,cutoff,reviewer):
    t=lambda z,e:tr(lang,z,e);r=read_report(db,cutoff);packet=template(r);refs={x['commitment_id']:x for x in packet['references']}
    if not refs:st.info(t('沒有可審核承諾。','No commitments to review.'));return
    if st.session_state.get('m4_r_cid') not in refs:st.session_state.pop('m4_r_cid',None)
    cid=st.selectbox(t('選擇承諾','Commitment'),list(refs),format_func=lambda k:refs[k]['statement'][:120],key='m4_r_cid');x=refs[cid];prefix='m4_r_'+digest([r['report_id'],cid])[:20]
    st.write(x['statement']);anchors(st,x['anchors']);st.write(x['tracking']);st.caption(t('資格限制：','Eligibility blockers: ')+str(x['eligibility_blockers']))
    ds,_=context(db,root,cutoff);existing=next((a for a in ds['rows'] if a['commitment_id']==cid),None)
    if existing:st.caption(t('目前研究狀態：','Current research status: ')+existing['approval_status'])
    if existing and existing['research_review']:
        with st.expander(t('已儲存審核','Saved review')):st.write(existing['research_review'])
    allowed=['DEFER','EXCLUDE']+([] if x['eligibility_blockers'] else ['APPROVE'])
    decision=st.selectbox(t('研究納入決策','Inclusion decision'),allowed,key=prefix+'decision');d={'commitment_id':cid,'row_sha256':x['row_sha256'],'decision':decision,'reason':st.text_area(t('納入／排除理由','Inclusion / exclusion rationale'),key=prefix+'reason'),'research_scope':None,'scope_reason':None,'coding':None,'outcome_attestation':None}
    if decision=='APPROVE':
        d['research_scope']=st.selectbox(t('研究分類','Research scope'),['UNDETERMINED','AI','DIGITAL'],key=prefix+'scope');d['scope_reason']=st.text_area(t('分類理由（來源位置）','Scope rationale (source locator)'),key=prefix+'scope_reason');d['coding']={}
        options={a['anchor_id']:a for a in x['anchors'] if a.get('analysis_scope')!='FOCUSED_EXPLORATORY'}
        for f,values in FIELDS.items():
            with st.expander(f+' · '+CODEBOOK[f]):
                v=st.selectbox(t('編碼','Code'),[None,*values],format_func=lambda x:'Unknown / 未知' if x is None else str(x),key=prefix+f+'value');why=st.text_area(t('編碼依據','Coding rationale'),key=prefix+f+'why');ids=st.multiselect(t('原始承諾引文','Original commitment anchors'),list(options),format_func=lambda k:options[k]['selected_quote'][:120],key=prefix+f+'anchors');d['coding'][f]={'value':v,'rationale':why,'anchor_ids':ids}
        d['outcome_attestation']={'reviewed':st.checkbox(t('已獨立確認後續成果判斷','Independently reviewed outcome assessment'),key=prefix+'outcome'),'rationale':st.text_area(t('成果判斷理由（即使尚未確認也需說明）','Outcome rationale (including if unresolved)'),key=prefix+'outcome_reason')}
    base={**packet['plan'],'reviewer':reviewer,'decisions':[d]};ok=st.checkbox(t('我已確認原文、編碼及納入決策。','I confirm the original sources, coding and inclusion decision.'),key=prefix+'attest')
    if st.button(t('保存研究審核','Save research review'),disabled=not(ok and reviewer.strip()),key=prefix+'save'):_save(st,lang,'research',base,db,root,cutoff,ok)

def diagnostic_page(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e)
    section_heading(st,t('系統健康狀態','System health'),t('唯讀檢查，不會自動修復或重新呼叫 API。','Read-only checks; no automatic repair or API calls.'),'blue')
    d=diagnostics(db,root,cutoff);healthy=d['integrity']==['ok']
    kpis(st,[('teal' if healthy else 'red','SQLite',t('正常','OK') if healthy else t('需檢查','CHECK'),t('資料庫完整性','Database integrity'),'check'),('teal' if not d['foreign_key_violations'] else 'red',t('外部鍵違規','Foreign-key violations'),d['foreign_key_violations'],t('資料關聯完整性','Relational integrity'),'link'),('blue',t('分析任務','Analysis jobs'),d['job_count'],t('已保存的分析工作','Saved analysis jobs'),'file')])
    with st.expander(t('分析狀態及文件診斷','Analysis status and document diagnostics')):
        st.write(d['job_statuses']);st.dataframe(d['documents'],hide_index=True);st.caption(str(d['versions']))
    with st.expander(t('銀行識別與別名核對','Issuer identity and alias review')):
        info=d['issuer_identity'];st.caption(t('已核對別名共用識別值；未確認名稱維持獨立，不進行模糊合併。','Reviewed aliases share an identity key; unverified names remain distinct. No fuzzy merging.'))
        st.dataframe(info['inventory'],hide_index=True)
        if info['possible_aliases_for_review']:
            st.warning(t('以下名稱可能是同一企業，需先核對正式來源再更新別名規則。','These names may refer to the same issuer; verify official sources before updating the alias policy.'))
            for pair in info['possible_aliases_for_review']:st.write(' / '.join(pair))
        else:st.caption(t('目前沒有依公司名稱後綴發現的待核對別名。','No suffix-based alias review candidates currently detected.'))
        st.caption(info['policy_version'])
    if d['jobs']:
        jobs={j['job_id']:j for j in d['jobs']};jid=st.selectbox(t('工作診斷','Job diagnostics'),list(jobs),format_func=lambda k:', '.join(jobs[k]['filenames'])+' · '+jobs[k]['status'],key='m4_diag_job');j=job_info(jid,db);st.write({k:j.get(k) for k in ('status','model','completed_chunks','total_chunks','max_calls','error_message','updated_at')});st.write([{k:v.get(k) for k in ('repair_id','status','error_message','created_at')} for v in list_repairs(jid,db)])
    if st.button(t('重新核對原始來源及 PDF 文字涵蓋','Recheck original sources and PDF text coverage'),key='m4_diag_recheck'):
        from integrity import source_traceability
        r=read_report(db,cutoff);checked=source_traceability(root,db,r);st.write({'passed':checked['passed'],'checked':checked['checked'],'failures':checked['failures']})
        for item in checked['documents']:
            pdf=item.get('pdf_diagnostics') or {};st.write({'filename':item['filename'],'stored_parser_status':item['stored_parser_status'],'current_text_coverage_status':item['current_text_coverage_status'],'source_sections_unchanged':item['source_sections_unchanged'],'blank_visible_pages':pdf.get('blank_visible_pages',[]),'unresolved_pages':pdf.get('unresolved_pages',[])})
        st.caption(t('原有解析狀態保持不變；歷史 PARTIAL 仍限制完整搜尋涵蓋核准。','Historical parser status is unchanged; stored PARTIAL still restricts complete coverage approval.'))
    st.caption(t('舊版 CSV 流程已凍結，完整測試仍包含已知失敗。請參考驗收報告；不代表新版全部測試通過。','Legacy CSV flow remains frozen; full regression still reports known failures. See acceptance report; not an all-green suite.'))


# --- M4 Gold View ---
import json,sqlite3
from evaluation import build_scope, verify_scope, empty_review, validate_review, validate_label, section_map, draft_adjudication, validate_adjudication, evaluate_gold, META, CODE, RELATIONS
from models import EvidenceType, OutcomeSignal, Rollout




def _file(st,label,key):
    f=st.file_uploader(label,type=['json'],key=key)
    return load_json_bytes(f.getvalue()) if f else None


def label_editor(st,lang,scope,text,doc,prefix):
    t=lambda z,e:tr(lang,z,e);sections={s['section_id']:s for s in doc['sections']}
    if not sections:return None
    sid=st.selectbox(t('來源區段','Source section'),list(sections),format_func=lambda k:sections[k]['locator']+' · '+k,key=prefix+'section')
    st.text_area(t('來源文字（唯讀）','Source text (read-only)'),value=text[sid],height=260,disabled=True,key=prefix+'source_'+sid)
    quote=st.text_area(t('逐字引文','Exact quote'),key=prefix+'quote');bank=st.text_input(t('銀行（未知留空）','Bank (blank if unknown)'),key=prefix+'bank').strip() or None;initiative=st.text_input(t('計畫／產品（未知留空）','Initiative / product (blank if unknown)'),key=prefix+'init').strip() or None
    kind=st.selectbox(t('證據類型','Evidence type'),list(EvidenceType._value2member_map_),key=prefix+'type');meta={}
    with st.expander(t('事件日期、KPI 與其他中繼資料（無則留空）','Event dates, KPI and metadata (blank if absent)')):
        for f in META:meta[f]=st.text_input(f,key=prefix+'meta'+f).strip() or None
    coding=None
    if kind=='COMMITMENT':
        coding={}
        for f in CODE:
            options=list(Rollout._value2member_map_) if f=='rollout' else ([0,1,2] if f in ('specificity','timeframe') else [0,1]);v=st.selectbox(f,[None,*options],format_func=lambda k:'—' if k is None else str(k),key=prefix+'code'+f);coding[f]=v
    notes=st.text_area(t('證據分類與編碼理由','Evidence and coding rationale'),key=prefix+'notes')
    return {'section_id':sid,'quote':quote,'bank':bank,'initiative':initiative,'bank_aliases':[],'initiative_aliases':[],'evidence_type':kind,'metadata':meta,'coding':coding,'notes':notes}


def review_editor(st,lang,scope,text,review,prefix):
    t=lambda z,e:tr(lang,z,e);review['reviewer_id']=st.text_input(t('審核者 ID','Reviewer ID'),value=review['reviewer_id'],key=prefix+'person');docmap={d['sha256']:d for d in scope['documents']};labels={d['document_sha256']:d for d in review['documents']}
    h=st.selectbox(t('文件','Document'),list(docmap),format_func=lambda k:docmap[k]['path'],key=prefix+'doc');doc=docmap[h];r=labels[h];p=prefix+h
    st.caption(t('獨立閱讀原始文件的所有文字區段，不可參照 AI 預測或其他審核者答案。','Independently read all original text sections; do not consult predictions or another reviewer’s labels.'))
    entry=label_editor(st,lang,scope,text,doc,p)
    if st.button(t('新增人工證據標註','Add human evidence label'),key=p+'add',disabled=entry is None):
        validate_label(entry,text,section_map(scope),h);r['labels'].append(entry)
    for i,row in enumerate(r['labels']):
        with st.expander(f"{i+1}. {row['evidence_type']} · {row['quote'][:100]}"):
            st.write(row)
            if st.button(t('移除這項標註','Remove label'),key=p+'del'+str(i)):r['labels'].pop(i);st.rerun()
    r['notes']=st.text_area(t('整份文件的查閱紀錄（無證據也要說明）','Full-document review notes (including zero labels)'),value=r['notes'],key=p+'docnotes')
    r['all_text_reviewed']=st.checkbox(t('我已閱讀整份文件的所有文字區段','I reviewed all text sections in this document'),value=r['all_text_reviewed'],key=p+'docattest')
    if scope.get('tracking'):
        review['tracking_reviewed']=st.checkbox(t('納入獨立後續成果及配對標註','Include independent follow-up and matching labels'),value=review['tracking_reviewed'],key=prefix+'tracking')
        if review['tracking_reviewed']:
            refs={x['commitment_id']:x for x in scope['tracking']['commitments']}
            if refs:
                cid=st.selectbox(t('承諾','Commitment'),list(refs),format_func=lambda k:refs[k]['statement'][:100],key=prefix+'tcid');trr=next(x for x in review['tracking'] if x['commitment_id']==cid);p=prefix+cid;st.write(refs[cid]);choices=[None,*OutcomeSignal._value2member_map_];trr['outcome_signal']=st.selectbox(t('獨立成果判斷','Independent outcome judgment'),choices,index=choices.index(trr['outcome_signal']),key=p+'outcome');trr['notes']=st.text_area(t('判斷理由','Rationale'),value=trr['notes'],key=p+'tnote')
                if trr['outcome_signal']=='FOUND':
                    later=st.selectbox(t('後續文件','Later document'),list(docmap),format_func=lambda k:docmap[k]['path'],key=p+'later');sects={s['section_id']:s for s in docmap[later]['sections']};sid=st.selectbox(t('後續區段','Later section'),list(sects),format_func=lambda k:sects[k]['locator'],key=p+'sid');st.text_area(t('後續來源文字','Later source text'),value=text[sid],disabled=True,height=160,key=p+'latertext'+sid)
                    link={'document_sha256':later,'section_id':sid,'quote':st.text_area(t('後續原文','Later exact quote'),key=p+'lquote'),'relation_type':st.selectbox(t('關聯類型','Relation type'),sorted(RELATIONS),key=p+'relation')}
                    if st.button(t('新增人工關聯標註','Add human link label'),key=p+'addlink'):
                        from evaluation import verify_anchor
                        verify_anchor(link,text,section_map(scope));trr['links'].append(link)
                for i,l in enumerate(trr['links']):
                    st.write(l)
                    if st.button(t('移除關聯','Remove link')+f' {i+1}',key=p+'dellink'+str(i)):trr['links'].pop(i);st.rerun()
        else:
            # No implied labels: disabling tracking resets only tracking-specific draft fields.
            review['tracking']=empty_review(scope)['tracking']
    review['independent_source_review']=st.checkbox(t('我獨立完成來源查閱，沒有使用 AI 預測作為答案','I independently reviewed sources without using AI predictions as answers'),value=review['independent_source_review'],key=prefix+'independent')
    st.caption(t('已查閱文件：','Reviewed documents: ')+str(sum(x['all_text_reviewed'] for x in review['documents']))+'/'+str(len(review['documents'])))
    return review


def render_gold(st,lang,db,root,cutoff):
    t=lambda z,e:tr(lang,z,e);st.subheader(t('獨立品質評估','Independent quality evaluation'))
    st.caption(t('兩位審核者分別在來源模式標註，第三位裁決。下載個別 JSON 後交由裁決者；程式不會驗證真人身分。','Two reviewers label sources separately; a third adjudicates. Exchange individual JSON files with the adjudicator; the app does not authenticate identities.'))
    mode=st.radio(t('操作','Action'),['scope','label','adjudicate','evaluate'],format_func=lambda k:{'scope':t('建立範圍','Freeze scope'),'label':t('獨立標註','Independent labeling'),'adjudicate':t('第三人裁決','Adjudication'),'evaluate':t('正式評分','Evaluation')}[k],horizontal=True,key='m4_gold_mode')
    try:
        if mode=='scope':
            inv=originals(root);hs=st.multiselect(t('選擇原始文件','Select original documents'),list(inv),format_func=lambda k:inv[k]['path'],key='m4_gold_docs');purpose=st.selectbox(t('資料用途','Scope purpose'),['DEVELOPMENT','HELD_OUT_USER_DECLARED'],key='m4_gold_purpose')
            st.caption(t('已用於開發或已看過模型答案的文件不得宣稱為獨立保留測試。','Do not declare development or previously inspected prediction cases held out.'))
            if st.button(t('凍結來源範圍','Freeze source scope'),disabled=not hs,key='m4_gold_freeze'):
                scope,_=build_scope(root,db,hs,cutoff,purpose);st.session_state['m4_gold_scope']=scope
            if st.session_state.get('m4_gold_scope'):download(st,lang,'scope.json',st.session_state['m4_gold_scope'],'m4_gold_scope_download')
            return
        scope=_file(st,t('凍結的 scope.json','Frozen scope.json'),'m4_gold_scope_file')
        if scope is None:return
        text=verify_scope(root,scope);mid=scope['manifest_id'];st.caption(mid)
        if mode=='label':
            # Distinct reviewer sessions/files are necessary for real independence.
            prior=_file(st,t('恢復自己的草稿（選填）','Resume your own draft (optional)'),'m4_gold_resume');key='m4_gold_draft_'+mid
            if key not in st.session_state:st.session_state[key]=empty_review(scope)
            if prior and st.button(t('載入草稿','Load draft'),key='m4_gold_load'):
                if prior.get('manifest_id')!=mid:raise ValueError('Draft scope mismatch')
                st.session_state[key]=prior
            review=review_editor(st,lang,scope,text,st.session_state[key],key);download(st,lang,'review_draft.json',review,key+'draftdl')
            if st.checkbox(t('檢查並下載已完成的標註','Validate and download completed labels'),key=key+'complete'):
                validate_review(review,scope,text);download(st,lang,'review_completed.json',review,key+'finaldl')
            return
        left=_file(st,t('審核者 A 標註','Reviewer A labels'),'m4_gold_a');right=_file(st,t('審核者 B 標註','Reviewer B labels'),'m4_gold_b')
        if left is None or right is None:return
        if mode=='adjudicate':
            draft=draft_adjudication(scope,text,left,right);key='m4_gold_adjud_'+mid+digest(left)+digest(right)
            if key not in st.session_state:st.session_state[key]=draft
            g=st.session_state[key];st.write(t('歧異：','Disagreements: ')+str(g['disagreement_keys']))
            with st.expander(t('比較兩份人工標註（只在裁決階段）','Compare human labels (adjudication only)')):
                a,b=st.columns(2);a.write(left);b.write(right)
            # Expose the full adjudication contract, including additional resolution notes.
            g['final']=review_editor(st,lang,scope,text,g['final'],key)
            for k in g['disagreement_keys']:g['resolution_notes'][k]=st.text_area(t('裁決理由','Resolution rationale')+' '+k,key=key+k)
            notes=st.text_area(t('其他變更裁決理由 JSON（選填，鍵為 doc:hash 或 tracking:id）','Additional change rationales JSON (optional; keys doc:hash or tracking:id)'),key=key+'additional')
            if notes.strip():g['resolution_notes'].update(load_json_bytes(notes.encode()))
            g['adjudicated']=st.checkbox(t('第三位審核者確認最終裁決','Third reviewer confirms final adjudication'),key=key+'attest')
            download(st,lang,'adjudication_draft.json',g,key+'draft')
            if g['adjudicated']:
                validate_adjudication(scope,text,left,right,g);download(st,lang,'adjudication_final.json',g,key+'final')
        else:
            gold=_file(st,t('最終裁決 JSON','Final adjudication JSON'),'m4_gold_final')
            if gold is not None and st.button(t('計算正式品質指標','Compute formal quality metrics'),key='m4_gold_score'):
                st.session_state['m4_gold_result']={'binding':digest([scope,left,right,gold]),'result':evaluate_gold(root,db,scope,left,right,gold)}
            saved=st.session_state.get('m4_gold_result')
            if gold is not None and saved and saved['binding']==digest([scope,left,right,gold]):
                st.write(saved['result']);download(st,lang,'quality_evaluation.json',saved['result'],'m4_gold_result_dl')
    except (ValueError,OSError,sqlite3.Error,KeyError,TypeError,AttributeError) as exc:st.error(str(exc))


# --- Research Statistics View ---
from datetime import date
import json, html
from ui_components import LABELS
from analytics import read_dataset, csv_text, DEFAULT_DB, ROOT
from analytics import analyze
from ui_components import kpis, progress_bar, section_heading


def render_statistics(st,language='zh',db=DEFAULT_DB,*,cutoff=None,root=ROOT):
    en=language=='en';t=lambda zh,eng:eng if en else zh
    if cutoff is None:cutoff=st.date_input(t('研究觀察截止日','Research observation cutoff'),value=date.today(),max_value=date.today(),key='m3_cutoff_'+language)
    if cutoff is None:cutoff=date.today()  # component may return None until initialized
    try:
        ds=read_dataset(db,cutoff if isinstance(cutoff,str) else cutoff.isoformat(),root);s=analyze(ds)
    except (OSError,ValueError) as e:
        st.error(str(e));return
    kpis(st,[('amber',t('追蹤承諾（含未審核）','Tracked commitments (incl. pending)'),ds['counts']['tracked'],t('包含候選紀錄','Includes candidates'),'target'),('teal',t('正式核准承諾','Approved commitments'),ds['counts']['approved'],t('正式研究樣本','Formal research sample'),'check'),('blue',t('核准樣本涵蓋銀行','Banks in approved sample'),s['approved_banks'],t('核准樣本中的唯一銀行','Unique issuers in approved sample'),'bank')])
    st.caption(t('候選清冊與正式研究資料完全分開；截止日或來源版本變更須重新確認審核。','Candidate and approved records are separate; cutoff or input revision changes require renewed review.'))
    section_heading(st,t('候選追蹤狀態','Candidate tracking states'),t('不代表正式研究成果','Not formal research outcomes'),'blue')
    # Plain-language labels and consistent evidence-state colors rather than a raw dict.
    counts=s['candidate_tracking_counts'];total=sum(counts.values());tones={'FOUND':'teal','SEARCH_INCOMPLETE':'amber','UNKNOWN':'slate','SEARCHED_NO_PUBLIC_SIGNAL':'slate','NOT_YET_EVALUABLE':'blue'}
    with st.container(border=True):
        for key,labels in LABELS.items():
            n=counts.get(key,0)
            if not n:continue
            progress_bar(st,labels[en],n,total,tones[key],show_total=False)
    corpus=ds['source_corpus']
    if corpus:st.caption(t('新版 Workbench 已分析原始文件：','Original documents analyzed in current Workbench: ')+str(corpus['analyzed_original_documents'])+' / '+str(corpus['distinct_original_documents']))
    if ds['missing_source_hashes']:st.warning(t('原始文件不完整，正式樣本暫停納入。','Original-source corpus incomplete; approvals withheld.'))
    approved=[r for r in ds['rows'] if r['approval_status']=='APPROVED']
    if not approved:st.info(t('尚無正式核准研究樣本；不計算正式比例、相關性或迴歸。','No approved research sample; no formal proportions, correlations or regression.'))
    else:
        summary=s['approved_summary'];st.write(t('核准樣本的公開揭露訊號','Public disclosure signals in approved sample'))
        st.write({t('已審核且找到','Reviewed present'):summary['reviewed_disclosure_present'],t('指定搜尋範圍未找到','No signal in reviewed scope'):summary['no_signal_in_reviewed_scope'],t('未知／未完成','Unresolved'):summary['unresolved']})
        st.bar_chart({t('已確認公開訊號','Reviewed present'):[summary['reviewed_disclosure_present']],t('未找到','No signal'):[summary['no_signal_in_reviewed_scope']],t('未知','Unresolved'):[summary['unresolved']]})
        for scope in s['scope_results']:
            with st.expander(scope['research_scope']+' — '+t('描述統計','Descriptive analysis')):
                st.dataframe(scope['by_bank']);st.write(scope['sensitivity']);st.dataframe(scope['coding_correlations'])
                for item in scope['by_feature']:
                    st.write(item['field']);st.dataframe(item['groups'])
        with st.expander(t('相同宣告搜尋期間與範圍的比較','Common declared-scope comparisons')):
            st.write(t('符合比較範圍的樣本：','Eligible records: ')+str(s['common_scope_eligible_n']))
            for cohort in s['common_scope_cohorts']:
                st.write(cohort['scope_description']);st.write(cohort['summary']);st.dataframe(cohort['feature_outcome_correlations'])
                for item in cohort['feature_cross_tabs']:st.write(item['field']);st.dataframe(item['groups'])
    st.caption(t('公開揭露不是成功率、ROI 或因果效果。未找到或未搜尋完整不可視為失敗。','Disclosure is not success, ROI or causal impact. Missing follow-up is not failure.'))
    with st.expander(t('下載研究資料','Download research data')):
        st.download_button(t('匯出正式承諾 CSV','Export approved commitments CSV'),'\ufeff'+csv_text(approved),file_name='approved_commitments.csv',mime='text/csv')
        st.download_button(t('匯出未核准清冊 CSV','Export pending/excluded CSV'),'\ufeff'+csv_text([r for r in ds['rows'] if r['approval_status']!='APPROVED']),file_name='pending_or_excluded_commitments.csv',mime='text/csv')
        st.download_button(t('匯出研究統計 JSON','Export research statistics JSON'),json.dumps(s,ensure_ascii=False,indent=2),file_name='research_statistics.json',mime='application/json')
    st.caption(t('正式審核請使用研究審核中心，或 M3 的 review packets。','Use the Review Center or M3 review packets for formal review.'))


# --- M4 Refined View ---
import os, html
from pathlib import Path
import hashlib
from jobs import DEFAULT_DB, AppError, list_jobs, job_info, submit_job, start_worker, authorize_next_stage, recover_stale_job, _bank_identity, result, list_repairs, validate_job_files, submit_repair, start_repair_worker, retry_repair, authorize_repair_retry, recover_stale_repair, REPAIR_LIMIT
from extraction import DEFAULT_MODEL, prepare, ResearchError, confirm_decorative_pages, select_analysis_scope, validate_navigation
from models import EvidenceType
from jobs import feature_title
from jobs import plan_calls, make_session_plan, reusable_full_analysis, STAGE_LIMIT, JOB_LIMIT
from sources import MB, MAX_FILES, MAX_FILE_MB, MAX_BATCH_MB, UploadLimitError, validate_upload_sizes
from analytics import ROOT, FIELDS
from tracking import read_report
from tracking import source_inventory_summary, session_label, research_group, read_discovery

from ui_components import LABELS


from extraction import screen_extraction_gaps
from jobs import attach_display_summaries, summarize_existing_job, DisplaySummaryError
from ui_components import PALETTE, kpis, page_heading, section_heading, progress_bar, reset_filters, load_style, panel_intro, source_heading, next_step, distribution_html

STATUS={'QUEUED':('等待開始','Queued'),'PREPARING':('準備中','Preparing'),'PREFLIGHT':('解析中','Parsing'),
 'ANALYZING':('分析中','Analyzing'),'VALIDATING':('驗證中','Validating'),'PAUSED':('已暫停','Paused'),
 'FAILED':('分析中斷','Interrupted'),'PRELIMINARY':('初步分析完成','Preliminary analysis saved'),'BLOCKED':('需檢查品質','Quality review required')}
FINISHED={'PRELIMINARY','BLOCKED'}
FIELDS_LABEL={'specificity':('具體性','Specificity'),'success_metric':('成功指標','Success metric'),'timeframe':('時間表','Timeframe'),'rollout':('部署方式','Rollout'),'governance':('治理','Governance'),'tracking':('追蹤','Tracking')}
APPROVAL={'APPROVED':('已核准','Approved'),'PENDING':('待研究審核','Pending research review'),'EXCLUDED':('已排除','Excluded')}
COLORS={'FOUND':'#16806c','SEARCH_INCOMPLETE':'#b7791f','UNKNOWN':'#64748b','SEARCHED_NO_PUBLIC_SIGNAL':'#64748b','NOT_YET_EVALUABLE':'#477ba6'}
# Role colors, not performance ratings. Green/teal means evidence located, not success.
SIGNAL_TONE={'FOUND':'teal','SEARCH_INCOMPLETE':'amber','UNKNOWN':'slate','SEARCHED_NO_PUBLIC_SIGNAL':'slate','NOT_YET_EVALUABLE':'blue'}
APPROVAL_TONE={'APPROVED':'teal','PENDING':'amber','EXCLUDED':'slate'}

def role_header(st,label,tone,detail=''):
    section_heading(st,label,detail,tone)

def status_chip(st,label,tone):
    fg,bg=PALETTE[tone]
    st.markdown(f'<span class="bankai-chip" style="color:{fg};background:{bg}">{html.escape(str(label))}</span>',unsafe_allow_html=True)

def metric_text(e):
    """Use stored qualifier/value verbatim; no inferred numbers or invented units."""
    if e.get('metric_value') in (None,''):return ''
    return ' '.join(str(v) for v in (e.get('metric_qualifier'),e.get('metric_value')) if v)

def evidence_metrics(row):
    seen=set();out=[]
    for link in row['links']:
        for pair in link['pairs']:
            a=pair['later_anchor'];e=a.get('evidence') or {};v=metric_text(e)
            k=(a['document']['file_sha256'],a['source_locator'],a['original_quote'])
            if v and k not in seen:out.append((v,e,a));seen.add(k)
    return out

def evidence_first(rows):
    return sorted(rows,key=lambda x:(not bool(x['links']),not bool(evidence_metrics(x)),x['outcome_signal']!='FOUND',str(x.get('bank') or '').casefold(),str(x.get('initiative') or '').casefold(),x['commitment_id']))

def navigation_for_rows(db):
    """Read persisted display metadata without modifying scientific records."""
    with closing(_readonly(db)) as con:
        return {(job,e.evidence_id):e for job,_,_,batch,_ in _read_snapshots(con) for e in batch.evidence}


def commitment_navigation(row, evidence, lang):
    for a in row['source_anchors']:
        e=evidence.get((a['job_id'],a['evidence_id']))
        # Never transfer a composite quotation's summary onto a smaller commitment.
        if e is None or a['selected_quote']!=e.verbatim_quote:continue
        nav=validate_navigation(e.navigation,e.verbatim_quote,e.evidence_type)
        if nav:return nav['title_'+lang],nav['summary_'+lang],True
    if lang=='zh':
        title,origin=feature_title(row['statement'])
        if origin=='SOURCE_PATTERN':return title,None,False
        return '原始承諾（尚無中文摘要）',None,False
    return 'Source excerpt: '+row['statement'][:100],None,False


def comparison_label(lang,row):
    t=lambda z,e:tr(lang,z,e);m=evidence_metrics(row)
    status=t('有配對證據','Matched evidence') if row['links'] else t(*LABELS[row['outcome_signal']])
    return ' · '.join([row.get('initiative') or t('未辨識計畫','Unidentified initiative'),status,*([m[0][0]] if m else []),row['statement'][:105]])

def metric_callout(st,lang,e):
    t=lambda z,en:tr(lang,z,en);v=metric_text(e)
    if not v:return
    # Translation is intentionally limited to known qualifiers, not arbitrary extracted text.
    shown=v
    if lang=='zh' and e.get('metric_qualifier')=='nearly':shown='接近 '+str(e['metric_value'])
    fg,bg=PALETTE['teal'];esc=html.escape
    meta=' · '.join(str(x) for x in (e.get('metric_name') or e.get('metric_unit'),e.get('metric_period')) if x)
    st.markdown(f'<div class="bankai-number" style="background:{bg};color:{fg}"><div>{esc(t("原文揭露數值","Reported metric"))}</div><strong>{esc(shown)}</strong><div>{esc(meta)}</div></div>',unsafe_allow_html=True)



def go(st,page,**state):
    st.session_state['m4_nav']=page
    for k,v in state.items():st.session_state[k]=v


def action(st,label,page,key,*,primary=False,**state):
    st.button(label,key=key,on_click=go,args=(st,page),kwargs=state,width='stretch',type='primary' if primary else 'secondary')

def fragment_action(st,label,page,key,**state):
    if st.button(label,key=key,width='stretch'):
        go(st,page,**state);st.rerun()  # full-app rerun from fragment


def style(st):
    load_style(st)


def page_title(st,lang,zh,en,subzh,suben):
    page_heading(st,tr(lang,zh,en),tr(lang,subzh,suben))

def state_label(lang,k):return tr(lang,*STATUS.get(k,(k,k)))

def bank_label(x,lang='en'):
    return x.get('bank') or tr(lang,'未確認銀行','Issuer unverified')


def dashboard(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e);ds,s=context(db,root,cutoff);c=ds['counts'];corpus=ds['source_corpus'];esc=html.escape
    linked=evidence_first([x for x in ds['rows'] if x['links']])
    inventory=source_inventory_summary(db)
    saved_jobs=list_jobs(db=db,limit=1000)
    blocked_jobs=[j for j in saved_jobs if j['status']=='BLOCKED']
    banks=inventory['groups']
    commitment_groups={research_group(x.get('bank'))[0] for x in ds['rows'] if x.get('bank')}
    st.markdown(f'<div class="bankai-hero"><div class="bankai-hero-kicker">{esc(t("BANKAI  /  RESEARCH INTELLIGENCE","BANKAI  /  RESEARCH INTELLIGENCE"))}</div><div class="bankai-hero-title">{esc(t("研究總覽","Research overview"))}</div><div class="bankai-hero-sub">{esc(t("從公開承諾到後續證據，掌握銀行 AI 計畫的進展。","From public commitments to follow-up evidence. Explore the progress of banking AI initiatives."))}</div></div>',unsafe_allow_html=True)
    a,b=st.columns(2)
    with a:action(st,t('＋ 分析新文件','＋ Analyze new documents'),'analyze','dash_analyze',primary=True)
    with b:action(st,t('查看研究結果 →','Explore research results →'),'results','dash_results',m4_result_mode='initiatives',m4_result_job=None)
    kpis(st,[
        ('blue',t('文件涵蓋銀行集團','Bank groups in documents'),len(banks),t('依文件內候選營運實體歸屬','Candidate issuers in saved documents'),'bank'),
        ('purple',t('已分析文件','Documents analyzed'),corpus['distinct_analyzed_documents'],t('已保存分析的唯一文件','Unique documents with saved analysis'),'file'),
        ('amber',t('追蹤承諾','Tracked commitments'),c['tracked'],t('包含待審核承諾','Includes pending review'),'target'),
        ('teal',t('已核准承諾','Approved commitments'),c['approved'],t('可納入正式研究的承諾','Eligible for formal research'),'check'),
    ])
    if corpus.get('focused_only_original_documents'):st.caption(t(f"其中 {corpus['focused_only_original_documents']} 份僅重點分析，不能視為完整分析。",f"{corpus['focused_only_original_documents']} originals have focused analysis only; not full analysis."))
    with st.expander(t('銀行與文件涵蓋情形','Bank and document coverage'),expanded=True):
        st.caption(t(f'其中 {len(commitment_groups)} 家銀行集團具有候選承諾。沒有承諾不代表沒有分析。',f'{len(commitment_groups)} groups have candidate commitments. No commitment does not mean no analysis.'))
        st.dataframe([{t('銀行集團','Bank group'):v['label'],t('文件','Documents'):v['documents'],t('候選承諾','Commitments'):sum(research_group(r.get('bank'))[0]==k for r in ds['rows']),t('營運實體','Operating issuers'):', '.join(v['issuers'])} for k,v in banks.items()],hide_index=True,width='stretch')
    # Evidence and next action are first-class product surfaces.
    left,right=st.columns([1.35,1],gap='medium')
    with left:
        panel_intro(st,t('值得關注的證據','Evidence highlights'),t('從原始承諾追蹤至後續公開揭露。','Trace commitments to subsequent public disclosures.'))
        if not linked:st.info(t('尚未找到配對證據。分析更多文件後將在此更新。','No matched evidence yet. Analyze more documents to update this section.'))
        for x in linked[:3]:
            with st.container(border=True,key='bankai_featured_'+x['commitment_id']):
                st.subheader(x.get('initiative') or t('未辨識計畫','Unidentified initiative'))
                st.caption(bank_label(x,lang))
                status_chip(st,t(*APPROVAL[x['approval_status']]),APPROVAL_TONE[x['approval_status']])
                for _,e,a in evidence_metrics(x)[:2]:
                    metric_callout(st,lang,e)
                    source_heading(st,t('後續證據來源','Follow-up source'),a['document']['filename'],a['source_locator'],a.get('date_label') or t('日期未確認','Date unverified'))
                if not evidence_metrics(x):st.write(x['statement'])
                action(st,t('左右比較原始承諾與後續證據 →','Compare original commitment and follow-up →'),'results','dash_evidence_'+x['commitment_id'],m4_result_mode='initiatives',m4_result_job=None,m4_trace_target=x['commitment_id'])
    with right:
        with st.container(border=True,key='bankai_status_panel'):
            panel_intro(st,t('後續證據狀態','Follow-up evidence'),t('候選承諾依公開證據狀態分類。','Candidate commitments by disclosure status.'))
            counts=s['candidate_tracking_counts'];total=sum(counts.values())
            if total:st.html(distribution_html([(t(*LABELS[k]),counts.get(k,0),SIGNAL_TONE[k]) for k in LABELS]))
            if not total:st.info(t('尚無候選承諾。','No candidate commitments yet.'))
            st.caption(t('候選證據不等於已確認成果；沒有公開訊號不等於失敗。','Candidate evidence is not a verified outcome; no public signal does not mean failure.'))
        with st.container(border=True,key='bankai_progress_panel'):
            panel_intro(st,t('研究進度','Research progress'))
            n=corpus.get('full_mode_original_documents',corpus['analyzed_original_documents']);total=corpus['distinct_original_documents']
            progress_bar(st,t('原始文件完整模式分析','Original documents in full mode'),n,total,'blue')
            progress_bar(st,t('承諾研究核准','Research approvals'),c['approved'],c['tracked'],'teal')
            if not c['approved']:st.caption(t('尚無正式核准樣本，暫不提供正式統計結論。','No approved sample yet; formal statistical findings are not available.'))
            if blocked_jobs:
                next_step(st,t('建議下一步','NEXT STEP'),t('檢查分析品質','Resolve analysis quality issues'),t(f'有 {len(blocked_jobs)} 筆分析紀錄需要品質檢查。先核對證據，再進行研究審核。',f'{len(blocked_jobs)} analyses need quality review before research approval.'))
                action(st,t('查看待檢查分析','Inspect analysis'),'analyze','dash_blocked_job',primary=True,m4_active_job=blocked_jobs[0]['job_id'])
            elif n<total:
                next_step(st,t('建議下一步','NEXT STEP'),t('分析尚未處理的文件','Analyze remaining documents'),t(f'還有 {total-n} 份原始文件尚未完成新版分析。',f'{total-n} original documents still await current analysis.'))
                action(st,t('查看待分析文件','View unprocessed documents'),'library','dash_library',primary=True,ref_lib_status='pending',ref_library_q='',ref_lib_issuer_keys_v3=[])
            elif c['pending']>0:
                next_step(st,t('建議下一步','NEXT STEP'),t('確認研究證據','Review research evidence'),t('正式研究需要人工確認承諾與來源。','Formal research requires human confirmation of commitments and sources.'))
                action(st,t('前往研究審核','Open research review'),'review','dash_next_review',primary=True)
                action(st,t('開啟文件庫','Open document library'),'library','dash_library')
            else:action(st,t('開啟文件庫','Open document library'),'library','dash_library')
    if corpus['missing_analyzed_hashes']:st.warning(t('原始來源缺失，正式研究納入暫停。','Original sources missing; approvals withheld.'))
    panel_intro(st,t('最近分析','Recent analyses'),t('繼續先前的研究工作。','Pick up where you left off.'))
    for j in saved_jobs[:3]:
        with st.container(border=True):
            a,b=st.columns([3,1]);
            with a:
                st.write(session_label(j,lang));st.caption(' · '.join(j.get('groups',[])) or t('銀行歸屬待確認','Issuer attribution pending'));status_chip(st,state_label(lang,j['status']),'teal' if j['status']=='PRELIMINARY' else 'amber' if j['status'] in ('PAUSED','BLOCKED') else 'red' if j['status']=='FAILED' else 'blue')
            with b:action(st,t('查看分析紀錄','Open analysis'),'analyze','dash_job_'+j['job_id'],m4_active_job=j['job_id'])


def analyze_page(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e)
    page_title(st,lang,'分析文件','Analyze documents','上傳銀行文件，自動擷取承諾與公開證據。','Upload banking documents to extract commitments and public evidence.')
    steps=[t('選擇文件','Choose documents'),t('確認費用並分析','Authorize & analyze'),t('查看結果','View results')]
    st.markdown('<div class="bankai-steps">'+''.join(f'<div class="bankai-step"><b>{i}</b>{html.escape(label)}</div>' for i,label in enumerate(steps,1))+'</div>',unsafe_allow_html=True)
    with st.container(border=True,key='bankai_upload_panel'):
        panel_intro(st,t('選擇文件','Choose documents'),t('上傳公開投資人文件，或從文件庫選取。','Upload public investor documents or select them from the library.'),eyebrow='01')
        uploads=st.file_uploader(t('上傳文件','Upload documents'),type=['pdf','html','htm','mhtml','mht','txt'],accept_multiple_files=True,key='ref_upload',max_upload_size=MAX_FILE_MB)
        st.caption(t(f'支援 PDF、HTML、MHTML、TXT；每批最多 {MAX_FILES} 份，每份 {MAX_FILE_MB} MB，合計 {MAX_BATCH_MB:,} MB。',f'PDF, HTML, MHTML or TXT • Up to {MAX_FILES} files • {MAX_FILE_MB} MB per file • {MAX_BATCH_MB:,} MB per batch.'))
        selected=st.session_state.get('m4_library_upload');raw=[];parsed=None
        upload_invalid=False
        if uploads:
            try:
                total=validate_upload_sizes(((f.name,f.size) for f in uploads),lang='zh' if lang=='zh' else 'en')
                st.caption(t(f'已選取 {len(uploads)} / {MAX_FILES} 份文件 · {total/MB:,.1f} / {MAX_BATCH_MB:,} MB',f'{len(uploads)} / {MAX_FILES} files selected · {total/MB:,.1f} / {MAX_BATCH_MB:,} MB'))
                raw=[(f.name,f.getvalue()) for f in uploads]
            except UploadLimitError as exc:
                upload_invalid=True;st.error(str(exc))
        elif selected:
            p,b=read_original(selected,root);raw=[(p.name,b)];st.write(t('已從文件庫選取：','Selected from library: ')+p.name)
            if st.button(t('取消選取','Clear selection'),key='clear_lib_upload'):st.session_state.pop('m4_library_upload',None);st.rerun()
        if not raw and not upload_invalid:
            st.info(t('先選擇文件，系統會在分析前檢查文件內容。','Select documents first. BankAI checks the file content before analysis.'))
            action(st,t('從文件庫選擇文件','Choose from document library'),'library','ref_open_library')
        plan=None; session_plan=None; cover_confirmations={}; selection_key='none'; limit=0
        if raw:
            analysis_mode=st.radio(t('分析模式','Analysis mode'),['full','focused'],index=0,
                format_func=lambda k:t('完整分析','Full analysis') if k=='full' else t('重點分析','Focused analysis'),key='ref_analysis_mode')
            st.caption(t('完整分析送出所有可擷取文字。重點分析使用本機關鍵線索與相鄰區段，可能遺漏未命名計畫，不適用正式研究核准。','Full analysis sends all extractable text. Focused analysis uses local cues and neighboring chunks, may miss unnamed initiatives, and is not eligible for formal research approval.'))
            try:
                # Use precisely the same safe filenames and bytes as the worker.
                validated=validate_job_files(raw)
                parsed=prepare([(name,data) for name,data,_ in validated])
                # An image-only cover is not automatically a blank page. Let the
                # user attest only inspected first/last pages, bound to file hash.
                for d, (_,_,original_name) in zip(parsed.documents,validated):
                    pdf=parsed.pdf_diagnostics.get(d.document_id, {})
                    for page in pdf.get('pages', []):
                        number=page['page']
                        if number in {1,pdf['total_pages']} and page['status'] in {'IMAGE_WITHOUT_TEXT','NO_TEXT_UNCERTAIN'}:
                            if st.checkbox(t(f'{original_name} · 第 {number} 頁：我已查看原始頁面，確認僅為裝飾性封面／封底',f'{original_name} · Page {number}: I inspected the original and confirm a purely decorative cover'),key=f'ref_cover_{d.file_sha256}_{number}'):
                                cover_confirmations.setdefault(d.file_sha256, []).append(number)
                confirm_decorative_pages(parsed, cover_confirmations)
                select_analysis_scope(parsed, analysis_mode)
                session_plan=make_session_plan(parsed, cover_confirmations)
                plan=plan_calls(len(parsed.call_groups),session_plan['budget_ceiling'])
                selection_key=session_plan['plan_sha256'][:24]
                panel_intro(st,t('分析用量預估','Estimated API usage'),t('依文件實際解析結果計算，尚未呼叫 AI，也未產生 API 費用。','Calculated from parsed documents. No AI calls or API charges yet.'))
                kpis(st,[
                    ('blue',t('預計 API 呼叫次數','Expected API calls'),plan.required,t('所有區段首次分析所需','One first-pass call per chunk'),'target'),
                    ('teal',t('建議總呼叫額度','Recommended total allowance'),plan.recommended_total,t('另加 10% 重試緩衝（無條件進位），不是已授權額度','Includes 10% retry headroom (rounded up), not authorization'),'check'),
                    ('purple',t('最少授權階段','Minimum authorization stages'),plan.stages,t('每階段最多 100 次；假設首次分析均成功','Up to 100 per stage; assumes all first attempts succeed'),'file'),
                ])
                st.caption(t('預估只涵蓋本次初始擷取；失敗重試可能增加呼叫，後續補抓或其他 AI 作業另行授權。呼叫次數不是美元費用，實際費用取決於模型與 token 用量。','Estimate covers initial extraction only. Failed attempts can increase usage; later repairs or other AI tasks require separate authorization. Call count is not a dollar estimate; actual charges depend on model and token usage.'))
                st.caption(t(f"自動分為 {len(session_plan['work_units']):,} 個內部工作單元；共用一份授權帳本。累計安全上限 {session_plan['budget_ceiling']:,} 次（尚未授權）。",f"Automatically organized into {len(session_plan['work_units']):,} internal work units sharing one authorization ledger. Cumulative safety ceiling: {session_plan['budget_ceiling']:,} calls (not yet authorized)."))
                if parsed.analysis_mode=='focused':
                    sel=parsed.selection;full=sel['full_calls'];selected_count=sel['selected_calls']
                    st.info(t(f'重點分析：{selected_count:,} / {full:,} 次基礎呼叫，減少 {full-selected_count:,} 次（{(full-selected_count)/full:.1%}）；未送出 {len(sel["omitted_section_ids"]):,} 個來源區段。不是完整研究涵蓋。',f'Focused: {selected_count:,} / {full:,} baseline calls, {full-selected_count:,} fewer ({(full-selected_count)/full:.1%}); {len(sel["omitted_section_ids"]):,} source sections not sent. Not complete research coverage.'))
                page_reports=parsed.pdf_diagnostics
                for d,(_,_,original_name) in zip(parsed.documents,validated):
                    pdf=page_reports.get(d.document_id,{})
                    unresolved=pdf.get('unresolved_pages',[])
                    if unresolved:
                        page_list=', '.join(map(str,unresolved))
                        st.warning(t(f'{original_name}：第 {page_list} 頁需要確認（可能為掃描、圖表或非文字內容）。其餘文字仍可分析。',f'{original_name}: page(s) {page_list} require review (possibly scans, charts or non-text content). Other text can still be analyzed.'))
                    elif d.parser_status.value!='COMPLETE':
                        st.warning(t(f'{original_name}：文件文字涵蓋待確認。',f'{original_name}: text coverage requires review.'))
                with st.expander(t('文件檢查詳情','Document checks')):
                    for d,(_,_,original_name) in zip(parsed.documents,validated):
                        st.caption(f'{original_name} · {d.publication_date or t("發布日期未確認（非解析錯誤）","Publication date unverified (not a parsing error)")}')
                        pdf=page_reports.get(d.document_id,{})
                        if not pdf: continue
                        normal=pdf.get('blank_visible_pages',[])+pdf.get('decorative_pages',[])
                        st.write(t(f"總頁數 {pdf['total_pages']} · 文字擷取 {len(pdf['text_pages'])} · 正常略過 {len(normal)} · 待確認 {len(pdf['unresolved_pages'])}",f"Pages {pdf['total_pages']} · Text extracted {len(pdf['text_pages'])} · Normal skips {len(normal)} · Review {len(pdf['unresolved_pages'])}"))
                        if normal:st.caption(t('正常略過頁碼：','Normally skipped pages: ')+', '.join(map(str,sorted(normal))))
                        for page in pdf.get('pages',[]):
                            if page['page'] in pdf['unresolved_pages']:
                                reason={'IMAGE_WITHOUT_TEXT':t('圖片無文字層；需 OCR 或人工檢視','Image without text layer; OCR or manual review needed'),'NO_TEXT_UNCERTAIN':t('非文字內容；需人工檢視','Non-text content; manual review needed'),'TEXT_ENCODING_SUSPECT':t('文字層疑似編碼異常；須修復或核對原始頁面','Suspect text encoding; original-page review or repair required'),'DIAGNOSTIC_FAILED':t('頁面診斷失敗','Page diagnostics failed')+' ('+page.get('reason','')+')'}.get(page['status'],page['status'])
                                st.caption(t(f"第 {page['page']} 頁：",f"Page {page['page']}: ")+reason)
            except (AppError,ResearchError,ValueError,OSError) as exc:
                parsed=None;plan=None
                st.error(t('無法解析文件：','Unable to parse documents: ')+str(exc))
        with st.expander(t('進階分析設定','Advanced analysis settings')):
            model=st.text_input(t('AI 模型','AI model'),value=os.getenv('OPENAI_MODEL',DEFAULT_MODEL),key='ref_model')
            if plan and plan.feasible:
                limit=plan.recommended_stage
                manual=st.checkbox(t('自訂 API 呼叫上限','Customize API call limit'),key='ref_manual_limit_'+selection_key)
                if manual:
                    limit=st.number_input(t('API 呼叫上限','API Call Limit'),min_value=1,max_value=STAGE_LIMIT,value=limit,key='ref_limit_'+selection_key)
                else:
                    st.caption(t(f'自動設定：本階段最多 {limit} 次。',f'Automatic allowance: up to {limit} calls this stage.'))
        panel_intro(st,t('確認並分析','Confirm & analyze'),t('確認文件與費用授權後，系統將自動擷取並驗證。','After you confirm the documents and API costs, extraction and validation run automatically.'),eyebrow='02')
        if plan and plan.feasible:
            next_step(st,t('本次費用授權','THIS AUTHORIZATION'),t(f'API 呼叫上限：{limit} 次',f'API call limit: {limit}'),t('只會依實際需要呼叫，不會為了用完額度而額外呼叫。','Only needed calls are made; unused allowance does not trigger extra calls.'))
            if plan.required>limit:st.info(t(f'預計需 {plan.required} 次，本次授權 {limit} 次；達上限時會保存進度，待你追加授權。',f'Expected {plan.required} calls; {limit} authorized now. Progress is saved at the limit and further calls require approval.'))
        if parsed and plan and plan.feasible and parsed.analysis_mode=='full':
            reuse=reusable_full_analysis(parsed,model.strip() or os.getenv('OPENAI_MODEL',DEFAULT_MODEL),decorative_pages=cover_confirmations,db=db)
            if reuse:
                st.info(t(f"已有相同文件、模型與分析規則的完整結果（{reuse['created_at']}）。直接開啟可免去 {reuse['avoided_calls']:,} 次基礎呼叫；不是重新分析。",f"An identical completed analysis exists ({reuse['created_at']}). Open it to avoid {reuse['avoided_calls']:,} baseline calls; this is not a fresh run."))
                if st.button(t('開啟既有完整結果（不使用 API）','Open existing full result (no API)'),key='ref_reuse_full_'+reuse['job_id']):
                    st.session_state['m4_active_job']=reuse['job_id'];st.session_state.pop('m4_library_upload',None);st.rerun()
        consent_key='ref_consent_'+hashlib.sha256(repr((selection_key,model,limit)).encode()).hexdigest()[:24]
        consent=st.checkbox(t('我有權處理文件，並同意本階段可能產生的 API 費用。','I am authorized to process these files and consent to API costs for this stage.'),key=consent_key)
        if st.button(t('開始 AI 分析','Analyze documents'),type='primary',width='stretch',disabled=not(parsed and plan and plan.feasible and limit and consent),key='ref_start'):
            if not os.getenv('OPENAI_API_KEY'):st.error(t('請在專案根目錄 .env 設定 OPENAI_API_KEY。','Set OPENAI_API_KEY in the project-root .env file.'))
            else:
                try:
                    jid=submit_job(raw,model=model,max_calls=int(limit),db=db,session=True,expected_plan_hash=session_plan['plan_sha256'],decorative_pages=cover_confirmations,analysis_mode=analysis_mode);st.session_state['m4_active_job']=jid;st.session_state.pop('m4_library_upload',None);start_worker(jid,db=db);st.rerun()
                except (AppError,OSError,ValueError) as exc:st.error(str(exc))
    panel_intro(st,t('分析進度與結果','Analysis status and results'),t('查看進度、恢復中斷工作或開啟已保存結果。','Track progress, resume interrupted work or open saved results.'),eyebrow='03')
    jobs={j['job_id']:j for j in list_jobs(db=db,limit=1000)}
    if not jobs:st.info(t('尚無分析紀錄。','No analyses yet.'));return
    target=st.session_state.get('m4_active_job');ids=list(jobs);idx=ids.index(target) if target in ids else 0
    jid=st.selectbox(t('選擇分析紀錄','Select analysis'),ids,index=idx,format_func=lambda k:session_label(jobs[k],lang)+' · '+state_label(lang,jobs[k]['status']),key='ref_job_'+str(target))
    @st.fragment(run_every='3s')
    def progress():
        job=job_info(jid,db);
        with st.expander(t('本次分析的文件清單','Documents in this analysis')):
            for f in jobs[jid]['filenames']:st.write(f)
        status=job['status'];status_chip(st,state_label(lang,status),'teal' if status=='PRELIMINARY' else 'amber' if status in ('PAUSED','BLOCKED') else 'red' if status=='FAILED' else 'blue');n=int(job.get('total_chunks') or 0)
        completed=int(job.get('completed_chunks') or 0);used=int(job.get('api_attempts') or 0);authorized=int(job.get('max_calls') or 0)
        stored_plan=job.get('analysis_plan') or {}
        if stored_plan.get('analysis_mode')=='focused':st.info(t('重點分析（探索用途，非完整研究涵蓋）','Focused analysis (exploratory, not full coverage)'))
        units=stored_plan.get('work_units',[])
        if units:
            units_done=sum(u['last_chunk']<=completed for u in units)
            st.caption(t(f'內部工作單元完成：{units_done} / {len(units)}',f'Internal work units completed: {units_done} / {len(units)}'))
        if n:st.progress(min(1.,completed/n),text=f"{completed} / {n}")
        st.caption(t(f'已使用 API 呼叫：{used} / {authorized} 次（已授權）',f'API calls used: {used} / {authorized} authorized'))
        if n and completed<n:st.caption(t(f'剩餘分析預計至少 {n-completed} 次呼叫（不含重試）。',f'At least {n-completed} calls remain, excluding retries.'))
        if status in FINISHED:
            if status=='BLOCKED':st.warning(t('已保存結果，但有重要品質問題。','Results saved, but important quality issues remain.'))
            else:st.success(t('初步分析已儲存，尚非正式研究結論。','Preliminary analysis saved; not a formal research finding.'))
            fragment_action(st,t('查看研究結果','View research results'),'results','ref_results_'+jid,m4_result_mode='initiatives',m4_result_job=jid)
            fragment_action(st,t('查看本次完整分析','View saved analysis'),'results','ref_details_'+jid,m4_result_mode='saved',m4_result_job=jid)
        elif status=='PAUSED' or (status=='FAILED' and job.get('api_attempts',0)>=job.get('max_calls',0)):
            remain=max(0,int(job.get('budget_ceiling',JOB_LIMIT))-authorized);st.info(t('授權上限已到，進度已保存。','Authorized limit reached; progress saved.'))
            if status=='FAILED':st.error(str(job.get('error_message') or t('未知錯誤','Unknown error')))
            if remain:
                extra=st.number_input(t('追加 API 呼叫額度','Additional API call allowance'),min_value=1,max_value=min(STAGE_LIMIT,remain),value=max(1,plan_calls(max(0,n-completed),remain).recommended_stage),key='ref_extra_'+jid+'_'+str(authorized))
                yes=st.checkbox(t('同意追加費用','Authorize additional API costs'),key='ref_yes_'+jid+'_'+str(authorized)+'_'+str(extra))
                if st.button(t('授權並繼續','Authorize and resume'),disabled=not yes,key='ref_resume_'+jid):
                    authorize_next_stage(jid,int(extra),db=db);start_worker(jid,db=db);st.rerun()
            else:st.warning(t('已達工作安全上限。','Job safety limit reached.'))
        elif status in ('FAILED','QUEUED'):
            if status=='FAILED':st.error(str(job.get('error_message') or t('未知錯誤','Unknown error')))
            if st.button(t('從保存進度啟動／重試','Start / retry from saved progress'),key='ref_retry_'+jid):start_worker(jid,db=db);st.rerun()
        else:
            with st.expander(t('分析似乎中斷？','Analysis interrupted?')):
                if st.button(t('檢查是否需要恢復','Check for stale job'),key='ref_stale_'+jid):
                    if recover_stale_job(jid,db=db):st.rerun()
                    else:st.info(t('目前無需恢復。','No recovery needed yet.'))
    progress()


def evidence_file(h,root,db,job_id=None):
    try:return read_original(h,root)
    except (ValueError,OSError):
        if not job_id:raise
        for f in job_info(job_id,db)['files']:
            if f.get('sha256')!=h:continue
            p=(root/'data'/'uploads'/job_id/f['name']).resolve()
            if not p.is_relative_to((root/'data'/'uploads').resolve()):continue
            raw=p.read_bytes()
            if hashlib.sha256(raw).hexdigest()==h:return p,raw
        raise ValueError('Verified original or uploaded file unavailable')


def source_card(st,lang,anchor,root,key,later=False,db=DEFAULT_DB):
    t=lambda z,e:tr(lang,z,e);d=anchor['document'] if later else anchor;h=d['file_sha256'];q=anchor['original_quote'] if later else anchor['selected_quote']
    with st.container(border=True):
        source_heading(st,t('原始來源','Source document'),d['filename'],anchor['source_locator'],(anchor.get('date_label') if later else anchor.get('publication_date')) or t('日期未確認','Date unverified'))
        if later:
            ev=anchor.get('evidence') or {};metric_callout(st,lang,ev)
            nav=validate_navigation(ev.get('navigation'),q,EvidenceType(ev.get('evidence_type','CONTEXT')))
            if nav:
                st.write(nav['title_'+lang]);st.write(nav['summary_'+lang]);st.caption(t('AI 摘要，以原文為準','AI paraphrase; original is authoritative'))
        st.caption(t('原文引述','Original quotation'))
        st.write(q)
        with st.expander(t('原始文件與來源詳情','Original document and source details')):
            st.caption(t('來源日期依據：','Date basis: ')+str(anchor.get('date_basis' if later else 'publication_date_basis') or '—'))
            if anchor.get('bank_raw'):st.caption(t('原始擷取銀行名稱：','Original extracted issuer: ')+anchor['bank_raw'])
            if anchor.get('source_flags'):st.warning(str(anchor['source_flags']))
            if st.checkbox(t('載入原始文件','Load original file'),key=key+'_load'):
                try:p,raw=evidence_file(h,root,db,d.get('job_id'));st.download_button(t('下載原始文件','Download original file'),raw,file_name=p.name,key=key+'_download')
                except (ValueError,OSError) as exc:st.warning(t('原始來源目前不可用：','Original source unavailable: ')+str(exc))
            st.caption('SHA-256: '+h)


def results_page(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e);page_title(st,lang,'研究結果','Research results','查看原始承諾、後續證據及研究統計。','Explore original commitments, follow-up evidence and research statistics.')
    mode=st.session_state.get('m4_result_mode','initiatives')
    if mode not in ('initiatives','statistics','saved'):mode='initiatives'
    a,b=st.columns(2)
    with a:action(st,t('承諾與證據比較','Commitment & evidence'),'results','result_initiatives',primary=mode=='initiatives',m4_result_mode='initiatives',m4_result_job=None)
    with b:action(st,t('統計分析','Statistics'),'results','result_statistics',primary=mode=='statistics',m4_result_mode='statistics',m4_result_job=None)
    if mode=='statistics':
        render_statistics(st,lang,db,cutoff=cutoff,root=root)
        ds,_=context(db,root,cutoff);approved={x['commitment_id']:x for x in ds['rows'] if x['approval_status']=='APPROVED'}
        if approved:
            with st.expander(t('追溯正式研究樣本','Trace approved research records')):
                chosen=st.selectbox(t('正式研究樣本','Approved research record'),list(approved),format_func=lambda k:(approved[k]['initiative'] or 'Unknown')+' · '+approved[k]['statement'][:100],key='stat_trace_select')
                action(st,t('查看原始承諾及編碼依據','View original commitment and coding basis'),'results','stat_trace_open',m4_result_mode='initiatives',m4_result_job=None,m4_trace_target=chosen)
        return
    if mode=='saved':
        saved_analysis(st,lang,db);return
    ds,_=context(db,root,cutoff);rows=ds['rows'];job=st.session_state.get('m4_result_job');st.caption(t('以獨立承諾為分析單位；候選資料尚未通過研究審核。','Unit of analysis: independent commitment. Candidate records are not approved research.'))
    if job:
        st.caption(t('目前篩選至指定分析紀錄。','Showing commitments associated with the selected analysis.'))
        action(st,t('查看全部研究計畫','Show all initiatives'),'results','clear_result_job',m4_result_job=None,m4_result_mode='initiatives')
        rows=[x for x in rows if any(a['job_id']==job for a in x['source_anchors']) or any(p['later_anchor']['document']['job_id']==job for l in x['links'] for p in l['pairs'])]
        action(st,t('查看本次完整分析','View saved analysis'),'results','selected_job_detail',m4_result_mode='saved',m4_result_job=job)
    if not rows:st.info(t('尚無符合條件的承諾；請先分析文件或檢查本次分析。','No matching commitments; analyze documents or inspect the saved analysis.'));return
    leads=read_discovery(db,rows,ds['as_of'])
    nav_evidence=navigation_for_rows(db)
    nav_by_id={r['commitment_id']:commitment_navigation(r,nav_evidence,lang) for r in rows}
    searchable_nav={r['commitment_id']:' '.join(v for l in ('zh','en') for v in commitment_navigation(r,nav_evidence,l)[:2] if v) for r in rows}
    st.caption(t(f'另有 {sum(bool(v) for v in leads.values())} 筆承諾具有待核對線索；不計入已配對數。',f'{sum(bool(v) for v in leads.values())} commitments have discovery leads; not counted as matched.'))
    target=st.session_state.pop('m4_trace_target',None)
    traced=next((x for x in rows if x['commitment_id']==target),None)
    scope=str(job);mode_key='ref_evidence_mode_'+scope;search_key='ref_search_'+scope;bank_key='ref_filter_issuer_keys_v3_'+scope;states_key='ref_filter_states_'+scope
    defaults={mode_key:'all',search_key:'',bank_key:[],states_key:[]}
    if traced:reset_filters(st,defaults)
    linked=sum(bool(x['links']) for x in rows)
    kpis(st,[
        ('blue',t('全部承諾','All commitments'),len(rows),t('目前研究範圍內','In the current research scope'),'target'),
        ('teal',t('有配對證據','With matched evidence'),linked,t('候選關聯，仍須審核','Candidate links, subject to review'),'link'),
        ('amber',t('尚無配對','Without matched evidence'),len(rows)-linked,t('不代表承諾失敗','Not evidence of failure'),'clock'),
    ])
    filter_left,filter_right=st.columns([1,1.2])
    with filter_left:
        mode=st.segmented_control(t('比較範圍','Comparison scope'),['all','matched','leads','unmatched'],default='all',required=True,format_func=lambda k:{'all':t('全部','All'),'matched':t('有配對','Matched'),'leads':t('待核對線索','Review leads'),'unmatched':t('尚無配對','Unmatched')}[k],width='stretch',wrap=True,key=mode_key)
    with filter_right:
        q=st.text_input(t('搜尋計畫、承諾或證據','Search initiatives, commitments or evidence'),key=search_key,placeholder=t('例如 Fargo、600 million','e.g. Fargo, 600 million')).strip().casefold()
    banks={x.get('bank_key') or '':bank_label(x,lang) for x in rows}
    with st.expander(t('銀行及成果狀態篩選','Bank and follow-up filters')):
        chosen=st.multiselect(t('銀行','Banks'),list(banks),default=[],format_func=lambda k:banks[k],key=bank_key,placeholder=t('全部銀行','All banks'))
        states=st.multiselect(t('後續證據狀態','Follow-up status'),list(LABELS),default=[],format_func=lambda k:t(*LABELS[k]),key=states_key,placeholder=t('全部狀態','All statuses'))
        st.button(t('清除所有篩選','Clear all filters'),key='ref_clear_'+scope,on_click=reset_filters,args=(st,defaults))
    rows=[x for x in rows if (not chosen or (x.get('bank_key') or '') in chosen) and (not states or x['outcome_signal'] in states) and (mode=='all' or (mode=='matched' and bool(x['links'])) or (mode=='unmatched' and not x['links']) or (mode=='leads' and bool(leads.get(x['commitment_id'])))) and (not q or q in ' '.join([bank_label(x,lang),*[a.get('bank_raw') or '' for a in x['source_anchors']],x.get('initiative') or '',x['statement'],searchable_nav[x['commitment_id']],*[p['later_anchor']['original_quote'] for l in x['links'] for p in l['pairs']],*[v for v,_,_ in evidence_metrics(x)],*[v['quote'] for v in leads.get(x['commitment_id'],[])]]).casefold())]
    rows=sorted(evidence_first(rows),key=lambda x:(not bool(x['links']),not bool(leads.get(x['commitment_id']))))
    if not rows:
        st.info(t('沒有符合篩選條件的承諾。','No commitments match your filters.'))
        st.button(t('恢復全部承諾','Show all commitments'),key='ref_empty_reset_'+scope,on_click=reset_filters,args=(st,defaults),type='primary')
        return
    st.caption(t(f'{len(rows)} 筆符合條件的承諾 · 有配對證據優先',f'{len(rows)} matching commitments · evidence first'))
    if mode!='all' or q or chosen or states:
        st.button(t('清除篩選並查看全部','Clear filters & show all'),key='ref_visible_reset_'+scope,on_click=reset_filters,args=(st,defaults))
    ids={x['commitment_id']:x for x in rows};key='ref_compare_'+hashlib.sha256((scope+'|'+ '|'.join(ids)).encode()).hexdigest()[:20]
    if traced and target in ids:st.session_state[key]=target
    if st.session_state.get(key) not in ids:st.session_state[key]=next(iter(ids))
    cid=st.session_state[key]
    st.caption(t('選擇原始承諾','Select commitment'))
    all_ids=list(ids);page_size=12
    page_key=key+'_page';selected_page=all_ids.index(cid)//page_size+1
    if traced:st.session_state[page_key]=selected_page
    pages=(len(ids)+page_size-1)//page_size
    page=st.selectbox(t('承諾清單頁次','Commitment list page'),list(range(1,pages+1)),index=selected_page-1,key=page_key) if pages>1 else 1
    for item_id in all_ids[(page-1)*page_size:page*page_size]:
        item=ids[item_id];title,summary,is_ai=nav_by_id[item_id]
        status=t('有配對證據','Matched evidence') if item['links'] else t('待核對','Review required') if leads.get(item_id) else t(*LABELS[item['outcome_signal']])
        if not item['links'] and any('IDENTITY_NEEDS_REVIEW' in a.get('source_flags',[]) for a in item['source_anchors']):status=t('原始識別資訊不足','Insufficient source attribution')
        if all(a.get('analysis_scope')=='FOCUSED_EXPLORATORY' for a in item['source_anchors']):status+=' · '+t('重點分析','Focused')
        with st.container(border=True,key=('bk_commit_selected_' if cid==item_id else 'bk_commit_card_')+item_id):
            st.markdown('<div class="bk-commit-meta">'+html.escape(bank_label(item,lang)+' · '+(item.get('initiative') or t('未辨識計畫','Unidentified initiative')))+'</div>',unsafe_allow_html=True)
            if st.button(title,key='bk_pick_'+key+'_'+item_id,width='stretch',type='primary' if cid==item_id else 'secondary'):
                st.session_state[key]=item_id;st.rerun()
            if not is_ai and lang=='zh' and title.startswith('原始承諾（'):
                st.caption(item['statement'][:115])
            st.markdown('<div class="bk-commit-status '+('bk-commit-matched' if item['links'] else '')+'">'+html.escape(status)+'</div>',unsafe_allow_html=True)
    x=ids[cid]
    panel_intro(st,x.get('initiative') or t('未辨識計畫','Unidentified initiative'),bank_label(x,lang),eyebrow=t('目前選取的承諾','SELECTED COMMITMENT'))
    a,b=st.columns(2)
    with a:status_chip(st,t(*APPROVAL[x['approval_status']]),APPROVAL_TONE[x['approval_status']])
    with b:status_chip(st,t(*LABELS[x['outcome_signal']]),SIGNAL_TONE[x['outcome_signal']])
    left,right=st.columns(2,gap='medium')
    with left:
        with st.container(border=True,key='bankai_original_'+cid):
            role_header(st,t('原始承諾','Original commitment'),'blue',t('銀行當時承諾了什麼？','What did the bank commit to?'))
            title,summary,is_ai=nav_by_id[cid]
            if summary:
                st.subheader(title);st.write(summary);st.caption(t('AI 摘要，尚待語意核對；以原始引文為準。','AI paraphrase, pending semantic review; source quote is authoritative.'))
                with st.expander(t('完整原始承諾','Complete original commitment')):st.write(x['statement'])
            else:st.write(x['statement'])
            for i,a in enumerate(x['source_anchors']):source_card(st,lang,a,root,f'ref_src_{cid}_{i}',db=db)
    with right:
        with st.container(border=True,key='bankai_later_'+cid):
            tone=SIGNAL_TONE[x['outcome_signal']]
            role_header(st,t('後續證據','Follow-up evidence'),tone,t('之後公開揭露了什麼？','What was disclosed later?'))
            if not x['links']:st.info(t('目前沒有通過配對規則的證據。這不代表承諾失敗。','No evidence has passed matching checks. This does not mean failure.'))
            matched={(p['later_anchor']['document']['file_sha256'],p['later_anchor']['original_quote']) for l in x['links'] for p in l['pairs']}
            candidates=[v for v in leads.get(cid,[]) if (v['file_sha256'],v['quote']) not in matched]
            strength_labels={'DIRECT_SCOPE':t('範圍相符（待驗證）','Scope aligned (review required)'),
                             'PARTIAL_SCOPE':t('部分範圍相符','Partial scope'),
                             'INITIATIVE_LEVEL':t('計畫層級證據','Initiative-level evidence'),
                             'CONTEXTUAL':t('背景／待釐清','Contextual / unresolved')}
            def show_scope(item):
                scope=item.get('scope_assessment') or {}
                if not scope:return
                st.caption(strength_labels.get(scope.get('strength'),scope.get('strength','')))
                if scope.get('covered_targets'):st.write(t('已揭露的目標範圍：','Disclosed targets: ')+', '.join(scope['covered_targets']))
                if scope.get('unconfirmed_targets'):st.caption(t('尚未確認的目標範圍：','Unconfirmed targets: ')+', '.join(scope['unconfirmed_targets']))
                st.caption(t('範圍相符不代表承諾準時完成或研究已核准。','Scope relevance does not prove on-time fulfillment or research approval.'))
            if candidates:
                with st.expander(t(f'待核對的後續線索（{len(candidates)}）',f'Follow-up leads to review ({len(candidates)})'),expanded=not bool(x['links'])):
                    st.warning(t('以下為搜尋線索，尚未通過完整驗證，不計入配對或統計。同一文件的多段引文不代表多項獨立成果。','Discovery only; excluded from match counts and statistics. Multiple excerpts from a source are not independent outcomes.'))
                    for v in candidates:
                        show_scope(v)
                        st.caption(v['filename']+' · '+v['publication_date']+' · '+v['source_locator'])
                        ev=nav_evidence.get((v['job_id'],v.get('evidence_id')))
                        nav=validate_navigation(ev.navigation,ev.verbatim_quote,ev.evidence_type) if ev and ev.verbatim_quote==v['quote'] else None
                        if nav:st.write(nav['title_'+lang]);st.write(nav['summary_'+lang]);st.caption(t('AI 摘要，以原文為準','AI paraphrase; original is authoritative'))
                        st.write(v['quote'])
                        st.caption(t('原始文件段落','Original source passage') if v['kind']=='SOURCE_PASSAGE_NEEDS_REVIEW' else t('已儲存擷取結果，待核對','Saved extraction, review required'))
                        if len(v.get('source_occurrences',[]))>1:
                            with st.expander(t('其他來源位置','Other source occurrences')):
                                for occurrence in v['source_occurrences']:
                                    st.caption(occurrence['filename']+' · '+occurrence['publication_date']+' · '+occurrence['source_locator']);st.write(occurrence['quote'])

            for i,l in enumerate(x['links']):
                status_chip(st,t('關聯審核：','Link review: ')+l['review_status'],'amber' if l['review_status']=='PENDING' else 'slate')
                for j,p in enumerate(l['pairs']):
                    show_scope(p)
                    source_card(st,lang,p['later_anchor'],root,f'ref_later_{cid}_{i}_{j}',True,db=db)
                if l.get('basis'):st.caption(l['basis'])
                if l.get('limitation'):st.caption(l['limitation'])
    with st.container(border=True,key='bankai_assessment_'+cid):
        role_header(st,t('研究判斷','Research assessment'),'purple',t('這些證據能說明什麼？','What does the evidence support?'))
        st.write(x['reason'])
        if any(l['relation_type']=='PRODUCT_LAUNCH_TO_ADOPTION' for l in x['links']):
            st.info(t('後續使用量可作為產品採用的候選證據，但不能證明每項功能承諾均已實現，或產品準時推出。','Later usage is candidate evidence of product adoption, not proof that every promised feature was delivered or that the launch was on time.'))
        st.caption(t('公開訊號不是成功率、ROI 或因果效果。','Public signals are not success rates, ROI or causal effects.'))
        if x['coding']:
            st.dataframe([{t('變數','Variable'):t(*FIELDS_LABEL[f]),t('正式編碼','Approved code'):str(x['coding'][f]['value']),t('依據','Rationale'):x['coding'][f]['rationale']} for f in FIELDS],hide_index=True)
        else:st.caption(t('正式研究編碼尚未核准；不將候選編碼當作研究結果。','Research coding is not approved; preliminary coding is not a formal result.'))
    action(st,t('前往此承諾的研究審核','Review this commitment'),'review','review_'+cid,m4_review_target=cid,m4_review_stage='research')
    with st.expander(t('研究限制、候選編碼及技術追溯','Limitations, preliminary coding and audit trail')):
        st.write(x['eligibility_blockers']);st.write(x['coverage'] or t('尚未記錄人工搜尋涵蓋。','No human-attested search coverage.'));st.write(x['screening'])
        for a in x['source_anchors']:
            st.caption(a['filename']+' · '+a['source_locator']);st.write(a.get('coding_references',[]))
        download(st,lang,'commitment_trace.json',{'report_id':ds['report_id'],'row':x},'ref_trace_'+cid)


def repair_tools(st,lang,jid,batch,db):
    t=lambda z,e:tr(lang,z,e);repairs=list_repairs(jid,db);latest=repairs[0] if repairs else None
    if latest:
        rid=latest['repair_id'];state=latest['status'];st.caption(t('最近補抓狀態：','Latest targeted repair: ')+state)
        if state in ('QUEUED','RUNNING'):
            st.info(f"{latest['completed_sections']} / {len(latest['section_ids'])}")
            if st.button(t('重新整理進度','Refresh repair status'),key='ref_repair_refresh_'+rid):st.rerun()
            if st.button(t('檢查逾時恢復','Check stale repair'),key='ref_repair_stale_'+rid):
                if recover_stale_repair(rid,db=db):st.rerun()
                else:st.info(t('目前無需恢復。','No recovery needed yet.'))
            return
        if state=='FAILED':
            st.error(str(latest.get('error_message') or state))
            if latest['api_attempts']<latest['max_calls'] or latest.get('cached_sections')==len(latest['section_ids']):
                if st.button(t('沿用保存進度重試','Retry from saved progress'),key='ref_repair_retry_'+rid):retry_repair(rid,db=db);start_repair_worker(rid,db=db);st.rerun()
            else:
                ok=st.checkbox(t('同意追加一次 API 費用','Authorize one additional API attempt'),key='ref_repair_retry_ok_'+rid)
                if st.button(t('授權並重試','Authorize and retry'),disabled=not ok,key='ref_repair_authorize_'+rid):authorize_repair_retry(rid,1,db=db);start_repair_worker(rid,db=db);st.rerun()
        elif state=='COMPLETE':st.success(t('已建立新研究版本，原始結果保留。','A new research revision was saved; originals retained.'))
        elif state=='NO_NEW_EVIDENCE':st.info(t('未找到符合驗證規則的新證據；不代表沒有成果。','No new validated candidate evidence; this does not imply no outcome.'))
    screen=screen_extraction_gaps(batch);items={}
    for c in screen['potential_gaps']:items.setdefault(c['section_id'],c)
    if not items:st.caption(t('沒有新的優先補抓線索；不代表完整召回。','No new priority repair cues; not proof of complete recall.'));return
    st.caption(t('可能遺漏的段落只是候選線索，不是研究證據。每個選定段落最多授權一次呼叫。','Possible missed passages are cues, not findings. Each selected section authorizes one call.'))
    selected=st.multiselect(t('選擇補抓段落','Select targeted sections'),list(items),format_func=lambda k:f"{items[k]['source_locator']} · {items[k]['excerpt'][:100]}",default=[],max_selections=REPAIR_LIMIT,key='ref_repair_select_'+jid)
    for k in selected:st.write(items[k]['excerpt'])
    yes=st.checkbox(t('我同意這次補抓的 API 費用','I consent to the API costs of this repair'),key='ref_repair_consent_'+jid)
    if st.button(t('開始選擇性補抓','Start targeted repair'),disabled=not(selected and yes),key='ref_repair_start_'+jid):
        rid=submit_repair(jid,selected,db=db);start_repair_worker(rid,db=db);st.rerun()


def saved_analysis(st,lang,db):
    t=lambda z,e:tr(lang,z,e);jid=st.session_state.get('m4_result_job');jobs={j['job_id']:j for j in list_jobs(db=db,limit=1000) if j['status'] in FINISHED}
    if jid not in jobs:st.info(t('尚無此分析紀錄。','Saved analysis is unavailable.'));return
    st.write(session_label(jobs[jid],lang));st.caption(' · '.join(jobs[jid].get('groups',[])));
    with st.expander(t('本次分析的文件清單','Documents in this analysis')):
        for f in jobs[jid]['filenames']:st.write(f)
    action(st,t('回到研究計畫','Back to initiatives'),'results','saved_back',m4_result_mode='initiatives')
    batch,audit,diag=result(jid,db);attach_display_summaries(batch,jid,db)
    if diag.get('analysis_mode')=='focused':
        selection=diag.get('analysis_selection',{});st.info(t('重點分析：未送出區段不代表沒有證據，不可直接作為正式研究樣本。','Focused analysis: unsubmitted sections do not imply no evidence; not eligible for formal research.'))
        st.caption(t('未送出區段數：','Unsubmitted sections: ')+str(len(selection.get('omitted_section_ids',[]))))
    st.subheader(t('本次分析紀錄','Saved analysis'));st.caption(t('初步擷取結果，不代表正式研究結論。','Preliminary extraction, not approved research findings.'))
    if audit.get('blocked_ids'):st.warning(t('部分證據有阻擋性品質問題。','Some evidence has blocking quality issues.'))
    docs={d.document_id:d for d in batch.documents};inits={i.initiative_id:i for i in batch.initiatives}
    kpis(st,[('blue',t('文件','Documents'),len(docs),t('本次分析','This analysis'),'file'),('purple',t('候選計畫','Candidate initiatives'),len(inits),t('待研究確認','Subject to research review'),'target'),('teal',t('擷取證據','Extracted evidence'),len(batch.evidence),t('保留原文與來源','Original text and source retained'),'link')])
    labels={None:t('未歸屬','Unattributed'),**{k:i.canonical_name for k,i in inits.items()}}
    choose=st.selectbox(t('篩選計畫','Filter initiative'),['all',*labels],format_func=lambda k:t('全部','All') if k=='all' else labels[k],key='saved_init_'+jid)
    evs={e.evidence_id:e for e in batch.evidence if choose=='all' or e.initiative_id==choose}
    if evs:
        eid=st.selectbox(t('查看擷取證據','Inspect extracted evidence'),list(evs),format_func=lambda k:evs[k].evidence_type.value+' · '+evs[k].verbatim_quote[:100],key='saved_ev_'+jid);e=evs[eid];d=docs[e.document_id]
        st.caption(d.filename+' · '+e.source_locator);metric_callout(st,lang,e.model_dump(mode='json'));st.write(e.verbatim_quote)
        nav=validate_navigation(e.navigation,e.verbatim_quote,e.evidence_type)
        if nav:st.write(nav['title_'+lang]);st.write(nav['summary_'+lang]);st.caption(t('AI 摘要，以原文為準','AI paraphrase; original is authoritative'))
        elif lang=='zh' and e.display_summary:st.caption(t('AI 摘要（以原文為準）：','AI summary (source is authoritative): ')+e.display_summary)
        st.caption(t('來源核對／計畫歸屬：','Source support / attribution: ')+e.source_support_status.value+' / '+e.product_attribution_status.value)
        with st.expander(t('候選研究編碼','Preliminary research coding')):
            for c in batch.coding:
                if c.evidence_id==eid:st.write({t(*FIELDS_LABEL[f]):str(getattr(c,f).value if hasattr(getattr(c,f),'value') else getattr(c,f)) for f in FIELDS});st.caption(c.coding_rationale)
    with st.expander(t('品質檢查、補抓及匯出','Quality checks, repair and export')):
        if audit.get('blocked_ids'):
            st.warning(t('以下為本次被阻擋的證據；不代表其他證據也不正確。','These records are blocked; unrelated records are not automatically invalid.'))
            for finding in audit.get('findings',[]):
                if finding.get('severity')=='BLOCK':
                    st.write(finding['message'])
                    bad=next((e for e in batch.evidence if e.evidence_id==finding['target_id']),None)
                    if bad:st.caption(docs[bad.document_id].filename+' · '+bad.source_locator);st.write(bad.verbatim_quote)
        from tracking import future_classification_cues
        cues=future_classification_cues(batch)
        if cues:
            st.caption(t('未來意圖分類核對：以下不是已確認承諾。','Future-intent classification review: these are not confirmed commitments.'))
            for cue in cues:
                st.caption(cue['filename']+' · '+cue['source_locator']+' · '+cue['current_type']);st.write(cue['quote'])
        for d in batch.documents:
            st.caption(f"{d.filename} · {d.publication_date or t('發布日期未確認','Publication date unverified')} · {d.parser_status.value}")
            pdf=(diag.get('pdf_diagnostics') or {}).get(d.document_id,{})
            if pdf:
                normal=pdf.get('blank_visible_pages',[])+pdf.get('decorative_pages',[])
                if normal:st.caption(t('正常略過頁碼：','Normally skipped pages: ')+', '.join(map(str,sorted(normal))))
                if pdf.get('unresolved_pages'):st.warning(t('需要確認的頁碼：','Pages requiring review: ')+', '.join(map(str,pdf['unresolved_pages'])))
        st.caption(t('歷史解析狀態保留；最新覆蓋率請到設定與診斷重新核對。','Stored parser status is retained; recheck current coverage in Settings & Diagnostics.'))
        if diag.get('analysis_mode')=='focused':
            st.caption(t('完整涵蓋需另行授權完整分析；本次保留未送出區段清冊。','Full coverage requires a separately authorized full analysis; omitted section manifest retained.'))
            download(st,lang,'focused_scope.json',diag.get('analysis_selection',{}),'ref_focus_manifest_'+jid)
        else:repair_tools(st,lang,jid,batch,db)
        if lang=='zh' and not (diag.get('analysis_plan') or {}).get('prompt_policy','').startswith('fva5.2') and any(e.initiative_id and not e.display_summary and not e.navigation for e in batch.evidence):
            st.caption('選填：對既有擷取證據整理中文摘要，不會重新分析文件。')
            if st.button('同意一次 API 呼叫，整理中文摘要',key='ref_summary_'+jid):
                try:summarize_existing_job(jid,batch,jobs[jid]['model'],db=db);st.rerun()
                except DisplaySummaryError as exc:st.error(str(exc))
        st.download_button(t('下載初步分析（內部研究用）','Download preliminary analysis (internal)'),batch.model_dump_json(indent=2),file_name='preliminary_analysis.json',mime='application/json',key='ref_batch_'+jid)
        st.caption(t('驗證發現：','Validation findings: ')+str(len(audit.get('findings',[]))))
        if st.checkbox(t('顯示進階技術資訊','Show advanced technical details'),key='ref_saved_tech_'+jid):st.write(diag);st.write(audit)

def library(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    t=lambda z,e:tr(lang,z,e);page_title(st,lang,'文件庫','Document library','管理原始文件及已儲存分析。','Manage original documents and saved analyses.')
    ds,_=context(db,root,cutoff);r=read_report(db,cutoff);docs=ds['source_corpus']['original_documents'];byhash={}
    for d in r['documents']:byhash.setdefault(d['file_sha256'],[]).append(d)
    def doc_status(h):
        records=byhash.get(h,[])
        if not records:return t('待分析','Not analyzed')
        if all(d.get('analysis_scope')=='FOCUSED_EXPLORATORY' for d in records):return t('僅重點分析','Focused only')
        return t('已分析','Analyzed')
    bankmap={};datemap={};issuer_labels={}
    inv=source_inventory_summary(db)
    for h,rec in inv['documents'].items():
        for k,label in rec['groups'].items():
            issuer_labels[k]=label;bankmap.setdefault(h,set()).add(k)
    for row in r['rows']:
        for a in row['source_anchors']:
            if row.get('bank'):
                k,label=research_group(row['bank']);issuer_labels[k]=label;bankmap.setdefault(a['file_sha256'],set()).add(k)
            if a.get('publication_date'):datemap.setdefault(a['file_sha256'],set()).add(a['publication_date'])
        for link in row['links']:
            for pair in link['pairs']:
                a=pair['later_anchor'];h=a['document']['file_sha256']
                if row.get('bank'):
                    k,label=research_group(row['bank']);issuer_labels[k]=label;bankmap.setdefault(h,set()).add(k)
    jobs={j['job_id']:j for j in list_jobs(db=db,limit=1000)}
    panel_intro(st,t('原始文件','Original documents'),t('選擇文件以分析、重新分析或查看相關證據。','Select a document to analyze, reanalyze or explore its evidence.'))
    kpis(st,[('blue',t('原始文件','Original documents'),len(docs),t('依內容去重','Deduplicated by content'),'file'),('teal',t('完整模式分析','Full-mode analysis'),sum(doc_status(d['sha256'])==t('已分析','Analyzed') for d in docs),t('已保存完整模式分析','Saved full-mode analysis'),'check'),('amber',t('待完整分析','Awaiting full mode'),sum(doc_status(d['sha256'])!=t('已分析','Analyzed') for d in docs),t('含僅重點分析的文件','Includes focused-only originals'),'clock')])
    search_col,status_col=st.columns([1.6,1])
    with search_col:q=st.text_input(t('搜尋文件','Search documents'),key='ref_library_q',placeholder=t('輸入檔案名稱','Enter a filename')).casefold().strip()
    with status_col:status=st.selectbox(t('分析狀態','Analysis status'),['all','analyzed','pending','focused'],format_func=lambda k:dict(all=t('全部','All'),analyzed=t('完整模式','Full mode'),pending=t('待完整分析','Awaiting full mode'),focused=t('僅重點分析','Focused only'))[k],key='ref_lib_status')
    # Folder placement is not a verified issuer identity (a duplicated Citi file exists under BofA).
    unknown='';issuer_labels[unknown]=t('未確認銀行','Issuer unverified');bankopts=sorted({b for bs in bankmap.values() for b in bs})+[unknown]
    with st.expander(t('銀行篩選','Bank filter')):
        selected_banks=st.multiselect(t('候選銀行','Candidate banks'),bankopts,default=[],format_func=lambda k:issuer_labels[k],key='ref_lib_issuer_keys_v3',placeholder=t('全部銀行','All banks'))
        st.button(t('清除所有篩選','Clear all filters'),key='ref_lib_reset',on_click=reset_filters,args=(st,{'ref_library_q':'','ref_lib_status':'all','ref_lib_issuer_keys_v3':[]}))
    rows=[d for d in docs if q in d['path'].casefold() and (status=='all' or (status=='analyzed' and doc_status(d['sha256'])==t('已分析','Analyzed')) or (status=='pending' and doc_status(d['sha256'])!=t('已分析','Analyzed')) or (status=='focused' and doc_status(d['sha256'])==t('僅重點分析','Focused only'))) and (not selected_banks or bool(set(selected_banks)&bankmap.get(d['sha256'],{unknown})))]
    st.caption(t(f'{len(rows)} 份符合條件的文件',f'{len(rows)} matching documents'))
    if q or status!='all' or selected_banks:
        st.button(t('清除篩選並查看全部','Clear filters & show all'),key='ref_lib_visible_reset',on_click=reset_filters,args=(st,{'ref_library_q':'','ref_lib_status':'all','ref_lib_issuer_keys_v3':[]}))
    st.caption(t('原始文件依內容去重。銀行身分及日期以來源證據為準。','Originals are deduplicated by content; issuer and dates depend on source evidence.'))
    st.dataframe([{t('文件','Document'):Path(d['path']).name,t('候選銀行','Candidate bank'):', '.join(sorted(issuer_labels[k] for k in bankmap.get(d['sha256'],{unknown}))),t('發布日期','Publication date'):', '.join(sorted({a['publication_date'] for a in byhash.get(d['sha256'],[]) if a['publication_date']}|datemap.get(d['sha256'],set()))) or t('未確認','Unverified'),t('狀態','Status'):doc_status(d['sha256'])} for d in rows],hide_index=True,row_height=48,width='stretch')
    if rows:
        ids={d['sha256']:d for d in rows};h=st.selectbox(t('選擇文件','Select document'),list(ids),format_func=lambda k:Path(ids[k]['path']).name,key='ref_library_doc')
        status_chip(st,doc_status(h),'teal' if doc_status(h)==t('已分析','Analyzed') else 'amber')
        action(st,t('分析／重新分析此文件','Analyze / reanalyze this document'),'analyze','lib_analyze',m4_library_upload=h)
        for d in byhash.get(h,[]):
            action(st,t('查看相關分析','View related analysis')+' · '+jobs.get(d['job_id'],{}).get('created_at','')[:10],'results','lib_'+d['document_ref'],m4_result_job=d['job_id'],m4_result_mode='initiatives')
        with st.expander(t('原始文件與詳細資訊','Original file and details')):
            st.caption(ids[h]['path']);st.caption('SHA-256: '+h)
            for d in byhash.get(h,[]):st.write({k:d.get(k) for k in ('publication_date','parser_status','revision','pipeline_version')})
            if st.checkbox(t('載入原始文件','Load original file'),key='ref_lib_load'):
                p,raw=read_original(h,root);st.download_button(t('下載原始文件','Download original file'),raw,file_name=p.name,key='ref_lib_download')
    if not rows:
        st.info(t('沒有符合篩選條件的文件。','No matching documents.'))
        st.button(t('恢復全部文件','Show all documents'),key='ref_lib_empty_reset',on_click=reset_filters,args=(st,{'ref_library_q':'','ref_lib_status':'all','ref_lib_issuer_keys_v3':[]}))
    panel_intro(st,t('歷史分析紀錄','Saved analyses'),t('查看既有分析或繼續進行中的工作。','Open existing results or resume an active analysis.'))
    for j in list_jobs(db=db,limit=1000):
        if q and not any(q in f.casefold() for f in [*j['filenames'],*j.get('groups',[]),session_label(j,lang)]):continue
        with st.container(border=True):
            st.write(session_label(j,lang));st.caption(' · '.join(j.get('groups',[])) or t('銀行歸屬待確認','Issuer attribution pending'));status_chip(st,state_label(lang,j['status']),'teal' if j['status']=='PRELIMINARY' else 'amber' if j['status'] in ('PAUSED','BLOCKED') else 'red' if j['status']=='FAILED' else 'blue')
            if j['status'] in FINISHED:action(st,t('查看完整分析','View saved analysis'),'results','saved_'+j['job_id'],m4_result_job=j['job_id'],m4_result_mode='saved')
            else:action(st,t('查看分析進度','View analysis status'),'analyze','saved_'+j['job_id'],m4_active_job=j['job_id'])



# Retired R2 analyze page uses the existing shared formal-workspace helpers.
from ui_pages import Workspace, _r5_header, _r51_documents, _r5_label, _r5_assemble, R5_ROUTES

def _r5_analyze(st,lang,db=DEFAULT_DB,root=ROOT,cutoff=None):
    import os
    from jobs import DEFAULT_MODEL
    t=lambda z,e:tr(lang,z,e);ws=Workspace(root);rows=ws.originals();jobs=ws.jobs()
    _r5_header(st,lang,'分析文件','Analyze documents','全面擷取所有可讀文字；每次付費工作須獨立授權。','Scan all extractable text; each paid stage requires explicit authorization.')
    with st.container(border=True):
        st.subheader(t('準備新版完整分析','Prepare full analysis'))
        model=st.text_input(t('AI 模型','AI model'),value=os.getenv('OPENAI_MODEL',DEFAULT_MODEL),key='r5_model')
        by={r['path']:r for r in rows};bank=st.selectbox(t('銀行','Bank'),['ALL',*ws.issuer_labels()],format_func=lambda k:t('全部銀行','All banks') if k=='ALL' else ws.issuer_labels()[k],key='r5_analyze_bank')
        paths=st.multiselect(t('選擇原始文件','Select registered documents'),[p for p,r in by.items() if bank=='ALL' or r['issuer_id']==bank],format_func=lambda p:ws.display_name(by[p]),key='r5_analyze_paths_'+bank)
        st.caption(t('準備工作只解析文件、建立分段與用量估計，不會呼叫 AI。','Preparation parses files and builds the call plan without AI requests.'))
        if st.button(t('準備分析','Prepare analysis'),key='r5_prepare',disabled=not paths or not model.strip(),type='primary'):
            result=ws.prepare(paths,model);st.session_state['r5_job_select']='.|'+result['job_id'];st.session_state['r5_job_picker']=st.session_state['r5_job_select'];st.rerun()
    _r51_documents(st,lang,ws)
    st.subheader(t('分析工作','Analysis jobs'))
    if not jobs:st.info(t('尚無新版分析工作。','No new analysis jobs.'));return
    byjob={j['key']:j for j in jobs};keys=list(byjob);chosen=st.session_state.get('r5_job_select',keys[-1]);chosen=chosen if chosen in keys else keys[-1]
    # Stable widget identity: selection is a value, never part of the widget key.
    # Restore the durable selection after navigation or removal of a job.
    if st.session_state.get('r5_job_picker') not in keys:st.session_state['r5_job_picker']=chosen
    key=st.selectbox(t('選擇工作','Select job'),keys,format_func=lambda k:byjob[k]['job_id'][-8:]+' · '+_r5_label(lang,byjob[k]['status']),key='r5_job_picker');st.session_state['r5_job_select']=key;j=byjob[key]
    if j['status']=='INVALID':st.error(t('工作檔案無法驗證。','Job files could not be verified.'));return
    kpis(st,[('blue',t('初始發掘分組','Discovery groups'),j['discovery_calls'],t('後續呼叫依證據而定','Later calls depend on evidence'),'file'),('teal',t('已完成分組','Completed groups'),j['completed_groups'],t('完整擷取及分類','Discovery and classification'),'check'),('amber',t('已用／授權','Used / authorized'),str(j['api_attempts'])+' / '+str(j['authorized_attempts']),t('包含失敗呼叫','Includes failed attempts'),'clock')])
    st.progress(min(1,j['completed_groups']/max(1,j['discovery_calls'])));st.write(_r5_label(lang,j['status']))
    if j.get('last_error'):st.error(j['last_error'])
    if j.get('validation_failure_count'):
        st.warning(t('部分證據未通過驗證；有效結果已保留，相關來源不得列為正式研究已核准。','Some evidence failed validation. Valid results are retained; affected sources are not eligible for formal approval.')+' ('+str(j['validation_failure_count'])+')')
    dispatch=j.get('dispatch',{});busy=dispatch.get('status') in {'RUNNING','QUEUED'}
    if busy:
        st.caption(t('工作已提交／執行中。','Worker queued or running.'))
        with st.expander(t('中斷後復原工作','Recover interrupted worker')):
            recovered=st.checkbox(t('確認工作已中斷；不增加任何 API 額度。','Confirm the worker was interrupted; no API allowance is added.'),key='r5_recover_confirm_'+j['job_id'])
            if st.button(t('復原中斷工作','Recover interrupted worker'),key='r5_recover_'+j['job_id'],disabled=not recovered):ws.recover_dispatch(key,recovered);st.rerun()
    if j['status']!='PRELIMINARY' and not busy:
        # An explicit click is the only path to the paid stage. No callbacks on rerender.
        calls=st.number_input(t('追加 API 呼叫上限','Additional API attempt limit'),min_value=0,max_value=100,value=0,step=1,key='r5_calls_'+j['job_id'])
        allow=st.checkbox(t('我同意使用上述額度及既有未用額度。','I authorize this allowance plus previously unused attempts.'),key='r5_authorize_'+j['job_id'])
        if st.button(t('執行／續跑分析','Run / resume analysis'),key='r5_run_'+j['job_id'],disabled=not allow or (calls==0 and j['authorized_attempts']==j['api_attempts']),type='primary'):
            ws.launch(key,int(calls),allow);st.success(t('工作已提交，請重新整理進度。','Worker submitted. Refresh status to see progress.'))
    if st.button(t('重新整理進度','Refresh progress'),key='r5_refresh'):st.rerun()
    if j['status']=='PRELIMINARY':_r5_assemble(st,lang,ws,cutoff or date.today().isoformat())

LEGACY_R5_ROUTES={**R5_ROUTES, "analyze":_r5_analyze}
