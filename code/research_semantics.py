"""Conservative, document-grounded initiative scope and commitment-to-followup rules.

No LLM calls and no claim that a matched observation *fulfills* a commitment.
This is a screening policy: a product launch can be followed by explicit usage,
whereas a promised feature needs evidence about that SAME feature.  It must
never infer that a language/hand-off/financial-wellness feature was delivered
from an aggregate usage statistic.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

AI = re.compile(r"(?<![a-z])(?:ai|genai|generative ai|artificial intelligence|machine learning|"
                r"large language model|llm|copilot|virtual assistant|conversational ai|"
                r"predictive analytics)(?![a-z])", re.I)
DIGITAL = re.compile(r"\b(?:blockchain|digital|online|payment|tokeniz\w*|mobile|cloud|"
                     r"automation|electronic|fintech|cryptocurrenc\w*|stablecoin|zelle)\b", re.I)
FUTURE = re.compile(r"\b(?:will|plan(?:s|ned)? to|intend(?:s)? to|set to|expect(?:s|ed)? to|"
                    r"scheduled to|aim(?:s)? to|next year|upcoming)\b", re.I)
LAUNCH = re.compile(r"\b(?:launch(?:ing|ed)?|introduc(?:e|ing)|roll[ -]?out|"
                    r"deploy(?:ing)?|release(?:d)?|go live|be available|pilot)\b", re.I)
# A launch/deployment must be about the product itself, not a new feature
# delivered "at launch" or a language feature rolling out later.
FEATURE = re.compile(r"\b(?:spanish|languages?|live agent|human agent|representative|"
                     r"hand[ -]?off|transfer|debit card|credit limit|transaction|"
                     r"financial wellness|financial insight|budgets?|personalized advice|"
                     r"recommendations?|search|fraud detection|security alert)\b", re.I)
IGNORE = frozenset("the this that from with will would could using across they their than into after before "
                   "other product products project initiative service services solution solutions support "
                   "company companies bank banking customer customers feature features new this coming months "
                   "plans launch launched launching rollout roll out deployed deploy pilot available provide "
                   "offered offer offering more many year years help data improve improve".split())


@dataclass(frozen=True)
class Relationship:
    category: str
    explanation: str


def classify_scope(name: str, quotes: list[str]) -> tuple[str, str]:
    """Categorize research scope from THIS initiative's own evidence, not other products.

    This is an advisory classification, never human verification or ground truth.
    """
    name = str(name or '').strip()
    if AI.search(name):
        return 'AI', 'The initiative name itself explicitly identifies AI or an AI assistant.'
    # An annual-report paragraph can list several DIFFERENT products. An AI
    # reference near a payment wallet is not evidence that the wallet uses AI.
    # Require the initiative's full name and AI concept in the same sentence.
    relevant = []
    if name:
        name_pattern = re.compile(r'(?<!\w)' + re.escape(name) + r'(?!\w)', re.I)
        for quote in quotes:
            for sentence in re.split(r'(?<=[.!?])\s+', str(quote or '')):
                if name_pattern.search(sentence):
                    relevant.append(sentence)
    if any(AI.search(s) for s in relevant):
        return 'AI', 'A source sentence explicitly names this initiative and an AI technique/assistant.'
    if DIGITAL.search(name) or any(DIGITAL.search(s) for s in relevant):
        return 'DIGITAL', 'Digital transformation subject; no explicit AI technique established.'
    return 'UNDETERMINED', 'No initiative-specific sentence supports an AI or digital category.'


def _terms(text: str, product: str) -> set[str]:
    text = re.sub(re.escape(product), ' ', str(text or ''), flags=re.I)
    words = re.findall(r"[a-z]{4,}", text.casefold())
    stemmed = set()
    for w in words:
        if w.endswith('ies') and len(w)>5:
            w = w[:-3]+'y'
        elif w.endswith('s') and len(w)>5 and not w.endswith('ss'):
            w = w[:-1]
        if w not in IGNORE:
            stemmed.add(w)
    return stemmed


def _is_product_launch(quote: str, product: str) -> bool:
    """Identify explicit planned launch/rollout, not generic future feature claims."""
    q = str(quote or '')
    if not (FUTURE.search(q) and LAUNCH.search(q)):
        return False
    # If a quote contains a distinctive feature, do not infer the whole product
    # launch from it; its later proof must discuss that feature specifically.
    if FEATURE.search(q):
        return False
    # Product name is checked separately by the caller; direct text supports the
    # idea of a product-level rollout, not a claimed business outcome.
    return True


def _has_numeric_signal(text: str, metric_value: str | None) -> bool:
    return bool(metric_value or re.search(r"\b\d[\d,.]*\s*(?:million|billion|thousand|%|users?|interactions?|requests?)", text, re.I))


def evaluate_relation(earlier_type: str, earlier_quote: str,
                      later_type: str, later_quote: str,
                      product_name: str, *, later_metric: str | None = None) -> Relationship | None:
    """Screen a prospective older-to-newer relation with explicit semantic limits.

    Name, bank, sources, product attribution, chronology and blocked findings
    must already have been independently checked before calling this function.
    """
    a = str(earlier_quote or '')
    b = str(later_quote or '')
    if earlier_type == 'DEPLOYMENT':
        if later_type in {'ADOPTION', 'OPERATIONAL_OUTCOME', 'FINANCIAL_OUTCOME'} and _has_numeric_signal(b, later_metric):
            return Relationship('DEPLOYMENT_TO_OBSERVATION',
                                'A previously deployed named product has a later observed metric. '
                                'This does not establish causation or investment success.')
        return None
    if earlier_type != 'COMMITMENT':
        return None

    # Product-level rollout -> observed product usage is meaningful, without
    # claiming the promised date or all promised features were achieved.
    if _is_product_launch(a, product_name):
        if later_type == 'DEPLOYMENT' and LAUNCH.search(b):
            return Relationship('PRODUCT_LAUNCH_TO_DEPLOYMENT',
                                'A planned product-level rollout is followed by explicit deployment evidence; timing requires review.')
        if later_type == 'ADOPTION' and _has_numeric_signal(b, later_metric):
            return Relationship('PRODUCT_LAUNCH_TO_ADOPTION',
                                'The later usage metric is evidence that the product is in use, '
                                'not proof of all promised functionality or of on-time launch.')
        return None

    # Promises about individual capabilities must NOT automatically inherit
    # generic product usage metrics. Demand a matching substantive feature.
    if later_type not in {'CAPABILITY', 'DEPLOYMENT'}:
        return None
    shared = _terms(a, product_name) & _terms(b, product_name)
    if len(shared) >= 2 and (FEATURE.search(a) or len(shared) >= 3):
        return Relationship('FEATURE_SPECIFIC_FOLLOWUP',
                            'The later excerpt repeats substantive feature details. '
                            'Review required to determine actual delivery and scope.')
    return None


def short_comparison_label(product: str, earlier_quote: str, later_quote: str,
                           category: str, later_metric: str | None = None) -> str:
    """A readable, source-faithful label; not a generated research finding."""
    kind = {
        'PRODUCT_LAUNCH_TO_ADOPTION': '產品推出規劃 → 後續使用量',
        'PRODUCT_LAUNCH_TO_DEPLOYMENT': '產品推出規劃 → 後續部署',
        'DEPLOYMENT_TO_OBSERVATION': '已部署產品 → 後續觀察指標',
        'FEATURE_SPECIFIC_FOLLOWUP': '具體功能承諾 → 功能後續資訊',
    }.get(category, '承諾 → 後續資訊')
    detail = f'（{str(later_metric)[:34]}）' if later_metric else ''
    return f'{product}｜{kind}{detail}'
