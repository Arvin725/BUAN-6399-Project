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



def _has(quote: str, pattern: str) -> bool:
    return bool(re.search(pattern, quote, re.I))


def feature_title(quote: str, display_summary: str | None = None) -> tuple[str, str]:
    """Produce a *navigation label*, not a new scientific finding.

    Current/legacy evidence often has no Chinese display_summary. For a small
    set of explicit phrases we provide a literal, conservative Chinese label;
    otherwise we show a short source excerpt rather than pretending to know
    what the commitment is about. This function never changes Evidence.
    """
    q = ' '.join(str(quote or '').split())
    summary = str(display_summary or '').strip()
    # Avoid promoting old generic templates to a useful-sounding 'finding'.
    generic = bool(re.search(r'文件提出.*(?:未來行動|請查核|詳細目標)|文件中辨識到.*候選承諾', summary))
    if summary and not generic:
        return short_source(summary, 90), 'AI_DISPLAY_SUMMARY'
    if _has(q, r'\bspanish\b.{0,35}\b(?:language|capabilit|support)\b|\bspanish language\b'):
        return '計畫新增西班牙語服務', 'SOURCE_PATTERN'
    if _has(q, r'\b(?:live|human) (?:agent|representative)\b') and _has(q, r'\b(?:connect|transfer|hand ?off|route|seamless)\b'):
        return '無法處理詢問時轉接真人客服', 'SOURCE_PATTERN'
    actions=[]
    if _has(q, r'\bdebit cards?\b') and _has(q, r'\b(?:turn(?:ing)?|switch(?:ing)?|on/off|manage|control)\b'):
        actions.append('簽帳金融卡管理')
    if _has(q, r'\bcredit limits?\b') and _has(q, r'\b(?:check(?:ing)?|view(?:ing)?|monitor(?:ing)?|search)\b'):
        actions.append('信用額度查詢')
    if _has(q, r'\btransactions?\b') and _has(q, r'\b(?:search(?:ing)?|find(?:ing)?|look(?:ing)? up|quer(?:y|ying))\b'):
        actions.append('交易查詢')
    if actions:
        return '規劃提供' + '、'.join(actions), 'SOURCE_PATTERN'
    if _has(q, r'\bpredictive analytics\b') and _has(q, r'\bfinancial wellness\b'):
        return '計畫運用預測分析協助財務健康管理', 'SOURCE_PATTERN'
    if _has(q, r'\bpersonaliz(?:ed|ation) financial (?:insights?|guidance|information)\b'):
        return '計畫提供個人化財務洞察', 'SOURCE_PATTERN'
    if _has(q, r'\b(?:roll ?out|set to roll out|launch|introduc(?:e|ing))\b') and _has(q, r'\bvirtual assistant\b'):
        return '計畫向客戶推出虛擬助理', 'SOURCE_PATTERN'
    if _has(q, r'\b(?:will|plans? to|set to)\b') and _has(q, r'\bpilot\b'):
        return '計畫啟動試辦', 'SOURCE_PATTERN'
    # Original-language excerpt is visibly labeled as such in the UI.
    return short_source(q, 112), 'SOURCE_EXCERPT'


def initiative_description(name: str, quote_texts: list[str]) -> tuple[str, bool]:
    """Identify a product's *type* only from a named source description.

    Never identify it based solely on its name or on general bank-wide metrics.
    The bool indicates an explicit type statement in the source, not human approval.
    """
    escaped = re.escape(str(name or '').strip())
    if not escaped:
        return '產品定位尚待確認；請查看下方原文。', False
    named = rf'(?<!\w){escaped}(?!\w)'
    kinds = [
        (r'virtual assistant', '虛擬助理'),
        (r'(?:AI|artificial intelligence)[ -]powered assistant|generative AI assistant', 'AI 助理'),
        (r'chatbot|chat assistant', '聊天助理'),
        (r'digital (?:banking|client) platform', '數位銀行平台'),
    ]
    for quote in quote_texts:
        q = ' '.join(str(quote or '').split())
        # A product name and its type must appear near each other in the same quote.
        # For example, Wells Fargo's company name is not itself the Fargo assistant.
        for kind, label in kinds:
            if re.search(rf'{named}.{{0,105}}\b(?:{kind})\b|\b(?:{kind})\b.{{0,60}}{named}', q, re.I):
                return f'官方文件將「{name}」描述為{label}。', True
    return '產品定位尚待確認；下方只列文件明確描述的承諾與功能。', False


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
        title, origin = feature_title(ev.verbatim_quote, summary if is_summary else None)
        result.append({
            'feature_title':title,'feature_origin':origin,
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


def group_commitments_by_initiative(cards: list[dict]) -> list[dict]:
    """Group commitments under one named initiative; preserve distinct source facts.

    This is a *display-only* projection. Do not deduplicate the research dataset:
    several genuinely distinct commitments can belong to one initiative.
    """
    groups: dict[tuple[str, str], dict] = {}
    for card in cards:
        key = (str(card['bank']).casefold().strip(), str(card['initiative_id']))
        if key not in groups:
            groups[key] = {
                'id': f"{card['bank']}:{card['initiative_id']}",
                'bank': card['bank'],
                'initiative': card['initiative'],
                'scope': card['scope'],
                'scope_key': card['scope_key'],
                'commitments': [],
                'duplicates_hidden': 0,
                'description': None,
                'description_source_supported': False,
            }
        group = groups[key]
        # Only exact normalized text duplicates are collapsed on screen.
        # Do not merge different promises merely because their summaries match.
        source_key = ' '.join(str(card['evidence'].verbatim_quote or '').casefold().split())
        if any(' '.join(str(prev['evidence'].verbatim_quote or '').casefold().split()) == source_key
               for prev in group['commitments']):
            group['duplicates_hidden'] += 1
            continue
        group['commitments'].append(card)
    for group in groups.values():
        group['description'], group['description_source_supported'] = initiative_description(
            group['initiative'], [c['evidence'].verbatim_quote for c in group['commitments']])
    priority = {'AI': 0, 'DIGITAL': 1, 'UNDETERMINED': 2}
    return sorted(groups.values(), key=lambda group: (
        priority.get(group['scope_key'], 3), group['bank'].casefold(),
        group['initiative'].casefold()))
