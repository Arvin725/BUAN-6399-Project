#!/usr/bin/env python3
"""BUAN 6399 — reader-first visual research application.

Start: uv run streamlit run demo/research_app.py
Existing SQLite and old demo/app.py are never changed. API calls require an
explicit action. Source data remain preliminary until independently reviewed.
"""
from __future__ import annotations

import html
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))

from research_schema import ResearchBatch, audit_batch
from research_pipeline import OpenAIExtractor, ResearchError, _atomic_json, prepare, run
from research_view import build_lookup, last_reviews, load_reviews, read_result, write_review
from research_visual import (TYPE_COLORS, chronological_events, commitment_cards,
                             evidence_status, initiative_counts, issues_for_evidence,
                             kpi_records, safe_dataset_info, source_banks, summary,
                             term, type_counts)

OUTPUT = ROOT / "output"
REVIEW_LOG = ROOT / "data" / "annotations" / "research_review_log.jsonl"
SUPPORTED = ["pdf", "html", "htm", "mhtml", "mht", "txt"]

st.set_page_config(page_title="AI Evidence Tracker | BUAN 6399", page_icon="📈", layout="wide", initial_sidebar_state="expanded")
st.markdown("""<style>
 .block-container {padding-top: 2rem; max-width: 1450px;}
 .hero {padding:25px 29px;border-radius:17px;background:linear-gradient(115deg,#183c43,#255a5d);color:#fff;margin:5px 0 17px;}
 .hero .eyebrow {font-size:.77rem;letter-spacing:.12em;color:#b4d9d4;font-weight:700;}
 .hero h1 {font-size:2.05rem;font-weight:750;line-height:1.28;color:white;margin:6px 0 4px;}
 .hero p {color:#e0eeee;font-size:.95rem;margin:0;}
 .section-intro {color:#54646d;font-size:.90rem;margin:0 0 12px;}
 .callout {padding:13px 16px;border:1px solid #d8e5e5;border-left:4px solid #337a7d;background:#f5fbfa;border-radius:9px;font-size:.91rem;color:#24434b;margin:8px 0 14px;}
 .callout-warn {border-left-color:#b57b3a;background:#fff9ef;border-color:#ead9b8;color:#5d452a;}
 .record {border:1px solid #dce6e8;border-radius:13px;padding:14px 18px;background:#fff;margin:5px 0 11px;min-height:116px;}
 .record .record-kicker {font-size:.76rem;font-weight:730;color:#657b84;text-transform:uppercase;letter-spacing:.035em;margin-bottom:5px;}
 .record .record-title {font-size:1.06rem;font-weight:740;color:#1c3b45;line-height:1.3;margin-bottom:6px;}
 .record .record-copy {font-size:.86rem;color:#546771;line-height:1.5;}
 .record .value {font-size:1.5rem;font-weight:730;color:#176c71;line-height:1.32;margin-bottom:2px;}
 div[data-testid="stMetric"]{border:1px solid #dce6e8;padding:18px 19px;background:#fff;border-radius:13px;min-height:106px;}
 div[data-testid="stMetricLabel"]{color:#526971;}
 div[data-testid="stMetricValue"]{color:#1b4850;}
 div[data-testid="stTabs"] button[role="tab"]{font-size:.94rem;font-weight:630;}
 .quiet {font-size:.81rem;color:#77868f;}
 </style>""", unsafe_allow_html=True)

LANG = {
    "zh": {
        "title":"企業 AI 承諾與成果追蹤", "subtitle":"將不同年度的銀行公告整理成可驗證的研究證據，而非只產生文件摘要",
        "data":"研究案例", "open":"查看已完成研究", "upload":"分析新文件", "source":"資料來源", "guide":"閱讀方式",
        "overview":"研究總覽", "timeline":"事件時間軸", "metrics":"成果數據", "review":"證據與複核", "method":"來源與方法",
        "documents":"公告文件", "initiatives":"辨識產品／計畫", "commitments":"未來承諾", "observations":"使用與營運觀察", "links":"候選關聯", "flagged":"待複核證據",
        "overview_intro":"先看這批文件談到哪些產品、宣告了哪些事情，再往下查看時間與原文。",
        "counts":"資訊分類", "projects":"產品／計畫分布", "promises":"值得追蹤的未來承諾", "no_promise":"所選文件沒有擷取到可編碼的未來承諾。",
        "followup_yes":"找到可能相關的後續公告（尚未驗證）", "followup_no":"目前這批文件尚無可確認的後續配對；不代表承諾未實現",
        "timeline_intro":"每個點是一則原始公告中的一項證據。它的橫向位置是公告日期，不是成果實際發生日期。",
        "product":"選擇產品／計畫", "all":"全部", "timeline_table":"依時間查看原始說法", "metric_intro":"不同產品或分母的數字不可直接加總、相減或畫成同一條成長曲線。以下保留每個 KPI 的定義與期間。",
        "no_metrics":"這批文件沒有可顯示的數值或描述性 KPI。", "no_period":"期間未說明", "metric":"衡量指標", "period":"衡量期間", "population":"對象", "denominator":"分母／比較基準",
        "relations":"有證據支持的跨文件候選關聯", "no_links":"這批文件沒有找到符合目前配對規則的關聯。這不等於產品沒有後續進展。",
        "earlier":"較早公告", "later":"較晚公告", "limitations":"研究限制", "caution":"候選關聯只表示找到較晚的相關公開資訊，不能證明承諾如期完成、投資報酬率或因果關係。",
        "filter":"證據種類", "select_evidence":"選一筆證據看原文", "quote":"原始引文", "full_section":"查看所在原始段落", "source_link":"開啟官方公告", "issues":"需要確認", "no_flags":"目前的自動規則未標記問題，但尚未完成獨立人工驗證。",
        "review_title":"人工複核（選填）", "reviewer":"複核人員代號", "decision":"我的判斷", "reason":"原因或修正說明", "save_review":"儲存複核紀錄", "review_saved":"複核紀錄已保存；原始 AI 結果不會改寫。",
        "sources":"本次使用的官方文件", "glossary":"研究術語，如何解釋？", "downloads":"進階資料匯出（非 Demo 必看）", "download_data":"研究資料 JSON", "download_audit":"驗證報告 JSON", "save_snapshot":"另存一份本機研究結果", "saved":"已另存新的研究快照", "file_note":"JSON 是供程式讀取的原始研究記錄，不是要直接呈現給觀眾的報告。",
        "new_intro":"加入官方 PDF／HTML／MHTML，先預覽文件和模型呼叫量；只有確認 Analyze 才會呼叫 API。", "upload_files":"上傳官方文件", "ready":"文件預檢", "sections":"文字區段", "calls":"預計模型擷取呼叫", "date_unverified":"部分公告日期未驗證；時間先後不能當作確定結論。", "model":"模型（留白使用預設）", "max_calls":"最多擷取呼叫次數", "pay_ack":"我知道執行 AI 分析會產生 API 費用", "analyze":"開始 AI 分析", "analysis_done":"分析完成；結果仍須人工複核。",
    },
    "en": {
        "title":"AI Commitment & Outcome Tracker", "subtitle":"Turn public bank announcements into traceable research evidence—not just document summaries",
        "data":"Research case", "open":"Open saved research", "upload":"Analyze new documents", "source":"Source", "guide":"How to read",
        "overview":"Overview", "timeline":"Evidence timeline", "metrics":"Metrics & outcomes", "review":"Evidence & review", "method":"Sources & methods",
        "documents":"Documents", "initiatives":"Initiatives", "commitments":"Future commitments", "observations":"Adoption / outcomes", "links":"Candidate links", "flagged":"Items to review",
        "overview_intro":"Begin with the initiatives and what the bank publicly announced. Then inspect timing and source evidence.",
        "counts":"Evidence categories", "projects":"Initiative coverage", "promises":"Future commitments to follow", "no_promise":"No codable future commitments extracted from this document set.",
        "followup_yes":"Possible later related disclosure found (unverified)", "followup_no":"No qualified later match in this limited document set; not evidence of non-delivery",
        "timeline_intro":"Each dot is a source-backed statement. Position indicates publication date—not necessarily the date of the underlying event.",
        "product":"Select initiative", "all":"All", "timeline_table":"Read the source statements in date order", "metric_intro":"Metrics with different products, denominators, or periods should not be added, subtracted, or shown as a single trend. Original definitions are retained below.",
        "no_metrics":"No reported metric values were extracted.", "no_period":"Period not reported", "metric":"Metric", "period":"Measurement period", "population":"Population", "denominator":"Denominator / baseline",
        "relations":"Candidate cross-document relationships", "no_links":"No relationship met the current candidate-link rules in this document set. This does not establish lack of subsequent progress.",
        "earlier":"Earlier disclosure", "later":"Later disclosure", "limitations":"Limitations", "caution":"A candidate link is not proof of on-time delivery, investment return, or causality.",
        "filter":"Evidence category", "select_evidence":"Inspect source evidence", "quote":"Exact source quote", "full_section":"Read full original section", "source_link":"Open official announcement", "issues":"Review needed", "no_flags":"No automated flags for this record; independent human validation has not been established.",
        "review_title":"Human review (optional)", "reviewer":"Reviewer ID", "decision":"Review decision", "reason":"Reason / correction", "save_review":"Save review", "review_saved":"Review saved. Original model output remains unchanged.",
        "sources":"Official source documents", "glossary":"Research terminology explained", "downloads":"Technical exports (optional)", "download_data":"Research JSON", "download_audit":"Audit JSON", "save_snapshot":"Save a new local result snapshot", "saved":"Saved a new research snapshot", "file_note":"JSON is structured machine-readable research data, not a presentation for the audience.",
        "new_intro":"Upload official PDF/HTML/MHTML documents. Preview first; only an explicit Analyze action calls the API.", "upload_files":"Upload official documents", "ready":"Preflight", "sections":"Text sections", "calls":"Planned extraction calls", "date_unverified":"Some publication dates are unknown; chronological interpretation remains provisional.", "model":"Model (blank = default)", "max_calls":"Maximum extraction calls", "pay_ack":"I understand AI analysis may incur API charges", "analyze":"Run AI analysis", "analysis_done":"Analysis finished; human review still required.",
    }
}


def esc(value: object) -> str:
    return html.escape(str(value))


def record(title: str, subtitle: str, value: str | None = None, *, eyebrow: str = "") -> None:
    v = f'<div class="value">{esc(value)}</div>' if value else ""
    st.markdown(f'<div class="record"><div class="record-kicker">{esc(eyebrow)}</div>'
                f'<div class="record-title">{esc(title)}</div>{v}'
                f'<div class="record-copy">{esc(subtitle)}</div></div>', unsafe_allow_html=True)


def language_text(language: str, zh: str, en: str) -> str:
    return zh if language == "zh" else en


def fmt_value(value: object, *, fallback: str = "—") -> str:
    if value is None or str(value).strip() == "":
        return fallback
    return str(value)


def cached_files() -> list[Path]:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    paths = []
    for file in OUTPUT.glob("*.json"):
        if file.name.endswith(".audit.json"):
            continue
        try:
            # Do not fill the selector with validation reports or unrelated JSON.
            obj = json.loads(file.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and isinstance(obj.get("documents"), list) and isinstance(obj.get("evidence"), list) and isinstance(obj.get("initiatives"), list):
                paths.append(file)
        except (OSError, UnicodeError, ValueError):
            pass
    def priority(p: Path):
        name = p.name.lower()
        v05 = "v0_5" in name
        return (v05, p.stat().st_mtime, p.name)
    return sorted(paths, key=priority, reverse=True)


def review_widget(batch: ResearchBatch, target_type: str, target_id: str, language: str, reviews: list) -> None:
    txt = LANG[language]
    previous = last_reviews(reviews).get((target_type, target_id))
    with st.expander(txt["review_title"]):
        if previous:
            st.caption(f"{previous.decision.value} · {previous.reviewer_id} · {previous.reviewed_at:%Y-%m-%d}")
        with st.form(f"review_{target_type}_{target_id}"):
            reviewer = st.text_input(txt["reviewer"], placeholder="Reviewer01")
            choices = ["CORRECT", "INCORRECT", "UNCERTAIN"]
            decision = st.radio(txt["decision"], choices,
                                format_func=lambda x: ({"CORRECT":"正確", "INCORRECT":"錯誤", "UNCERTAIN":"不確定"}.get(x,x) if language == "zh" else x), horizontal=True)
            reason = st.text_area(txt["reason"])
            clicked = st.form_submit_button(txt["save_review"])
        if clicked:
            try:
                write_review(REVIEW_LOG, batch, target_type=target_type, target_id=target_id,
                             decision=decision, reviewer_id=reviewer, rationale=reason)
                st.success(txt["review_saved"])
                st.rerun()
            except (OSError, ValueError) as exc:
                st.error(str(exc))


def evidence_detail(batch: ResearchBatch, audit: dict, evidence_id: str, language: str, reviews: list) -> None:
    txt = LANG[language]
    lookup = build_lookup(batch)
    ev = lookup["evidence"][evidence_id]
    doc = lookup["documents"][ev.document_id]
    section = lookup["sections"][ev.section_id]
    initiative = lookup["initiatives"].get(ev.initiative_id)
    st.markdown(f"**{initiative.canonical_name if initiative else 'Unassigned'}** · {term(ev.evidence_type.value,language)}")
    st.caption(f"{ev.publication_date or doc.publication_date or 'Date unknown'} · {doc.filename} · {ev.source_locator}")
    st.markdown(f"**{txt['quote']}**")
    st.info(ev.verbatim_quote)
    if doc.source_url and doc.source_url.startswith("https://"):
        st.link_button(txt["source_link"], doc.source_url)
    flags = issues_for_evidence(audit, evidence_id, language)
    if flags:
        st.warning(txt["issues"] + "：" + "、".join(flags))
    else:
        st.caption(txt["no_flags"])
    if ev.metric_value:
        a, b, c = st.columns(3)
        a.metric(txt["metric"], ev.metric_name or "—")
        b.metric(language_text(language,"來源報告數值","Reported value"), ev.metric_value)
        c.metric(txt["period"], ev.metric_period or txt["no_period"])
        st.caption(f"{txt['population']}: {ev.metric_population or '—'} · {txt['denominator']}: {ev.metric_denominator or '—'}")
    with st.expander(txt["full_section"]):
        st.text(section.text)
    review_widget(batch, "EVIDENCE", evidence_id, language, reviews)


def evidence_chart(batch: ResearchBatch, language: str) -> None:
    rows = type_counts(batch)
    if not rows:
        return
    df = pd.DataFrame([{**r,"label":term(r["type"], language), "color":TYPE_COLORS.get(r["type"],"#97a0a5")} for r in rows])
    chart = alt.Chart(df).mark_bar(size=23, cornerRadiusEnd=5).encode(
        x=alt.X("count:Q", title=None, axis=alt.Axis(tickMinStep=1,grid=False)),
        y=alt.Y("label:N", sort=alt.EncodingSortField(field="count",order="descending"), title=None),
        color=alt.Color("type:N", scale=alt.Scale(domain=list(TYPE_COLORS.keys()), range=list(TYPE_COLORS.values())), legend=None),
        tooltip=[alt.Tooltip("label:N",title="Type"),alt.Tooltip("count:Q",title="Count")]
    ).properties(height=max(200, len(df)*40)).configure_view(stroke=None)
    st.altair_chart(chart, use_container_width=True)


def timeline_chart(rows: list[dict], language: str) -> None:
    events = [r for r in rows if r["when"] is not None]
    if not events:
        st.info(language_text(language,"來源沒有可供繪圖的公告日期。","Publication dates unavailable."))
        return
    df = pd.DataFrame([{"when":r["when"], "initiative":r["initiative"], "type":r["type"],
                       "category":term(r["type"],language),"quote":r["quote"][:160], "value":r["value"]}
                      for r in events])
    order = sorted(df["initiative"].unique())
    chart = alt.Chart(df).mark_circle(size=155, opacity=.82, stroke="white", strokeWidth=1).encode(
        x=alt.X("when:T",title=language_text(language,"公告日期","Publication date"),axis=alt.Axis(format="%Y-%m")),
        y=alt.Y("initiative:N",title=None,sort=order),
        color=alt.Color("type:N",scale=alt.Scale(domain=list(TYPE_COLORS),range=list(TYPE_COLORS.values())),legend=None),
        tooltip=[alt.Tooltip("when:T",title="Date",format="%Y-%m-%d"),
                 alt.Tooltip("initiative:N",title="Initiative"),alt.Tooltip("category:N",title="Type"),
                 alt.Tooltip("value:N",title="Metric"),alt.Tooltip("quote:N",title="Source")]
    ).properties(height=max(240,90+50*len(order))).configure_view(stroke=None)
    st.altair_chart(chart,use_container_width=True)
    legend_codes = ["COMMITMENT", "DEPLOYMENT", "ADOPTION", "OPERATIONAL_OUTCOME", "CAPABILITY"]
    legend = " ".join(
        f'<span style="display:inline-block;margin:4px 15px 0 0;font-size:.85rem;color:#526971">'
        f'<span style="color:{TYPE_COLORS[code]};font-size:1.1rem">●</span> {esc(term(code,language))}</span>'
        for code in legend_codes)
    st.markdown(legend, unsafe_allow_html=True)


def overview_page(batch: ResearchBatch, audit: dict, language: str) -> None:
    txt = LANG[language]
    counts = summary(batch,audit)
    st.markdown(f"<div class='section-intro'>{esc(txt['overview_intro'])}</div>", unsafe_allow_html=True)
    cols = st.columns(5)
    for col, key in zip(cols,["documents","initiatives","commitments","observations","review_items"]):
        col.metric(txt[{"review_items":"flagged"}.get(key,key)], counts[key])
    if counts["blocked"]:
        st.error(language_text(language, "有證據未通過來源檢查；請勿視為已驗證研究結論。", "Blocked evidence found; do not treat this as validated research."))
    else:
        st.markdown(f"<div class='callout'>{esc(language_text(language,'這是一份「初步研究結果」。標記待複核不代表 AI 一定錯；未標記也不代表人工已驗證。', 'Preliminary research only. A review flag is not proof of error; unflagged evidence is not human-verified.'))}</div>",unsafe_allow_html=True)
    c1,c2 = st.columns([1.06,1],gap="large")
    with c1:
        st.subheader(txt["counts"])
        evidence_chart(batch,language)
    with c2:
        st.subheader(txt["projects"])
        for item in initiative_counts(batch)[:8]:
            st.markdown(f"<div class='record' style='min-height:65px;padding:10px 14px;margin:2px 0 7px'>"
                        f"<div class='record-title' style='font-size:.94rem'>{esc(item['name'])}</div>"
                        f"<div class='record-copy'>{item['evidence']} {esc(language_text(language,'筆相關證據','evidence items'))}</div>"
                        "</div>",unsafe_allow_html=True)
    st.subheader(txt["promises"])
    promises = commitment_cards(batch)
    if not promises:
        st.info(txt["no_promise"])
    else:
        for item in promises[:6]:
            with st.container(border=True):
                st.markdown(f"**{item['initiative']}** · {item['date']}")
                st.write(item["quote"])
                st.caption(txt["followup_yes"] if item["has_candidate_followup"] else txt["followup_no"])
        if len(promises)>6:
            st.caption(language_text(language,f"另有 {len(promises)-6} 筆未在此頁展開；可到證據頁檢視。",f"{len(promises)-6} more commitments are available in the evidence view."))


def timeline_page(batch: ResearchBatch, language: str) -> None:
    txt=LANG[language]
    st.markdown(f"<div class='section-intro'>{esc(txt['timeline_intro'])}</div>", unsafe_allow_html=True)
    names = sorted({r["initiative"] for r in chronological_events(batch)})
    product = st.selectbox(txt["product"],[txt["all"]]+names,key="timeline_product")
    rows=chronological_events(batch,None if product==txt["all"] else product)
    timeline_chart(rows,language)
    st.subheader(txt["timeline_table"])
    for row in rows[:35]:
        with st.expander(f"{row['date']}  ·  {row['initiative']}  ·  {term(row['type'],language)}" + (f"  ·  {row['value']}" if row["value"] else "")):
            st.write(row["quote"])
            st.caption(f"{row['source']} · {txt['period']}: {row['period'] or txt['no_period']}")
    if len(rows)>35:
        st.caption(language_text(language,"此頁先顯示 35 筆，請用產品篩選縮小範圍。","Showing first 35; filter by initiative to see more."))


def metric_page(batch: ResearchBatch, audit: dict, language: str) -> None:
    txt=LANG[language]
    st.markdown(f"<div class='callout callout-warn'>{esc(txt['metric_intro'])}</div>",unsafe_allow_html=True)
    items=kpi_records(batch)
    if not items:
        st.info(txt["no_metrics"])
        return
    names=sorted({r["initiative"] for r in items})
    pick=st.selectbox(txt["product"],[txt["all"]]+names,key="kpi_initiative")
    filtered=items if pick==txt["all"] else [r for r in items if r["initiative"]==pick]
    for i in range(0,len(filtered),3):
        columns=st.columns(3)
        for col,row in zip(columns,filtered[i:i+3]):
            with col:
                brief=(f"{row['period'] or txt['no_period']} · {row['date']}")
                record(row["metric"] or language_text(language,"未命名衡量指標","Unspecified metric"),
                       brief, row["value"],eyebrow=row["initiative"])
                if evidence_status(audit,row["evidence_id"])!="PRELIMINARY":
                    st.caption(" · ".join(issues_for_evidence(audit,row["evidence_id"],language)) or txt["issues"])
    st.caption(language_text(language,
        "這些卡片顯示的是各銀行在公告中自行揭露的數值，並非經獨立驗證的績效指標，也不能直接比較不同定義的數字。",
        "Figures come from company disclosures; they are not independently verified performance measures. Incompatible KPIs are not plotted together."))


def evidence_page(batch: ResearchBatch, audit: dict, language: str, reviews: list) -> None:
    txt=LANG[language]
    rows=chronological_events(batch)
    if not rows:
        st.info(language_text(language,"沒有可檢視的證據。","No evidence available."))
        return
    selection=st.columns([1,1])
    with selection[0]:
        names=sorted({r["initiative"] for r in rows})
        product=st.selectbox(txt["product"],[txt["all"]]+names,key="detail_product")
    subset=[r for r in rows if product==txt["all"] or r["initiative"]==product]
    with selection[1]:
        types=sorted({r["type"] for r in subset})
        typ=st.selectbox(txt["filter"],[txt["all"]]+types,format_func=lambda v:txt["all"] if v==txt["all"] else term(v,language),key="detail_type")
    subset=[r for r in subset if typ==txt["all"] or r["type"]==typ]
    if not subset:
        st.info(language_text(language,"目前篩選條件沒有結果。","No records match these filters."))
        return
    chosen=st.selectbox(txt["select_evidence"],subset,format_func=lambda r:f"{r['date']} · {r['initiative']} · {term(r['type'],language)} · {r['quote'][:65]}",key="detail_item")
    evidence_detail(batch,audit,chosen["evidence_id"],language,reviews)
    flagged=[r for r in rows if evidence_status(audit,r["evidence_id"]) == "REVIEW"]
    if flagged:
        st.divider()
        st.subheader(f"{txt['flagged']} · {len(flagged)}")
        with st.expander(language_text(language,"查看待複核清單","Open review queue")):
            for row in flagged:
                st.markdown(f"**{row['initiative']}** · {row['date']} · {term(row['type'],language)}")
                st.caption("、".join(issues_for_evidence(audit,row["evidence_id"],language)))


def method_page(batch: ResearchBatch, audit: dict, language: str, reviews: list) -> None:
    txt=LANG[language]
    st.subheader(txt["sources"])
    for doc in batch.documents:
        with st.container(border=True):
            st.markdown(f"**{doc.filename}**")
            st.caption(f"{language_text(language,'公告日期','Publication date')}: {doc.publication_date or '—'} · {doc.file_type.upper()} · {doc.parser_status.value}")
            if doc.source_url and doc.source_url.startswith("https://"):
                st.link_button(txt["source_link"],doc.source_url)
    st.subheader(txt["glossary"])
    glossary=[
        ("Commitment", "銀行公開表示未來計畫做的事；不等於已完成。", "An announced future action, not evidence of delivery."),
        ("Deployment", "銀行表示已推出、部署或上線的服務。", "A claimed launch or deployment."),
        ("Adoption", "有多少客戶使用、使用次數等。", "Customer usage and uptake observations."),
        ("Operational outcome", "服務效率、處理速度等營運結果；不必然是 AI 造成。", "Reported operational results; AI causation is not established."),
        ("Candidate link", "兩份公告間可能有關聯，仍要看主題與證據是否真正一致。", "Potential relationship between sources, not independently confirmed."),
        ("Review flag", "自動檢查發現需要人確認的地方，不代表一定有錯。", "An item needing confirmation, not proof of error."),
    ]
    for name,zh,en in glossary:
        with st.expander(name):
            st.write(zh if language=="zh" else en)
    st.markdown(f"<div class='callout'>{esc(txt['file_note'])}</div>",unsafe_allow_html=True)
    st.markdown(language_text(language,
        "**檔案說明：** `.json` 保存 AI 擷取結果、證據與候選關聯；`.audit.json` 保存程式驗證警告；`research_review_log.jsonl` 另存人工複核；`research.sqlite3` 是既有研究資料庫，目前新版介面不會自動修改。",
        "**File roles:** `.json` holds extracted evidence and candidate links; `.audit.json` holds validation findings; `research_review_log.jsonl` is an append-only human review log. The legacy `research.sqlite3` is not automatically modified."))
    st.subheader(txt["relations"])
    lookup=build_lookup(batch)
    if not batch.links:
        st.info(txt["no_links"])
    for link in batch.links:
        a=lookup["evidence"][link.from_evidence_id]
        b=lookup["evidence"][link.to_evidence_id]
        initiative=lookup["initiatives"].get(a.initiative_id)
        with st.container(border=True):
            st.markdown(f"**{initiative.canonical_name if initiative else 'Initiative'} · {a.publication_date} → {b.publication_date}**")
            left,right=st.columns(2)
            with left:
                st.caption(txt["earlier"]); st.write(a.verbatim_quote)
            with right:
                st.caption(txt["later"]); st.write(b.verbatim_quote)
            st.caption(f"{txt['limitations']}: {link.limitations}")
            review_widget(batch,"LINK",link.link_id,language,reviews)
    st.markdown(f"<div class='callout callout-warn'>{esc(txt['caution'])}</div>",unsafe_allow_html=True)
    with st.expander(txt["downloads"]):
        st.download_button(txt["download_data"],batch.model_dump_json(indent=2).encode("utf-8"),
                           file_name=f"{batch.batch_id}.json",mime="application/json")
        st.download_button(txt["download_audit"],json.dumps(audit,ensure_ascii=False,indent=2).encode("utf-8"),
                           file_name=f"{batch.batch_id}.audit.json",mime="application/json")
        if reviews:
            st.download_button("Human review history JSON",json.dumps([r.model_dump(mode="json") for r in reviews],ensure_ascii=False,indent=2).encode("utf-8"),
                               file_name=f"{batch.batch_id}.reviews.json",mime="application/json")
        if st.button(txt["save_snapshot"],disabled=bool(audit.get("blocked_ids"))):
            stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            name=f"research_{stamp}_{batch.batch_id[:14]}.json"
            target=OUTPUT/name
            try:
                if target.exists() or target.with_name(target.stem+".audit.json").exists():
                    raise ResearchError("Snapshot exists; existing files cannot be overwritten")
                _atomic_json(target,batch.model_dump(mode="json"))
                _atomic_json(target.with_name(target.stem+".audit.json"),
                             {"pipeline_version":"streamlit-recomputed-audit","audit":audit,
                              "status":"PRELIMINARY_WITH_WARNINGS" if audit.get("review_ids") else "PRELIMINARY"})
                st.success(f"{txt['saved']}: {name}")
            except (ResearchError,OSError) as exc:
                st.error(str(exc))


def render_results(batch: ResearchBatch, audit: dict, language: str) -> None:
    txt=LANG[language]
    if audit.get("batch_id")!=batch.batch_id:
        st.error("Research batch and audit do not match")
        return
    try:
        reviews=load_reviews(REVIEW_LOG,batch_id=batch.batch_id)
    except ValueError as exc:
        st.warning(f"Review file could not be loaded: {exc}")
        reviews=[]
    tabs=st.tabs([txt["overview"],txt["timeline"],txt["metrics"],txt["review"],txt["method"]])
    with tabs[0]: overview_page(batch,audit,language)
    with tabs[1]: timeline_page(batch,language)
    with tabs[2]: metric_page(batch,audit,language)
    with tabs[3]: evidence_page(batch,audit,language,reviews)
    with tabs[4]: method_page(batch,audit,language,reviews)


def uploader(language: str) -> tuple[ResearchBatch|None,dict]:
    txt=LANG[language]
    st.info(txt["new_intro"])
    files=st.file_uploader(txt["upload_files"],type=SUPPORTED,accept_multiple_files=True)
    if not files:
        return None,{}
    if len(files)>6:
        st.error(language_text(language,"每次最多六份文件。","Up to six documents per batch."))
        return None,{}
    raw=[(f.name,f.getvalue()) for f in files]
    try:
        prepared=prepare(raw)
        a,b,c=st.columns(3)
        a.metric(txt["documents"],len(prepared.documents))
        b.metric(txt["sections"],len(prepared.sections))
        c.metric(txt["calls"],len(prepared.call_groups))
        for doc in prepared.documents:
            st.caption(f"{doc.filename} · {doc.publication_date or 'Unknown date'}")
        if any(d.publication_date is None for d in prepared.documents):
            st.warning(txt["date_unverified"])
        with st.form("new_analysis_form"):
            model=st.text_input(txt["model"],value="")
            cap=st.number_input(txt["max_calls"],min_value=1,max_value=50,value=2,step=1)
            acknowledgement=st.checkbox(txt["pay_ack"])
            submitted=st.form_submit_button(txt["analyze"],type="primary")
        if submitted:
            if not acknowledgement:
                st.error(txt["pay_ack"])
            elif len(prepared.call_groups)>int(cap):
                st.error(f"{len(prepared.call_groups)} calls planned; cap is {cap}. No API calls made.")
            else:
                try:
                    with st.spinner(language_text(language,"正在擷取與驗證證據…","Extracting and validating evidence…")):
                        batch,diag=run(raw,OpenAIExtractor(model=model.strip() or None),max_calls=int(cap))
                    check=audit_batch(batch).model_dump(mode="json")
                    if check.get("blocked_ids"):
                        st.error(language_text(language,"存在阻擋性來源錯誤；結果不會加入正式研究檔案。","Blocked source evidence found. Result not saved."))
                    else:
                        st.session_state["visual_result"]=batch.model_dump(mode="json")
                        st.session_state["visual_hashes"]=[d.file_sha256 for d in prepared.documents]
                        st.success(txt["analysis_done"])
                except (ResearchError,OSError,ValueError) as exc:
                    st.error(str(exc))
        if st.session_state.get("visual_hashes")==[d.file_sha256 for d in prepared.documents] and st.session_state.get("visual_result"):
            batch=ResearchBatch.model_validate(st.session_state["visual_result"])
            return batch,audit_batch(batch).model_dump(mode="json")
    except (ResearchError,ValueError,OSError) as exc:
        st.error(str(exc))
    return None,{}


with st.sidebar:
    language_label=st.selectbox("Language / 語言",["繁體中文","English"],index=0)
    language="zh" if language_label=="繁體中文" else "en"
    txt=LANG[language]
    st.markdown(f"### {txt['data']}")
    mode=st.radio(txt["guide"],[txt["open"],txt["upload"]],label_visibility="collapsed")
    saved=cached_files() if mode==txt["open"] else []
    selected=None
    if saved:
        friendly={}
        for p in saved:
            try:
                doc=json.loads(p.read_text(encoding="utf-8"))
                b=set(i.get("bank_name","") for i in doc.get("initiatives",[]) if i.get("bank_name"))
                dates=sorted(d.get("publication_date") for d in doc.get("documents",[]) if d.get("publication_date"))
                bank=" / ".join(sorted(b)) or "Unknown"
                period=f"{dates[0][:4]}–{dates[-1][:4]}" if dates else "Unknown"
                friendly[p]=f"{bank}  ·  {period}  ·  {len(doc['evidence'])} " + ("筆證據" if language=="zh" else "items")
            except (ValueError,OSError,KeyError):
                friendly[p]=p.name
        selected=st.selectbox(txt["source"],saved,format_func=lambda p:friendly[p],key="selected_research_dataset")
        with st.expander(language_text(language,"檔案名稱（進階）","Technical filename")):
            st.code(selected.name)
    elif mode==txt["open"]:
        st.info(language_text(language,"output/ 尚未找到可用的研究結果。","No readable research results in output/."))
    st.divider()
    st.caption(language_text(language,
        "閱讀順序：總覽 → 時間軸 → 成果數據 → 原始證據。\n\n不需要開啟 JSON 檔案。",
        "Reading path: Overview → Timeline → Metrics → Source evidence.\n\nNo need to open a JSON file."))

st.markdown(f"<div class='hero'><div class='eyebrow'>BUAN 6399 · RESEARCH APPLICATION</div>"
            f"<h1>{esc(txt['title'])}</h1><p>{esc(txt['subtitle'])}</p></div>",unsafe_allow_html=True)

if mode==txt["open"] and selected:
    try:
        batch,audit,_diag=read_result(selected)
        render_results(batch,audit,language)
    except (OSError,ValueError) as exc:
        st.error(f"Unable to read research result: {exc}")
elif mode==txt["upload"]:
    batch,audit=uploader(language)
    if batch:
        st.divider()
        render_results(batch,audit,language)
