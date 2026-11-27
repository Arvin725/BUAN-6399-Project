"""BankAI ui components — consolidated production module."""
from __future__ import annotations

# --- Bankai Ui ---
from html import escape
from pathlib import Path

CSS_PATH = Path(__file__).with_name('bankai.css')
PALETTE = {
    'blue': ('#245E97', '#EAF2FD'), 'teal': ('#086758', '#E5F5EF'),
    'amber': ('#855005', '#FFF3DF'), 'slate': ('#43596F', '#ECF1F6'),
    'purple': ('#60428C', '#F1EBFA'), 'red': ('#A33030', '#FCEBEC'),
}
ICONS = {
    'bank': '<path d="M3 9h18L12 3 3 9Zm2 1v8m5-8v8m4-8v8m5-8v8M3 21h18M3 18h18"/>',
    'file': '<path d="M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10Zm0 0v7h7M8 14h8m-8 3h5"/>',
    'target': '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    'check': '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
    'link': '<path d="M10 13a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-2 2m3 5a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l2-2"/>',
    'clock': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    'chart': '<path d="M4 19h16M7 16v-4m5 4V8m5 8V5"/>',
}

def icon_svg(name):
    return '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+ICONS.get(name, ICONS['chart'])+'</svg>'

def kpi_html(items):
    """Items: (role, label, live value, explanation, legacy icon name, intentionally not rendered)."""
    cards=[]
    for tone,label,value,note,_icon in items:
        if tone not in PALETTE: raise ValueError('Invalid role color')
        # No markdown p nesting; own text hierarchy unaffected by Streamlit metric DOM.
        cards.append(f'<div class="bankai-kpi bankai-tone-{tone}"><dl><dt class="bankai-kpi-label">{escape(str(label))}</dt><dd class="bankai-kpi-value"><span class="bankai-kpi-digits">{escape(str(value))}</span></dd></dl><div class="bankai-kpi-note">{escape(str(note))}</div></div>')
    return f'<div class="bankai-kpi-region"><div class="bankai-kpi-grid bankai-kpi-grid-{len(cards)}">'+''.join(cards)+'</div></div>'

def kpis(st, items):
    st.html(kpi_html(items))

def page_heading(st, title, description, section='BANKAI'):
    st.markdown(f'<div class="bankai-page-heading"><div class="bankai-eyebrow">{escape(section)}</div><h1>{escape(title)}</h1><div class="bankai-page-description">{escape(description)}</div></div>',unsafe_allow_html=True)

def section_heading(st, title, description='', tone='blue'):
    if tone not in PALETTE: raise ValueError('Invalid role color')
    st.markdown(f'<div class="bankai-role bankai-tone-{tone}"><div class="bankai-role-title">{escape(str(title))}</div>'+ (f'<div class="bankai-role-detail">{escape(str(description))}</div>' if description else '') + '</div>',unsafe_allow_html=True)

def progress_html(label, count, total, tone='blue', *, show_total=True):
    if tone not in PALETTE: raise ValueError('Invalid role color')
    n=int(count); d=int(total); width=min(100,max(0,100*n/max(1,d)))
    val=f'{n} / {d}' if show_total else str(n)
    return f'<div class="bankai-progress-row bankai-tone-{tone}"><div class="bankai-stat-line"><span>{escape(str(label))}</span><b>{val}</b></div><div class="bankai-progress" role="img" aria-label="{escape(str(label),quote=True)}: {n} / {d}"><div style="width:{width:.2f}%"></div></div></div>'

def progress_bar(st, label, count, total, tone='blue', *, show_total=True):
    st.markdown(progress_html(label,count,total,tone,show_total=show_total),unsafe_allow_html=True)

def brand_html(subtitle):
    return f'<div class="bankai-brand"><span class="bankai-brand-mark" aria-hidden="true">B<span>A</span></span><div><div class="bankai-brand-name">Bank<span>AI</span></div><div class="bankai-brand-sub">{escape(subtitle)}</div></div></div>'

def reset_filters(st, defaults):
    # Explicit assignments reset the actual widget values on the next rerun.
    for key,value in defaults.items(): st.session_state[key]=value

def load_style(st):
    # Native theme is the baseline; this stylesheet owns only specific presentation roles.
    st.html('<style>'+CSS_PATH.read_text(encoding='utf-8')+'</style>')


def panel_intro(st, title, description='', *, eyebrow=''):
    """A plain-language section intro; no fake controls or status claims."""
    st.markdown('<div class="bankai-panel-intro">'+(f'<div class="bankai-panel-kicker">{escape(str(eyebrow))}</div>' if eyebrow else '')+f'<h2>{escape(str(title))}</h2>'+ (f'<div class="bankai-panel-description">{escape(str(description))}</div>' if description else '')+'</div>',unsafe_allow_html=True)

def source_heading(st, label, filename, locator, date_label):
    st.markdown(f'<div class="bankai-source-meta"><div class="bankai-source-kicker">{escape(str(label))}</div><div class="bankai-source-name">{escape(str(filename))}</div><div class="bankai-source-locator">{escape(str(locator))} · {escape(str(date_label))}</div></div>',unsafe_allow_html=True)

def next_step(st, label, title, description):
    st.markdown(f'<div class="bankai-next"><div class="bankai-next-label">{escape(str(label))}</div><div class="bankai-next-title">{escape(str(title))}</div><div class="bankai-next-description">{escape(str(description))}</div></div>',unsafe_allow_html=True)

def distribution_html(items):
    """Items are (label, count, tone). All counts are actual supplied records."""
    total=sum(int(n) for _,n,_ in items)
    if total<=0:return ''
    segments=[];legend=[]
    for label,n,tone in items:
        if tone not in PALETTE:raise ValueError('Invalid role color')
        n=int(n)
        if n<0:raise ValueError('Invalid count')
        if not n:continue
        segments.append(f'<span class="bankai-tone-{tone}" style="flex-grow:{n}"></span>')
        legend.append(f'<div class="bankai-distribution-item bankai-tone-{tone}"><span class="bankai-distribution-dot" aria-hidden="true"></span><span>{escape(str(label))}</span><b>{n}</b></div>')
    return '<div class="bankai-distribution"><div class="bankai-distribution-bar" aria-hidden="true">'+''.join(segments)+'</div><div class="bankai-distribution-legend">'+''.join(legend)+'</div></div>'


# --- Tracker View ---
from tracking import read_report, DEFAULT_DB

LABELS={
 'FOUND':('找到後續候選證據','Follow-up evidence located'),
 'SEARCHED_NO_PUBLIC_SIGNAL':('指定搜尋範圍內未找到公開訊號','No signal in reviewed search scope'),
 'NOT_YET_EVALUABLE':('尚未到可評估時間','Not yet evaluable'),
 'SEARCH_INCOMPLETE':('搜尋尚未完成','Search incomplete'),
 'UNKNOWN':('原始識別資訊不足','Unknown / identity unresolved'),
}
