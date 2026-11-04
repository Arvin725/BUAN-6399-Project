"""Source-grounded, initiative-first executive analysis.

Pure presentation layer: never rewrites evidence, invents causality, or calls an API.
It presents commitments, subsequent observations and *candidate* cross-file links
at the initiative level rather than treating raw PDF excerpts as a report.
"""
from __future__ import annotations

from collections import defaultdict
import re
from typing import Any

from app_service import _product_is_named

from commitment_presenter import (
    audit_level, enum_value, render_summary, scope_classification, short_source,
    feature_title, initiative_description,
)

OUTCOMES = {"DEPLOYMENT", "CAPABILITY", "ADOPTION", "OPERATIONAL_OUTCOME", "FINANCIAL_OUTCOME"}
OUTCOME_LABEL = {
    "DEPLOYMENT": "部署進度", "CAPABILITY": "公開功能", "ADOPTION": "使用與採用",
    "OPERATIONAL_OUTCOME": "營運成果", "FINANCIAL_OUTCOME": "財務成果",
}


def _date(ev: Any, doc: Any) -> str:
    for key in ('observation_period_end', 'event_date', 'publication_date'):
        val = getattr(ev, key, None)
        if val:
            return str(val)
    if doc is not None and getattr(doc, 'publication_date', None):
        return str(doc.publication_date)
    return '日期未確認'


def _identity(initiative: Any) -> str:
    return (initiative.bank_name or '銀行未確認').strip() + ' · ' + initiative.canonical_name.strip()


def _is_supported(ev: Any, blocked: set[str]) -> bool:
    return audit_level(ev, blocked) == 'SOURCE_SUPPORTED'


def short_chinese_headline(ev: Any, name: str, summary: str, has_ai_summary: bool) -> str:
    """Do not make untranslated source text the main executive finding.

    For legacy jobs without LLM-generated display summaries, only synthesize
    conservative stage/metric templates, never ungrounded purposes or ROI.
    """
    if has_ai_summary:
        return summary
    kind = enum_value(ev.evidence_type)
    quote = str(ev.verbatim_quote or '')
    if kind == 'COMMITMENT':
        if re.search(r'\b(?:will|plans? to|set to|intend(?:s)? to)\b[^.]{0,120}\bpilot\b', quote, re.I):
            return f'文件提出「{name}」的試辦計畫；詳細目標與範圍請查核原文。'
        if re.search(r'\b(?:will|plans? to|set to|intend(?:s)? to)\b[^.]{0,150}\b(?:launch|roll out|deploy|introduce)\b', quote, re.I):
            return f'文件提出推出或部署「{name}」的計畫；具體時程請查核原文。'
        return f'文件提出「{name}」的未來行動承諾；細節請查核來源。'
    label = OUTCOME_LABEL.get(kind, '其他公開資訊')
    if ev.metric_value:
        metric = ev.metric_name or '公開指標'
        time = f'（{ev.metric_period}）' if ev.metric_period else ''
        return f'文件披露「{name}」的{label}指標：{metric} {ev.metric_value}{time}。'
    return f'文件披露「{name}」的{label}資訊；詳細內容可展開查核。'


def build_executive_insights(batch: Any, audit: dict, links: list[dict]) -> dict:
    """Only source-supported evidence gets headline status.

    All link descriptions remain candidate-only; evidence without a verified
    initiative attribution goes in the quality backlog, not into success KPIs.
    """
    blocked = set(audit.get('blocked_ids', []))
    docs = {x.document_id: x for x in batch.documents}
    initiatives = {x.initiative_id: x for x in batch.initiatives}
    collected = defaultdict(list)
    backlog = 0
    for ev in batch.evidence:
        init = initiatives.get(ev.initiative_id)
        if init is None or enum_value(ev.evidence_type) not in (OUTCOMES | {'COMMITMENT'}):
            continue
        # A bank-wide KPI in the same paragraph as an AI project is not
        # necessarily attributable to that project. For headline quantitative
        # outcomes require the initiative itself to be explicitly identified
        # in the quoted evidence, after removing the bank name.
        if (not _is_supported(ev, blocked) or
                (enum_value(ev.evidence_type) in OUTCOMES and ev.metric_value
                 and not _product_is_named(ev.verbatim_quote, init))):
            backlog += 1
            continue
        collected[ev.initiative_id].append(ev)

    items = []
    used_links = set()
    for init_id, evidence in collected.items():
        init = initiatives[init_id]
        promises = [ev for ev in evidence if enum_value(ev.evidence_type) == 'COMMITMENT']
        progress = [ev for ev in evidence if enum_value(ev.evidence_type) in OUTCOMES]
        if not promises and not progress:
            continue
        # Scope is based on the initiative and *its* actual quoted evidence.
        # Classifications are provisional and never replace researcher approval.
        scopes = [scope_classification(init.canonical_name, ev.verbatim_quote)[1] for ev in evidence]
        scope = 'AI' if 'AI' in scopes else ('DIGITAL' if 'DIGITAL' in scopes else 'UNDETERMINED')
        primary = promises[0] if promises else progress[0]
        related = []
        local_ids = {ev.evidence_id for ev in evidence}
        for link in links:
            if link.get('status') != 'CANDIDATE_NEEDS_REVIEW':
                continue
            # Exact evidence-ID checks, rather than assuming same bank is same initiative.
            if link.get('earlier_id') in local_ids or link.get('later_id') in local_ids:
                key = link.get('candidate_id')
                if key and key not in used_links:
                    related.append(link)
                    used_links.add(key)
        def evidence_record(ev):
            doc = docs.get(ev.document_id)
            summary, summarized = render_summary(ev)
            title, title_origin = feature_title(ev.verbatim_quote, summary if summarized else None)
            return {
                'feature_title': title, 'feature_origin': title_origin,
                'id': ev.evidence_id, 'type': enum_value(ev.evidence_type),
                'type_label': OUTCOME_LABEL.get(enum_value(ev.evidence_type), '承諾'),
                'date': _date(ev, doc), 'summary': summary,
                'headline': short_chinese_headline(ev, init.canonical_name, summary, summarized),
                'is_chinese_summary': summarized,
                'quote': ev.verbatim_quote, 'source_locator': ev.source_locator,
                'source_file': doc.filename if doc else '文件未確認',
                'source_url': getattr(doc, 'source_url', None) if doc else None,
                'metric_name': ev.metric_name, 'metric_value': ev.metric_value,
                'metric_period': ev.metric_period, 'metric_unit': ev.metric_unit,
                'metric_population': ev.metric_population,
            }
        product_description, description_source_supported = initiative_description(
            init.canonical_name, [ev.verbatim_quote for ev in evidence])
        items.append({
            'description': product_description,
            'description_source_supported': description_source_supported,
            'id': init_id, 'title': init.canonical_name, 'bank': init.bank_name or '銀行未確認',
            'identity': _identity(init), 'scope': scope,
            'commitments': [evidence_record(ev) for ev in promises],
            'progress': [evidence_record(ev) for ev in progress],
            'links': related,
            'primary_date': _date(primary, docs.get(primary.document_id)),
            'has_commitment': bool(promises),
        })
    priority = {'AI': 0, 'DIGITAL': 1, 'UNDETERMINED': 2}
    items.sort(key=lambda x: (priority[x['scope']], -len(x['links']), x['title'].casefold()))
    count_promises = sum(len(item['commitments']) for item in items)
    count_progress = sum(len(item['progress']) for item in items)
    return {
        'documents': len(batch.documents), 'initiatives': len(items),
        'commitments': count_promises, 'progress': count_progress,
        'links': sum(len(item['links']) for item in items),
        'unverified_evidence': backlog,
        'items': items,
        'coverage_warning': any(enum_value(d.parser_status) != 'COMPLETE' for d in batch.documents),
        'date_warning': any(not d.publication_date for d in batch.documents),
    }


def brief_sentence(brief: dict) -> str:
    """Deterministic overview; no extra API request and no unsupported claims."""
    if not brief['items']:
        return ('已解析文件，但尚未取得來源與產品歸屬都通過檢查的承諾或後續證據。'
                '此結果不代表銀行沒有相關計畫；請檢查文件覆蓋率與擷取紀錄。')
    parts = [f"本次從 {brief['documents']} 份文件辨識到 {brief['initiatives']} 項具來源支持的相關候選計畫"]
    parts.append(f"{brief['commitments']} 筆候選承諾與 {brief['progress']} 筆部署／採用／成果資訊")
    if brief['links']:
        parts.append(f"其中有 {brief['links']} 組跨文件候選關聯，尚未經研究人員核准")
    else:
        parts.append('尚未建立合格的承諾與後續成果關聯')
    return '；'.join(parts) + '。'
