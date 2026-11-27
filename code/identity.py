"""BankAI identity — consolidated production module."""
from __future__ import annotations

# --- Bank Identity ---
import re
import unicodedata
from dataclasses import dataclass

POLICY_VERSION = 'issuer-identity-1'
# Research-cohort aliases. Separate legal entities (e.g. Citibank N.A.,
# U.S. Bank N.A., Wells Fargo Bank N.A.) are deliberately NOT mapped here.
CATALOG = {
    'wellsfargo': ('Wells Fargo', 'Wells Fargo & Company', 'Wells Fargo and Company', 'Wells Fargo & Co.', 'Wells Fargo & Co'),
    'bankofamerica': ('Bank of America', 'Bank of America Corporation', 'Bank of America Corp.', 'Bank of America Corp', 'BofA'),
    'citigroup': ('Citigroup', 'Citigroup Inc.', 'Citigroup Inc', 'Citi'),
    'usbancorp': ('U.S. Bancorp', 'US Bancorp', 'U.S. Bancorp.'),
    # Operational brand remains distinct from the holding company.
    'usbank': ('U.S. Bank', 'US Bank'),
}

def name_key(name):
    text=unicodedata.normalize('NFKC', str(name or '')).casefold().strip()
    # Preserve word boundaries for unknown issuers; punctuation normalization
    # is limited to dots and whitespace, not removal of meaningful words.
    return ' '.join(text.replace('.', '').split())

ALIASES={name_key(a): (key, names[0]) for key,names in CATALOG.items() for a in names}
PLACEHOLDERS={'', 'unknown','unconfirmed','unidentified','unspecified','bank','company','issuer','the bank','the company','n/a','na','none','null','not identified','not specified','unnamed bank','unknown bank','unknown company','unverified','未知','未確認','不明','銀行','公司'}

@dataclass(frozen=True)
class IssuerIdentity:
    key: str | None
    label: str | None
    status: str

def resolve(name):
    k=name_key(name)
    if k in PLACEHOLDERS or not any(c.isalnum() for c in k):
        return IssuerIdentity(None,None,'UNRESOLVED')
    if k in ALIASES:
        key,label=ALIASES[k];return IssuerIdentity(key,label,'CATALOG_ALIAS')
    # Unlisted names are valid extraction candidates, not verified legal identities.
    # Preserve punctuation and words in the key to avoid aggressive collisions.
    return IssuerIdentity('candidate:'+k,' '.join(str(name).strip().split()),'UNLISTED_CANDIDATE')

def bank_key(name):return resolve(name).key or ''
def bank_label(name):return resolve(name).label

def bank_forms(name):
    r=resolve(name)
    return tuple(dict.fromkeys([str(name or ''),*CATALOG.get(r.key,())]))

def remove_bank_mentions(text,name):
    for form in sorted(filter(None,bank_forms(name)),key=len,reverse=True):
        text=re.sub(r'(?<!\w)'+re.escape(form)+r'(?!\w)',' ',text,flags=re.I)
    return text

# Legal-suffix variation is a review suggestion, not an automatic equivalence.
_LEGAL_SUFFIX = re.compile(r"(?:\s+(?:corporation|corp|incorporated|inc|limited|ltd|plc|llc|& company|and company|& co|and co))$")

def alias_review_candidates(names):
    """Find likely unlisted name variants for human verification, never merge."""
    from collections import defaultdict
    groups=defaultdict(dict)
    for name in names:
        r=resolve(name)
        if not r.key:continue
        stem=_LEGAL_SUFFIX.sub('',name_key(name)).strip()
        if len(stem)>=4:groups[stem][r.key]=r.label
    return [list(sorted(v.values())) for k,v in sorted(groups.items()) if len(v)>1]

def issuer_mentioned(text,name):
    """Token-boundary mention, supporting only candidate attribution, not legal identity."""
    normalized=unicodedata.normalize('NFKC',str(text or '')).casefold().replace('.', '')
    normalized=' '.join(normalized.split())
    for form in bank_forms(name):
        key=name_key(form)
        if key and re.search(r'(?<!\w)'+re.escape(key)+r'(?!\w)',normalized):return True
    return False


# --- Research Semantics ---
import re
from dataclasses import dataclass

AI = re.compile(r"(?<![a-z])(?:ai|genai|generative ai|artificial intelligence|machine learning|"
                r"large language model|llm|copilot|virtual assistant|conversational ai|"
                r"predictive analytics)(?![a-z])", re.I)
DIGITAL = re.compile(r"\b(?:blockchain|digital|online|payment|tokeniz\w*|mobile|cloud|"
                     r"automation|electronic|fintech|cryptocurrenc\w*|stablecoin|zelle)\b", re.I)
FUTURE = re.compile(r"\b(?:will|plan(?:s|ned)? to|intend(?:s)? to|set to|expect(?:s|ed)? to|"
                    r"scheduled to|aim(?:s)? to|next year|upcoming)\b", re.I)
# Classification hints: positive future action, not generic future language.
# A cue is never itself a verified issuer commitment or an approved sample.
_FUTURE_ACTION = re.compile(
    r"\b(?:will|plans? to|intends? to|aims? to|expects? to|set to|scheduled to|committed to|"
    r"is planning to|are planning to)\s+(?:[a-z-]+\s+){0,3}?"
    r"(?:launch|roll[ -]?out|pilot|deploy|introduce|expand|provide|offer|build|use|integrate|"
    r"implement|enable|develop|automate|upgrade|enhance|deliver|reduce|increase|add|extend|"
    r"support|open|onboard|release|leverage|allow)\b"
    r"|\b(?:upcoming|planned|future)\s+enhancements?\s+(?:include|will include)\b"
    r"|\bcontinues? to pursue\s+(?:onboarding|expansion|deployment)\b", re.I)
_FUTURE_UNCERTAIN = re.compile(r"\b(?:not|never|no plans?|may|might|could|if|subject to|depending on|"
                               r"would|potentially|hypothetical|risk)\b", re.I)


def prospective_actions(text: str) -> list[str]:
    """Return literal future-action cues; leave conditional/negative clauses for review.

    Do not infer intent from generic 'will', a historic launch, a vendor forecast,
    or a numeric result. The source/issuer and classification still need review.
    """
    found = []
    for match in _FUTURE_ACTION.finditer(text):
        start = max(text.rfind('.', 0, match.start()), text.rfind(';', 0, match.start()),
                    text.rfind('\n', 0, match.start())) + 1
        # Conditionals may follow a future statement, too.
        end = re.search(r'[.;\n]', text[match.end():])
        stop = match.end() + end.start() if end else len(text)
        if not _FUTURE_UNCERTAIN.search(text[start:stop]):
            found.append(match.group())
    return found

# Broader guard for forecasts/conditions wrongly labelled as actual outcomes.
# Unlike prospective_actions, this does not imply any intended issuer action.
_FORECAST = re.compile(r"\b(?:expected|projected|forecast|estimated|anticipated|designed|intended) to\s+"
                       r"(?:\w+\s+){0,2}?(?:reduce|increase|improve|save|deliver|enable|generate|achieve|support|"
                       r"provide|cut|boost|reach|handle|process)\b"
                       r"|\b(?:will|could|may|might|would)\s+(?:\w+\s+){0,2}?"
                       r"(?:reduce|increase|improve|save|deliver|enable|generate|achieve|support|provide|"
                       r"cut|boost|reach|handle|process)\b", re.I)


def prospective_not_observed(text: str) -> bool:
    """Conservative review gate for planned or projected outcomes, including conditional ones."""
    return bool(prospective_actions(text) or _FORECAST.search(text))

LAUNCH = re.compile(r"\b(?:launch(?:ing|ed)?|introduc(?:e|ing)|roll[ -]?out|"
                    r"deploy(?:ing)?|release(?:d)?|go live|be available|pilot)\b", re.I)
# A launch/deployment must be about the product itself, not a new feature
# delivered "at launch" or a language feature rolling out later.
FEATURE = re.compile(r"\b(?:spanish|languages?|live agent|human agent|representative|"
                     r"hand[ -]?off|transfers?|debit cards?|credit limits?|transactions?|"
                     r"financial wellness|financial insights?|budgets?|budgeting|personalized advice|"
                     r"recommendations?|search|fraud detection|security alert)\b", re.I)
# Distinct feature families, not generic word overlap. Expand conservatively.
FEATURE_FAMILIES = {
    'language': r'\b(?:spanish|french|mandarin|chinese|german|japanese|languages?)\b',
    'handoff': r'\b(?:live agents?|human agents?|representatives?|hand[ -]?off)\b',
    'card': r'\b(?:debit cards?|credit cards?|card controls?)\b',
    'credit_limit': r'\bcredit limits?\b',
    'transaction': r'\btransactions?\b',
    'financial_wellness': r'\b(?:financial wellness|financial insights?|budgets?|budgeting|personalized advice|recommendations?)\b',
    'search': r'\bsearch(?:ing|es)?\b',
    'fraud': r'\bfraud detection\b',
    'security': r'\bsecurity alerts?\b',
    'account': r'\b(?:servicing their accounts|account (?:services?|management|servicing))\b',
}
LANGUAGES = re.compile(r'\b(?:spanish|french|mandarin|chinese|german|japanese)\b', re.I)
NEGATIVE = re.compile(r'\b(?:cancel(?:led|ed|lation)|discontinued|abandoned|suspended|postponed|delayed|'
                      r'has not (?:launched|been launched|been deployed|been released)|'
                      r'was not (?:launched|deployed|released)|failed to (?:launch|deploy|deliver))\b', re.I)
NEGATION_AMBIGUOUS = re.compile(r'\b(?:not|never|no|without|avoid|prevent|if|may|might|could|risk)\b', re.I)
SEMANTIC_POLICY_VERSION = 'm2b-1'


def feature_families(text: str) -> set[str]:
    return {name for name, pattern in FEATURE_FAMILIES.items() if re.search(pattern, text, re.I)}


def feature_overlap(a: str, b: str, product: str) -> bool:
    # Require every explicitly identified feature family, plus the named language.
    # Shared generic words alone cannot establish delivery of a specific feature.
    fa, fb = feature_families(a), feature_families(b)
    la, lb = {x.lower() for x in LANGUAGES.findall(a)}, {x.lower() for x in LANGUAGES.findall(b)}
    if fa and (not fa <= fb or not la <= lb):
        return False
    return len(_terms(a, product) & _terms(b, product)) >= 2 and bool(fa or FEATURE.search(a))


def negative_signal(text: str) -> bool:
    # Reject common hypothetical/negated cancellation contexts. A positive hit
    # is still just an adverse-disclosure candidate, never confirmed failure.
    for sentence in re.split(r'(?<=[.!?])\s+', text):
        m = NEGATIVE.search(sentence)
        if not m:
            continue
        prefix = sentence[:m.start()]
        if NEGATION_AMBIGUOUS.search(prefix) or re.search(r'\b(?:not|never)\s+(?:been\s+)?(?:cancelled|canceled|delayed|postponed|suspended)', sentence, re.I):
            continue
        if re.search(r'\b(?:if|unless|may|might|could|would)\b', sentence, re.I):
            continue
        return True
    return False


def adverse_subject(text: str, product: str, *, feature: bool) -> bool:
    if not product:
        return False
    name=r'(?<!\w)'+re.escape(product)+r'(?!\w)'
    predicate=r'(?:was|is|has been|had been|were|have been)\s+(?:officially\s+)?(?:cancelled|canceled|discontinued|abandoned|suspended|postponed|delayed)\b|(?:has not|was not|failed to)\s+(?:been\s+)?(?:launched|launch|deployed|deploy|released|release|deliver|delivered)\b'
    for sentence in re.split(r'(?<=[.!?])\s+',text):
        if not negative_signal(sentence):continue
        if feature:
            # Require explicit feature nouns in the same clause as the adverse
            # predicate; a broad product cancellation is not a feature finding.
            if feature_families(sentence) and re.search(name+r'(?:[’\']s)?\s+[^.!?;]{1,85}?\s+(?:'+predicate+r')',sentence,re.I):
                return True
        else:
            if re.search(name+r'(?:[’\']s)?(?:\s+(?:launch|rollout|roll-out|deployment|project|initiative|release))?\s+(?:'+predicate+r')',sentence,re.I):return True
            if re.search(r'\b(?:cancelled|canceled|discontinued|abandoned|suspended|postponed|delayed)\s+(?:the\s+)?'+name+r'(?:\s+(?:launch|rollout|deployment|project|initiative|release))?(?=\s*(?:[.,;:]|$|(?:in|on|until|because|due|after|by)\b))',sentence,re.I):return True
    return False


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
    """Require an explicit named-product rollout, not a launch of a feature.

    This deliberately sacrifices recall on ambiguous syntax. It is screening,
    not a semantic proof; the LLM extraction and human review remain separate.
    """
    q = str(quote or '')
    if not product or not (FUTURE.search(q) and LAUNCH.search(q)):
        return False
    if FEATURE.search(q) or feature_families(q) or re.search(r"\bat launch\b", q, re.I):
        return False
    name = r'(?<!\w)' + re.escape(product) + r'(?!\w)'
    # "plans to launch Atlas Assist in 2024", or "Fargo, a new virtual
    # assistant, is set to roll out to customers ...". A direct object after
    # 'Atlas Assist will launch ...' must not be mistaken for product rollout.
    launch = r'(?:launch|introduce|roll[ -]?out|deploy|release)'
    tail = r'(?=\s*(?:[.,;:]|$|(?:in|on|by|to|for|across|throughout|during|next|this|later|early|soon|starting|beginning|nationwide|globally|publicly|widely)\b))'
    object_pattern = launch + r'\s+(?:the\s+)?' + name + tail
    subject_pattern = name + r'(?:,\s*[^.!?;]{0,100}?)?\s*,?\s*(?:(?:is|was|will be)\s+)?(?:will|set to|scheduled to|expected to|plans to|is to)\s+(?:be\s+)?(?:launched|introduced|deployed|released|roll[ -]?out|launch|go live|be available)' + tail
    passive_pattern = name + r'\s+(?:will|is set to|is scheduled to)\s+be\s+(?:launched|introduced|deployed|released)' + tail
    return bool(re.search(object_pattern, q, re.I) or re.search(subject_pattern, q, re.I) or re.search(passive_pattern,q,re.I))


def _has_numeric_signal(text: str, metric_value: str | None) -> bool:
    return bool((metric_value and metric_value in text and re.search(r"\d", metric_value)) or re.search(r"\b\d[\d,.]*\s*(?:million|billion|thousand|%|users?|interactions?|requests?)", text, re.I))


def evaluate_relation(earlier_type: str, earlier_quote: str,
                      later_type: str, later_quote: str,
                      product_name: str, *, later_metric: str | None = None, scope_hint: str | None = None) -> Relationship | None:
    """Screen a prospective older-to-newer relation with explicit semantic limits.

    Name, bank, sources, product attribution, chronology and blocked findings
    must already have been independently checked before calling this function.
    """
    a = str(earlier_quote or '')
    b = str(later_quote or '')
    if earlier_type == 'DEPLOYMENT':
        if negative_signal(b):
            return None
        if later_type in {'ADOPTION', 'OPERATIONAL_OUTCOME', 'FINANCIAL_OUTCOME'} and _has_numeric_signal(b, later_metric):
            return Relationship('DEPLOYMENT_TO_OBSERVATION',
                                'A previously deployed named product has a later observed metric. '
                                'This does not establish causation or investment success.')
        return None
    if earlier_type != 'COMMITMENT':
        return None

    product_launch = _is_product_launch(a, product_name) and scope_hint not in {
        'FEATURE_OR_CAPABILITY', 'IMPLEMENTATION', 'OTHER', 'UNDETERMINED'}
    if negative_signal(b):
        # Require an adverse statement about the named product or feature, not
        # ordinary customer transactions such as cancelling a subscription.
        if not adverse_subject(b, product_name, feature=not product_launch):
            return None
        # A product-level promise must not inherit a feature-specific delay.
        # Conversely an individual feature requires explicit matching scope.
        if (product_launch and not feature_families(b) and not FEATURE.search(b)
                or not product_launch and feature_overlap(a, b, product_name)):
            return Relationship('ADVERSE_FOLLOWUP',
                                'A later source explicitly reports a possible delay, cancellation or non-delivery. '
                                'Review exact scope and wording; not an automatic failure label.')
        return None

    # Product-level rollout -> observed product usage is meaningful, without
    # claiming the promised date or all promised features were achieved.
    if product_launch:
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
    if feature_overlap(a, b, product_name) and not FUTURE.search(b):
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
        'ADVERSE_FOLLOWUP': '承諾 → 延期／取消等後續資訊',
    }.get(category, '承諾 → 後續資訊')
    detail = f'（{str(later_metric)[:34]}）' if later_metric else ''
    return f'{product}｜{kind}{detail}'

# --- Cross-document scope screening ---
# These labels describe candidate relevance, not delivery, timeliness or success.
SCOPE_POLICY_VERSION = 'fva3.3-scope-1'

def product_key(name):
    text=unicodedata.normalize('NFKC',str(name or '')).casefold()
    return ' '.join(re.findall(r'[^\W_]+',text.replace('®',' ').replace('™',' ')))


def product_relationship(a,b,*,parent_a=None,parent_b=None):
    """Strict issuer and canonical identity; family/alias suggestions never merge.

    Parent IDs are batch-local. Callers resolve them to names in their own batch.
    A textual family resemblance is a search cue, not verified hierarchy.
    """
    if not bank_key(a.bank_name) or bank_key(a.bank_name)!=bank_key(b.bank_name):
        return 'DIFFERENT_ISSUER'
    x,y=product_key(a.canonical_name),product_key(b.canonical_name)
    generic={'platform','service','solution','product','assistant','technology','tool','system','unknown','application'}
    if not x or not y or x in generic or y in generic or len(x)<3 or len(y)<3:
        return 'UNRESOLVED'
    if x==y:
        # A contradictory declared parent should never be silently ignored.
        if parent_a and parent_b and product_key(parent_a)!=product_key(parent_b):return 'PARENT_CONFLICT'
        return 'SAME_PRODUCT'
    if product_key(parent_a)==y or product_key(parent_b)==x:
        return 'PARENT_CHILD_CANDIDATE'
    if x.startswith(y+' ') or y.startswith(x+' '):return 'NAME_FAMILY_UNVERIFIED'
    aa={product_key(v) for v in a.aliases}-generic-{''}
    bb={product_key(v) for v in b.aliases}-generic-{''}
    if y in aa or x in bb or aa&bb:return 'ALIAS_NEEDS_REVIEW'
    return 'DIFFERENT_PRODUCT'


# A bounded enumerated location clause, not a global country-name dictionary.
# Unrecognized syntax stays unresolved instead of fabricating geographic coverage.
_LOCATION_LIST = re.compile(r'\b(?:across|in|throughout)\s+((?:the\s+)?(?:[A-Z][A-Za-z.\-]*(?:\s+[A-Z][A-Za-z.\-]*){0,3})(?:(?:,\s*(?:and\s+)?|\s+and\s+|\s+&\s+)(?:the\s+)?[A-Z][A-Za-z.\-]*(?:\s+[A-Z][A-Za-z.\-]*){0,3})+)', re.ASCII)

def rollout_locations(text):
    """Return literal targets from an explicitly enumerated rollout geography."""
    found={}
    for m in _LOCATION_LIST.finditer(text or ''):
        if not re.search(r'\b(?:pilot|live|launch\w*|roll[ -]?out|deploy\w*|available|expand\w*)\b', (text or '')[max(0,m.start()-100):m.start()],re.I):continue
        items=re.split(r',\s*(?:and\s+)?|\s+and\s+|\s+&\s+',m.group(1))
        if any(re.match(r'^(?:the\s+)?(?:January|February|March|April|May|June|July|August|September|October|November|December|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|English|Spanish|French|Mandarin|Chinese|German|Japanese)\b',v.strip()) for v in items):continue
        for value in items:
            value=re.sub(r'^the\s+','',value.strip()).rstrip('.')
            key=product_key(value.replace('.',''))
            key={'united kingdom':'uk','united states':'us','united states of america':'us'}.get(key,key)
            if key:found[key]=value
    return found


# Explicit audience descriptors only; no inference from an initiative's name.
_AUDIENCES = {
    'retail':r'(?:retail|consumer|individual|personal banking)\s+(?:banking\s+)?(?:clients?|customers?|users?|accounts?)',
    'commercial':r'commercial(?:\s+banking)?\s+(?:clients?|customers?|users?)',
    'corporate':r'corporate(?:\s+banking)?\s+(?:clients?|customers?|users?)',
    'institutional':r'institutional(?:\s+banking)?\s+(?:clients?|customers?|users?|investors?)',
    'small_business':r'small[ -]business(?:es|\s+(?:clients?|customers?|owners?|users?))',
    'employees':r'(?:bank\s+)?employees',
    'developers':r'(?:third[ -]party\s+)?developers',
}


def explicit_audiences(text,*,commitment=False):
    """Find narrowly worded audiences; do not equate client segments."""
    prefix=r'\b(?:to|for|among|across)\s+(?:(?:all|its|our|the|eligible|existing|new)\s+){0,3}' if commitment else r'\b'
    return {label for label,pattern in _AUDIENCES.items() if re.search(prefix+pattern+r'\b',text,re.I)}


def assess_scope(earlier,later,product,later_type,*,relationship='SAME_PRODUCT',later_metric=None,scope_hint=None):
    """Conservative, explainable scope tiers; no probabilistic confidence score.

    DIRECT_SCOPE/PARTIAL_SCOPE describe evidence relevance only. Market overlap
    does not establish pilot dates, exact functionality, or on-time delivery.
    """
    result={'strength':'CONTEXTUAL','scope_targets':[],'covered_targets':[],
            'unconfirmed_targets':[],'audience_targets':[],'covered_audiences':[],
            'unconfirmed_audiences':[],'feature_specific':False,'feature_overlap_established':False,
            'strict_scope_eligible':False,'basis':'Related context; specific commitment scope not established.'}
    if relationship!='SAME_PRODUCT':
        result['basis']='Product identity or hierarchy needs independent review; no scope inheritance.'
        return result
    if prospective_not_observed(later) and not negative_signal(later):
        result['basis']='Future or expected benefit, not an observed outcome.';return result
    targets=rollout_locations(earlier);covered=rollout_locations(later);hits=set(targets)&set(covered)
    audiences=explicit_audiences(earlier,commitment=True);audience_hits=audiences&explicit_audiences(later)
    # Remove the named product before looking for a feature: a brand such as
    # CashPro Search does not by itself describe a promised search function.
    feature_text=re.sub(re.escape(product),' ',earlier,flags=re.I) if product else earlier
    feature_specific=scope_hint=='FEATURE_OR_CAPABILITY' or bool(feature_families(feature_text) or re.search(r'\b(?:integrat\w*|functionalit\w*|features?|enhancements?|authentication|security meter)\b',feature_text,re.I))
    feature_confirmed=feature_overlap(earlier,later,product) if feature_specific else False
    result.update(scope_targets=[targets[k] for k in sorted(targets)],covered_targets=[targets[k] for k in sorted(hits)],unconfirmed_targets=[targets[k] for k in sorted(set(targets)-hits)],
                  audience_targets=sorted(audiences),covered_audiences=sorted(audience_hits),unconfirmed_audiences=sorted(audiences-audience_hits),feature_specific=feature_specific,feature_overlap_established=feature_confirmed)
    observed=bool(not re.search(r'\b(?:not|never|no longer|will|could|may|might|would|expected|planned)\b',later,re.I) and re.search(r'\b(?:is live|are live|went live|has launched|have launched|launched|rolled out|deployed|is available|are available)\b',later,re.I))
    rel=evaluate_relation('COMMITMENT',earlier,later_type,later,product,later_metric=later_metric,scope_hint=scope_hint)
    if targets and hits and observed:
        scope_ok=audience_hits==audiences and (not feature_specific or feature_confirmed)
        direct=hits==set(targets) and scope_ok and not feature_specific
        result.update(strength='DIRECT_SCOPE' if direct else 'PARTIAL_SCOPE',strict_scope_eligible=scope_ok,
                      basis=('Later observed deployment names all promised markets.' if hits==set(targets) else 'Later observed deployment names only a subset of promised markets.'))
        if not scope_ok:result['basis']+=' Specified feature or audience is not established; discovery only.'
        result['basis']+=' Pilot timing and fulfillment remain unverified.'
        return result
    # Explicit geographic constraints require scope overlap. An unrelated market
    # or generic usage metric is still a discovery cue, not a stricter match.
    if targets:
        if later_type in {'ADOPTION','DEPLOYMENT','OPERATIONAL_OUTCOME','FINANCIAL_OUTCOME'}:
            result.update(strength='INITIATIVE_LEVEL',basis='Later product-level disclosure does not establish the named rollout markets.')
        return result
    if rel and rel.category in {'FEATURE_SPECIFIC_FOLLOWUP','ADVERSE_FOLLOWUP'}:
        result.update(strength='PARTIAL_SCOPE',basis=rel.explanation,strict_scope_eligible=audience_hits==audiences);return result
    if rel or later_type in {'ADOPTION','DEPLOYMENT','OPERATIONAL_OUTCOME','FINANCIAL_OUTCOME'}:
        result.update(strength='INITIATIVE_LEVEL',basis='Later product-level disclosure; not evidence of all promised features, target population or timing.',strict_scope_eligible=bool(rel and audience_hits==audiences and not feature_specific))
    return result
