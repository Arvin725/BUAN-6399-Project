"""Research views; only explicit new-candidate summary actions may dispatch AI."""
from pathlib import Path
import csv,io,json,re,sqlite3
from urllib.parse import urlsplit,quote
from baseline import sha
from models import R1ResearchSnapshot
from study_review import build
from compact_workspace import CompactWorkspace

ROOT_REL='docs/corpus_review_evidence'
FACT_LABELS={'COMMITMENT':('承諾','Commitment'),'CAPABILITY':('功能','Capability'),'DEPLOYMENT':('已部署功能','Deployed features'),'DEPLOYMENT_UNCONFIRMED':('部署計畫或狀態待確認','Planned or unconfirmed deployments'),'ADOPTION':('採用','Adoption'),'OPERATIONAL_VALUE':('營運價值','Operational value'),'FINANCIAL_VALUE':('財務價值','Financial value'),'ADVERSE_EVENT':('負面事件','Adverse event'),'CONTEXT':('背景','Context'),'AMBIGUOUS':('待釐清','Ambiguous')}
FEATURE_LABELS={'specificity':('具體程度','Specificity'),'success_metric':('成功衡量指標','Success metric'),'timeframe':('時間規劃','Timeframe'),'rollout':('部署方式','Rollout'),'governance':('治理機制','Governance'),'tracking':('追蹤機制','Tracking')}
SOURCE_LABELS={'ANNUAL_REPORT':('年報','Annual report'),'PRESS_RELEASE':('新聞稿','Press release'),'FILING':('申報文件','Filing'),'INVESTOR_DECK':('投資人簡報','Investor presentation'),'EARNINGS_TRANSCRIPT':('財報會議逐字稿','Earnings transcript'),'OTHER':('其他文件','Other document'),'OFFICIAL_METADATA':('來源日期紀錄','Publication record')}
SCOPE_LABELS={'AI':('明確涉及 AI（含平台）','Explicit AI (including platform)'), 'DIGITAL':('數位轉型（未確認 AI）','Digital transformation (AI not established)'), 'UNCERTAIN':('範圍待確認','Scope needs review')}
EVIDENCE_LABELS={'VALUE':('有成效線索，尚待核實','Reported benefit, not verified'),'PROGRESS':('有部署或使用紀錄','Reported implementation or use'),'RELATED':('相關資訊，成效未確認','Related information, results unconfirmed'), 'CONTINUATION':('持續規劃，成效未確認','Continued plans, results unconfirmed'),'EARLIER':('僅基準或較早證據','Baseline or earlier evidence only'),'NONE':('尚無已審查後續證據','No reviewed follow-up evidence')}
ASSESSMENT_LABELS={'PROGRESS':('執行進展','Implementation progress'),'PROGRESS_SHORTFALL':('進展不足／交付延誤','Insufficient progress / delays'),'PARTIAL_REPORTED_VALUE':('部分價值線索','Partial value lead'),'RELATED_NOT_ATTRIBUTABLE':('相關但無法歸屬','Related, not attributable'),'BASELINE_OR_EARLIER':('基準或較早證據','Baseline or earlier evidence'),'CONTINUATION':('後續投資計畫','Later investment plan')}


def localized_select(st, title, options, *, key, lang, format_func):
    """Use language-specific widgets, keeping only the stable option ID across languages."""
    options=list(options)
    remembered=key+'_selection'
    previous=st.session_state.get(remembered)
    index=options.index(previous) if previous in options else 0
    widget_key=key+'_'+lang
    # Remove an obsolete selection before creating the widget, never after creation.
    if widget_key in st.session_state and st.session_state[widget_key] not in options:
        del st.session_state[widget_key]
    # A prior-language widget may still have a stale value; reset on language transition.
    language_key=key+'_render_language'
    if st.session_state.get(language_key)!=lang and widget_key in st.session_state:
        del st.session_state[widget_key]
    chosen=st.selectbox(title, options, index=index, format_func=format_func, key=widget_key)
    if chosen not in options:chosen=options[index]
    st.session_state[remembered]=chosen
    st.session_state[language_key]=lang
    return chosen


def valid_external_lead(item,issuer):
    """Web excerpts are presentation leads, not replayable original-source anchors."""
    if not isinstance(item,dict) or item.get('issuer_id')!=issuer or item.get('assessment') not in ('PROGRESS','RELATED_NOT_ATTRIBUTABLE','CONTINUATION') or item.get('source_status')!='WEB_TEXT_REVIEWED_NOT_ARCHIVED' or item.get('formal_pair') is not False:
        return False
    if any(not isinstance(item.get(k),str) or not item[k].strip() for k in ('title_zh','title_en','date_label','locator','excerpt','url','reason_zh','reason_en','retrieved_date')):return False
    try: u=urlsplit(item['url'])
    except ValueError:return False
    return u.scheme=='https' and bool(u.netloc) and not any(c.isspace() for c in item['url']) and sha(item['excerpt'])==item.get('excerpt_sha256')


def show_external_lead(st,item,lang):
    t=lambda z,e:e if lang=='en' else z
    source_reference(st,item['title_'+lang]+' · '+item['date_label'],item['url'])
    st.caption(t('外部公開資料；原件尚未封存','Public web source; original not archived'))
    st.write(item['excerpt'])


def source_groups(index,anchors,lang):
    groups={}
    for b in distinct_display_anchors(anchors):
        title,url,_,_=evidence_origin(index,b,lang)
        groups.setdefault((title,url),[]).append(b)
    return groups


def show_source_group(st,index,anchors,lang,*,links=True):
    for (title,url),items in source_groups(index,anchors,lang).items():
        if links:source_reference(st,title,url)
        for b in items:st.write(b['quote'])


def show_readable_evidence(st,index,anchors,external,lang,expander_title):
    """One source link per document/location, with numbered passages on demand."""
    t=lambda z,e:e if lang=='en' else z
    groups=[(title,url,[b['quote'] for b in items]) for (title,url),items in source_groups(index,anchors,lang).items()]
    web_groups={}
    for item in external:
        key=(item['title_'+lang],item['url'])
        web_groups.setdefault(key,[]).append(item)
    for (title,url),items in web_groups.items():
        dates=' / '.join(dict.fromkeys(e['date_label'] for e in items))
        passages=[(e['date_label']+' · ' if len(items)>1 else '')+e['excerpt'] for e in items]
        groups.append((title+' · '+dates,url,passages))
    for n,(title,url,_) in enumerate(groups,1):
        source_reference(st,(f'{n}. ' if len(groups)>1 else '')+title,url)
    if external:st.caption(t('外部連結為補充資料，原件尚未封存。','External links are supplementary; original files are not archived.'))
    if groups:
        with st.expander(expander_title):
            for n,(_,_,passages) in enumerate(groups,1):
                if len(groups)>1:st.caption(t(f'來源 {n}',f'Source {n}'))
                for passage in passages:st.write(passage)


def source_index(snapshot,ws=None):
    # Identify each source by its evidence hash, never by selected bank/page.
    catalog={r['file_sha256']:r for r in ws.originals()} if ws else {}
    labels=ws.issuer_labels() if ws else {}
    return {src.file_sha256:{'source':src,'name':ws.display_name(catalog[src.file_sha256]) if src.file_sha256 in catalog else None,'issuer':labels.get(src.issuer_id,src.issuer_id)} for src in getattr(snapshot,'sources',[])}


def evidence_origin(index,anchor,lang):
    t=lambda z,e:e if lang=='en' else z
    item=index.get(anchor['file_sha256']); loc=anchor['locator']
    if item is None:return t('來源文件未確認','Source document unresolved'),None,loc,None
    src=item['source']; name=item['name']; kind=label(SOURCE_LABELS,src.source_type,lang)
    title=' · '.join(x for x in (item['issuer'],str(src.fiscal_year) if src.fiscal_year else None,kind) if x)
    if src.source_type!='ANNUAL_REPORT' and name:title+=' · '+name
    # PDF locators are physical PDF page numbers, not necessarily printed pages.
    m=re.search(r'(?:第\s*(\d+)\s*頁|(?:PDF\s*)?page\s*(\d+))',loc,re.I)
    page=t('PDF 第 '+(m.group(1) or m.group(2))+' 頁','PDF page '+(m.group(1) or m.group(2))) if m else t('網頁原文','Web document') if loc.startswith('HTML') else t('原文位置','Source location')
    return title+' · '+page,src.source_url,loc,name


def source_reference(st,title,url):
    if url:
        try: valid=urlsplit(url).scheme in ('http','https') and bool(urlsplit(url).netloc) and not any(c.isspace() for c in url)
        except ValueError: valid=False
        if valid:
            safe_title=re.sub(r'([\\`*_{}\[\]<>])',r'\\\1',title)
            st.markdown('['+safe_title+']('+quote(url,safe=':/?&=#%+;,@!$*-._~')+')');return
    st.write(title)


def show_evidence(st,index,b,lang,*,technical=False):
    title,url,loc,name=evidence_origin(index,b,lang)
    source_reference(st,title,url);st.write(b['quote'])
    if technical:
        if name and name not in title:st.caption(name)
        st.caption(loc)


def distinct_display_anchors(anchors):
    # Remove only identical/nested quotations in the SAME source block for display.
    seen=[]
    for b in sorted(anchors,key=lambda x:-len(x['quote'])):
        normalized=' '.join(b['quote'].split())
        if any(b['file_sha256']==x['file_sha256'] and b['block_id']==x['block_id'] and normalized in ' '.join(x['quote'].split()) for x in seen):continue
        seen.append(b)
    return seen


def case_evidence_status(row,reviewed):
    tags={x['assessment'] for x in row['followups']} | {x['assessment'] for x in reviewed}
    for tag,status in (('PARTIAL_REPORTED_VALUE','VALUE'),('PROGRESS','PROGRESS'),('PROGRESS_SHORTFALL','PROGRESS'),('RELATED_NOT_ATTRIBUTABLE','RELATED'),('CONTINUATION','CONTINUATION'),('BASELINE_OR_EARLIER','EARLIER')):
        if tag in tags:return status
    return 'NONE'


# User-facing follow-up evidence means observed progress/use or reported benefit,
# not merely a later mention, earlier evidence or continued investment plans.
FOLLOWUP_STATUSES=frozenset({'VALUE','PROGRESS'})


def case_views(review,outcomes,summaries):
    by_id={x['origin_fact_id']:x for x in review['rows']}
    reviewed={i:[b for b in outcomes['reviewed_passages'] if b['origin_fact_id']==i] for i in by_id}
    supplemental={i:summaries.get(i,{}).get('supplemental_evidence',[]) for i in by_id}
    external={i:summaries.get(i,{}).get('external_leads',[]) for i in by_id}
    statuses={i:case_evidence_status(c,reviewed[i]+supplemental[i]+external[i]) for i,c in by_id.items()}
    scopes={i:summaries.get(i,{}).get('display_scope','UNCERTAIN') for i in by_id}
    scopes={i:v if v in SCOPE_LABELS else 'UNCERTAIN' for i,v in scopes.items()}
    return reviewed,supplemental,external,statuses,scopes


def initiative_counts(snapshot,review,statuses,scopes,issuer=None):
    """Count distinct existing candidate initiative identities, never evidence rows.

    Scope uses the reviewed presentation inventory, not unreviewed candidate labels.
    It covers selected study cases only; it does not merge or approve identities.
    """
    facts={f.fact_id:f for f in snapshot.facts}
    ai=set(); followup=set()
    for row in review['rows']:
        if issuer and row['issuer_id']!=issuer:continue
        key=row['origin_fact_id']; fact=facts.get(key)
        if scopes.get(key)!='AI' or fact is None or not fact.initiative_id or fact.issuer_id!=row['issuer_id']:continue
        identity=(fact.issuer_id,fact.initiative_id)
        ai.add(identity)
        if statuses.get(key) in FOLLOWUP_STATUSES:followup.add(identity)
    return len(ai),len(followup)



def followed_detail_ids(snapshot,review,statuses,scopes,issuer=None):
    """Count original detail IDs with reviewed actual follow-up, not evidence passages.

    The details denominator includes AI and digital transformation candidates.
    Only reviewed commitment-origin details with observed progress/use or reported
    benefit qualify here. No extrapolation to other facts in the same initiative.
    This presentation count does not change formal eligibility.
    """
    facts={f.fact_id:f for f in snapshot.facts}
    result=set()
    for row in review['rows']:
        key=row['origin_fact_id'];fact=facts.get(key)
        if fact is None or fact.issuer_id!=row['issuer_id'] or (issuer and fact.issuer_id!=issuer):continue
        if fact.kind!='COMMITMENT' or scopes.get(key) not in ('AI','DIGITAL'):continue
        if statuses.get(key) in FOLLOWUP_STATUSES:result.add(key)
    return result


def render_dashboard_metrics(st,names,values,help_texts):
    """Five native metrics; the keyed CSS grid spans the document card over two rows."""
    with st.container(key='archive_dashboard_region'):
        with st.container(key='archive_dashboard_metrics'):
            for index in (0,1,3,2,4):
                st.metric(names[index],values[index],help=help_texts[index])


def fact_display_kind(fact):
    """Do not present prospective or uncertain deployment candidates as already live."""
    return 'DEPLOYMENT_UNCONFIRMED' if fact.kind=='DEPLOYMENT' and fact.modality!='OBSERVED' else fact.kind


def fact_display_label(fact,lang):
    return label(FACT_LABELS,fact_display_kind(fact),lang)


def label(mapping,key,lang):
    return mapping.get(key,(str(key),str(key)))[lang=='en']

FILES=('combined_candidate_review.json','baseline_context.json','source_qualification_return.json','source_qualification_return_review.json','study_review_reconstructed_plan.json','study_review_reconstructed_result.json','study_outcome_reconstructed.json','study_periodic_gaps_reconstructed.json')

def load(root):
    p=Path(root)/ROOT_REL; manifest=p/'research_archive_manifest.json'
    if not manifest.exists():return None
    m=json.loads(manifest.read_bytes());raw={n:(p/n).read_bytes() for n in FILES}
    if m.get('status')!='RECONSTRUCTED_CANDIDATE_ONLY' or set(m['files'])!=set(FILES) or any(sha(v)!=m['files'][n] for n,v in raw.items()):raise ValueError('Research archive checksum mismatch')
    d={n:json.loads(v) for n,v in raw.items()}; s=R1ResearchSnapshot.model_validate(d[FILES[0]]); review=d[FILES[5]]; outcomes=d[FILES[6]]; gaps=d[FILES[7]]
    if review!=build(p,d[FILES[4]]):raise ValueError('Exploratory study is not reproducible')
    if any(x.get('snapshot_sha256')!=sha(raw[FILES[0]]) or x.get('study_sha256')!=sha(raw[FILES[5]]) for x in (outcomes,gaps)):raise ValueError('Archive reference mismatch')
    if any(c.review_status!='CANDIDATE' for c in s.commitments) or any(r['formal_eligible'] or r['positive_value_signal'] is not None for r in review['rows']):raise ValueError('Archive is not candidate only')
    rows={r['origin_fact_id']:r for r in review['rows']}; source={s.file_sha256:s for s in s.sources}
    if {r['origin_fact_id'] for r in outcomes['rankings']}!=set(rows):raise ValueError('Incomplete search inventory')
    if any(x['formal_pair'] or x['origin_fact_id'] not in rows or source[x['file_sha256']].issuer_id!=rows[x['origin_fact_id']]['issuer_id'] or sha(x['quote'])!=x['block_sha256'] for x in outcomes['reviewed_passages']):raise ValueError('Invalid reviewed passage')
    for item in outcomes['rankings']:
        for sr in item['sources']:
            if source[sr['file_sha256']].issuer_id!=rows[item['origin_fact_id']]['issuer_id'] or any(sha(h['quote'])!=h['block_sha256'] for h in sr['hits']):raise ValueError('Invalid search passage')
    if any(x['status']!='METADATA_ONLY_CONTENT_NOT_ACQUIRED' or any(c['origin_fact_id'] not in rows for c in x['cases']) for x in gaps['records']):raise ValueError('Invalid filing inventory')
    return s,review,outcomes,gaps

def acquired_filing_keys(root,gaps):
    """Use the recorded acquisition review, not an assumption of local HTML availability."""
    p=Path(root)/ROOT_REL
    returned=p/'periodic_return_review.json'
    if not returned.is_file():return set()
    plan_raw=(p/'periodic_acquisition_plan.json').read_bytes()
    plan=json.loads(plan_raw);report=json.loads(returned.read_bytes())
    if report.get('plan_sha256')!=sha(plan_raw) or any(plan.get(k)!=gaps.get(k) for k in ('snapshot_sha256','study_sha256')):
        raise ValueError('Supplemental acquisition reference mismatch')
    key=lambda x:(x['issuer_id'],x['accession'])
    planned={key(x):x for x in plan['records'] if x['decision']=='ACQUIRE_FOR_UNIFORM_REVIEW'}
    inventory={key(x):x for x in gaps['records']}; found=set()
    for x in report['filings']:
        k=key(x)
        if k in found or k not in planned or k not in inventory or any(x[f]!=planned[k][f] or x[f]!=inventory[k][f] for f in ('form','filing_date','url')) or not x.get('sha256') or x.get('formal_approved') is not False:
            raise ValueError('Supplemental acquisition inventory mismatch')
        found.add(k)
    return found

def load_case_summaries(root,review):
    """Optional, persisted AI-assisted presentation text; not new research coding."""
    p=Path(root)/ROOT_REL
    path=p/'exploratory_case_summaries.json'
    if not path.is_file():return {}
    m=json.loads(path.read_bytes())
    if m.get('status')!='AI_ASSISTED_PRESENTATION_ONLY' or m.get('study_sha256')!=sha((p/FILES[5]).read_bytes()) or m.get('outcome_sha256')!=sha((p/FILES[6]).read_bytes()):
        raise ValueError('Presentation source version mismatch')
    source={r['origin_fact_id']:r['scope'] for r in review['rows']}
    issuer_by_case={r['origin_fact_id']:r['issuer_id'] for r in review['rows']}
    source_issuers={r['file_sha256']:r['issuer_id'] for r in json.loads((p/FILES[0]).read_bytes())['sources']} if any(row.get('supplemental_evidence') for row in m['rows']) else {}
    rows={}
    for row in m['rows']:
        key=row['origin_fact_id']
        if key in rows or key not in source or row['source_scope']!=source[key] or any(not isinstance(row[k],str) or not row[k].strip() for k in ('title_zh','baseline_zh','baseline_en','followup_zh','followup_en')):
            raise ValueError('Invalid presentation row')
        if row.get('display_scope') is not None and row['display_scope'] not in SCOPE_LABELS:raise ValueError('Invalid display-only scope')
        for b in row.get('supplemental_evidence',[]):
            if source_issuers.get(b['file_sha256'])!=issuer_by_case[key] or b['assessment'] not in ASSESSMENT_LABELS or b['start']!=0 or b['end']!=len(b['quote']) or sha(b['quote'])!=b['block_sha256']:
                raise ValueError('Invalid supplementary display evidence')
        for item in row.get('external_leads',[]):
            if not valid_external_lead(item,issuer_by_case[key]):raise ValueError('Invalid external presentation lead')
        rows[key]=row
    if set(rows)!=set(source):raise ValueError('Incomplete presentation inventory')
    return rows

def csv_cases(review,issuer=None):
    f=io.StringIO();w=csv.writer(f); fields=('specificity','success_metric','timeframe','rollout','governance','tracking')
    w.writerow(['issuer','scope','date_proxy',*fields,'positive_value_signal','formal_eligible','review_status'])
    def safe(s):return "'"+s if isinstance(s,str) and s.lstrip().startswith(('=','+','-','@','\t','\r')) else s
    for r in review['rows']:
        if issuer and r['issuer_id']!=issuer:continue
        w.writerow([safe(r['issuer_id']),safe(r['scope']),r['source_date_proxy'],*[r['coding'][k]['value'] for k in fields],'',False,'RECONSTRUCTED_EXPLORATORY'])
    return f.getvalue()

def render_candidate_quotes(st,lang,snapshot,key,*,cw=None,h=None,summary=None):
    """Shared candidate presentation for Analyze and Research Results."""
    t=lambda z,e:e if lang=='en' else z
    st.caption(t('保留原始語言；可選擇生成雙語摘要。','Original language retained; bilingual summaries are optional.'))
    a={x.anchor_id:x for x in snapshot.anchors};facts=snapshot.facts
    origins=source_index(snapshot,cw.ws if cw else None)
    if not facts:
        st.info(t('本次未辨識到相關資訊。','No relevant information identified in this analysis.'));return
    model=cw.status(h)['model'] if cw else None
    if cw:
        st.caption(t('雙語摘要另計費。','Bilingual summaries are charged separately.'))
        try:
            usage=cw.summary_usage(h)
            cost=usage['reported_usd'];amount=f'US${cost:.6f}' if cost is not None else t('未知','Unknown')
            with st.expander(t('摘要費用明細','Summary cost details')):
                st.caption(t('文件累計摘要已回報用量估算：','Document summary reported-usage estimate: ')+amount+' · '+t('有可計價用量／付費嘗試：','Priced usage / paid attempts: ')+f"{usage['priced']}/{usage['provider_attempts']}"+t('；不確定紀錄：','; uncertain records: ')+str(usage['uncertain_records'])+t('。非帳單；未回報不等於免費。','; not a bill; unreported does not mean free.'))
        except (ValueError,OSError,RuntimeError,KeyError,TypeError,AttributeError):st.warning(t('摘要帳本無法核對，累計費用未知。','Summary ledger cannot be verified; cumulative summary cost unknown.'))
        kinds=sorted({fact_display_kind(f) for f in facts})
        selected=localized_select(st,t('事實類別','Fact category'),['',*kinds],format_func=lambda x:label(FACT_LABELS,x,lang) if x else t('全部','All'),key=key+'_kind',lang=lang)
        facts=[f for f in facts if not selected or fact_display_kind(f)==selected]
    else:selected=''
    pages=(len(facts)+19)//20
    pagekey=key+('_'+selected if selected else '')+'_'+str(pages)
    page=int(st.number_input(t('頁次','Page'),min_value=1,max_value=pages,value=1,key=pagekey)) if pages>1 else 1
    for f in facts[(page-1)*20:page*20]:
        row=None; corrupt=False
        if cw:
            try:row=cw.display_summary(h,snapshot,f,model)
            except (ValueError,OSError,RuntimeError,KeyError,TypeError,AttributeError):corrupt=True
        text=row['summary'] if row else None
        heading=fact_display_label(f,lang)
        if text:heading+=' · '+text['title_'+lang]
        elif cw:
            preview=' '.join(a[f.anchor_ids[0]].quote.split())
            heading+=' · '+t('原文：','Source: ')+preview[:95]+('…' if len(preview)>95 else '')
        with st.expander(heading):
            if cw:
                modality={'PROSPECTIVE':('前瞻','Prospective'),'OBSERVED':('已觀察','Observed'),'CONDITIONAL':('有條件','Conditional'),'UNCLEAR':('未釐清','Unclear')}
                st.caption(label(modality,f.modality,lang))
                if text:
                    st.write(text['summary_'+lang]);st.caption(t('AI 摘要','AI summary'))
                    if row.get('execution_kind')=='INJECTED_TEST':st.warning(t('注入式測試摘要，非研究資料。','Injected test summary, not research data.'))
                elif corrupt:st.warning(t('摘要紀錄無法驗證；保留原文，不重新付費。','Summary record cannot be verified; original retained, no retry.'))
                elif row['status']=='UNCERTAIN':st.warning(t('摘要請求狀態不確定；不自動重試。','Summary request status uncertain; no automatic retry.'))
                elif row['status']=='NOT_AVAILABLE':st.warning(t('摘要未取得可用結果；不自動重試，保留原文。','No usable summary returned; no automatic retry. Original retained.'))
                else:
                    st.caption(t('尚未生成語意摘要。','Semantic summary not generated.'))
                    if not summary['injected_attempts'] and row['estimated_usd'] is not None:
                        st.caption(t('摘要預估費用：','Estimated summary cost: ')+f"US${row['estimated_usd']:.6f} · {model}")
                        if st.button(t('授權並生成雙語摘要（1 次付費請求）','Authorize and generate bilingual summary (1 paid request)'),key=key+'_summary_'+row['binding']):
                            try:cw.generate_summary(h,f.fact_id,row['binding'],summary['candidate_snapshot_sha256'],True);st.rerun()
                            except (ValueError,OSError,RuntimeError,KeyError,TypeError) as e:st.error(str(e))
                    elif summary['injected_attempts']:st.caption(t('測試結果不提供付費摘要。','Paid summaries are disabled for injected results.'))
                    else:st.caption(t('此模型／請求無可用費用估算，暫不提供付費摘要。','Paid summary unavailable: no applicable price estimate for this model/request.'))
                if row and row.get('execution_kind')=='PROVIDER':
                    st.caption(t('摘要已回報用量估算：','Summary reported-usage estimate: ')+(f"US${row['cost_usd']:.6f}" if row['cost_usd'] is not None else t('未知（不代表免費）','Unknown (not necessarily free)')))
            for aid in f.anchor_ids:
                b=a[aid]
                if origins:show_evidence(st,origins,b.model_dump(),lang)
                else:st.write(b.quote);st.caption(str(b.locator))


def render_integration(st,lang,root,snapshot):
    from corpus_integration import load_result
    t=lambda z,e:e if lang=='en' else z
    try: result=load_result(root,snapshot)
    except (ValueError,OSError,KeyError,TypeError):
        st.error(t('跨文件整合資料無法驗證。','Cross-document integration could not be verified.'));return
    if not result:return
    ws=CompactWorkspace(root).ws; labels=ws.issuer_labels(); origins=source_index(snapshot,ws)
    a={x.anchor_id:x.model_dump() for x in snapshot.anchors}
    f={x.fact_id:x for x in snapshot.facts}
    st.caption(t('歷史資料跨文件整合預覽 · 非正式研究樣本','Historical cross-document integration preview · not formal research samples'))
    bank=localized_select(st,t('銀行','Bank'),['',*result['by_issuer']],key='integration_bank',lang=lang,format_func=lambda x:labels.get(x,x) if x else t('全部銀行','All banks'))
    counts=result['by_issuer'][bank] if bank else result['summary']
    for col,key,name in zip(st.columns(3),('groups_with_details','reviewed_followed_groups','reviewed_followed_details'),(t('候選計畫群組','Candidate initiative groups'),t('有後續證據的群組','Groups with follow-up'),t('有後續證據的原始細節','Original details with follow-up'))):
        with col:st.metric(name,counts[key])
    st.caption(t(f'{counts["unassigned_facts"]} 筆資訊尚未歸類。',f'{counts["unassigned_facts"]} records remain unassigned.'))
    groups=[g for g in result['groups'] if g['detail_ids'] and (not bank or bank==g['issuer_id'])]
    if st.checkbox(t('只看已核對後續證據','Only source-reviewed follow-up'),value=True,key='integration_followed'):
        groups=[g for g in groups if g['reviewed_followed_detail_ids']]
    lookup={g['group_id']:g for g in groups}
    if not groups:st.info(t('此篩選無符合資料。','No matching records.'));return
    choice=localized_select(st,t('計畫','Initiative'),lookup,key='integration_group',lang=lang,format_func=lambda x:labels.get(lookup[x]['issuer_id'],lookup[x]['issuer_id'])+' · '+lookup[x]['label_'+lang])
    g=lookup[choice];st.subheader(g['label_'+lang]);st.caption(label(SCOPE_LABELS,g['scope'],lang))
    pairs=[p for p in result['reviewed_pairs'] if p['group_id']==choice]
    for p in pairs:
        st.write(p['summary_zh'] if lang=='zh' else p['reason'])
        with st.expander(t('查看前後原始證據','View earlier and later evidence')):
            l,r=st.columns(2)
            with l:
                st.write(t('原始資訊','Earlier detail'))
                show_source_group(st,origins,[a[k] for k in f[p['earlier_fact_id']].anchor_ids],lang)
            with r:
                st.write(t('後續資訊','Later evidence'))
                show_source_group(st,origins,[p['later_anchor']],lang)
                if lang=='en':st.caption(p['later_event_basis'])
                else:st.caption(p['reason'])
    with st.expander(t('群組中的候選資訊','Candidate details in this group')):
        for fid in g['detail_ids']:
            show_source_group(st,origins,[a[k] for k in f[fid].anchor_ids],lang)


def render(st,lang,db,root,cutoff,page,formal):
    t=lambda z,e:e if lang=='en' else z
    # The three primary pages use only the canonical registry. The historical
    # archive remains available to the separate research review workflow.
    if page in ('overview','results','library'):
        if page=='overview':page='results'  # compatibility with saved navigation
        from semantic_product_preview import render as render_product
        from semantic_document_ui import render_library
        headings={'results':('研究洞察','Research Insights'),'library':('文件庫','Document library')}
        from ui_components import page_heading
        descriptions={'results':('探索銀行 AI 進展、比較前後揭露及查閱原始證據。','Explore bank AI progress, compare disclosures, and inspect original evidence.'),'library':('查找已匯入文件、分析狀態及原始來源。','Find imported documents, analysis status and original sources.')}
        if page=='library':page_heading(st,t(*headings[page]),t(*descriptions[page]),'BANKAI')
        try:
            if page=='library':return render_library(st,lang,root)
            return render_product(st,lang,root,canonical=True)
        except (ValueError,OSError,KeyError,TypeError,sqlite3.Error):
            st.error(t('統一產品資料暫時無法驗證，未回退至歷史展示資料。','Canonical product data could not be verified; no historical fallback.'));return
    return render_historical(st,lang,db,root,cutoff,page,formal)


def render_historical(st,lang,db,root,cutoff,page,formal):
    """Retained historical presentation for offline review, not primary routing."""
    t=lambda z,e:e if lang=='en' else z
    archive_available=(Path(root)/ROOT_REL/'research_archive_manifest.json').is_file()
    choices=(['archive'] if archive_available else [])+['formal']+(['new'] if page=='results' else [])
    if archive_available and page=='results' and (Path(root)/ROOT_REL/'corpus_integration_result.json').is_file():choices.append('integration')
    if page in ('overview','results') and (Path(root)/'docs/corpus_review_evidence/semantic_pilot/APP_PRODUCT_SOURCE_REVIEW.json').is_file():choices.insert(0,'reviewed_timeline')
    if page in ('overview','results') and (Path(root)/'output/semantic_review/product.sqlite3').is_file():choices.append('canonical_timeline')
    if len(choices)==1:return formal(st,lang,db,root,cutoff)
    with st.sidebar.expander(t('資料檢視','Data view'),expanded=page=='results'):
        mode=st.radio(t('查看內容','View content'),choices,format_func=lambda x:{'canonical_timeline':t('統一產品資料（驗收）','Canonical product data (preview)'),'reviewed_timeline':t('已核對的計畫歷程','Reviewed program timelines'),'archive':t('承諾與成果追蹤','Commitment and outcome tracking'),'formal':t('正式研究工作區（進階）','Formal research workspace (advanced)'),'new':t('新文件分析結果','New document analysis results'),'integration':t('跨文件計畫整合（審閱）','Cross-document initiative review')}[x],key=('research_lane_product_' if 'canonical_timeline' in choices else 'research_lane_v5_' if 'reviewed_timeline' in choices else 'research_lane_')+page)
    if mode=='formal':return formal(st,lang,db,root,cutoff)
    from ui_pages import _r5_header
    headings={'overview':('研究總覽','Research overview'),'results':('研究結果','Research results'),'library':('文件庫','Document library')}
    _r5_header(st,lang,*headings[page],'查看公開揭露、研究證據與目前進度。','Explore public disclosures, research evidence and progress.')
    if mode=='canonical_timeline':
        from semantic_product_preview import render as render_preview, render_dashboard
        try:return (render_dashboard if page=='overview' else render_preview)(st,lang,root,canonical=True)
        except (ValueError,OSError,KeyError,TypeError,sqlite3.Error):
            st.error(t('統一產品資料暫時無法驗證，未回退至歷史展示資料。','Canonical product data could not be verified; no historical fallback.'));return
    if mode=='reviewed_timeline':
        from semantic_product_preview import render as render_preview, render_dashboard
        return (render_dashboard if page=='overview' else render_preview)(st,lang,root)
    if mode=='integration':return render_integration(st,lang,root,load(root)[0])
    if mode=='new':
        cw=CompactWorkspace(root);tasks=cw.list_tasks();st.caption(t('單一分析任務，未匯入正式版本。','Single analysis task; not imported to formal revisions.'))
        if not tasks:st.info(t('尚無新分析任務。','No new analysis tasks.'));return
        labels={r['file_sha256']:cw.ws.display_name(r) for r in cw.ws.originals()};h=localized_select(st,t('分析文件','Analyzed document'),tasks,format_func=lambda h:labels.get(h,t('待查核來源','Source pending review')),key='archive_new_task',lang=lang)
        status=cw.status(h)['dispatch'].get('status');
        if status!='FINISHED':st.info(t('任務尚未產生可查看的結果。','Task has no finalized candidate result.'));return
        summary,snap=cw.result(h)
        if summary['injected_attempts']:st.warning(t('注入測試資料，非研究結果。','Injected test data, not research.'))
        st.metric(t('已辨識計畫細節','Identified Initiative Details'),len(snap.facts));render_candidate_quotes(st,lang,snap,'archive_new_quotes_'+h,cw=cw,h=h,summary=summary)
        st.download_button(t('匯出候選 CSV','Export candidates CSV'),cw.csv(h),'candidate_facts.csv',key='archive_new_export');return
    s,r,out,gaps=load(root);st.caption(t('歷史研究資料 · 不含尚未整合的新分析','Historical research data · excludes new analyses not yet integrated'))
    ws=CompactWorkspace(root).ws; labels=ws.issuer_labels(); a={x.anchor_id:x for x in s.anchors}
    if page=='overview':
        try: summaries=load_case_summaries(root,r)
        except (ValueError,OSError,KeyError,TypeError,AttributeError):summaries={}
        scopes_available=bool(summaries) and all(x.get('display_scope') in SCOPE_LABELS for x in summaries.values())
        _,_,_,statuses,scopes=case_views(r,out,summaries)
        def counts(issuer=None):
            docs=len({x.file_sha256 for x in s.sources if not issuer or x.issuer_id==issuer})
            details=sum(not issuer or x.issuer_id==issuer for x in s.facts)
            ai,followup=initiative_counts(s,r,statuses,scopes,issuer) if scopes_available else ('—','—')
            followed_details=len(followed_detail_ids(s,r,statuses,scopes,issuer)) if scopes_available else '—'
            return docs,ai,followup,details,followed_details
        names=[t('已分析文件','Analyzed Documents'),t('已辨識 AI 計畫','Identified AI Initiatives'),t('具有後續證據的計畫','Initiatives with Follow-up Evidence'),t('已辨識計畫細節','Identified Initiative Details'),t('具有後續證據的計畫細節','Initiative Details with Follow-up Evidence')]
        help_texts=[t('已處理的歷史研究文件（含部分完成）。','Historical documents processed, including partial analyses.'),
            t('已整理案例中明確涉及 AI 的不同計畫。','Distinct explicitly AI-related initiatives among reviewed cases.'),
            t('上述 AI 計畫中有實際進展、部署、使用或成效證據的計畫。','AI initiatives above with evidence of implementation, use, progress or benefit.'),
            t('已擷取的 AI 與數位轉型資訊，尚未全部配對至計畫。','Extracted AI and digital transformation information, not all linked to initiatives yet.'),
            t('已辨識細節中，找到實際後續進展的原始承諾紀錄（含數位轉型）；每筆只計一次。','Original commitment details with reviewed actual follow-up, including digital transformation; each detail counted once.')]
        render_dashboard_metrics(st,names,counts(),help_texts)
        if (Path(root)/ROOT_REL/'corpus_integration_result.json').is_file():
            st.caption(t('首頁計畫與後續證據仍為既有22案例口徑；擴充結果請查看研究結果 → 跨文件計畫整合。','Dashboard initiative and follow-up counts retain the existing 22-case scope; see Research Results → Cross-document initiative review for expanded results.'))
        if not scopes_available:st.warning(t('計畫分類暫無法確認。','Initiative classification unavailable.'))
        from ui_pages import action
        left,right=st.columns(2)
        with left:action(st,t('分析新文件','Analyze new documents'),'analyze','archive_start',primary=True)
        with right:action(st,t('查看研究結果','Explore research results'),'results','archive_results')
        st.subheader(t('各銀行資料涵蓋','Research coverage by bank'))
        st.dataframe([{t('銀行','Bank'):labels.get(i,i),**dict(zip(names,counts(i)))} for i in sorted({x.issuer_id for x in s.sources})],hide_index=True);return
    if page=='library':
        st.metric(t('研究文件','Research documents'),len(s.sources))
        catalog={row['file_sha256']:row for row in ws.originals()}
        unknown=t('未記錄','Not recorded')
        rows=[]
        for src in s.sources:
            record=catalog.get(src.file_sha256)
            name=ws.display_name(record) if record else t('文件名稱待確認','Document name unavailable')
            if src.source_type=='ANNUAL_REPORT' and src.fiscal_year:
                shown_date=t(f'{src.fiscal_year} 年度',f'FY {src.fiscal_year}')
            elif src.publication:
                first,last=src.publication.earliest,src.publication.latest
                shown_date=str(first) if first==last else f'{first} – {last}'
            else:shown_date=unknown
            rows.append({t('銀行','Bank'):labels.get(src.issuer_id,src.issuer_id),t('文件','Document'):name,t('類型','Type'):label(SOURCE_LABELS,src.source_type,lang),t('文件日期／年度','Document date / year'):shown_date,t('來源網址','Source URL'):src.source_url or t('本機文件 · 未記錄網址','Local file · URL not recorded')})
        st.dataframe(rows,hide_index=True,width='stretch')
        if st.checkbox(t('顯示補充文件管理清單','Show supplemental document inventory'),key='archive_library_inventory'):
            st.subheader(t('補充申報清單（尚未正式納入研究）','Supplemental filing inventory (not formally included)'))
            try: acquired=acquired_filing_keys(root,gaps)
            except (ValueError,OSError,KeyError,TypeError):
                acquired=None;st.warning(t('取得紀錄無法驗證。','Acquisition record could not be verified.'))
            if acquired is not None:
                st.caption(t(f'{len(gaps["records"])} 份待補查申報文件，{len(acquired)} 份有取得紀錄。',f'{len(gaps["records"])} filings to check; {len(acquired)} with acquisition records.'))
            def status(x):
                if acquired is None:return t('取得狀態待核對','Acquisition unverified')
                if (x['issuer_id'],x['accession']) in acquired:return t('取得紀錄已驗證','Acquisition recorded')
                return t('僅有清單紀錄','Inventory only')
            st.dataframe([{t('銀行','Bank'):labels.get(x['issuer_id'],x['issuer_id']),t('日期','Filing date'):x['filing_date'],t('類型','Form'):x['form'],t('取得狀態','Acquisition status'):status(x),t('來源','Source'):x['url']} for x in gaps['records']],hide_index=True)
        return
    origins=source_index(s,ws)
    issuers=sorted({f.issuer_id for f in s.facts});bank=localized_select(st,t('銀行','Bank'),['',*issuers],format_func=lambda x:labels.get(x,x) if x else t('全部銀行','All banks'),key='archive_issuer',lang=lang)
    st.subheader(t('承諾與後續證據','Commitments and follow-up evidence'))
    try: summaries=load_case_summaries(root,r)
    except (ValueError,OSError,KeyError,TypeError,AttributeError):
        summaries={};st.warning(t('摘要未能驗證，改顯示原文。','Summary unavailable; showing original text.'))
    by_id={x['origin_fact_id']:x for x in r['rows']}
    reviewed,supplemental,external,statuses,scopes=case_views(r,out,summaries)
    bank_cases=[x for x in r['rows'] if not bank or x['issuer_id']==bank]
    left,right=st.columns(2)
    with left:scope=localized_select(st,t('計畫類型','Initiative type'),['',*SCOPE_LABELS],format_func=lambda x:label(SCOPE_LABELS,x,lang) if x else t('全部類型','All types'),key='archive_scope',lang=lang)
    with right:has_followup=st.checkbox(t('只看具有後續證據的計畫','Only initiatives with follow-up evidence'),key='archive_has_followup')
    later=FOLLOWUP_STATUSES
    cases=[x for x in bank_cases if (not scope or scopes[x['origin_fact_id']]==scope) and (not has_followup or statuses[x['origin_fact_id']] in later)]
    cases.sort(key=lambda x:(list(EVIDENCE_LABELS).index(statuses[x['origin_fact_id']]),x['scope']))
    st.write(t(f'符合篩選：{len(cases)} 個案例',f'{len(cases)} matching cases'))
    if has_followup:st.caption(t('僅顯示有實際進展、部署、使用或成效證據的案例。','Shows cases with evidence of actual progress, deployment, use or reported benefit.'))
    def case_title(row):
        return summaries.get(row['origin_fact_id'],{}).get('title_'+lang,row['scope'])
    def option_title(i):
        row=by_id[i];return labels.get(row['issuer_id'],row['issuer_id'])+' · '+case_title(row)
    selected_case=None
    if cases:
        ids=[x['origin_fact_id'] for x in cases]
        chosen=localized_select(st,t('選擇案例','Select case'),ids,format_func=option_title,key='archive_case_v2_'+bank+'_'+scope+'_'+str(has_followup),lang=lang)
        if chosen not in ids:chosen=ids[0]
        c=by_id[chosen];selected_case=c; status=statuses[chosen];summary=summaries.get(chosen)
        st.subheader(case_title(c));st.write(labels.get(c['issuer_id'],c['issuer_id'])+' · '+label(SCOPE_LABELS,scopes[chosen],lang)+' · '+label(EVIDENCE_LABELS,status,lang))
        items=[(link['assessment'],b) for link in c['followups'] for b in link['anchors']]+[(b['assessment'],b) for b in reviewed[chosen]+supplemental[chosen]]
        earlier=[b for assessment,b in items if assessment=='BASELINE_OR_EARLIER']
        items=[(assessment,b) for assessment,b in items if assessment!='BASELINE_OR_EARLIER']
        left,right=st.columns(2)
        with left:
            from ui_components import section_heading
            section_heading(st,t('原始承諾','Original commitment'),tone='blue')
            if summary:st.write(summary[t('baseline_zh','baseline_en')])
            else:st.write(c['baseline_anchors'][0]['quote'])
            baseline=distinct_display_anchors(c['baseline_anchors'])
            show_readable_evidence(st,origins,baseline,[],lang,t('查看承諾原文','View commitment evidence'))
            if earlier:
                with st.expander(t('較早背景（非後續成果）','Earlier context (not later outcomes)')):
                    show_source_group(st,origins,earlier,lang)
        with right:
            from ui_components import section_heading
            section_heading(st,t('後續進展與成果','Later progress and outcomes'),tone='teal')
            if status in ('NONE','EARLIER'):
                st.info(t('尚無已審查後續證據；不能判定成效。','No reviewed follow-up evidence; outcome unknown.'))
                if summary and summary.get('targeted_review_note_'+lang):st.write(summary['targeted_review_note_'+lang])
                elif not c['mature_12_month_proxy']:st.write(t('依本次研究快照日期估計，尚未滿 12 個月觀察期。','The estimated 12-month observation window had not elapsed at the study snapshot.'))
                else:st.write(t('後續資料仍待補查。','Follow-up evidence still needs review.'))
            else:
                if summary:st.write(summary[t('followup_zh','followup_en')])
                else:st.write(label(EVIDENCE_LABELS,status,lang))
                anchors=[b for _,b in items]
                show_readable_evidence(st,origins,anchors,external[chosen],lang,t('查看相關原文','View related evidence'))
        if st.checkbox(t('顯示研究審查細節','Show research review details'),key='archive_case_details_'+chosen):
            st.caption(t('揭露日期代理值（非已確認首度揭露）：','Disclosure date proxy (not verified first disclosure): ')+str(c['source_date_proxy']))
            st.caption(t('缺值表示尚無法判定，不代表未揭露或無效益。','Missing codes are unassessable, not evidence of nondisclosure or no benefit.'))
            st.dataframe([{t('特徵','Feature'):label(FEATURE_LABELS,k,lang),t('編碼','Code'):v['value'],t('原始判斷理由','Original rationale'):v['rationale']} for k,v in c['coding'].items()],hide_index=True)
            for b in c['baseline_anchors']:show_evidence(st,origins,b,lang,technical=True)
            for link in c['followups']:
                st.write(link['reason'])
                for b in link['anchors']:show_evidence(st,origins,b,lang,technical=True)
            for b in reviewed[chosen]:st.write(b['reason']);show_evidence(st,origins,b,lang,technical=True)
            if summary and summary.get('display_scope_reason'):st.write(summary['display_scope_reason'])
            for b in supplemental[chosen]:st.write(label(ASSESSMENT_LABELS,b['assessment'],lang));show_evidence(st,origins,b,lang,technical=True)
            for e in external[chosen]:
                st.write(e['reason_'+lang]);st.caption(e['locator']);show_external_lead(st,e,lang)
    else:st.info(t('沒有符合目前條件的案例。','No cases match these filters.'))
    with st.expander(t('正式研究資格（進階）','Formal research eligibility (advanced)')):
        eligible=sum(row['formal_eligible'] is True for row in bank_cases)
        st.write(t(f'正式研究樣本：{eligible}。',f'Eligible research samples: {eligible}.'))
        st.caption(t('正式樣本須完成來源、獨立承諾、編碼、觀察期間及後續證據查核與獨立審查，才可進入正式統計。','Formal samples require source, distinct commitment, coding, observation-window and follow-up checks plus independent review before formal statistics.'))
    # Preserve the bank-wide exploratory CSV; do not silently export a different sample.
    if bank_cases:st.download_button(t('匯出所選銀行全部探索性案例 CSV','Export all exploratory cases for selected bank(s) CSV'),csv_cases(r,bank or None),'exploratory_cases.csv',key='archive_cases_export')
    st.divider()
    if not st.checkbox(t('顯示原始候選證據（進階）','Show raw candidate evidence (advanced)'),key='archive_show_raw'):return
    # In all-bank case view, raw evidence follows the selected case's issuer.
    # If no case is selected, require an explicit bank rather than showing unrelated facts.
    effective_bank=bank or (selected_case['issuer_id'] if selected_case else '')
    if not effective_bank:
        st.info(t('請先選擇銀行或案例。','Select a bank or case first.'));return
    st.subheader(t('搜尋候選證據','Search candidate evidence')+' · '+labels.get(effective_bank,effective_bank))
    st.caption(t('僅搜尋此銀行；下列為原始候選，包含背景資料，不代表獨立計畫或成果。','Search this bank only. Raw candidates include contextual material; they are not independent initiatives or outcomes.'))
    left,right=st.columns([2,1])
    with left:q=st.text_input(t('搜尋原文','Search original text'),key='archive_query').casefold().strip()
    kinds=sorted({fact_display_kind(f) for f in s.facts if f.issuer_id==effective_bank})
    with right:kind=localized_select(st,t('事實種類','Fact type'),['',*kinds],format_func=lambda x:label(FACT_LABELS,x,lang) if x else t('全部','All'),key='archive_kind_'+effective_bank,lang=lang)
    facts=[f for f in s.facts if f.issuer_id==effective_bank and (not kind or fact_display_kind(f)==kind) and (not q or any(q in a[i].quote.casefold() for i in f.anchor_ids))];st.metric(t('符合條件的候選事實','Matching candidate facts'),len(facts))
    if facts:
        pages=(len(facts)+19)//20;pg=st.number_input(t('頁次','Page'),min_value=1,max_value=pages,value=1,key='archive_fact_page_'+effective_bank+'_'+kind+'_'+str(pages))
        for f in facts[(int(pg)-1)*20:int(pg)*20]:
            preview=' '.join(a[f.anchor_ids[0]].quote.split());title=fact_display_label(f,lang)+' · '+preview[:100]+('…' if len(preview)>100 else '')
            with st.expander(title):
                for b in distinct_display_anchors([a[i].model_dump() for i in f.anchor_ids]):show_evidence(st,origins,b,lang)
    else:st.info(t('沒有符合條件的候選證據。','No candidate evidence matches these filters.'))
