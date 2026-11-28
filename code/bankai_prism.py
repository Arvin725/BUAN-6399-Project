"""Prism presentation layer. Canonical registry only; no database or model writes.
Visual design informed by Unslop, Damir Sokolovsky, CC BY 4.0,
https://github.com/heydamir/unslop. Native analysis and library remain authoritative.
"""
from pathlib import Path
from datetime import datetime
from collections import Counter

TRACKED={'DETAIL_FOLLOWUP','PROGRAM_PROGRESS'}
ALLOWED=TRACKED|{'PROGRAM_HISTORY'}


def registry_payload(root, view=None):
    """Read/validate using the existing registry adapter, project only display fields."""
    from semantic_product_preview import registry_project,BANK_LABELS
    v=registry_project(root) if view is None else view
    if v['status']!='ACCEPTED_PRODUCT_REGISTRY':
        raise ValueError('Prism requires the accepted product registry')
    programs=[]; counts=Counter()
    for p in v['programs']:
        if not any(l['relation'] in TRACKED for l in p['links']):continue
        links=[{k:l[k] for k in ('earlier_id','later_id','relation','reason')} for l in p['links'] if l['relation'] in ALLOWED]
        by={d['id']:d for d in p['details']}; ids={l[k] for l in links for k in ('earlier_id','later_id')}
        if not ids<=by.keys():raise ValueError('Missing relation endpoint')
        details=[]
        for d in p['details']:
            if d['id'] not in ids:continue
            if not d['evidence']:raise ValueError('Missing reviewed evidence')
            ev=[{k:e.get(k) for k in ('source','locator','quote','publication','fiscal_year','source_url')} for e in d['evidence']]
            details.append(dict(id=d['id'],statement=d['statement'],statement_zh=d.get('statement_zh') or d['statement'],kind=d['kind'],modality=d['modality'],evidence=ev))
        counts.update(l['relation'] for l in links)
        programs.append(dict(bank=p['bank'],program=p['program'],details=details,links=links))
    banks={k:BANK_LABELS.get(k,k) for k in sorted({p['bank'] for p in programs})}
    from prism_zh_tw import localized_payload
    return localized_payload(dict(programs=programs,banks=banks,direct=counts['DETAIL_FOLLOWUP'],progress=counts['PROGRAM_PROGRESS'],history=counts['PROGRAM_HISTORY'],loaded_at=datetime.now().astimezone().isoformat(timespec='minutes')))


def render_insights(st,lang,root):
    from streamlit.components.v1 import declare_component
    # The component gets an immutable JSON view on each Streamlit rerun. It has no
    # ability to invoke native actions; only the shell uses existing page routing.
    from semantic_product_preview import registry_project, BANK_LABELS
    view=registry_project(root)
    payload=registry_payload(root,view)
    component=declare_component('bankai_prism_insights',path=str(Path(__file__).with_name('prism_component')))
    component(data=payload,lang=lang,key='bankai_prism_insights',default=None)
    zh = lang == 'zh'
    programs = view['programs']
    if programs:
        with st.expander('瀏覽全部已核對計畫' if zh else 'Browse all reviewed initiatives'):
            chosen = st.selectbox('選擇計畫' if zh else 'Choose initiative', range(len(programs)),
                format_func=lambda i: BANK_LABELS.get(programs[i]['bank'],programs[i]['bank'])+' · '+programs[i]['program'],
                key='desk_all_initiatives')
            for detail in programs[chosen]['details']:
                st.write((detail.get('statement_zh') if zh else None) or detail['statement'])
                for source in detail['evidence']:
                    st.caption(f"{source['source']} · {source['locator']}")
                    st.text(source['quote'])



SHELL_CSS='''<style>
:root{--paper:#f6f1e8;--sheet:#fffcf5;--ink:#222b26;--forest:#193f34;--rule:#cfc6b6;--muted:#615f55;--serif:Georgia,"Noto Serif TC","PMingLiU",serif}
.stApp,[data-testid="stMain"]{background:var(--paper)!important;color:var(--ink)}
[data-testid="stSidebar"],[data-testid="stSidebarCollapsedControl"],[data-testid="stToolbar"],[data-testid="stHeader"]{display:none!important}
[data-testid="stMainBlockContainer"],.block-container{max-width:1730px!important;padding:20px clamp(32px,3.4vw,68px) 44px!important}
.st-key-prism_topbar{background:var(--forest);padding:10px 20px;border-bottom:3px solid #a78b5c;margin-bottom:6px}
.st-key-prism_topbar [data-testid="stHorizontalBlock"]{align-items:center;gap:8px}
.prism-wordmark{display:flex;align-items:center;gap:12px;font:normal 31px/1.2 var(--serif);letter-spacing:-1px;color:#fff9e8}
.prism-mark{position:relative;display:inline-block;width:24px;height:24px;border:1px solid #dbc398;transform:rotate(-12deg)}.prism-mark:after{content:"";position:absolute;inset:4px -4px -4px 4px;border:1px solid #dbc398}
.st-key-prism_topbar .stButton button{background:transparent!important;border:0!important;border-radius:0!important;color:#e5ede2!important;box-shadow:none!important;min-height:38px!important}
.st-key-prism_topbar .stButton button[kind="primary"]{border-bottom:2px solid #dfbf88!important;color:white!important}
.st-key-prism_topbar .stButton button:hover{background:#305548!important}.st-key-prism_topbar .stButton button p{font-size:15px!important}
.st-key-prism_topbar [data-testid="stColumn"]:last-child{background:#f6f1e8;border-radius:4px}
.st-key-prism_topbar [data-testid="stColumn"]:last-child button{color:#193f34!important}
.bankai-page-heading{border-bottom:3px double var(--forest);margin:8px 0 12px!important;padding:12px 0 18px!important;background:none!important;box-shadow:none!important;border-radius:0!important}
.bankai-page-heading h1,h1{font-family:var(--serif)!important;font-size:clamp(40px,3vw,58px)!important;font-weight:400!important;color:var(--ink)!important;letter-spacing:-.03em!important}.bankai-eyebrow{display:none}.bankai-page-description,.sand-meta{color:var(--muted)}
.st-key-sand_workspace,.st-key-sand_upload,.st-key-sand_document_detail{background:var(--sheet);border:1px solid var(--rule);padding:20px 24px;min-width:0}
.st-key-sand_workspace,.st-key-sand_document_detail{border-top:4px solid var(--forest)}.st-key-sand_upload{border-top:4px solid #95764b}
.sand-section{font:normal 27px/1.2 var(--serif)!important;color:var(--forest);padding:0!important;margin:0 0 8px}
.sand-doc-title{font:normal 21px/1.35 var(--serif);overflow-wrap:anywhere}.sand-meta,.sand-step small{display:block;font-size:13px}.sand-step{display:flex;align-items:baseline;gap:10px;padding:8px 0;border-bottom:1px solid var(--rule)}.sand-step-number{font:18px var(--serif);color:#815e36}
.sand-detail-list{margin:12px 0}.sand-detail-list div,.sand-progress-copy{display:flex;justify-content:space-between;gap:16px;border-top:1px solid var(--rule);padding:8px 0;font-size:14px}.sand-detail-list dd{margin:0;text-align:right}.sand-progress{height:5px;background:#ded7ca}.sand-progress span{display:block;height:100%;background:var(--forest)}
.bankai-library-wrap{overflow:auto;max-height:535px;border-block:1px solid var(--rule)}.bankai-library-table{width:100%;border-collapse:collapse;background:var(--sheet);font-size:14px}.bankai-library-table td,.bankai-library-table th{border:0!important;border-bottom:1px solid var(--rule)!important;padding:11px 14px!important;text-align:left;vertical-align:top;overflow-wrap:anywhere}.bankai-library-table th{position:sticky;top:0;background:var(--forest);color:#fff9eb;font-weight:500}.bankai-library-table td:first-child{width:43%}.bankai-library-table td:nth-child(2){width:15%}.sand-selected{background:#e3eadf}.sand-selected td:first-child{box-shadow:inset 3px 0 var(--forest)}.sand-source{display:inline-block;margin-top:5px}.bankai-library-table a,.sand-source{color:#484967!important}.bankai-library-table strong{font-weight:600}
[data-testid="stMain"] button:focus-visible,summary:focus-visible,.bankai-library-wrap:focus-visible{outline:3px solid #a07b42!important;outline-offset:2px}
[data-testid="stFileUploaderDropzone"]{background:#f0e9da!important;border:1px dashed #968261!important}
</style>'''


def shell_style(st):st.html(SHELL_CSS)


def render_nav(st,page,operator,go,pages,main_pages,advanced_pages,picker,workspace):
    current=st.session_state.get('m4_language_v4',st.session_state.get('m4_language','zh'))
    current=current if current in ('en','zh') else 'en'
    with st.container(key='prism_topbar'):
        brand,nav1,nav2,nav3,language=st.columns([2.2,1.65,1.65,1.65,1.1],vertical_alignment='center')
        with brand:
            st.html('<div class="prism-wordmark"><span class="prism-mark" aria-hidden="true"></span>BankAI</div>')
        with language:
            lang=st.segmented_control('Language / 語言',['en','zh'],default=current,required=True,format_func=lambda k:'EN' if k=='en' else '繁中',key='m4_language_v4',width='stretch',label_visibility='collapsed')
        for col,k in zip((nav1,nav2,nav3),main_pages):
            with col:
                state={'m4_result_mode':'initiatives','m4_result_job':None} if k=='results' else {}
                st.button(pages[k][lang=='en'],key='nav_'+k,type='primary' if page==k else 'secondary',width='stretch',on_click=go,args=(st,k),kwargs=state)
    if operator:
        with st.expander('Local operator tools' if lang=='en' else '本機審查工具',expanded=page in advanced_pages):
            for k in advanced_pages:
                st.button(pages[k][lang=='en'],key='nav_'+k,type='primary' if page==k else 'secondary',width='stretch',on_click=go,args=(st,k))
            picker(st,lang,workspace)
    return lang
