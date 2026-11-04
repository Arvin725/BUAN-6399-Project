"""Source-first, read-only summaries for the executive research workbench.

This module never calls an LLM or changes research records. An executive summary is
an affordance, not a replacement for the immutable source quotation.
"""
from __future__ import annotations

import re
from collections import defaultdict

TYPE_LABELS = {
    'COMMITMENT':'承諾與目標','DEPLOYMENT':'部署進度','CAPABILITY':'AI 功能',
    'ADOPTION':'採用與使用','OPERATIONAL_OUTCOME':'營運成果',
    'FINANCIAL_OUTCOME':'財務成果','CONTEXT':'背景資訊','AMBIGUOUS':'待確認資訊',
}
OUTCOME_TYPES = {'DEPLOYMENT','CAPABILITY','ADOPTION','OPERATIONAL_OUTCOME','FINANCIAL_OUTCOME'}


def enum_value(value) -> str:
    return str(getattr(value,'value',value or ''))


def short_source(text: str, limit: int = 165) -> str:
    """Extract a short literal passage; never pretend it is a validated paraphrase."""
    plain = ' '.join(str(text or '').split())
    if len(plain) <= limit:
        return plain
    boundary = max(plain.rfind('; ', 0, limit), plain.rfind('. ', 0, limit),
                   plain.rfind(', ', 0, limit))
    if boundary >= max(52, limit//2):
        return plain[:boundary+1].strip() + '…'
    return plain[:limit].rsplit(' ',1)[0].rstrip(',;') + '…'


def render_summary(ev) -> tuple[str, bool]:
    """Return (display text, is AI-generated Chinese summary).

    Old stored records have no display_summary, and retain a visibly labeled
    *source excerpt*, not a hallucinated Chinese interpretation.
    """
    value = getattr(ev, 'display_summary', None)
    if isinstance(value, str) and value.strip():
        return value.strip(), True
    return short_source(getattr(ev,'verbatim_quote','')), False


def audit_level(ev, blocked: set[str]) -> str:
    if ev.evidence_id in blocked:
        return 'BLOCKED'
    if (enum_value(ev.source_support_status) in {'EXACT','NORMALIZED_WHITESPACE'}
            and enum_value(ev.product_attribution_status) == 'SUPPORTED'):
        return 'SOURCE_SUPPORTED'
    return 'NEEDS_REVIEW'


def document_date(ev, doc) -> str:
    date = getattr(ev,'publication_date',None) or getattr(doc,'publication_date',None)
    return str(date) if date else '日期待確認'


def scope_classification(initiative_name: str, quote: str) -> tuple[str, str]:
    """Conservative disclosure scope classification; never imply an AI claim from a digital product.

    These are *display* categories only, not a new research label or a substitute
    for human-reviewed initiative classification.
    """
    value = f"{initiative_name} {quote}".casefold()
    if re.search(r'(?<![a-z])(?:ai|genai|artificial intelligence|machine learning|'
                 r'generative ai|large language model|llm|copilot|virtual assistant|'
                 r'conversational ai|predictive analytics)(?![a-z])', value):
        return 'AI 相關', 'AI'
    if re.search(r'blockchain|digital|online|payment|tokeniz|mobile|cloud|automation|'
                 r'electronic|fintech|cryptocurrenc|stablecoin', value):
        return '數位轉型（未直接證明使用 AI）', 'DIGITAL'
    return '研究範圍待確認', 'UNDETERMINED'


def executive_promise(card: dict) -> tuple[str, bool]:
    """Present a concise action summary using only supported input.

    Prefer source-checked AI display summaries. Older jobs may lack those, in
    which case produce neutral, explicitly limited wording instead of posting
    entire English source passages in the executive landing page.
    """
    if card.get('ai_summary'):
        return str(card['summary']), True
    text = ' '.join(str(getattr(card.get('evidence'), 'verbatim_quote', '') or '').split())
    title = str(card.get('initiative', '該計畫'))
    if re.search(r'\b(?:will|plans? to|intend(?:s)? to|set to)\b[^.]{0,100}\bpilot\b|\bwill (?:also )?pilot\b', text, re.I):
        return f'文件提出試辦「{title}」的計畫。實施範圍、期間與具體目標請見承諾詳情。', False
    if re.search(r'\b(?:will|plans? to|intend(?:s)? to|set to)\b[^.]{0,120}\b(?:launch|roll out|introduce|deploy)\b', text, re.I):
        return f'文件提出推出或部署「{title}」的計畫；詳細時程與預期成果請見原始證據。', False
    if re.search(r'\b(?:will|plans? to|intend(?:s)? to|set to)\b', text, re.I):
        return f'文件提出與「{title}」相關的未來行動；具體內容需要對照原文。', False
    return f'文件中辨識到「{title}」相關的候選承諾。請展開確認原始敘述。', False


def build_commitment_cards(batch, audit: dict) -> list[dict]:
    """List every extracted commitment, with source/coding/follow-up details.

    No guesses about fulfillment, ROI or association are manufactured here.
    A commitment is included even when its attribution needs review, but the
    status is transparently marked and it never counts as verified evidence.
    """
    blocked = set(audit.get('blocked_ids',[]))
    initiatives = {i.initiative_id:i for i in batch.initiatives}
    docs = {d.document_id:d for d in batch.documents}
    coding = {c.evidence_id:c for c in batch.coding}
    grouped = defaultdict(list)
    for ev in batch.evidence:
        if getattr(ev,'initiative_id',None):
            grouped[ev.initiative_id].append(ev)
    result=[]
    for ev in batch.evidence:
        if enum_value(ev.evidence_type) != 'COMMITMENT':
            continue
        init = initiatives.get(ev.initiative_id)
        doc = docs.get(ev.document_id)
        if not init:
            # Do not attach a product-less statement to an arbitrary initiative.
            continue
        peers = [x for x in grouped[ev.initiative_id]
                 if x.evidence_id != ev.evidence_id and enum_value(x.evidence_type) in OUTCOME_TYPES]
        # Same-document observations are not automatically fulfillment of the promise.
        peers.sort(key=lambda x: (document_date(x, docs.get(x.document_id)), x.evidence_id))
        summary, is_summary = render_summary(ev)
        result.append({
            'id':ev.evidence_id,'initiative':init.canonical_name,
            'bank':init.bank_name or '銀行待確認',
            'initiative_id':init.initiative_id, 'summary':summary,
            'ai_summary':is_summary, 'date':document_date(ev,doc),
            'quality':audit_level(ev,blocked),'coding':coding.get(ev.evidence_id),
            'evidence':ev,'document':doc,'followups':peers,
            'scope':scope_classification(init.canonical_name,ev.verbatim_quote)[0],
            'scope_key':scope_classification(init.canonical_name,ev.verbatim_quote)[1],
            'other_commitments':sum(1 for x in grouped[ev.initiative_id]
                if enum_value(x.evidence_type)=='COMMITMENT' and x.evidence_id!=ev.evidence_id),
        })
    for card in result:
        card['executive_summary'], card['executive_is_ai'] = executive_promise(card)
    return sorted(result, key=lambda x:(x['bank'].casefold(),x['initiative'].casefold(),
                                        x['date'],x['id']))


def build_other_progress(batch, audit: dict) -> list[dict]:
    """Progress with no related commitment in this batch, never called 'success'."""
    blocked=set(audit.get('blocked_ids',[]))
    init_by_id={i.initiative_id:i for i in batch.initiatives}
    docs={d.document_id:d for d in batch.documents}
    commitments={ev.initiative_id for ev in batch.evidence
                 if enum_value(ev.evidence_type)=='COMMITMENT'}
    out=[]
    for ev in batch.evidence:
        if not ev.initiative_id or ev.initiative_id in commitments:
            continue
        if enum_value(ev.evidence_type) not in OUTCOME_TYPES:
            continue
        init=init_by_id.get(ev.initiative_id)
        if init is None:
            continue
        summary, is_summary=render_summary(ev)
        out.append({'id':ev.evidence_id,'initiative':init.canonical_name,
                    'bank':init.bank_name or '銀行待確認',
                    'date':document_date(ev,docs.get(ev.document_id)),
                    'kind':TYPE_LABELS.get(enum_value(ev.evidence_type),'後續資訊'),
                    'summary':summary,'ai_summary':is_summary,
                    'quality':audit_level(ev,blocked),'evidence':ev,
                    'document':docs.get(ev.document_id)})
    return out


def coding_labels(code) -> list[tuple[str,str]]:
    """Readable research coding without treating 0 as unknown/success."""
    if code is None:
        return [('研究編碼','尚未取得')]
    specificity={0:'未明訂具體目標',1:'部分具體',2:'具體明確'}
    timeframe={0:'未提及',1:'概略期間',2:'明確期間'}
    rollout={'PILOT':'試辦','PHASED':'分階段','FULL':'一次全面推出','UNCLEAR':'未說明'}
    return [
        ('目標具體性',specificity.get(code.specificity,'待確認')),
        ('事先明訂成功指標','有' if code.success_metric == 1 else '未提及'),
        ('實施時間',timeframe.get(code.timeframe,'待確認')),
        ('推出方式',rollout.get(enum_value(code.rollout),'未說明')),
        ('治理機制','有提及' if code.governance == 1 else '未提及'),
        ('績效追蹤','有提及' if code.tracking == 1 else '未提及'),
    ]


def related_historical_links(card: dict, links: list[dict]) -> list[dict]:
    """Only links explicitly anchored to this exact commitment ID."""
    return [link for link in links if link.get('earlier_id') == card['id']
            or link.get('later_id') == card['id']]
