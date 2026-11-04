#!/usr/bin/env python3
"""BankAI Research Milestone 1 — source-grounded executive Streamlit workbench.

Run: uv run streamlit run demo/research_workbench.py --theme.base light
Only reads live SQLite research jobs, never precomputed output/*.json.
Researcher-only approvals are intentionally absent from this UI.
"""
from __future__ import annotations

import html
import os
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))

from app_service import (  # noqa: E402
    AppError, DEFAULT_DB, approved_dataset, authorize_next_stage, dataset_csv,
    historical_candidates, initialize, job_info, list_jobs, result,
    start_worker, submit_job, recover_stale_job,
    submit_repair, repair_info, list_repairs, start_repair_worker,
    retry_repair, authorize_repair_retry, recover_stale_repair, REPAIR_LIMIT,
)
from research_pipeline import DEFAULT_MODEL, ResearchError, prepare, publication_date as source_publication_date  # noqa: E402
from display_summaries import (  # noqa: E402
    DisplaySummaryError, attach_display_summaries, summarize_existing_job,
)
from executive_insights import build_executive_insights, brief_sentence  # noqa: E402
from research_quality import screen_extraction_gaps  # noqa: E402
from commitment_presenter import (  # noqa: E402
    TYPE_LABELS, audit_level, build_commitment_cards, build_other_progress,
    group_commitments_by_initiative,
    coding_labels, related_historical_links, render_summary, short_source,
    scope_classification, executive_promise,
    feature_title, initiative_description,
)

load_dotenv(ROOT / ".env", override=False)
st.set_page_config(page_title="BankAI Research", page_icon="🏦", layout="wide",
                   initial_sidebar_state="expanded")

# Styling is limited to layout, typography and supported visual surfaces.
# Do not hide error messages or rely on generated internal widget IDs.
st.markdown("""
<style>
:root {--navy:#17233D;--primary:#564AC8;--text:#263551;--soft:#F6F8FC;--line:#E2E8F3}
.stApp {background:#F6F8FC}
.block-container {max-width:1420px; padding-top:1.25rem; padding-bottom:3rem}
[data-testid="stSidebar"] {background:linear-gradient(#17243D,#121F35)}
[data-testid="stSidebar"] * {color:#EFF2FF!important}
[data-testid="stSidebar"] [role="radiogroup"] label {border-radius:10px;padding:6px 8px}
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) {background:#544BC1}
h1,h2,h3 {color:#20304D;letter-spacing:-.02em}
[data-testid="stMetric"] {background:#FFF;border:1px solid var(--line);border-radius:12px;padding:15px}
[data-testid="stMetric"] * {color:#20304D!important}
[data-testid="stVerticalBlockBorderWrapper"] {border-color:#E1E8F3!important;border-radius:15px!important}
.stButton button {border-radius:10px}
.stButton button[kind="primary"] {background:#5749C9;border-color:#5749C9}
.bankai-hero {background:linear-gradient(110deg,#fff,#e8efff);border:1px solid #DEE6F6;
  border-radius:15px;padding:23px 26px;margin:0 0 18px}
.bankai-hero h1 {margin:0 0 7px;font-size:1.85rem;color:#1F3050}
.bankai-hero p {color:#586985;margin:0}
.bankai-proof {border-left:3px solid #6B62CE;background:#fff;padding:12px 16px;
  margin-bottom:12px;border-radius:8px;color:#21324E}
.bankai-proof small {display:block;color:#697891;margin-top:8px}
.bankai-pill {display:inline-block;background:#E8EBFA;color:#343A83;padding:4px 11px;border-radius:9px;font-size:.82rem}
.bankai-section {color:#243456;font-weight:650;font-size:1.03rem}
.bankai-overview{background:#fff;border:1px solid #DEE6F0;border-radius:15px;padding:17px 20px;margin:8px 0 17px}
.bankai-overview h3{margin:0 0 7px;color:#1C2E4A;font-size:1.14rem}
.bankai-overview p{color:#354563;margin:0;font-size:.95rem;line-height:1.65}
.bankai-card-title{color:#1C2E4A;font-weight:700;font-size:1.06rem}
.bankai-soft{color:#52627C;font-size:.9rem}
/* Consistent light research canvas, readable headings and restrained hierarchy. */
[data-testid="stAppViewContainer"] {background:#F6F8FC}
[data-testid="stMainBlockContainer"] {color:#24344F}
[data-testid="stVerticalBlockBorderWrapper"] {background:#FFFFFF;box-shadow:0 2px 12px rgba(31,45,79,.035)}
[data-testid="stTabs"] button {font-weight:600}
.bankai-proof mark {background:#FFF0AC;color:#17243D;border-radius:3px;padding:1px 3px}
</style>""", unsafe_allow_html=True)

initialize(DEFAULT_DB)
NAV = ["工作台", "研究資料庫", "跨文件比較", "研究統計"]
FINISHED = {"PRELIMINARY", "BLOCKED"}
RUNNING = {"PREPARING", "PREFLIGHT", "ANALYZING", "VALIDATING", "QUEUED"}
STATE_LABEL = {
    "QUEUED":"等待開始", "PREPARING":"準備分析", "PREFLIGHT":"解析文件",
    "ANALYZING":"擷取證據", "VALIDATING":"檢查分析結果",
    "PAUSED":"已暫停，可續跑", "FAILED":"分析中斷，可重試",
    "PRELIMINARY":"初步分析完成", "BLOCKED":"已完成，但有重要品質問題",
}
TYPE_LABEL = {
    "COMMITMENT":"承諾與目標", "DEPLOYMENT":"部署進度", "CAPABILITY":"AI 功能",
    "ADOPTION":"採用與使用", "OPERATIONAL_OUTCOME":"營運成果",
    "FINANCIAL_OUTCOME":"財務成果", "CONTEXT":"背景資訊", "AMBIGUOUS":"待確認資訊",
}


def esc(value: object) -> str:
    return html.escape(str(value or ""))


def heading(title: str, subtitle: str) -> None:
    st.markdown(f'<div class="bankai-hero"><h1>{esc(title)}</h1>'
                f'<p>{esc(subtitle)}</p></div>', unsafe_allow_html=True)


def move(page: str, job_id: str | None = None) -> None:
    st.session_state["nav"] = page
    if job_id:
        st.session_state["active_job"] = job_id


def status_label(job: dict) -> str:
    return STATE_LABEL.get(job["status"], job["status"])


def job_title(job: dict) -> str:
    names = job.get("filenames", [])
    return ", ".join(names[:2]) or "未命名分析"


def date_label(value: str) -> str:
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return "日期未知"


def select_finished(*, key: str) -> str | None:
    jobs = [j for j in list_jobs() if j["status"] in FINISHED]
    if not jobs:
        st.info("目前沒有已完成的分析。先到工作台上傳一份文件即可開始。")
        return None
    job_ids = [j["job_id"] for j in jobs]
    active = st.session_state.get("active_job")
    index = job_ids.index(active) if active in job_ids else 0
    return st.selectbox("選擇研究紀錄", job_ids, index=index, key=f"{key}_{active}",
                        format_func=lambda jid: next(
                            f"{job_title(j)} · {date_label(j['created_at'])}"
                            for j in jobs if j["job_id"] == jid))


def render_job_progress(job: dict) -> None:
    state = job["status"]
    st.markdown(f"**{job_title(job)}**")
    total = int(job.get("total_chunks") or 0)
    done = int(job.get("completed_chunks") or 0)
    st.caption(f"{status_label(job)} · {date_label(job['created_at'])}")
    if total:
        st.progress(min(1., done/total), text=f"已分析 {done} / {total} 個區段")
    if state == "PRELIMINARY":
        st.success("初步分析完成，結果已自動保存。")
        if st.button("查看分析結果", key=f"go_result_{job['job_id']}"):
            st.session_state["active_job"] = job["job_id"]
            st.rerun()  # Full-app rerun: render the result panel below this fragment.
    elif state == "BLOCKED":
        st.warning("已保存結果，但有重要來源或一致性問題。請查看品質說明。")
        if st.button("查看問題與結果", key=f"go_blocked_{job['job_id']}"):
            st.session_state["active_job"] = job["job_id"]
            st.rerun()
    elif state == "PAUSED" or (state == "FAILED" and job.get("api_attempts",0) >= job.get("max_calls",0)):
        st.info("目前授權的 API 次數已用完，進度已保存；不會自動增加費用。")
        remaining = max(0, 300-int(job.get("max_calls") or 0))
        if remaining:
            extra = st.number_input("本次追加的 API 呼叫次數", 1, min(100,remaining),
                                    min(30,remaining), key=f"extra_{job['job_id']}")
            agree = st.checkbox("我同意追加這次 API 使用額度（可能產生費用）",
                                key=f"agree_{job['job_id']}")
            if st.button("授權並繼續", key=f"resume_{job['job_id']}", type="primary",disabled=not agree):
                try:
                    authorize_next_stage(job["job_id"], int(extra))
                    start_worker(job["job_id"])
                    st.rerun()
                except (AppError, OSError, ValueError) as exc:
                    st.error(str(exc))
        else:
            st.error("已達本工作的 API 授權安全上限；請先檢查工作設定。")
    elif state == "FAILED":
        st.error("分析在中途停止：" + str(job.get("error_message") or "未知錯誤"))
        if st.button("從已保存的進度重試", key=f"retry_{job['job_id']}"):
            try:
                start_worker(job["job_id"])
                st.rerun()
            except (AppError, OSError) as exc:
                st.error(str(exc))
    elif state == "QUEUED":
        if st.button("啟動分析", key=f"start_{job['job_id']}"):
            try:
                start_worker(job["job_id"])
                st.rerun()
            except (AppError, OSError) as exc:
                st.error(str(exc))
    elif state in RUNNING:
        with st.expander("分析似乎中斷？"):
            st.caption("只有在工作程序確實停止且逾時時才需要恢復；不要重複啟動正在執行的分析。")
            if st.button("檢查是否需要恢復", key=f"stale_{job['job_id']}"):
                if recover_stale_job(job["job_id"]):
                    st.warning("偵測到逾時的分析工作；現在可依狀態重試。")
                    st.rerun()
                else:
                    st.info("工作尚未達逾時條件，或目前狀態已更新。")


def preflight(files) -> tuple[object | None, str | None]:
    if not files:
        return None, None
    try:
        parsed = prepare([(f.name, f.getvalue()) for f in files])
    except (ResearchError, ValueError, OSError) as exc:
        return None, str(exc)
    return parsed, None


def upload_panel() -> None:
    with st.container(border=True):
        st.markdown('<div class="bankai-section">上傳文件，開始分析</div>',unsafe_allow_html=True)
        st.caption("支援 PDF、HTML、MHTML、TXT；最多 6 份，每份 30 MB。")
        uploads = st.file_uploader("拖曳文件到這裡，或點擊瀏覽",type=["pdf","html","htm","mhtml","mht","txt"],
                                   accept_multiple_files=True, label_visibility="collapsed")
        parsed, issue = preflight(uploads)
        if issue:
            st.error("文件無法解析：" + issue)
        if parsed:
            count = len(parsed.call_groups)
            st.caption(f"已選取 {len(parsed.documents)} 份文件 · 預計 {count} 個分析區段")
            cautions = []
            for d in parsed.documents:
                if not d.publication_date:
                    cautions.append(f"{d.filename}：無法確認發布日期，歷史配對將受限制")
                if d.parser_status.value != "COMPLETE":
                    cautions.append(f"{d.filename}：解析範圍為 {d.parser_status.value}，不能當作完整涵蓋")
            if cautions:
                st.warning("部分文件需要留意日期或解析完整性。")
                with st.expander("查看文件檢查詳情"):
                    for item in cautions: st.write("• " + item)
        with st.expander("進階設定（一般情況不需要修改）"):
            model = st.text_input("AI 模型",value=os.getenv("OPENAI_MODEL", DEFAULT_MODEL),
                                  help="使用現成模型做推論，不會重新訓練模型。")
            max_calls = st.number_input("單階段最多 API 嘗試次數", min_value=1,
                                        max_value=100, value=30, step=10,
                                        help="長文件到達上限後保留進度，需再次授權才會繼續。")
        if parsed and len(parsed.call_groups) > max_calls:
            st.info(f"這份工作預估 {len(parsed.call_groups)} 個區段。第一階段最多執行 {max_calls} 次 API 嘗試；"
                    "後續可以從已保存的進度繼續，不會自動追加費用。")
        agree = st.checkbox("我確認有權處理這些文件，且了解 AI API 可能產生費用。", key="upload_consent")
        if st.button("開始 AI 分析", type="primary",width="stretch",
                     disabled=not (uploads and parsed and agree)):
            if not os.getenv("OPENAI_API_KEY"):
                st.error("缺少 OPENAI_API_KEY；請在專案根目錄的 .env 設定。")
            else:
                try:
                    jid = submit_job([(f.name,f.getvalue()) for f in uploads],model=model,
                                     max_calls=int(max_calls))
                    start_worker(jid)
                    st.session_state["active_job"] = jid
                    st.rerun()
                except (AppError, OSError, ValueError) as exc:
                    st.error(str(exc))


def source_excerpt(section, quote: str) -> None:
    if section is None:
        st.warning("找不到原始文字區段，請勿直接採信這筆引用。")
        return
    source = section.text or ""
    idx = source.find(quote)
    if idx < 0:
        st.warning("引文與來源區段無法逐字對應。以下是解析後的來源文字片段。")
        st.text(source[:1200])
        return
    before = html.escape(source[max(0, idx-380):idx])
    mid = html.escape(quote)
    after = html.escape(source[idx+len(quote):idx+len(quote)+450])
    st.markdown('<div class="bankai-proof">' + before + '<mark>' + mid + '</mark>' + after + '</div>',
                unsafe_allow_html=True)
    st.caption("目前顯示解析後的原文，非 PDF 頁面上的同步定位。")


def safe_featured(batch, audit) -> list:
    blocked = set(audit.get("blocked_ids", []))
    return [ev for ev in batch.evidence if ev.evidence_id not in blocked
            and ev.initiative_id is not None
            and ev.evidence_type.value not in {"CONTEXT", "AMBIGUOUS"}
            and ev.source_support_status.value in {"EXACT", "NORMALIZED_WHITESPACE"}
            and ev.product_attribution_status.value == "SUPPORTED"]


def export_report(batch, audit) -> str:
    """User-readable, transparently preliminary markdown (no invented conclusions)."""
    docs = {d.document_id:d for d in batch.documents}
    initiatives = {i.initiative_id:i for i in batch.initiatives}
    lines = ["# BankAI 文件分析報告", "", "**狀態：AI 初步分析，尚非人工核准研究資料。**", "",
             f"文件數：{len(batch.documents)}；候選 AI 計畫數：{len(batch.initiatives)}；"
             f"擷取證據數：{len(batch.evidence)}", "", "## 涉及的文件"]
    for doc in batch.documents:
        lines.append(f"- {doc.filename}｜日期：{doc.publication_date or '未確認'}｜解析：{doc.parser_status.value}")
    lines.extend(["", "## 具來源支持、且可歸屬特定計畫的發現"])
    featured = safe_featured(batch,audit)
    if not featured:
        lines.append("- 本批沒有通過來源與產品歸屬檢查的核心發現。")
    for ev in featured:
        name = initiatives.get(ev.initiative_id)
        doc = docs.get(ev.document_id)
        description=getattr(ev,'display_summary',None)
        lines.append(f"### {name.canonical_name if name else '計畫未確認'} · {TYPE_LABEL.get(ev.evidence_type.value, ev.evidence_type.value)}")
        if description:
            lines.append(f"- 初步中文重點：{description}")
        lines.extend([f"- 原始引文：{ev.verbatim_quote}",
                      f"- 文件：{doc.filename if doc else '未知'}；位置：{ev.source_locator}", ""])
    lines.extend(["", "## 研究限制", "- AI 擷取與程式規則驗證，不等於獨立人工核准。",
                  "- 一般銀行營運或數位化 KPI 不應直接當成特定 AI 計畫的成果。",
                  "- 未找到後續成果不代表計畫失敗，也不代表投資報酬率為零。"])
    return "\n".join(lines).strip() + "\n"


def quality_label(value: str) -> str:
    return {"SOURCE_SUPPORTED":"來源與計畫歸屬已通過自動檢查",
            "NEEDS_REVIEW":"來源或歸屬待確認",
            "BLOCKED":"存在阻擋性查核問題"}.get(value,"待確認")


def show_commitment_details(card: dict, sections: dict, documents: dict, links: list[dict]) -> None:
    """Show researched facts only, with source navigation and explicit limitations."""
    ev = card['evidence']
    code = card['coding']
    st.divider()
    st.subheader(f"承諾詳情｜{card['feature_title']}")
    st.caption(f"{card['bank']} · {card['date']} · {quality_label(card['quality'])}")
    with st.container(border=True):
        st.markdown("**承諾目標**")
        st.write(card['feature_title'])
        st.caption('AI 初步摘要，須以原文核對。' if card['feature_origin'] == 'AI_DISPLAY_SUMMARY'
                   else ('依原文關鍵詞產生的導覽標題，並非人工驗證結論。'
                         if card['feature_origin'] == 'SOURCE_PATTERN'
                         else '原文短摘，尚未取得可靠中文摘要；請查看完整來源。'))
        st.markdown("**研究編碼（初步）**")
        attributes=coding_labels(code)
        for group in (attributes[:3], attributes[3:]):
            cols=st.columns(len(group))
            for col,(label,value) in zip(cols,group):
                with col:
                    st.caption(label)
                    st.write("**"+str(value)+"**")
        if code is not None:
            with st.expander("為什麼這樣編碼？"):
                st.write(code.coding_rationale)
                st.caption("這是 AI 提出的編碼理由，尚未經人工核准。")
        with st.expander("查看完整原始承諾與出處"):
            doc=card['document']
            st.caption(f"{doc.filename if doc else '未知文件'} · {ev.source_locator}")
            st.info(ev.verbatim_quote)
            source_excerpt(sections.get(ev.section_id),ev.verbatim_quote)
            if doc and doc.source_url:
                st.link_button("開啟官方來源",doc.source_url)
    related=related_historical_links(card,links)
    followups_by_id={e.evidence_id:e for e in card['followups']}
    st.markdown("#### 後續進度與可觀察成果")
    if related:
        st.caption("以下是跨文件候選關聯，不等於承諾完成、產生 ROI 或具備因果關係。")
        for link in related[:6]:
            with st.container(border=True):
                st.markdown(f"**{link.get('earlier_date','較早資料')} → {link.get('later_date','後續資料')}**")
                st.caption(TYPE_LABEL.get(link.get('later_type'),link.get('later_type','')))
                newer=followups_by_id.get(link.get('later_id'))
                if newer and newer.metric_value:
                    st.metric(newer.metric_name or "可觀察指標",newer.metric_value)
                    st.caption(f"觀察期間：{newer.metric_period or '未明訂'} · 請核對來源分母與單位")
                st.write(link.get('later_quote',''))
                if link.get('limitation'):
                    st.caption("研究限制："+link['limitation'])
        if len(related)>6: st.caption(f"另有 {len(related)-6} 組候選關聯可於歷史比較頁查看。")
    elif card['followups']:
        st.info("找到同一計畫的其他公開進度，但目前尚未建立符合研究規則的承諾—成果關聯。")
        for update in card['followups'][:5]:
            summary,is_ai=render_summary(update)
            with st.expander(f"{TYPE_LABEL.get(update.evidence_type.value,'後續資訊')}｜{short_source(summary,105)}"):
                st.write(summary)
                if update.metric_value:
                    st.markdown(f"**{update.metric_name or '公開指標'}：{update.metric_value}**")
                    st.caption(f"觀察期間：{update.metric_period or '未明訂'}；請確認該數值是否直接歸屬此計畫。")
                st.caption("AI 短摘要，原文如下。" if is_ai else "原文短摘，完整引文如下。")
                st.info(update.verbatim_quote)
                st.caption(update.source_locator)
    else:
        st.info("目前沒有擷取到可歸屬此計畫的後續進度。這不代表計畫未履行或失敗。")


def display_document_date(doc, source_sections) -> str:
    """Recover an official article dateline for display without editing SQLite.

    The inference is clearly marked as source-derived, not an approved research
    publication date. A 2025 reporting year is not silently used as a date.
    """
    if doc.publication_date:
        return str(doc.publication_date)
    for sec in source_sections:
        if sec.document_id != doc.document_id:
            continue
        if str(doc.file_type).casefold() not in {'pdf', 'txt'}:
            break
        found = source_publication_date(b'', '.' + str(doc.file_type).casefold(), sec.text)
        if found:
            return f"{found.isoformat()}（來源日期，待人工確認）"
        break
    return "待確認"


def render_findings(batch, audit, sections, documents, initiatives, jid: str, links: list[dict]) -> None:
    """One initiative per card, with individual promises shown only on request.

    Grouping changes the *presentation* only; all original Evidence and coding
    remain in SQLite, distinct commitments are never silently merged.
    """
    cards = build_commitment_cards(batch, audit)
    groups = group_commitments_by_initiative(cards)
    other = build_other_progress(batch, audit)
    st.markdown("### 計畫與承諾詳情")
    st.caption("同一項計畫只顯示一張卡片。展開後可選擇不同承諾、查看編碼與原始證據。")
    if not groups:
        st.info("目前尚未擷取到具體承諾。這不代表文件沒有相關計畫；請檢查其他進度和文件完整性。")
    for index, group in enumerate(groups, 1):
        promises = group['commitments']
        with st.container(border=True):
            a, b = st.columns([5, 1.5], gap="large", vertical_alignment="center")
            with a:
                st.markdown(f"#### {index:02d}　{esc(group['initiative'])}")
                st.caption(f"{group['bank']} · {group['scope']} · {len(promises)} 項不同承諾敘述")
                st.write(group['description'])
                st.markdown("**已公開的功能承諾**")
                for number, card in enumerate(promises[:6], 1):
                    st.write(f"{number}. {card['feature_title']}")
                if len(promises) > 6:
                    st.caption(f"還有 {len(promises)-6} 筆承諾可在詳情中查看。")
                if any(c['feature_origin'] == 'SOURCE_EXCERPT' for c in promises):
                    st.caption("部分舊紀錄缺少可核對的中文摘要，暫以原文短摘標示；不會虛構功能名稱。")
                linked_count = sum(len(related_historical_links(card, links)) for card in promises)
                if linked_count:
                    st.caption(f"有 {linked_count} 筆待審核的歷史候選關聯；不等於承諾已完成。")
                else:
                    st.caption("目前沒有形成可核對的跨文件承諾—成果關聯；請檢查是否有漏擷取。")
                if group['duplicates_hidden']:
                    st.caption(f"另有 {group['duplicates_hidden']} 筆原文完全相同的擷取紀錄已在畫面合併，原始資料沒有刪除。")
            with b:
                open_key = f"selected_group_{jid}"
                is_open = st.session_state.get(open_key) == group['id']
                if st.button("收合" if is_open else "查看承諾", key=f"initiative_{jid}_{index}",
                             type="secondary", width="stretch"):
                    st.session_state[open_key] = None if is_open else group['id']
                    st.rerun()
            if st.session_state.get(f"selected_group_{jid}") == group['id'] and promises:
                options = list(range(len(promises)))
                choice = st.selectbox(
                    "選擇要檢視的承諾敘述", options,
                    format_func=lambda idx: f"{idx+1:02d} · {promises[idx]['feature_title']}",
                    key=f"promise_selector_{jid}_{index}")
                selected = promises[choice]
                show_commitment_details(selected, sections, documents, links)
    if other:
        with st.expander(f"其他公開進度與 KPI · {len(other)} 筆（不代表承諾已達成）"):
            for item in other[:30]:
                with st.container(border=True):
                    st.markdown(f"**{esc(item['initiative'])}** · {item['kind']}")
                    st.write(item['summary'] if item['ai_summary'] else
                             f"原始引文短摘：{item['summary']}")
                    st.caption(f"{item['date']} · {quality_label(item['quality'])}")
                    with st.expander("查看來源"):
                        ev = item['evidence']
                        st.info(ev.verbatim_quote)
                        st.caption(f"{item['document'].filename if item['document'] else '來源未確認'} · {ev.source_locator}")


def render_executive_insights(batch, audit, links: list[dict]) -> None:
    """Executive-first reading experience, built only from validated citations."""
    brief = build_executive_insights(batch, audit, links)
    st.subheader("研究重點")
    st.write(brief_sentence(brief))
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("相關計畫", brief['initiatives'])
    m2.metric("承諾", brief['commitments'])
    m3.metric("部署與成果資訊", brief['progress'])
    m4.metric("歷史候選關聯", brief['links'])
    if brief['coverage_warning']:
        st.warning("部分文件解析不完整；此摘要只反映已成功擷取的內容。")
    if brief['date_warning']:
        st.caption("部分文件的正式發布日期尚未確認；研究時間軸可能只有年度精度。")
    if brief['unverified_evidence']:
        st.caption(f"另有 {brief['unverified_evidence']} 筆來源或計畫歸屬待確認的資料，未列入主要發現。")
    if not brief['items']:
        return
    st.markdown("### AI 與數位轉型計畫")
    st.caption("先看計畫與目前掌握的承諾，再按需查看公開進度和原始證據。"
               "候選關聯不代表承諾達成、財務報酬或因果效果。")
    labels = {'AI': 'AI 相關', 'DIGITAL': '數位轉型（不等同 AI）', 'UNDETERMINED': '領域待確認'}
    for item in brief['items']:
        with st.container(border=True):
            name = item['title']
            st.markdown(f"#### {name}")
            st.caption(f"{item['bank']} · {labels[item['scope']]}")
            st.write(item['description'])
            promises = item['commitments']
            outcomes = item['progress']
            if promises:
                st.markdown("**公開承諾**")
                for index, record in enumerate(promises[:6], 1):
                    st.write(f"{index}. {record['feature_title']}")
                if len(promises) > 6:
                    st.caption(f"另有 {len(promises)-6} 項承諾可以在詳情中查看。")
                if any(r['feature_origin'] == 'SOURCE_EXCERPT' for r in promises):
                    st.caption("部分內容仍以原文短摘呈現，因舊研究紀錄沒有可驗證的中文摘要。")
            else:
                st.caption("目前沒有從這批文件擷取到該計畫的原始承諾；以下僅是後續公開資訊。")
            if outcomes:
                st.markdown("**已公開的進度與成果訊號**")
                for record in outcomes[:3]:
                    caption = f"{record['type_label']} · {record['date']}"
                    if record['metric_value']:
                        metric = record['metric_name'] or record['type_label']
                        caption += f" · {metric}：{record['metric_value']}"
                        if record['metric_period']:
                            caption += f"（{record['metric_period']}）"
                    st.write(record['headline'])
                    st.caption(caption)
            if item['links']:
                st.info(f"發現 {len(item['links'])} 組跨文件候選關聯，尚待獨立審核；不能直接解讀為承諾已完成。")
            with st.expander("查看完整承諾、進展與來源證據"):
                for title, records in (("承諾", promises), ("進度／成果", outcomes)):
                    if records:
                        st.markdown(f"**{title}**")
                    for record in records:
                        st.markdown("**"+record['feature_title']+"**" if title == '承諾' else
                                    "**"+record['type_label']+"**")
                        if title != '承諾':
                            st.write(record['headline'])
                        if not record['is_chinese_summary']:
                            st.caption("舊研究紀錄尚無完整中文語意摘要；以下原始引文是權威依據。")
                        st.caption(f"{record['source_file']} · {record['source_locator']}")
                        st.info(record['quote'])
                        if record['source_url']:
                            st.link_button("開啟來源文件", record['source_url'])
                for link in item['links']:
                    st.markdown("**跨文件候選配對**")
                    st.caption(f"{link.get('earlier_date','日期未確認')} → {link.get('later_date','日期未確認')}")
                    st.write(link.get('earlier_quote',''))
                    st.write(link.get('later_quote',''))
                    st.caption("候選關聯尚非已核准的履行證明。")


def evidence_view(batch, audit, documents, initiatives, sections) -> None:
    if not batch.evidence:
        st.info("沒有擷取到相關證據，請檢查文件解析結果。")
        return
    types = sorted({e.evidence_type.value for e in batch.evidence})
    selected_type = st.selectbox("篩選證據類型",["全部",*types],
                                 format_func=lambda x:TYPE_LABEL.get(x,x))
    subset = [ev for ev in batch.evidence if selected_type=="全部" or ev.evidence_type.value==selected_type]
    if not subset:
        st.info("目前沒有符合篩選條件的證據。")
        return
    labels={ev.evidence_id:f"{TYPE_LABEL.get(ev.evidence_type.value,ev.evidence_type.value)}｜{ev.verbatim_quote[:88]}"
            for ev in subset}
    chosen=st.selectbox("選擇一筆發現", list(labels),format_func=lambda x: labels[x])
    ev=next(e for e in subset if e.evidence_id==chosen)
    init=initiatives.get(ev.initiative_id)
    doc=documents.get(ev.document_id)
    left,right=st.columns([1,1.1], gap="large")
    with left:
        with st.container(border=True):
            st.markdown("**擷取結果**")
            st.markdown(f"**分類：** {TYPE_LABEL.get(ev.evidence_type.value,ev.evidence_type.value)}")
            st.markdown(f"**AI 計畫：** {esc(init.canonical_name) if init else '未確認'}")
            st.markdown(f"**資料期間：** {esc(ev.metric_period) or '未知'}")
            if ev.metric_name or ev.metric_value:
                st.markdown(f"**KPI：** {esc(ev.metric_name) or '未標註'} · {esc(ev.metric_value) or '未提供'}")
            st.info(ev.verbatim_quote)
            if ev.product_attribution_status.value != "SUPPORTED":
                st.warning("計畫歸屬尚未確認；不可將這項數據視為特定 AI 計畫的成果。")
            if ev.evidence_id in set(audit.get("blocked_ids",[])):
                st.error("這筆證據存在阻擋性驗證問題。")
    with right:
        with st.container(border=True):
            st.markdown("**來源文件**")
            st.caption(f"{doc.filename if doc else '未知文件'} · {ev.source_locator}")
            source_excerpt(sections.get(ev.section_id), ev.verbatim_quote)
            if doc and doc.source_url:
                st.link_button("查看官方來源",doc.source_url)


def coding_view(batch, initiatives) -> None:
    evidence={ev.evidence_id:ev for ev in batch.evidence}
    rows=[]
    for code in batch.coding:
        ev=evidence.get(code.evidence_id)
        if ev is None: continue
        init=initiatives.get(ev.initiative_id)
        rows.append({"AI 計畫":init.canonical_name if init else "未確認",
                     "目標具體性":code.specificity,"成功指標":code.success_metric,
                     "時間範圍":code.timeframe,"推出方式":code.rollout.value,
                     "治理機制":code.governance,"追蹤機制":code.tracking,
                     "後續訊號":code.outcome_signal.value})
    if rows:
        st.dataframe(pd.DataFrame(rows),hide_index=True,width="stretch")
        st.caption("這些是 AI 初步編碼，尚未人工核准，不應直接用於正式統計推論。")
    else:
        st.info("本次未找到可以可靠進行承諾編碼的內容。")


def history_view(job_id: str) -> None:
    links=historical_candidates(job_id)
    st.caption("僅列出符合銀行、特定產品名稱與文件時間順序的候選關聯，不代表證實交付成果或 ROI。")
    if not links:
        batch, audit, _ = result(job_id)
        kinds = Counter(e.evidence_type.value for e in batch.evidence)
        st.info("目前尚未建立可供呈現的跨文件證據線索；這不表示原始文件之間沒有關聯，也不表示 AI 計畫失敗。")
        if len(batch.documents) == 1:
            st.caption("這筆分析只包含一份文件。若較早的官方公告尚未在本 App 完成分析並存入 SQLite，"
                       "系統無法從未分析的 data/ PDF 或舊 JSON 自行生成歷史證據。"
                       "請在工作台補充分析較早文件，再重新查看比較。")
        with st.expander("查看目前已取得的比對資料"):
            st.write(f"本次分析包含 {len(batch.documents)} 份文件、{len(batch.initiatives)} 個候選 AI 計畫。")
            st.write(f"已擷取原始承諾：{kinds.get('COMMITMENT', 0)} 筆；後續部署／採用／成果："
                     f"{sum(kinds.get(x, 0) for x in ('DEPLOYMENT','ADOPTION','OPERATIONAL_OUTCOME','FINANCIAL_OUTCOME'))} 筆。")
            for doc in batch.documents:
                st.caption(f"{doc.filename}｜發布日：{display_document_date(doc, batch.source_sections)}｜解析：{doc.parser_status.value}")
            st.caption("比對依賴已儲存的 AI 擷取證據。若相關原文沒有被擷取，僅更新比對規則不會自行補出證據；"
                       "需在研究證據頁確認是否漏抓，必要時才重新分析。")
        return
    # Keep candidate IDs as option values. Labels are grounded in *what*
    # is compared, rather than repeating the product and dates for every row.
    titles = {x['candidate_id']: (
        f"{x.get('display_label') or x['initiative']}｜{x['earlier_date']} → {x['later_date']}")
        for x in links}
    chosen=st.selectbox("選擇一組歷史關聯",list(titles),format_func=lambda k:titles[k],
                        key=f"history_pair_{job_id}")
    hit=next(x for x in links if x["candidate_id"]==chosen)
    st.markdown(f"**比較內容：{hit.get('display_label', hit['initiative'])}**")
    st.caption(f"{hit.get('earlier_document','較早文件')} → {hit.get('later_document','後續文件')}")
    a,b=st.columns(2,gap="large")
    with a:
        st.markdown("**較早文件**")
        st.caption(f"{hit['earlier_date']} · {TYPE_LABEL.get(hit['earlier_type'],hit['earlier_type'])}")
        st.info(hit["earlier_quote"])
    with b:
        st.markdown("**後續文件**")
        st.caption(f"{hit['later_date']} · {TYPE_LABEL.get(hit['later_type'],hit['later_type'])}")
        st.info(hit["later_quote"])
    if hit.get('temporal_basis') == 'YEAR_LEVEL':
        st.caption("時間比較使用文件中的明確觀察年度；尚未確認其中一份文件的完整發布日期。")
    if hit.get('same_upload'):
        st.caption("這兩段證據來自同一次上傳的不同文件。")
    st.warning("這是待查核的後續證據線索，尚未經研究人員核准；不等於承諾如期實現或產生財務效益。")
    if hit.get("limitation"):
        st.caption(hit["limitation"])



def render_targeted_repair(job_id: str, recall_screen: dict) -> None:
    """Optional recovery of missed evidence; keep this out of executive summary."""
    repairs = list_repairs(job_id)
    latest = repairs[0] if repairs else None
    if latest:
        current = latest["status"]
        if current in {"QUEUED", "RUNNING"}:
            st.info(f"針對性補抓進行中：已完成 {latest['completed_sections']} / "
                    f"{len(latest['section_ids'])} 個段落。原始研究不會被覆蓋。")
            if st.button("重新整理補抓進度", key=f"refresh_repair_{job_id}"):
                st.rerun()
            with st.expander("補抓程序似乎中斷？"):
                st.caption("只有程序超過 10 分鐘未更新時，才將它標記為可重試。")
                if st.button("檢查是否需要恢復", key=f"repair_stale_{job_id}"):
                    if recover_stale_repair(latest["repair_id"]):
                        st.rerun()
                    else:
                        st.info("目前未達恢復條件。")
            return
        if current == "COMPLETE":
            st.success(f"補抓已完成：新增 {latest['new_evidence']} 筆初步證據。"
                       "已建立新研究版本；原始結果與 API 回覆均保留。")
        elif current == "NO_NEW_EVIDENCE":
            st.info("補抓已完成，但沒有找到符合既有驗證規則的新證據；"
                    "不會把這視為計畫沒有成果。")
        elif current == "FAILED":
            st.error("上一輪補抓中斷：" + str(latest.get("error_message") or "未知錯誤"))
            if (latest["api_attempts"] < latest["max_calls"] or
                    latest.get("cached_sections") == len(latest["section_ids"])):
                if st.button("沿用已保存段落重試", key=f"repair_retry_{job_id}"):
                    try:
                        retry_repair(latest["repair_id"])
                        start_repair_worker(latest["repair_id"])
                        st.rerun()
                    except (AppError, OSError) as exc:
                        st.error(str(exc))
            else:
                with st.expander("這次補抓額度已用完（需再次授權）"):
                    st.caption("額外呼叫會產生 API 費用，已成功的段落不會重跑。")
                    agree = st.checkbox("我同意追加 1 次 API 呼叫額度",
                                        key=f"repair_retry_agree_{job_id}")
                    if st.button("授權並重試", key=f"repair_authorize_{job_id}",
                                 disabled=not agree):
                        try:
                            authorize_repair_retry(latest["repair_id"], 1)
                            start_repair_worker(latest["repair_id"])
                            st.rerun()
                        except (AppError, OSError) as exc:
                            st.error(str(exc))
    cues = recall_screen.get("potential_gaps", [])
    if not cues:
        st.caption("目前沒有新的優先補抓線索；不代表文件完全沒有漏抓。")
        return
    # A section is one atomic, source-grounded request; multiple cues inside
    # a single section must never silently create multiple paid calls.
    items = {}
    for cue in cues:
        items.setdefault(cue["section_id"], cue)
    options = list(items)
    with st.expander("選擇性補抓疑似遺漏段落（需授權 API 費用）", expanded=False):
        st.caption("原始文件不會重新分析；最多選 5 個來源區段，每個區段預計 1 次 API 呼叫。"
                   "補抓結果仍須通過來源與歸屬驗證，不會自動變成正式研究結論。")
        selected = st.multiselect(
            "選擇需要補抓的內容", options,
            default=[],
            format_func=lambda sid: (
                f"{items[sid]['initiative'] or '未命名 AI 計畫'} · "
                f"{items[sid]['source_locator']} · {items[sid]['excerpt'][:90]}"
            ), max_selections=REPAIR_LIMIT, key=f"repair_select_{job_id}",
        )
        if selected:
            st.caption(f"本次預計至多 {len(selected)} 次 API 呼叫，僅處理所選來源區段。")
        consent = st.checkbox("我同意本次補抓產生額外 API 費用",
                              key=f"repair_consent_{job_id}")
        if st.button("開始選擇性補抓", type="primary", key=f"repair_run_{job_id}",
                     disabled=not selected or not consent):
            try:
                new_id = submit_repair(job_id, selected)
                start_repair_worker(new_id)
                st.rerun()
            except (AppError, OSError, ValueError) as exc:
                st.error("無法啟動選擇性補抓：" + str(exc))

def show_result(jid: str) -> None:
    try:
        batch,audit,diagnostics=result(jid)
    except (AppError,ValueError) as exc:
        st.error("讀取研究結果失敗：" + str(exc))
        return
    # The stored ResearchBatch is never mutated on disk; cached presentation
    # summaries are attached to this in-memory copy only.
    attach_display_summaries(batch,jid)
    st.divider()
    st.markdown("## 研究結果")
    # Older research runs did not generate one-line summaries. Offer exactly
    # one explicit, opt-in API request; never re-run the 84 source chunks.
    remaining=[ev for ev in batch.evidence if ev.initiative_id
               and ev.evidence_type.value in {'COMMITMENT','DEPLOYMENT','CAPABILITY','ADOPTION',
                   'OPERATIONAL_OUTCOME','FINANCIAL_OUTCOME'}
               and not ev.display_summary]
    if remaining:
        st.warning("這份舊紀錄尚缺可直接閱讀的中文分析摘要；目前的通用句子不是研究結論。"
                   "可以只整理現有擷取結果，無需重新分析原始 PDF。")
        with st.expander("整理舊紀錄成中文重點（需要你同意額外 API 費用）", expanded=True):
            st.caption("只針對已擷取的最多 30 筆承諾與成果，進行一次 AI 摘要呼叫並儲存在 SQLite。"
                       "**這不會找回原本漏抓的資訊，也不會把摘要升級成已驗證研究。**")
            if st.button("同意一次 API 呼叫，產生中文研究摘要",key=f"translate_{jid}"):
                with st.spinner("正在整理中文重點..."):
                    try:
                        amount=summarize_existing_job(jid,batch,job_info(jid)['model'])
                        st.success(f"已儲存 {amount} 筆摘要，重新載入結果即可看到。")
                        st.rerun()
                    except DisplaySummaryError as exc:
                        st.error(str(exc))
    # Read-only recall screening also works on previously saved v0.6 batches.
    # It never mutates their original evidence or makes an API request.
    from research_quality import screen_extraction_gaps
    recall_screen = screen_extraction_gaps(batch)
    has_blocks=bool(audit.get("blocked_ids"))
    if has_blocks:
        st.error("初步結果存在重要品質問題；請勿用作已驗證的研究結論。")
    else:
        st.info("AI 初步分析完成。來源查核與計畫歸屬均以程式規則檢查；不等於人工核准。")
    named_cues = [c for c in recall_screen["potential_gaps"] if c["initiative"]]
    if named_cues:
        st.warning(f"完整性檢查發現 {len(named_cues)} 段可能尚未擷取的計畫相關敘述。"
                   "請到「品質與匯出」查看原始位置；這些線索尚不是研究結論。")
    documents={d.document_id:d for d in batch.documents}
    initiatives={i.initiative_id:i for i in batch.initiatives}
    sections={s.section_id:s for s in batch.source_sections}
    links=historical_candidates(jid)
    promises=build_commitment_cards(batch,audit)
    progress=build_other_progress(batch,audit)
    tabs=st.tabs(["研究總覽","承諾詳情","來源與編碼","歷史比較","品質與匯出"])
    with tabs[0]:
        render_executive_insights(batch,audit,links)
    with tabs[1]:
        render_findings(batch,audit,sections,documents,initiatives,jid,links)
    with tabs[2]:
        evidence_view(batch,audit,documents,initiatives,sections)
        with st.expander("查看完整研究編碼"):
            coding_view(batch,initiatives)
    with tabs[3]:
        history_view(jid)
    with tabs[4]:
        st.markdown("**資料品質與限制**")
        if recall_screen["potential_gaps"]:
            with st.expander(f"可能遺漏的原始段落 · {recall_screen['shown']} 筆待查核線索", expanded=False):
                st.caption("獨立掃描原始文件，找出可能未被 AI 擷取的關鍵敘述。"
                           "這些不是確認的研究證據，也不會自動列入結論；"
                           "同時不代表已找出所有漏抓項目。")
                for cue in recall_screen["potential_gaps"]:
                    with st.container(border=True):
                        st.markdown("**" + esc(cue["initiative"] or "未辨識計畫") + "**")
                        st.caption(f"{cue['document']} · {cue['source_locator']} · {cue['signal']}")
                        st.write(cue["excerpt"])
                if recall_screen["capped"]:
                    st.caption("僅顯示優先線索；其他潛在段落未全部列出。")

        render_targeted_repair(jid, recall_screen)
        for doc in batch.documents:
            line=f"{doc.filename}｜發布日期：{display_document_date(doc, batch.source_sections)}｜解析：{doc.parser_status.value}"
            if doc.parser_status.value != "COMPLETE" or not doc.publication_date:
                st.warning(line)
            else:
                st.caption(line)
        st.write(f"自動驗證發現：{len(audit.get('findings',[]))} 項；阻擋性項目：{len(audit.get('blocked_ids',[]))} 項。")
        st.caption("文件解析、來源引文、特定 AI 計畫的數值歸屬，都可能有尚未查明的限制。")
        st.download_button("下載初步研究報告 (.md)", export_report(batch,audit),
                           file_name=f"bankai_report_{jid}.md",mime="text/markdown",
                           key=f"download_{jid}")
        with st.expander("查看技術資訊"):
            job=job_info(jid)
            st.write(f"模型：{job['model']} · 已完成區段：{job['completed_chunks']}/{job['total_chunks']}")
            st.write("Pipeline 版本：",diagnostics.get("pipeline_version","未知"))
            if audit.get("findings"):
                st.dataframe(pd.DataFrame(audit["findings"]),hide_index=True,width="stretch")


def workbench() -> None:
    heading("銀行 AI 研究工作台","上傳陌生文件 → 查看承諾清單 → 點選承諾詳情與來源。")
    col1,col2=st.columns([1.4,.9], gap="large")
    with col1:
        upload_panel()
    with col2:
        with st.container(border=True):
            st.markdown('<div class="bankai-section">分析進度與最近紀錄</div>',unsafe_allow_html=True)
            jobs=list_jobs(limit=15)
            if not jobs:
                st.caption("還沒有分析紀錄。先從左邊上傳第一份文件。")
            else:
                active=st.session_state.get("active_job")
                indexes=[j["job_id"] for j in jobs]
                choice=st.selectbox("查看工作",indexes,
                                     index=indexes.index(active) if active in indexes else 0,
                                     key=f"work_choice_{active}",
                                     format_func=lambda jid:next(job_title(j) for j in jobs if j["job_id"]==jid))
                st.session_state["active_job"] = choice
                target=next(j for j in jobs if j["job_id"]==choice)
                @st.fragment(run_every="3s")
                def progress_fragment(jid: str) -> None:
                    latest=job_info(jid)
                    current={"job_id":jid,"filenames":[x.get("original_name",x["name"]) for x in latest["files"]],
                             **latest}
                    render_job_progress(current)
                progress_fragment(choice)
    active=st.session_state.get("active_job")
    if active:
        current=job_info(active)
        if current["status"] in FINISHED:
            show_result(active)
        else:
            st.caption("分析工作會自動保存進度。完成後，研究結果會顯示在這裡；無需重新上傳文件。")


def library_page() -> None:
    heading("研究資料庫","搜尋已保存的文件及分析紀錄，點一下就能重新開啟結果。")
    query=st.text_input("搜尋文件名稱",placeholder="例如 Wells Fargo、Annual Report")
    statuses=st.selectbox("工作狀態",["全部","已完成","進行中／待處理"])
    jobs=list_jobs(limit=1000)
    if query.strip():
        jobs=[j for j in jobs if query.casefold() in job_title(j).casefold()]
    if statuses=="已完成":
        jobs=[j for j in jobs if j["status"] in FINISHED]
    elif statuses=="進行中／待處理":
        jobs=[j for j in jobs if j["status"] not in FINISHED]
    st.caption(f"找到 {len(jobs)} 筆分析紀錄")
    if not jobs:
        st.info("找不到符合的分析紀錄。")
        return
    for j in jobs[:40]:
        with st.container(border=True):
            a,b=st.columns([4,1],vertical_alignment="center")
            with a:
                st.markdown("**"+esc(job_title(j))+"**")
                st.caption(f"{date_label(j['created_at'])} · {status_label(j)}")
            with b:
                st.button("開啟",key=f"lib_open_{j['job_id']}",width="stretch",
                          on_click=move,args=("工作台",j["job_id"]))


def comparison_page() -> None:
    heading("跨文件比較","查看同一銀行與 AI 計畫在不同時間的公開證據。")
    jid=select_finished(key="compare")
    if not jid:return
    history_view(jid)


def statistics_page() -> None:
    heading("研究統計與分析","僅使用已核准的研究資料；初步 AI 擷取不會混入正式統計。")
    rows=approved_dataset()
    a,b,c=st.columns(3)
    a.metric("核准承諾",len(rows))
    b.metric("涵蓋銀行",len({r["bank"] for r in rows}))
    c.metric("具有後續公開訊號",sum(r["outcome_status"] != "NOT_ASSESSED" for r in rows))
    if not rows:
        st.info("目前尚未建立足夠的正式核准樣本。可以先使用工作台分析新文件；"
                "正式關聯研究需要獨立研究後台完成資料審核。")
        return
    data=pd.DataFrame(rows)
    with st.expander("查看正式研究資料"):
        st.dataframe(data,hide_index=True,width="stretch")
    fields=[("goal_specificity","目標具體性"),("success_metric_stated","事先明訂成功指標"),
            ("timeframe","時間範圍"),("rollout","推出方式"),
            ("governance_mentioned","治理機制"),("tracking_mentioned","追蹤機制")]
    selected=st.selectbox("比較哪一項承諾特徵？",[x[0] for x in fields],
                          format_func=lambda k:dict(fields)[k])
    st.bar_chart(data[selected].astype(str).value_counts())
    st.warning("這些公開訊號不代表正面 ROI 或因果效應；樣本過少或缺乏明確 Outcome 定義時，不推論成功率。")
    st.download_button("匯出已核准資料 CSV","\ufeff"+dataset_csv(rows),
                       file_name="approved_commitments.csv",mime="text/csv")


with st.sidebar:
    st.markdown("## BankAI Research")
    st.caption("AI × Banking Innovation")
    if "nav" not in st.session_state:
        st.session_state["nav"]="工作台"
    page=st.radio("主選單",NAV,key="nav",label_visibility="collapsed")
    st.divider()
    st.caption("分析自動保存 · 引文可查核")
    st.caption("AI 初步分析不等於正式研究核准")

if page=="工作台":
    workbench()
elif page=="研究資料庫":
    library_page()
elif page=="跨文件比較":
    comparison_page()
else:
    statistics_page()
