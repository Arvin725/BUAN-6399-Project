#!/usr/bin/env python3
"""BUAN6399 BankAI Research v0.2 — executive-facing Streamlit entry point.

Run from the project root: uv run streamlit run demo/research_workbench.py
No precomputed JSON is loaded. Historical research lives in SQLite.
The researcher review workflow is deliberately not exposed in this interface.
"""
from __future__ import annotations

import html
import json
import os
from datetime import datetime
import sys
from collections import Counter
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))

from dotenv import load_dotenv
from app_service import (
    AppError, DEFAULT_DB, approved_dataset, authorize_next_stage, dataset_csv,
    historical_candidates, initialize, job_info, list_jobs,
    result, start_worker, submit_job, recover_stale_job,
)
from research_pipeline import DEFAULT_MODEL, ResearchError, prepare

load_dotenv(ROOT / ".env", override=False)
st.set_page_config(page_title="BankAI Research | BUAN 6399", layout="wide",
                   initial_sidebar_state="expanded", page_icon="📊")

st.markdown("""<style>
:root {--ink:#1B2945;--sub:#62708B;--line:#E4E9F2;--accent:#564BC5;}
.stApp {background:#F5F7FC;}
.block-container {max-width:1500px; padding-top:1.45rem;}
[data-testid="stSidebar"] {background:#15213A;}
[data-testid="stSidebar"] * {color:#EAF0FE!important;}
[data-testid="stSidebar"] button, [data-testid="stSidebar"] [role="radiogroup"] label {border-radius:10px;}
h1,h2,h3 {color:#1D2C49; letter-spacing:-.025em;}
[data-testid="stMetric"] {border:1px solid #E0E7F0; background:#F5F8FE; padding:16px;border-radius:14px;}
[data-testid="stMetric"] * {color:#20314E !important;}
[data-testid="stVerticalBlockBorderWrapper"] {border-color:#E2E9F2!important;border-radius:14px!important;}
.stButton button[kind="primary"] {background:#5748C4;border-color:#5748C4;border-radius:10px;}
.stButton button {border-radius:10px;}
.bankai-banner {background:linear-gradient(115deg,#ffffff,#e2eafc);border:1px solid #dce5f5;border-radius:15px;padding:20px 23px;margin-bottom:15px;color:#1d2c49;}
.bankai-banner h1 {font-size:2rem;margin:0 0 9px;color:#1d2c49;}
.bankai-banner p {color:#516180;margin:0;}
small,.muted {color:#68758C;}
</style>""", unsafe_allow_html=True)

initialize(DEFAULT_DB)


def top(title: str, subtitle: str) -> None:
    st.markdown('<div class="bankai-banner"><h1>' + html.escape(title) +
                '</h1><p>' + html.escape(subtitle) + '</p></div>',
                unsafe_allow_html=True)


def navigate(where: str, job_id: str | None = None) -> None:
    st.session_state["navigation"] = where
    if job_id:
        st.session_state["active_job"] = job_id


def recent_jobs(limit: int = 7) -> None:
    jobs = list_jobs(limit=limit)
    if not jobs:
        st.info("目前沒有分析紀錄。請先上傳一份銀行公開文件。")
        return
    for job in jobs:
        with st.container(border=True):
            name = ", ".join(job["filenames"][:2])
            left, right = st.columns([5, 1], vertical_alignment="center")
            left.markdown("**" + html.escape(name) + "**")
            left.caption(status_text(job))
            if job["status"] in {"PRELIMINARY", "BLOCKED"}:
                right.button("查看結果", key="recent_view_" + job["job_id"],
                             on_click=navigate, args=("研究資料庫", job["job_id"]))
            else:
                right.button("查看進度", key="recent_progress_" + job["job_id"],
                             on_click=navigate, args=("分析新文件", job["job_id"]))


def home_page() -> None:
    top("銀行 AI 創新研究分析平台", "從公開文件追蹤 AI 承諾、部署與成果；無須準備既有 JSON，每項研究發現都可追溯來源。")
    jobs = list_jobs()
    finished = [j for j in jobs if j["status"] in {"PRELIMINARY", "BLOCKED"}]
    progress = [j for j in jobs if j["status"] not in {"PRELIMINARY", "BLOCKED"}]
    a, b, c = st.columns(3)
    a.metric("已保存研究", len(finished))
    b.metric("進行中／需續跑", len(progress))
    c.metric("正式核准承諾", len(approved_dataset()))
    st.button("＋ 分析新文件", type="primary", on_click=navigate, args=("分析新文件",))
    st.subheader("最近研究紀錄")
    recent_jobs()
    st.caption("所有研究結果由 SQLite 保存。初步 AI 分析不等於完成正式人工驗證。")



def status_text(job: dict) -> str:
    states = {"QUEUED":"排程中", "PREPARING":"準備中", "PREFLIGHT":"文件解析中",
              "ANALYZING":"AI 擷取中", "VALIDATING":"驗證中", "PAUSED":"已暫停，等待授權",
              "FAILED":"失敗", "PRELIMINARY":"初步分析完成", "BLOCKED":"驗證阻擋"}
    return (f"{states.get(job['status'],job['status'])} · 已完成 {job['completed_chunks']}/{job['total_chunks']} 區段"
            f" · API 嘗試 {job.get('api_attempts',0)}/{job.get('max_calls',0)}")


def select_job(label: str = "選擇分析紀錄", allowed_ids: set[str] | None = None) -> str | None:
    jobs = [j for j in list_jobs() if j["status"] in {"PRELIMINARY", "BLOCKED"}
            and (allowed_ids is None or j["job_id"] in allowed_ids)]
    if not jobs:
        st.info("目前沒有已完成的新分析。請先從『分析新文件』上傳一份資料。")
        return None
    names = {j["job_id"]: f"{', '.join(j['filenames'][:2])} · {datetime.fromisoformat(j['created_at']).astimezone().strftime('%Y-%m-%d %H:%M %Z')} · {j['status']}" for j in jobs}
    preferred = st.session_state.get("active_job")
    index = next((i for i,j in enumerate(jobs) if j["job_id"] == preferred),0)
    return st.selectbox(label, list(names), index=index, format_func=lambda i: names[i])


def file_preflight(files) -> None:
    try:
        prepared = prepare([(f.name,f.getvalue()) for f in files])
        c1,c2,c3 = st.columns(3)
        c1.metric("文件數", len(prepared.documents))
        c2.metric("文字區段", len(prepared.sections))
        c3.metric("預計 API 呼叫數", len(prepared.call_groups))
        if len(prepared.documents) > 1:
            for d in prepared.documents:
                count = sum(any(s.document_id == d.document_id for s in group)
                            for group in prepared.call_groups)
                st.caption(f"{d.filename}：涉及 {count} 個分析區段")
        for d in prepared.documents:
            if d.publication_date is None:
                st.warning(f"{d.filename}：未能確認官方發布日期；不能推定歷史關係。")
            if d.parser_status.value != "COMPLETE":
                st.warning(f"{d.filename}：文件涵蓋狀態為 {d.parser_status.value}，需留意未解析頁面。")
        return prepared
    except (ResearchError,ValueError) as exc:
        st.error(str(exc))
        return None


def new_page() -> None:
    top("分析新文件", "拖曳公開銀行公告、年報或申報文件；AI 自動辨識計畫、擷取證據並比對歷史紀錄。")
    st.caption("上傳文件 → AI 分析 → 原文查核 → 歷史比對 → 自動儲存研究結果。初步結果會標示資料限制。")
    left, right = st.columns([1.25,1],gap="large")
    with left:
        with st.container(border=True):
            st.subheader("01 · 文件上傳")
            files = st.file_uploader("PDF / HTML / MHTML / TXT（最多 6 份，每份 30 MB）",
                                      type=["pdf","html","htm","mhtml","mht","txt"],
                                      accept_multiple_files=True)
            with st.expander("進階設定（模型與 API 額度）"):
                model = st.text_input("AI 模型", value=os.getenv("OPENAI_MODEL", DEFAULT_MODEL),
                                      help="使用現成模型推論，不會進行模型訓練。")
                max_calls = st.number_input("本階段 API 嘗試額度", min_value=1, max_value=100, value=30, step=10,
                                             help="長文件分階段授權，完成區段會保存，不會略過內容。")
            ready = file_preflight(files) if files else None
            if ready:
                n = len(ready.call_groups)
                if n > int(max_calls):
                    st.info(f"共需分析 {n} 個區段。第一階段最多授權 {max_calls} 次 API 嘗試；"
                            f"預計尚有至少 {n-int(max_calls)} 個區段，需要之後手動續跑。"
                            "若 API 有失敗，嘗試次數可能多於區段數。")
                st.caption("提示：若只是確認功能，建議先單獨測試較短的新聞稿；年報可再另行測試。")
            acknowledged = st.checkbox("我確認上傳的是有權處理的公開資料，並了解呼叫 OpenAI API 會產生費用。")
            if st.button("開始 AI 分析", type="primary", width="stretch",
                         disabled=not (files and ready and acknowledged)):
                if not os.getenv("OPENAI_API_KEY"):
                    st.error("尚未在專案根目錄 .env 設定 OPENAI_API_KEY。")
                else:
                    try:
                        job_id = submit_job([(f.name,f.getvalue()) for f in files],
                                            model=model,max_calls=int(max_calls))
                        start_worker(job_id)
                        st.session_state["active_job"] = job_id
                        st.success("第一階段已送出。長文件在授權額度用完後會保留進度並暫停；重新整理頁面不會清除已完成的區段。")
                    except (AppError,OSError,ValueError) as exc:
                        st.error(str(exc))
    with right:
        with st.container(border=True):
            st.subheader("02 · 最新工作狀態")
            @st.fragment(run_every="3s")
            def live_jobs() -> None:
                jobs = list_jobs(limit=8)
                if not jobs:
                    st.caption("尚無分析工作。")
                    return
                for j in jobs[:5]:
                    st.write(f"**{', '.join(j['filenames'])}**")
                    st.caption(status_text(j))
                    if j["total_chunks"]:
                        st.progress(min(1.0,j["completed_chunks"]/j["total_chunks"]))
                    if j["status"] == "FAILED":
                        st.error(j["error_message"] or "分析失敗")
                        if j.get("api_attempts",0) < j.get("max_calls",0):
                            if st.button("從檢查點重試（使用剩餘授權）", key="retry_"+j["job_id"]):
                                try:
                                    start_worker(j["job_id"])
                                    st.info("正在重試。已完成的區段不會再次呼叫 API。")
                                except (AppError, OSError) as exc:
                                    st.error(str(exc))
                    if j["status"] in {"PAUSED", "FAILED"} and j.get("api_attempts",0) >= j.get("max_calls",0):
                        remaining = max(0, j["total_chunks"] - j["completed_chunks"])
                        st.warning(f"已用完本輪授權，剩餘 {remaining} 個未完成區段。"
                                   "尚未完成全份分析，也不會產出初步研究結論。")
                        max_extra = min(100, 300 - j["max_calls"])
                        if max_extra:
                            extra = st.number_input("追加授權 API 嘗試次數", min_value=1, max_value=max_extra,
                                                    value=min(30, max_extra), step=1,
                                                    key="extra_"+j["job_id"])
                            consent = st.checkbox("同意追加 API 使用額度並繼續分析",key="consent_"+j["job_id"])
                            if st.button("授權並繼續此工作", key="continue_"+j["job_id"],disabled=not consent):
                                try:
                                    authorize_next_stage(j["job_id"],int(extra))
                                    start_worker(j["job_id"])
                                    st.success("已新增授權，從先前成功的檢查點繼續。")
                                except (AppError, OSError, ValueError) as exc:
                                    st.error(str(exc))
                        else:
                            st.error("已達 300 次 API 嘗試的安全上限，需人工檢查工作設定。")
                    if j["status"] == "QUEUED":
                        if st.button("重新啟動排程中的工作",key="start_"+j["job_id"]):
                            try:
                                start_worker(j["job_id"])
                            except (AppError, OSError) as exc:
                                st.error(str(exc))
                    if j["status"] in {"PREPARING", "PREFLIGHT", "ANALYZING", "VALIDATING"}:
                        if st.button("檢查並恢復中斷的工作", key="stale_"+j["job_id"]):
                            if recover_stale_job(j["job_id"]):
                                st.warning("確認工作已逾時；請使用重試或追加授權操作。")
                            else:
                                st.info("目前工作尚未達逾時條件，或狀態已改變。")
                    if j["status"] == "BLOCKED":
                        st.warning("來源檢查發現阻擋性問題；未納入正式研究資料集。")
                    if j["status"] == "PRELIMINARY":
                        st.success("已儲存研究結果（初步分析）")
                    if j["status"] in {"PRELIMINARY", "BLOCKED"}:
                        st.button("開啟研究結果", key="open_finished_"+j["job_id"],
                                  on_click=navigate, args=("研究資料庫", j["job_id"]))
                    st.divider()
                st.caption("執行中可關閉此頁面；若分析工作被系統終止，已完成的分段仍保存於 SQLite。")
            live_jobs()
        with st.container(border=True):
            st.subheader("研究如何確保可追溯？")
            st.markdown("AI 結果連結原始引文與來源位置；系統另外檢查日期、數值與計畫歸屬。"
                        "歷史比對僅提出候選關聯，不會直接宣告投資成功。")


def batch_page(*, show_banner: bool = True, allowed_ids: set[str] | None = None) -> None:
    if show_banner:
        top("研究結果", "所有結果由 SQLite 載入；不讀取 output/ 中事先產生的 Research JSON。")
    else:
        st.subheader("研究結果與來源證據")
    job = select_job(allowed_ids=allowed_ids)
    if not job:
        return
    try:
        batch,audit,diagnostics = result(job)
    except (AppError,ValueError) as exc:
        st.error(str(exc)); return
    if audit["blocked_ids"]:
        st.error("此分析存在阻擋性稽核問題，不能批准進正式資料集。請查看『品質與限制』。")
    else:
        st.warning("PRELIMINARY · AI 的引文與分類尚非人工確認的研究結論。")
    docs = {d.document_id:d for d in batch.documents}
    initiatives = {i.initiative_id:i for i in batch.initiatives}
    sections = {s.section_id:s for s in batch.source_sections}
    metrics = sum(bool(e.metric_value) for e in batch.evidence)
    c1,c2,c3,c4 = st.columns(4)
    c1.metric("文件",len(batch.documents));c2.metric("AI 計畫",len(batch.initiatives))
    c3.metric("擷取證據",len(batch.evidence));c4.metric("含數值的證據",metrics)
    overview,evidence_tab,coding_tab,history_tab,quality_tab = st.tabs(
        ["分析總覽","擷取證據","承諾與編碼","歷史比對","來源與品質"])
    with overview:
        for i in batch.initiatives:
            with st.container(border=True):
                st.markdown(f"**{i.bank_name or '銀行未確認'} · {i.canonical_name}**")
                st.caption(f"候選計畫 · 來源歸屬狀態：{i.identity_status.value}")
        # Only source-supported, initiative-attributed evidence can be highlighted
        # as a potential AI initiative finding; generic banking KPIs are not outcomes.
        featured = [e for e in batch.evidence
                    if e.evidence_id not in set(audit["blocked_ids"])
                    and e.initiative_id is not None
                    and e.evidence_type.value not in {"CONTEXT", "AMBIGUOUS"}
                    and e.source_support_status.value in {"EXACT", "NORMALIZED_WHITESPACE"}
                    and e.product_attribution_status.value == "SUPPORTED"]
        st.markdown("#### 核心發現（具來源支持且可歸屬特定計畫）")
        if not featured:
            st.info("目前沒有通過來源與計畫歸屬檢查的核心發現。仍可在『擷取證據』檢視初步資料與限制。")
        for e in featured[:6]:
            init = initiatives.get(e.initiative_id)
            with st.container(border=True):
                st.markdown(f"**{init.canonical_name if init else '計畫待確認'} · {e.evidence_type.value}**")
                st.info(e.verbatim_quote)
                st.caption(f"來源：{docs[e.document_id].filename if e.document_id in docs else '未知文件'} · {e.source_locator}")
        if batch.evidence:
            st.markdown("#### 本批證據分類")
            st.bar_chart(pd.DataFrame(Counter(e.evidence_type.value for e in batch.evidence).items(),
                                      columns=["Type","Count"]).set_index("Type"))
        st.caption("數量是 AI 擷取紀錄，不代表已驗證成果。只有具明確產品歸屬與來源支持的內容才列為核心發現。")
    with evidence_tab:
        if not batch.evidence:
            st.info("尚未擷取到相關證據；請確認文件範圍、解析完整性與來源。")
        else:
            types = sorted(set(x.evidence_type.value for x in batch.evidence))
            kind = st.selectbox("篩選證據種類",["全部",*types])
            rows = [e for e in batch.evidence if kind=="全部" or e.evidence_type.value==kind]
            labels = {e.evidence_id:f"{e.evidence_type.value} · {e.verbatim_quote[:90]}" for e in rows}
            if rows:
                chosen = st.selectbox("選擇證據",list(labels),format_func=lambda x:labels[x])
                ev = next(e for e in rows if e.evidence_id==chosen)
                doc = docs.get(ev.document_id)
                sect = sections.get(ev.section_id)
                i = initiatives.get(ev.initiative_id)
                left,right=st.columns([1.05,1.0],gap="large")
                with left:
                    with st.container(border=True):
                        st.markdown("**研究擷取結果**")
                        st.write("**銀行／產品：**",f"{i.bank_name or 'Unknown'} / {i.canonical_name}" if i else "未確認")
                        st.write("**證據分類：**",ev.evidence_type.value)
                        st.write("**發布日期：**",str(ev.publication_date or "未知"))
                        st.write("**KPI：**",f"{ev.metric_name or '—'} / {ev.metric_value or '—'}")
                        st.write("**計量期間：**",ev.metric_period or "未知")
                        st.write("**計畫歸屬狀態：**",ev.product_attribution_status.value)
                        if ev.product_attribution_status.value != "SUPPORTED":
                            st.warning("這筆證據尚未確認歸屬於特定 AI 計畫；不得當作該計畫的成果。")
                        st.markdown("**AI 擷取的原始引文**")
                        st.info(ev.verbatim_quote)
                with right:
                    with st.container(border=True):
                        st.markdown("**原始文件與來源位置**")
                        st.write(doc.filename if doc else "Unknown document")
                        st.caption(ev.source_locator)
                        if doc and doc.source_url:
                            st.link_button("開啟來源網頁",doc.source_url)
                        if sect:
                            source_text=sect.text
                            quote=ev.verbatim_quote
                            pos=source_text.find(quote)
                            if pos>=0:
                                # Escape the non-quote segments before inserting the highlight.
                                before=html.escape(source_text[max(0,pos-320):pos])
                                after=html.escape(source_text[pos+len(quote):pos+len(quote)+320])
                                st.markdown('<div style="line-height:1.7;white-space:pre-wrap">'+before+'<mark>'+html.escape(quote)+'</mark>'+after+'</div>', unsafe_allow_html=True)
                                st.caption("來源為解析文字區段；目前不是 PDF 原頁同步定位。")
                            else:
                                st.error("引用與來源段落不相符")
                        else:
                            st.error("找不到來源段落")
                findings=[x for x in audit["findings"] if x["target_id"]==ev.evidence_id]
                if findings:
                    st.warning("需注意："+"；".join(x["code"] for x in findings))
    with coding_tab:
        by_evidence={e.evidence_id:e for e in batch.evidence}
        records=[]
        for c in batch.coding:
            ev=by_evidence[c.evidence_id]
            init=initiatives.get(ev.initiative_id)
            records.append({"Evidence ID":c.evidence_id,"Initiative":init.canonical_name if init else "Unknown",
                            "Specificity":c.specificity,"Success metric":c.success_metric,
                            "Timeframe":c.timeframe,"Rollout":c.rollout.value,
                            "Governance":c.governance,"Tracking":c.tracking,
                            "Outcome signal":c.outcome_signal.value})
        if records: st.dataframe(pd.DataFrame(records),hide_index=True,width="stretch")
        else: st.info("這批文件沒有可供編碼的未來承諾，不能強制創造 Commitment。")
    with history_tab:
        candidates=historical_candidates(job)
        st.caption("跨分析批次的相同銀行與計畫名稱 + 嚴格日期順序所產生的候選配對；不是已證明的成果。")
        if not candidates:
            st.info("目前沒有符合保守規則的歷史候選關聯。可能缺少舊文件、發布日期或可核對的產品名稱；不代表 AI 計畫失敗。")
        if candidates:
            titles={c["candidate_id"]:f"{c['initiative']} · {c['earlier_date']} → {c['later_date']}" for c in candidates}
            selected_id=st.selectbox("選擇跨文件候選關聯",list(titles),format_func=lambda c:titles[c])
            link=next(c for c in candidates if c["candidate_id"]==selected_id)
            col1,col2=st.columns(2)
            with col1:
                st.markdown("**較早文件的原文**")
                st.info(link["earlier_quote"])
            with col2:
                st.markdown("**後續文件的原文**")
                st.info(link["later_quote"])
            st.warning(link["limitation"])
            st.info("這是根據來源、計畫名稱及日期提出的候選關聯；仍需要後台研究人員確認，並非已證實成果。")
            with st.expander("下載研究技術資料（進階功能）"):
                st.download_button("匯出候選關聯 JSON",json.dumps(candidates,ensure_ascii=False,indent=2),
                                   file_name="history_candidates.json",mime="application/json")
    with quality_tab:
        st.write("**模型：**",job_info(job)["model"])
        st.write("**Pipeline：**",diagnostics.get("pipeline_version","未知"))
        st.write("**已完成分析區段：**",job_info(job)["completed_chunks"])
        st.write("**文件完整涵蓋嘗試：**",diagnostics.get("full_document_scan_attempted"))
        for d in batch.documents:
            st.write(f"{d.filename}: {d.parser_status.value}; publication={d.publication_date or 'UNKNOWN'}")
        if audit["findings"]:
            st.dataframe(pd.DataFrame(audit["findings"]),hide_index=True,width="stretch")
        if diagnostics.get("issues"):
            with st.expander("其他擷取問題"):
                st.json(diagnostics["issues"])
        st.caption("通過程式規則檢查不等於資料正確，只有正式人工核准的紀錄才能用於研究統計。")
        with st.expander("匯出技術研究資料（進階功能）"):
            st.download_button("下載結構化 JSON",batch.model_dump_json(indent=2),
                               file_name=f"{job}_research.json",mime="application/json")


def analysis_page() -> None:
    top("研究統計與分析", "正式統計僅使用經研究後台核准的承諾，避免混入未驗證資料。")
    rows=approved_dataset()
    c1,c2,c3=st.columns(3)
    c1.metric("核准承諾",len(rows))
    c2.metric("銀行數",len(set(r["bank"] for r in rows)))
    c3.metric("已核准的後續公開訊號",sum(r["outcome_status"]!="NOT_ASSESSED" for r in rows))
    if not rows:
        st.info("目前沒有完成後台研究核准的正式樣本。一般使用者可以查看初步結果，"
                "但不能把未核准資料當作正式統計結果。")
        return
    table=pd.DataFrame(rows)
    st.dataframe(table,hide_index=True,width="stretch")
    for col in ["goal_specificity","success_metric_stated","timeframe","rollout","governance_mentioned","tracking_mentioned"]:
        st.subheader(col.replace("_"," ").title())
        st.bar_chart(table[col].astype(str).value_counts())
    st.warning("已核准的關聯只代表有可追溯的後續公開揭露，不代表正面財務成果或 AI 導致改善。樣本數、觀測期間與負面／未觀測結果尚未獨立完成研究設計前，不計算成功率或因果分析。")
    st.download_button("匯出核准承諾 CSV", "\ufeff"+dataset_csv(rows),file_name="approved_commitments.csv",mime="text/csv")


def library_page() -> None:
    top("研究資料庫", "搜尋並重新開啟過去的研究紀錄；不必管理 output/ 裡的 JSON。")
    query = st.text_input("搜尋文件名稱", placeholder="例如：Wells Fargo、Annual Report")
    jobs = list_jobs()
    if query:
        jobs = [j for j in jobs if query.casefold() in " ".join(j["filenames"]).casefold()]
    st.caption(f"找到 {len(jobs)} 組研究／分析工作")
    if not jobs:
        st.info("沒有符合條件的紀錄。")
        return
    for j in jobs[:10]:
        with st.container(border=True):
            st.markdown("**" + html.escape(", ".join(j["filenames"][:2])) + "**")
            st.caption(status_text(j))
            if j["status"] in {"PRELIMINARY", "BLOCKED"}:
                st.button("開啟這份研究", key="library_" + j["job_id"],
                          on_click=navigate, args=("研究資料庫", j["job_id"]))
    st.divider()
    batch_page(show_banner=False, allowed_ids={j["job_id"] for j in jobs})


def comparison_page() -> None:
    top("跨文件比較", "查看同一銀行與 AI 計畫在不同公開文件中的候選關聯；不直接推論因果或 ROI。")
    job = select_job("選擇一份研究紀錄進行比對")
    if not job:
        return
    candidates = historical_candidates(job)
    a, b = st.columns(2)
    a.metric("候選關聯", len(candidates))
    b.metric("已證實的投資成功", "未評估")
    if not candidates:
        st.info("目前沒有符合保守規則的歷史候選關聯。可能缺少舊文件或發布日期，不代表計畫失敗。")
        return
    titles = {c["candidate_id"]: f"{c['initiative']} · {c['earlier_date']} → {c['later_date']}" for c in candidates}
    candidate_id = st.selectbox("比較兩份證據", list(titles), format_func=lambda k: titles[k])
    c = next(item for item in candidates if item["candidate_id"] == candidate_id)
    left, right = st.columns(2)
    with left:
        st.markdown("**較早的公開紀錄**")
        st.caption(c["earlier_date"] + " · " + c["earlier_type"])
        st.info(c["earlier_quote"])
    with right:
        st.markdown("**後續的公開紀錄**")
        st.caption(c["later_date"] + " · " + c["later_type"])
        st.info(c["later_quote"])
    st.warning("這只是候選關聯，尚待研究後台確認；不是已實現的投資成果。")
    st.caption(c["limitation"])


with st.sidebar:
    st.markdown("## BankAI Research")
    st.caption("AI × Banking Innovation Research")
    if "navigation" not in st.session_state:
        st.session_state["navigation"] = "分析新文件"
    selection = st.radio("工作區", ["首頁","分析新文件","研究資料庫","跨文件比較","研究統計與分析"],
                         key="navigation", label_visibility="collapsed")
    st.divider()
    st.caption("SQLite 自動儲存 · 原始文件可追溯")
    st.caption("所有 AI 分析先以初步結果呈現。")

if selection == "首頁":
    home_page()
elif selection == "分析新文件":
    new_page()
elif selection == "研究資料庫":
    library_page()
elif selection == "跨文件比較":
    comparison_page()
else:
    analysis_page()
