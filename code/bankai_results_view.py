"""Read-only master/detail explorer for the canonical BankAI product registry."""
from html import escape
import re
from urllib.parse import urlsplit

RELATIONS = {'DETAIL_FOLLOWUP', 'PROGRAM_PROGRESS'}
KINDS = {'COMMITMENT':('承諾','Commitment'),'CAPABILITY':('功能','Capability'),
         'DEPLOYMENT':('部署','Deployment'),'ADOPTION':('採用','Adoption'),
         'OPERATIONAL_VALUE':('營運成果','Operational value'),'FINANCIAL_VALUE':('財務成果','Financial value'),
         'ADVERSE_EVENT':('不利事件','Adverse event'),'CONTEXT':('背景','Context')}
CSS = '''<style>
/* Editorial redesign informed by Unslop, Damir Sokolovsky, CC BY 4.0, https://github.com/heydamir/unslop */
.bke-spread,.bke-ledger,.bke-atlas,.bke-context,.bkx-source-grid,.bkx-event{font-family:var(--bk-font,"Segoe UI",system-ui,sans-serif);color:#19232d;min-width:0;overflow-wrap:anywhere;box-sizing:border-box}
.bke-spread{background:#fff;border-top:3px solid #253a4c;border-bottom:1px solid #cdd4da;padding:24px 24px 20px;margin:8px 0 12px;container-type:inline-size}
.bke-overline{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;color:#53616e;font-size:13px;line-height:20px}
.bke-heading{font-size:30px;line-height:1.2;font-weight:500;margin:12px 0 4px;letter-spacing:-.02em}
.bke-context{font-size:14px;line-height:1.5;color:#53616e;margin:0 0 8px}
.bke-track{display:grid;grid-template-columns:minmax(0,1fr) 64px minmax(0,2fr);align-items:center;margin:24px 0 16px;gap:0}
.bke-track span{font-size:13px;color:#53616e;line-height:20px;display:block}.bke-track time{font-size:24px;font-weight:500;display:block;font-variant-numeric:tabular-nums;color:#26394c;line-height:1.25}
.bke-track .bke-later-date{color:#12566d}.bke-track-line{height:1px;background:#aab5bc;position:relative;margin:12px 16px 0 0}.bke-track-line:after{content:"";position:absolute;right:0;top:-3px;width:6px;height:6px;border-right:1px solid #647481;border-top:1px solid #647481;transform:rotate(45deg)}
.bke-story{display:grid;grid-template-columns:minmax(0,1fr) 64px minmax(0,2fr);gap:0;align-items:start}.bke-story>section{min-width:0}.bke-story .bke-earlier{padding:16px 16px 8px 0}.bke-story .bke-later{padding:16px 0 8px 0;border-top:1px solid #b4c4cc}.bke-story .bke-earlier{border-top:1px solid #d6dce0}.bke-story p{margin:12px 0 16px;font-size:16px;line-height:1.65;color:#263441}.bke-story .bke-later p{font-size:clamp(19px,2.4cqi,30px);line-height:1.4;max-width:36em;color:#162d3a;font-weight:400}.bke-story .bke-quantity{display:inline;font-weight:500;color:#12566d;font-variant-numeric:tabular-nums;font-size:1.3em;letter-spacing:-.015em}.bke-kind{font-size:13px;color:#53616e;line-height:20px}.bke-source-label{font-size:12px;line-height:1.6;color:#53616e;overflow-wrap:anywhere}.bke-foot{margin-top:20px;padding-top:12px;border-top:1px solid #d6dce0;color:#53616e;font-size:12px;line-height:1.5}
.bke-ledger{margin:12px 0 16px}.bke-ledger table{border-collapse:collapse;width:100%;font-size:14px;line-height:1.5;table-layout:fixed}.bke-ledger caption{text-align:left;font-weight:500;font-size:18px;color:#19232d;margin:0 0 12px}.bke-ledger th{font-weight:500;text-align:left;color:#53616e;font-size:12px;border-bottom:1px solid #aebbc4;padding:8px 8px}.bke-ledger td{padding:12px 8px;border-bottom:1px solid #e2e6e8;vertical-align:top;overflow-wrap:anywhere}.bke-ledger tr.selected{background:#edf3f5}.bke-ledger td:first-child{font-variant-numeric:tabular-nums;color:#12566d}.bke-ledger .bke-cell-date{font-variant-numeric:tabular-nums;color:#53616e}.bke-ledger .bke-cell-type{font-size:12px;color:#53616e}.bke-ledger .bke-cell-statement{font-size:14px;line-height:1.5}
.bke-atlas{background:#fff;border-top:2px solid #253a4c;border-bottom:1px solid #d6dce0;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2.3fr);gap:32px;padding:24px 24px;margin:12px 0 20px;container-type:inline-size}.bke-atlas-value{font-size:clamp(48px,7cqi,84px);font-weight:500;line-height:1;color:#12566d;font-variant-numeric:tabular-nums;letter-spacing:-.03em;margin:12px 0}.bke-atlas-title{font-size:18px;line-height:1.4;font-weight:500;color:#19232d}.bke-atlas-sub{font-size:13px;line-height:1.5;color:#53616e;margin-top:8px}.bke-bars{display:grid;gap:12px}.bke-bar-row{display:grid;grid-template-columns:minmax(0,130px) minmax(0,1fr) 32px;gap:12px;align-items:center;font-size:13px}.bke-bar-total{font-variant-numeric:tabular-nums;text-align:right}.bke-bar-track{display:flex;height:10px;background:#edf0f2;overflow:hidden}.bke-bar-direct{background:#12566d;height:100%}.bke-bar-progress{background:#94aab4;height:100%}.bke-legend{display:flex;gap:16px;flex-wrap:wrap;margin-top:12px;font-size:12px;color:#53616e}.bke-legend i{display:inline-block;width:10px;height:10px;margin-right:6px}.bke-legend .direct{background:#12566d}.bke-legend .progress{background:#94aab4}
.bkx-source-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:24px;align-items:start}.bkx-source-grid section{min-width:0}.bkx-source{padding:12px 0 12px 12px;border-left:2px solid #9eafb8;margin:8px 0}.bkx-source blockquote{margin:8px 0 0;white-space:pre-wrap;font-size:14px;line-height:1.7;border:0;padding:0;color:#263441}.bkx-source-grid h4{font-size:15px;font-weight:500}.bkx-bank,.bkx-meta,.bkx-pair-label{font-size:13px;line-height:1.5;color:#53616e}.bkx-source-grid a,.bkx-source a{color:#12566d;font-size:13px}.bkx-reason{padding:12px 0;line-height:1.6;font-size:14px;color:#263441}.bkx-event{border-top:2px solid #253a4c;background:#fff;padding:20px 24px}.bkx-event p{font-size:18px;line-height:1.6}.bkx-date{font-size:24px;font-variant-numeric:tabular-nums}.bkx-kind-hero{font-size:16px;font-weight:500;margin:8px 0}.bkx-figure{font-weight:600;color:#12566d}.bkx-kpis{display:flex;gap:24px;flex-wrap:wrap}.bkx-kpi strong{display:block;font-size:32px;font-weight:500}.bkx-kpi span{font-size:13px}
@container(max-width:620px){.bke-track,.bke-story{grid-template-columns:1fr 32px 1.3fr}.bke-story .bke-later p{font-size:20px}.bke-track time{font-size:18px}.bke-atlas{gap:16px}}
@container(max-width:420px){.bke-track{grid-template-columns:1fr 24px 1fr}.bke-story{display:block}.bke-story .bke-spacer{display:none}.bke-story .bke-earlier{padding:12px 0}.bke-story .bke-later{padding:16px 0}.bke-story .bke-later p{font-size:22px}}
@media(max-width:760px){.bke-atlas{grid-template-columns:1fr;gap:20px;padding:16px}.bke-spread{padding:16px}.bkx-source-grid{grid-template-columns:1fr}.bke-ledger th,.bke-ledger td{padding:8px 4px;font-size:12px}.bke-bar-row{grid-template-columns:minmax(0,110px) minmax(0,1fr) 24px;gap:8px}.bke-heading{font-size:24px}}
/* Unslop full-screen audit: quiet page chrome and one editorial evidence moment. */
.bke-spread{margin:0 0 8px;padding:20px 24px 16px;border-top:2px solid #253a4c}
.bke-heading{margin:8px 0 0;font-size:28px}.bke-track{margin:20px 0 12px;grid-template-columns:minmax(0,1fr) 40px minmax(0,1.55fr)}
.bke-story{grid-template-columns:minmax(0,1fr) 40px minmax(0,1.55fr)}.bke-story .bke-later p{font-size:clamp(19px,3.2cqi,30px)}.bke-story .bke-quantity{font-size:1.45em;line-height:1.2}.bke-foot{margin-top:12px}.bke-source-label{font-size:12px}
@container(max-width:420px){.bke-track{grid-template-columns:minmax(0,1fr) 24px minmax(0,1fr)}.bke-story{display:block}.bke-story .bke-later p{font-size:22px}}
@media(max-width:760px){.bke-spread{padding:16px}.bke-heading{font-size:24px}}
</style>''' 

def relations(p):
    return [l for l in p['links'] if l['relation'] in RELATIONS]

def program_key(p):
    return (p['bank'],p['program'])

def filter_programs(programs,bank,query,mode):
    q=query.casefold().strip()
    rows=[]
    for p in programs:
        if bank!='ALL' and p['bank']!=bank:continue
        linked=bool(relations(p))
        if mode=='tracked' and not linked:continue
        if mode=='untracked' and linked:continue
        hay=' '.join([p['program'],p['bank'],p['bank'].replace('_',' '),*(str(d.get(k,'')) for d in p['details'] for k in ('statement','statement_zh'))]).casefold()
        if q and q not in hay:continue
        rows.append(p)
    return sorted(rows,key=lambda p:(not bool(relations(p)),-len(relations(p)),p['bank'],p['program'].casefold()))

def _e(x): return escape(str(x))
def _t(lang,zh,en):return zh if lang=='zh' else en

def _date(d,lang):
    dates=sorted({str((e.get('publication') or {}).get('earliest') or e.get('fiscal_year') or '') for e in d['evidence']}-{''})
    return ' · '.join(dates) if dates else _t(lang,'日期未確認','Date unconfirmed')

def _statement(d,lang):return (d.get('statement_zh') or d['statement']) if lang=='zh' else d['statement']

def _kind(d,lang):return _t(lang,*KINDS.get(d['kind'],(d['kind'],d['kind'])))

# Display-only emphasis: quantities remain in their original sentences and units.
# Never calculate a change, turn a date into a metric, or infer a missing value.
_QUANTITY = re.compile(r"(?<![\w.,])(?:(?:more than|over|nearly|approximately|about|around|up to|at least|less than|almost)\s+)?(?:[+−-]?\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|(?:billion|million|thousand)\b|[MBK]\b|(?:hours?|employees|people|users|interactions)\b)|(?:one|two|three|four|five|six|seven|eight|nine|ten|a)\s+(?:billion|million|thousand)\b)", re.I)
_QUANTITY_ZH = re.compile(r"(?:超過|逾|近|約|大約|至少|不到|最多|將近)?[+−-]?(?:\d+(?:,\d{3})*(?:\.\d+)?|[一二三四五六七八九十百千]+)(?:\s*[%％]|[億萬]|\s*(?:小時|名員工|人次))")
def _emphasized_statement(d,lang):
    value=str(_statement(d,lang)); pattern=_QUANTITY_ZH if lang=='zh' and re.search(r'[\u3400-\u9fff]',value) else _QUANTITY
    pieces=[]; start=0
    for m in pattern.finditer(value):
        pieces.extend((_e(value[start:m.start()]),'<span class="bkx-figure">'+_e(m.group())+'</span>'));start=m.end()
    pieces.append(_e(value[start:]));return ''.join(pieces)

def _timeline_html(earlier,later,lang):
    def node(d,is_later):
        label=_t(lang,'後續揭露／報告','Later disclosure / report') if is_later else _t(lang,'較早揭露／報告','Earlier disclosure / report')
        return f'<div class="bkx-time-node{" later" if is_later else ""}"><small>{_e(label)}</small><strong>{_e(_date(d,lang))}</strong><span class="bkx-dot" aria-hidden="true"></span></div>'
    return '<div class="bkx-timeline">'+node(earlier,False)+'<div class="bkx-time-track" aria-hidden="true">→</div>'+node(later,True)+'</div>'

def showcase_metrics_html(values):
    return '<div class="bkx-kpis">'+''.join(f'<div class="bkx-kpi"><strong>{_e(value)}</strong><span>{_e(label)}</span></div>' for label,value in values)+'</div>'

def _event_html(d,lang,label='',later=False,show_date=True):
    mod=_t(lang,'規劃／預期','Planned / prospective') if d['modality']=='PROSPECTIVE' else _t(lang,'已披露','Reported') if d['modality']=='OBSERVED' else str(d['modality'])
    date=f'<div class="bkx-date">{_e(_date(d,lang))}</div><div class="bkx-meta">{_e(_t(lang,"揭露日期／年度","Disclosure / report year"))}</div>' if show_date else ''
    return f'<div class="bkx-event{" later" if later else ""}"><div class="bkx-pair-label">{_e(label or _kind(d,lang))}</div>{date}<div class="bkx-kind-hero">{_e(_kind(d,lang))}</div><div class="bkx-meta">{_e(mod)}</div><p>{_emphasized_statement(d,lang)}</p></div>'

def _event(st,d,lang,label='',later=False):
    st.html(_event_html(d,lang,label,later))

def _sources_html(d,lang):
    parts=[]
    for ev in d['evidence']:
        when=(ev.get('publication') or {}).get('earliest') or ev.get('fiscal_year') or _t(lang,'日期未確認','Date unconfirmed')
        parts.append(f'<div class="bkx-source"><div class="bkx-bank">{_e(ev["source"])}</div><div class="bkx-meta">{_e(when)} · {_e(ev["locator"])}</div><blockquote>{_e(ev["quote"])}</blockquote></div>')
        url=ev.get('source_url')
        if isinstance(url,str) and urlsplit(url).scheme in ('http','https') and urlsplit(url).netloc:
            parts.append(f'<a href="{escape(url,quote=True)}" target="_blank" rel="noopener noreferrer">{_e(_t(lang,"開啟官方來源","Open official source"))}</a>')
    return ''.join(parts)

def _sources(st,d,lang):
    st.html(_sources_html(d,lang))

def _relation_label(link,lang):
    return _t(lang,'直接後續關係','Direct follow-up') if link['relation']=='DETAIL_FOLLOWUP' else _t(lang,'計畫層級進展','Program-level progress')

def _editorial_statement(d,lang):
    # Only emphasize a single unambiguous quantity in its original sentence; no derived KPI.
    s=str(_statement(d,lang)); pat=_QUANTITY_ZH if lang=='zh' and re.search(r'[\u3400-\u9fff]',s) else _QUANTITY
    ms=list(pat.finditer(s))
    if len(ms)!=1:return _e(s)
    m=ms[0];return _e(s[:m.start()])+'<span class="bke-quantity">'+_e(m.group())+'</span>'+_e(s[m.end():])

def _modality(d,lang):
    return _t(lang,'規劃／預期','Planned / prospective') if d['modality']=='PROSPECTIVE' else _t(lang,'已披露','Reported') if d['modality']=='OBSERVED' else str(d['modality'])

def _source_line(d):
    return ' · '.join(dict.fromkeys(str(e['source']) for e in d['evidence']))

def evidence_spread_html(earlier,later,link,lang,program='',bank=''):
    t=lambda z,e:_t(lang,z,e)
    def date(d,label,late=False):
        return '<div><span>'+_e(label)+'</span><time class="'+('bke-later-date' if late else '')+'">'+_e(_date(d,lang))+'</time></div>'
    def event(d,late=False):
        text=_editorial_statement(d,lang) if late else _e(_statement(d,lang))
        return '<section class="'+('bke-later' if late else 'bke-earlier')+'"><div class="bke-kind">'+_e(_kind(d,lang)+' · '+_modality(d,lang))+'</div><p>'+text+'</p><div class="bke-source-label">'+_e(_source_line(d))+'</div></section>'
    return ('<article class="bke-spread"><div class="bke-overline"><span>'+_e(bank or t('證據比較','Evidence comparison'))+'</span><span>'+_e(_relation_label(link,lang))+'</span></div>'
        +('<h2 class="bke-heading">'+_e(program)+'</h2>' if program else '')
        +'<div class="bke-track">'+date(earlier,t('原始揭露／報告年度','Earlier disclosure / report year'))+'<div class="bke-track-line" aria-hidden="true"></div>'+date(later,t('後續揭露／報告年度','Follow-up disclosure / report year'),True)+'</div>'
        +'<div class="bke-story">'+event(earlier)+'<div class="bke-spacer"></div>'+event(later,True)+'</div><div class="bke-foot">'+_e(t('依核准關係方向呈現；報告年度與發布日期可能不同，關係不代表因果。','Approved relationship direction; report years and publication dates may differ. No causal claim.'))+'</div></article>')

def evidence_register_html(p,lang,selected=0):
    t=lambda z,e:_t(lang,z,e);by={d['id']:d for d in p['details']};ls=relations(p)
    rows=[]
    for i,l in enumerate(ls):
        a,b=by[l['earlier_id']],by[l['later_id']]
        rows.append('<tr'+(' class="selected" aria-current="true"' if i==selected else '')+'><td>'+str(i+1).zfill(2)+'</td><td class="bke-cell-date">'+_e(_date(a,lang))+'</td><td class="bke-cell-date">'+_e(_date(b,lang))+'</td><td class="bke-cell-type">'+_e(_relation_label(l,lang))+'</td><td class="bke-cell-statement">'+_e(_statement(b,lang))+'</td></tr>')
    return '<div class="bke-ledger"><table><caption>'+_e(t('已核准關係清單','Approved evidence register'))+'</caption><colgroup><col style="width:6%"><col style="width:15%"><col style="width:15%"><col style="width:19%"><col></colgroup><thead><tr>'+''.join('<th scope="col">'+_e(x)+'</th>' for x in ['#',t('原始揭露','Earlier'),t('後續揭露','Follow-up'),t('關係','Relationship'),t('後續資訊','Later evidence')])+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table></div>'

def evidence_atlas_html(cases,labels,lang):
    t=lambda z,e:_t(lang,z,e);counts={}
    for case in cases:
        bank=case['program']['bank']; d,p=counts.get(bank,(0,0))
        d+=sum(l['relation']=='DETAIL_FOLLOWUP' for l in case['links']);p+=sum(l['relation']=='PROGRAM_PROGRESS' for l in case['links']);counts[bank]=(d,p)
    peak=max((d+p for d,p in counts.values()),default=1);rows=[]
    for bank,(d,p) in sorted(counts.items(),key=lambda x:(-sum(x[1]),x[0])):
        desc=f'{labels.get(bank,bank)}: {d} {t("直接後續","direct follow-up")}, {p} {t("計畫進展","program progress")}'
        rows.append(f'<div class="bke-bar-row"><span>{_e(labels.get(bank,bank))}</span><div class="bke-bar-track" role="img" aria-label="{_e(desc)}"><span class="bke-bar-direct" style="width:{100*d/peak:.6f}%"></span><span class="bke-bar-progress" style="width:{100*p/peak:.6f}%"></span></div><span class="bke-bar-total">{d+p}</span></div>')
    return '<section class="bke-atlas"><div><div class="bke-atlas-title">'+_e(t('具有核准後續證據的計畫','Initiatives with approved follow-up'))+'</div><div class="bke-atlas-value">'+str(len(cases))+'</div><div class="bke-atlas-sub">'+_e(t('僅統計已核准關係，不代表整體追蹤率。','Approved relationships only; not a coverage rate.'))+'</div></div><div><div class="bke-atlas-title" style="margin-bottom:16px">'+_e(t('各銀行已核准關係','Approved relationships by bank'))+'</div><div class="bke-bars">'+''.join(rows)+'</div><div class="bke-legend"><span><i class="direct"></i>'+_e(t('直接後續','Direct follow-up'))+'</span><span><i class="progress"></i>'+_e(t('計畫進展','Program progress'))+'</span></div></div></section>'

def render_evidence_pair(st,lang,earlier,later,link,*,program='',bank=''):
    t=lambda z,e:_t(lang,z,e)
    st.html(evidence_spread_html(earlier,later,link,lang,program,bank))
    with st.expander(t('配對依據與原始證據','Why linked & original evidence')):
        if link.get('reason'):st.html(f'<div class="bkx-reason"><b>{_e(t("配對依據","Why linked"))}</b><br>{_e(link["reason"])}</div>')
        st.html('<div class="bkx-source-grid"><section><h4>'+_e(t('原始揭露來源','Earlier sources'))+'</h4>'+_sources_html(earlier,lang)+'</section><section><h4>'+_e(t('後續揭露來源','Later sources'))+'</h4>'+_sources_html(later,lang)+'</section></div>')

def render_explorer(st,lang,v,labels,bank_filter,scope_caption):
    import hashlib
    t=lambda z,e:_t(lang,z,e)
    st.html(CSS)
    # This workspace is explicitly scoped to approved follow-up evidence.
    # Filtering changes presentation only; the canonical registry is untouched.
    a,b=st.columns([1,3],gap='medium')
    with a:bank=bank_filter(st,lang,v)
    rows=filter_programs(v['programs'],bank,'','tracked')
    if not rows:
        st.info(t('此銀行目前沒有已核准的後續證據。','No approved follow-up evidence for this bank.'));return
    keys=[program_key(p) for p in rows];lookup=dict(zip(keys,rows))
    if st.session_state.get('bke_program') not in keys:st.session_state['bke_program']=keys[0]
    def label(k):
        p=lookup[k]
        return (labels.get(p['bank'],p['bank'])+' / ' if bank=='ALL' else '')+p['program']
    with b:key=st.selectbox(t('已追蹤計畫','Tracked initiative'),keys,format_func=label,key='bke_program')
    p=lookup[key];links=relations(p);by={d['id']:d for d in p['details']};pid=hashlib.sha256(repr(key).encode()).hexdigest()[:16]
    # Use a native radio list rather than another long dropdown or duplicate table.
    # Every pair remains selectable, with full text and sources in the main report.
    pairkey='bke_pair_'+pid
    if st.session_state.get(pairkey,0) not in range(len(links)):st.session_state[pairkey]=0
    def pairlabel(i):
        l=links[i]; d=by[l['later_id']]
        return f'{i+1:02d} · '+_date(d,lang)+' · '+_kind(d,lang)+' — '+_statement(d,lang)
    nav,report=st.columns([1,2.5],gap='medium')
    with nav:
        with st.container(key='bk_evidence_nav'):
            st.markdown('**'+t('追蹤歷程','Evidence register')+'**')
            st.caption(str(len(links))+' '+t('組已核准關係','approved relationships'))
            i=st.radio(t('選擇證據關係','Select evidence relationship'),list(range(len(links))),format_func=pairlabel,key=pairkey,label_visibility='collapsed')
    with report:
        l=links[i];render_evidence_pair(st,lang,by[l['earlier_id']],by[l['later_id']],l,program=p['program'],bank=labels.get(p['bank'],p['bank']))
    # Retain the useful aggregate from the old overview, below the primary report.
    # Use the same bank filter and the same canonical approved relationships.
    from semantic_product_preview import followup_showcase, counts
    f=followup_showcase(v,bank); n=counts(v,bank)
    st.subheader(t('追蹤成果分布','Verified evidence by bank'))
    st.html(evidence_atlas_html(f['cases'],labels,lang))
    with st.expander(t('資料範圍與說明','Data scope & notes')):
        st.caption(t('本頁只呈現已核准關係及其原始揭露；未配對資料仍保留於完整清冊。','This page shows approved relationships and their original disclosures; unmatched information remains in the full inventory.'))
        scope_caption(st,lang,v,bank)
        st.caption(t(f"完整清冊：{n['programs']} 個 AI 計畫、{n['details']} 項已核對資訊；{n['followed_programs']} 個計畫及 {n['followed_details']} 項較早細節有後續證據。",f"Full inventory: {n['programs']} AI initiatives, {n['details']} reviewed details; {n['followed_programs']} initiatives and {n['followed_details']} earlier details have follow-up evidence."))
        if v['unreviewed_new_documents']:st.caption(t('待審候選未計入以上結果。','Unreviewed candidates are not included.'))
