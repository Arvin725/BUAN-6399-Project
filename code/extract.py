#!/usr/bin/env python3
"""BUAN 6399 | Phase 1: PDF/HTML/MHTML evidence-candidate retrieval.

This is rule-based retrieval, NOT validated commitment/outcome extraction.
All suggested excerpts and document roles require human verification.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import re
from collections import defaultdict
from datetime import datetime
from email import policy
from email.parser import BytesParser
from statistics import median
from pathlib import Path

import fitz  # PyMuPDF
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent

# 每個 Initiative 使用固定 ID；關鍵字命中不代表證據一定屬於該計畫。
# Stable IDs identify search targets, not verified evidence attribution.
INITIATIVES = {
    "Wells_Fargo": {
        "WF_FARGO_ASSISTANT": r"\bFargo\b",
        "WF_VANTAGE": r"\bVantage\b",
    },
    "Bank_of_America": {
        "BAC_CASHPRO_CHAT": r"\bCashPro\s*(?:®|™)?\s*Chat\b",
        "BAC_CASHPRO_INSIGHTS": r"\bCashPro\s*(?:®|™)?\s*Insights\b",
        "BAC_CASHPRO_SEARCH": r"\bCashPro\s*(?:®|™)?\s*Search\b",
        "BAC_CASHPRO_SUPPLY_CHAIN": r"\bCashPro\s*(?:®|™)?\s*Supply\s+Chain\b",
    },
    "Citi": {
        "CITI_DIRECT_COMMERCIAL": r"\bCitiDirect\s*(?:®|™)?\s+Commercial\s+Banking\b",
        "CITI_TOKEN_SERVICES": r"\bCiti\s+Token\s+Services\b",
    },
    "US_Bancorp": {
        "USB_AVVANCE": r"\bAvvance\b",
        "USB_ADVANCED_RECEIVABLES": r"\bAdvanced\s+Receivables\b",
    },
    "JPMorgan": {
        "JPM_FUSION_DATA_MESH": r"\bFusion\s+(?:Securities\s+Services\s+)?Data\s+Mesh\b",
        "JPM_FUSION_PRIVATE_MARKETS": r"\b(?:Fusion\s+)?Private\s+Markets\s+Data\s+Solutions\b",
    },
    "Citizens": {
        "CITIZENS_CASH_FLOW_FORECASTING": r"\bCash\s+Flow\s+Forecasting\b",
    },
}

INVENTORY_COLUMNS = [
    "bank", "document", "pages", "characters_extracted", "candidate_passages",
    "sha256", "extraction_status", "file_type", "publication_date",
    "date_basis", "source_url",
]
EVIDENCE_COLUMNS = [
    "evidence_id", "bank", "initiative_id", "document", "document_year_guess",
    "document_role_guess", "page", "evidence_excerpt", "review_status", "sha256",
    "publication_date", "date_basis", "source_url", "file_type", "locator",
    "review_flags", "section_heading", "attribution_basis",
]

MONTH = (
    r"January|February|March|April|May|June|July|August|September|"
    r"October|November|December"
)
DATE_PATTERNS = [
    (re.compile(rf"\b({MONTH})\s+\d{{1,2}},?\s+20\d{{2}}\b", re.I), "%B %d %Y"),
    (re.compile(rf"\b\d{{1,2}}\s+({MONTH})\s+20\d{{2}}\b", re.I), "%d %B %Y"),
    (re.compile(r"\b\d{1,2}/\d{1,2}/20\d{2}\b"), None),
    (re.compile(r"(?<!\d)20\d{2}-\d{2}-\d{2}(?=[Tt]|\b)"), "%Y-%m-%d"),
]

# 只清除高度確定的網站介面／列印資訊，避免刪除有用正文。
# Remove high-confidence website/print noise without deleting article content.
NOISE_RE = re.compile(
    r"(?:We use cookies and other tracking technologies|"
    r"tracking technologies and to the use|"
    r"prevention, analytics, and other purposes|"
    r"accordance with our Privacy|"
    r"^Skip to main content$|^Newsroom home$|^Press releases$|"
    r"^Subscribe to email alerts$|^Investor Relations$|"
    r"^View all news$|^Download PDF$)", re.I
)
END_OF_ARTICLE_RE = re.compile(
    r"^(?:About (?:Wells Fargo|Bank of America|Citi|U\.S\. Bank|U\.S\. Bancorp|LendPro|Elavon)|"
    r"Reporters may contact|Media Contacts?|News Release Category:)", re.I
)
SOURCE_URL_RE = re.compile(r"https?://[^\s]+", re.I)


def squash(text: str) -> str:
    """Normalize whitespace without rewriting the substance of evidence."""
    text = text.replace("\u00ad", "").replace("\xa0", " ")
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    return re.sub(r"\s+", " ", text).strip()


def clean_block(raw: str) -> str:
    lines = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or NOISE_RE.search(s):
            continue
        # 網站頁尾網址與頁碼不是研究內容。
        # Printed URLs and page counters are not research passages.
        if s.startswith(("https://newsroom.", "https://ir.usbank.com/", "https://www.citigroup.com/")):
            continue
        if re.fullmatch(r"\d+/\d+", s):
            continue
        lines.append(s)
    return squash(" ".join(lines))


def source_url_from_pdf(doc: fitz.Document) -> str:
    for page in list(doc)[:min(len(doc), 3)]:
        for item in SOURCE_URL_RE.findall(page.get_text("text")):
            url = item.rstrip(".,)")
            if any(host in url.lower() for host in (
                "newsroom.wf.com/", "newsroom.bankofamerica.com/",
                "citigroup.com/global/news/", "ir.usbank.com/news/", "elavon.com/company-news/",
            )):
                return url if "…" not in url and "..." not in url else ""
    return ""


class PDFLocator(str):
    """Keep historic evidence IDs stable while carrying PDF heading metadata."""

    def __new__(cls, value: str, is_heading: bool = False):
        result = str.__new__(cls, value)
        result.is_heading = is_heading
        return result


def pdf_heading_blocks(page: fitz.Page) -> list[tuple[float, float]]:
    """Detect high-confidence PDF headings using layout, not short-text alone.

    Text block IDs are taken from PyMuPDF's native block numbers. A heading is
    a font-emphasized standalone phrase, not a short KPI, date, or body sentence.
    An ordinary page boundary does NOT reset a product section.
    """
    blocks = [b for b in page.get_text("dict", sort=True)["blocks"]
              if b.get("type") == 0 and b.get("lines")]
    weighted_sizes = []
    for block in blocks:
        for line in block["lines"]:
            for span in line["spans"]:
                if span["text"].strip():
                    weighted_sizes.extend([float(span["size"])] * min(len(span["text"]), 60))
    body_size = median(weighted_sizes) if weighted_sizes else 10.0
    result = []
    for block in blocks:
        spans = [span for line in block["lines"] for span in line["spans"]
                 if span["text"].strip()]
        if not spans:
            continue
        text = squash(" ".join(span["text"] for span in spans))
        if not (6 <= len(text) <= 130 and re.search(r"[A-Za-z]{3}", text)):
            continue
        if text.endswith((".", "!", "?", ";", ",")) or re.fullmatch(r"[\d\W]+", text):
            continue
        prominent = max(span["size"] for span in spans) >= max(
            body_size * 1.18, body_size + 1.2)
        bold_chars = sum(len(span["text"]) for span in spans
                         if re.search(r"bold|black|heavy|demi", span["font"], re.I))
        total_chars = sum(len(span["text"]) for span in spans)
        strongly_bold = total_chars and bold_chars / total_chars >= 0.8 and len(text) <= 100
        # Font prominence alone is acceptable; boldness alone requires a short
        # heading-like phrase rather than an arbitrary emphasized paragraph.
        if prominent or (strongly_bold and len(block["lines"]) <= 2
                         and len(text.split()) <= 14):
            result.append((block["bbox"][0], block["bbox"][1]))
    return result


def read_pdf(path: Path) -> tuple[list[tuple[int | str, str, str]], int, str]:
    """Return page-local paragraphs, not merged whole-page keyword clusters."""
    units: list[tuple[int | str, str, str]] = []
    with fitz.open(path) as doc:
        pages = len(doc)
        url = source_url_from_pdf(doc)
        is_web_print = "annual" not in path.name.lower() and "report" not in path.name.lower()
        article_ended = False
        for page_num, page in enumerate(doc, 1):
            heading_positions = pdf_heading_blocks(page)
            segments = []
            for block_no, block in enumerate(page.get_text("blocks", sort=True), 1):
                x0, y0, x1, y1, raw, _, kind = block
                if kind != 0:
                    continue
                if is_web_print and (y1 < 36 or y0 > page.rect.height - 37):
                    continue
                text = clean_block(raw)
                if not text:
                    continue
                if is_web_print and END_OF_ARTICLE_RE.match(text):
                    article_ended = True
                if article_ended:
                    continue
                if is_web_print and len(text) < 110 and re.search(
                    r"^(?:About us|Newsroom|Our company|Help Center|"
                    r"Financials|Shareholder info|Locations|Careers|Investors|"
                    r"Our stories|Share|Home News)", text, re.I
                ):
                    continue
                segments.append((block_no, x0, y0, y1, text,
                                 any(abs(x0 - h_x) < 1 and abs(y0 - h_y) < 1
                                     for h_x, h_y in heading_positions)))

            # 網頁列印 PDF 常把一個段落拆成數個文字區塊。
            # Merge adjacent wrapped lines only, keeping section boundaries.
            if not is_web_print:
                for block_no, _, _, _, text, heading in segments:
                    locator = PDFLocator(f"p{page_num}_b{block_no}", heading)
                    units.append((page_num, locator, text))
                continue

            merged = []
            for block_no, x0, y0, y1, text, heading in segments:
                if merged:
                    last = merged[-1]
                    gap = y0 - last["bottom"]
                    continuation = (
                        not heading and not last["heading"]
                        and -2 <= gap <= 9 and abs(x0 - last["left"]) < 14
                        and not last["text"].rstrip().endswith((".", "!", "?", ":", "”"))
                    )
                    if continuation:
                        last["text"] += " " + text
                        last["bottom"] = y1
                        continue
                merged.append({"block_no": block_no, "left": x0,
                               "bottom": y1, "text": text, "heading": heading})
            for item in merged:
                locator = PDFLocator(f"p{page_num}_b{item['block_no']}", item["heading"])
                units.append((page_num, locator, item["text"]))
    return units, pages, url


def parse_html_bytes(
    raw: bytes, fallback_url: str = ""
) -> tuple[list[tuple[int | str, str, str]], int, str, str]:
    """Extract article text from HTML bytes without executing scripts.

    fallback_url is the original page URL from an MHTML Content-Location header.
    """
    soup = BeautifulSoup(raw, "html.parser")
    canonical = soup.find("link", rel=lambda v: v and "canonical" in str(v).lower())
    url = str(canonical.get("href", "")) if canonical else ""
    if not url.startswith(("http://", "https://")):
        url = fallback_url if fallback_url.startswith(("http://", "https://")) else ""

    published = ""
    for attrs in (
        {"property": "article:published_time"},
        {"name": "date"},
        {"name": "pubdate"},
        {"itemprop": "datePublished"},
    ):
        meta = soup.find("meta", attrs=attrs)
        if meta and meta.get("content"):
            published = str(meta["content"])
            break
    if not published:
        time_node = soup.find("time", attrs={"datetime": True})
        if time_node:
            published = str(time_node.get("datetime", ""))
    if not published:
        # Newsroom templates (including Citi) often publish the date in their
        # server-rendered pageInfo script rather than a standard <meta> field.
        # Restrict this search to explicit publication-date property names.
        head_text = str(soup.head or "")[:150000]
        found = re.search(
            r'(?:publishDate|datePublished|publicationDate|published_time)'
            r'\s*[=:]\s*[\"\\\'](20\d{2}-\d{2}-\d{2})(?:T[^\"\\\']*)?[\"\\\']',
            head_text, re.I
        )
        if found:
            published = found.group(1)
    if not published:
        # Fallback to the visible date close to the article title, not a
        # possibly unrelated body date or a website footer timestamp.
        h1 = soup.find("h1")
        if h1:
            parent = h1.parent
            for ancestor in [parent, parent.parent if parent else None]:
                if ancestor is not None:
                    around = ancestor.get_text(" ", strip=True)[:600]
                    date_found = parse_date(around)
                    if date_found:
                        published = date_found
                        break

    for tag in list(soup.find_all((
        "script", "style", "noscript", "template", "nav", "footer",
        "header", "aside", "form",
    ))):
        tag.decompose()
    for tag in list(soup.select(
        '[id*="cookie" i], [class*="cookie" i], '
        '[id*="consent" i], [class*="consent" i], '
        # 不要整個刪掉 aria-hidden=true：銀行公告會把 21%、70%、43%
        # 放在可見數字標記中，搭配隱藏的語音輔助文字。
        # Keep visible numeric spans even when aria-hidden=true; only remove
        # screen-reader-only duplicates to avoid deleting published KPI values.
        '[class*="breadcrumb" i], [class*="social-share" i], '
        '[class*="visually-hidden" i], [class*="sr-only" i]'
    )):
        tag.decompose()
    # Prefer the actual article body when the publisher marks it. Citi stores
    # headline highlights and the article body in different elements; using
    # the closest content container retains both without page navigation.
    content = next((t for t in (
        soup.find("article"), soup.find("main"),
        soup.select_one(".GpaInsightsDetail"),
        soup.select_one(".newsroom-article"), soup.body,
    ) if t and len(t.get_text(" ", strip=True)) > 150), soup)
    units: list[tuple[int | str, str, str]] = []
    seen: set[str] = set()
    # Banking newsrooms sometimes use styled <span class="section-subheader">
    # instead of semantic <h4> headings. Keep these to scope KPI bullet lists.
    article_nodes = content.find_all(
        lambda tag: tag.name in {"h1", "h2", "h3", "h4", "h5", "p", "li"}
        or (tag.name == "span" and "section-subheader" in tag.get("class", [])),
        recursive=True,
    )
    for idx, tag in enumerate(article_nodes, 1):
        text = clean_block(tag.get_text(" ", strip=True))
        key = text.casefold()
        # 公告正文後的公司介紹不是產品證據，不讓上個產品小節延伸至頁尾。
        # Stop at corporate boilerplate to prevent section-attribution leakage.
        if key in {
            "bank of america", "about bank of america", "about wells fargo",
            "about citi", "about u.s. bank", "about us",
            "about elavon", "about u.s. bancorp", "media contact", "media contacts",
        } or END_OF_ARTICLE_RE.match(text):
            break
        if len(text) < 20 or key in seen:
            continue
        seen.add(key)
        is_heading = (tag.name in {"h1", "h2", "h3", "h4", "h5"}
                      or (tag.name == "span" and "section-subheader" in tag.get("class", []))
                      or (tag.name == "p" and tag.find("strong") is not None
                          and len(text) <= 125 and tag.get_text(" ", strip=True) == tag.find("strong").get_text(" ", strip=True)))
        units.append(("", f"paragraph_{idx}" + ("_heading" if is_heading else ""), text))
    return units, 0, url, published


def read_html(path: Path) -> tuple[list[tuple[int | str, str, str]], int, str, str]:
    """Extract visible text from a locally saved HTML file."""
    return parse_html_bytes(path.read_bytes())


def read_mhtml(path: Path) -> tuple[list[tuple[int | str, str, str]], int, str, str]:
    """Extract the HTML MIME part from a saved MHTML/MHT web archive.

    MHTML may contain images, CSS, and scripts as separate MIME parts. Only
    the text/html part is read; embedded resources are neither run nor saved.
    """
    with path.open("rb") as stream:
        message = BytesParser(policy=policy.default).parse(stream)

    parts = [part for part in message.walk() if part.get_content_type() == "text/html"]
    if not parts:
        raise ValueError("MHTML does not contain a text/html MIME part")

    # Some archives include multiple HTML fragments; the largest is usually
    # the captured article rather than a small resource or iframe.
    part = max(parts, key=lambda item: len(item.get_payload(decode=True) or b""))
    html_bytes = part.get_payload(decode=True)
    if not html_bytes:
        raise ValueError("MHTML text/html MIME part has no content")
    url = str(part.get("Content-Location", "") or "")
    return parse_html_bytes(html_bytes, fallback_url=url)


def parse_date(text: str) -> str:
    for pattern, fmt in DATE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        raw = match.group(0).replace(",", "")
        try:
            if fmt:
                return datetime.strptime(raw.title(), fmt).strftime("%Y-%m-%d")
            month, day, year = map(int, raw.split("/"))
            return datetime(year, month, day).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def document_date(path: Path, units: list, html_meta_date: str = "") -> tuple[str, str, str]:
    # 發布日期優先於列印日期；年度報告年份不能當成發布日期。
    # Publication date takes priority; annual-report year is not a release date.
    if html_meta_date:
        value = parse_date(html_meta_date)
        if value:
            return value, "html_meta", value[:4]
    if "annual" not in path.name.casefold():
        header = " ".join(text for _, _, text in units[:12])[:3500]
        value = parse_date(header)
        if value:
            return value, "document_text", value[:4]
    year_match = re.search(r"(?<!\d)20(?:1\d|2\d)(?!\d)", path.name)
    return "", "filename_year_only" if year_match else "unknown", year_match.group(0) if year_match else ""


def other_initiatives(bank: str, initiative: str, text: str) -> list[str]:
    # 一段文字如果同時提到多個計畫，不自動歸屬成果。
    # A mixed-initiative passage cannot safely assign outcomes to one project.
    return [name for name, pattern in INITIATIVES[bank].items()
            if name != initiative and re.search(pattern, text, re.I)]


def split_into_sentences(text: str) -> list[str]:
    """Keep claims about different subproducts in separate evidence candidates.

    This is a conservative sentence boundary heuristic; it is NOT a complete NLP
    sentence tokenizer. Mixed-brand sentences retain a warning for human review.
    """
    parts = re.split(
        r'(?<!U\.S\.)(?<!U\.K\.)(?<!J\.D\.)(?<!Mr\.)(?<!Dr\.)'
        r'(?<=[.!?])\s+(?=[“"A-Z])', text
    )
    return [part.strip() for part in parts if part.strip()]


def heading_initiative(bank: str, text: str) -> str:
    """Detect chapter-like product headings, including ones without a colon."""
    if len(text) > 150 or text.rstrip().endswith(('.', '!', '?')):
        return ""
    for name, pattern in INITIATIVES.get(bank, {}).items():
        if re.match(pattern + r'(?:\s*[:：\-–—]|\s+enabled\s+by\b|\s*$)', text, re.I):
            return name
    return ""


def resets_product_section(text: str) -> bool:
    """Don't leak a prior product heading into another CashPro subproduct."""
    if re.search(r"\bcash[- ]forecasting\s+solution\b", text, re.I):
        return True
    return bool(re.match(
        r"^(?:What[’']s next|Looking ahead|Contact us|"
        r"CashPro:|CashPro forecasting|CashPro supply chain|"
        r"Coming soon to CashPro|A platform of innovation|"
        r"CashPro Insights|CashPro Search|CashPro transaction search|"
        r"About (?:Bank of America|Wells Fargo)|"
        r"CashPro: Innovation and momentum highlights)", text, re.I
    ))


def excerpt_from_block(text: str, match: re.Match, max_chars: int = 650) -> str:
    if len(text) <= max_chars:
        return text
    center = (match.start() + match.end()) // 2
    left = max(0, center - max_chars // 2)
    right = min(len(text), left + max_chars)
    left = max(0, right - max_chars)
    return ("…" if left else "") + text[left:right] + ("…" if right < len(text) else "")


# Broad, document-scoped retrieval is only used for narrowly titled source
# articles. Mixed-subproduct titles and annual reports are never auto-scoped.
# A document-scoped candidate is a retrieval suggestion, never verified
# product attribution. The LLM and the human reviewer must check the context.
METRIC_OR_ROLLOUT = re.compile(
    r"(?:\b\d+(?:[.,]\d+)*\s*%|\b\d[\d,]*(?:\.\d+)?\s*"
    r"(?:million|billion|thousand|sessions?|hours?|days?|weeks?|minutes?|seconds?|"
    r"countries|markets|locations|clients?|users?|transactions?|responses?)\b|"
    r"\b(?:third|thirds|half|quarters|pilot|roll.?out|launch\w*|deploy\w*|"
    r"integrat\w*|expand\w*|feature\w*|AI|APIs?|artificial intelligence|"
    r"machine learning|workflow\w*|satisfaction|adopt\w*|automat\w*|"
    r"survey\w*|ERP|financing|partner\w*|developer)\b)", re.I
)


def _document_scope(bank: str, path: Path, units: list) -> str:
    """Select a single initiative from the *article title*, not arbitrary body hits."""
    if "annual" in path.name.casefold() or "report" in path.name.casefold():
        return ""
    patterns = INITIATIVES.get(bank, {})
    # The first semantic article heading (or a short PDF title) is the anchor.
    headings = [txt for _, loc, txt in units[:15]
                if "_heading" in str(loc) and 12 <= len(txt) <= 180]
    if not headings:
        headings = [txt for _, _, txt in units[:8] if 12 <= len(txt) <= 180]
    headings.append(path.stem.replace("_", " "))
    for title in headings:
        found = [iid for iid, pat in patterns.items() if re.search(pat, title, re.I)]
        # A title covering Chat AND Search is intentionally not single-product.
        if len(found) > 1:
            return ""
        if len(found) == 1:
            return found[0]
    return ""


def _product_in_scope(bank: str, iid: str, text: str, heading: str) -> tuple[bool, str]:
    """Scope hints, NOT claims that all facts belong to the title initiative."""
    competing = other_initiatives(bank, iid, text)
    if competing:
        return False, ""
    if bank == "Citi" and iid == "CITI_DIRECT_COMMERCIAL":
        # ERP integration is separately branded as Citi Integrator; it must
        # not silently become a measured CitiDirect-wide improvement.
        if re.search(r"\bCiti\s+Integrator\b", text, re.I):
            return False, ""
    # Explicit references to other named tools, market research, unrelated
    # corporate metrics and investor boilerplate cannot be automatically
    # attributed to the article's headline initiative.
    if re.search(r"\bcash[- ]forecasting (?:solution|tool)\b|"
                 r"\bU\.S\. Bank Developer Portal\b|"
                 r"\bLendPro is a technology company\b|"
                 r"\b(?:Ipsos|J\.D\. Power)\b|"
                 r"\b(?:the company|Citi|U\.S\. Bancorp) does business in\b|"
                 r"\b(?:approximately|nearly) 70,000 employees\b|"
                 r"\b\$\d+(?:\.\d+)?\s*(?:billion|million) in assets\b", text, re.I):
        return False, ""
    if bank == "Citi" and iid == "CITI_TOKEN_SERVICES":
        if re.search(r"\bToken Services for (?:Cash|Trade)\b", heading, re.I):
            return True, "SUBPRODUCT_SCOPE_REVIEW"
    return True, "DOCUMENT_SCOPE_REVIEW"


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan_document(path: Path, data_root: Path) -> tuple[dict, list[dict]]:
    rel_path = path.relative_to(data_root)
    relative = rel_path.as_posix()
    bank = rel_path.parts[0] if len(rel_path.parts) >= 2 else "Unclassified"
    suffix = path.suffix.lower().lstrip(".")
    sha = hash_file(path)
    record = dict(bank=bank, document=relative, pages=0,
                  characters_extracted=0, candidate_passages=0, sha256=sha,
                  extraction_status="ok", file_type=suffix,
                  publication_date="", date_basis="", source_url="")
    evidence = []
    try:
        html_date = ""
        if suffix == "pdf":
            units, pages, url = read_pdf(path)
        elif suffix in {"html", "htm"}:
            units, pages, url, html_date = read_html(path)
        elif suffix in {"mhtml", "mht"}:
            units, pages, url, html_date = read_mhtml(path)
        else:
            raise ValueError(f"Unsupported file type: {suffix}")
        record["pages"] = pages
        record["source_url"] = url
        pub_date, date_basis, year = document_date(path, units, html_date)
        record["publication_date"] = pub_date
        record["date_basis"] = date_basis
        record["characters_extracted"] = sum(len(text) for _, _, text in units)
        if not units:
            record["extraction_status"] = "NO_SELECTABLE_TEXT_REQUIRES_REVIEW"
        patterns = INITIATIVES.get(bank, {})
        seen = set()
        active_section = ""
        section_heading = ""
        # Single-product headlines permit expanded retrieval of *surrounding*
        # paragraphs without requiring the product name in every sentence.
        # This is critical for US-only baseline usage, global sessions and
        # survey results. These still carry an unverified attribution warning.
        document_scope = _document_scope(bank, path, units)
        max_scoped_blocks = 80
        scoped_blocks = 0
        article_ended = False
        for page, locator, original_text in units:
            if article_ended:
                break
            is_heading = bool(getattr(locator, "is_heading", False)) or "_heading" in str(locator)
            if END_OF_ARTICLE_RE.match(original_text):
                article_ended = True
                break
            heading = heading_initiative(bank, original_text)
            if heading:
                active_section = heading
                section_heading = original_text
            elif is_heading:
                # Any new heading ends the previous product-specific section;
                # the doc-title scope can still include generic paragraphs.
                active_section = ""
                section_heading = original_text
            elif resets_product_section(original_text):
                active_section = ""
                section_heading = original_text

            # A paragraph switching to an explicitly different product must
            # not inherit a preceding product header (even for later sentences
            # that omit the new product name).
            other_topic_block = bool(re.search(
                r"\b(?:cash[- ]forecasting solution|Citi Integrator|"
                r"CashPro Forecasting|CashPro Search|U\.S\. Bank Developer Portal)\b",
                original_text, re.I
            )) and not bool(heading_initiative(bank, original_text))
            parts = split_into_sentences(original_text)
            for part_number, text in enumerate(parts, 1):
                if len(text) < 22:
                    continue
                # An informative headline with the product and rollout action
                # can be valid source evidence; generic section titles cannot.
                if is_heading and not (
                    isinstance(locator, PDFLocator)
                    and len(text) >= 50
                    and re.search(r"\b(?:launch\w*|power\w*|announc\w*|deploy\w*|AI)\b", text, re.I)
                    and any(re.search(pat, text, re.I) for pat in patterns.values())
                ):
                    continue
                part_locator = f"{locator}_s{part_number}" if len(parts) > 1 else locator
                for initiative_id, pattern in patterns.items():
                    masked = text
                    if initiative_id == "WF_FARGO_ASSISTANT":
                        masked = re.sub(r"\bWells\s+Fargo\b", lambda m: " " * len(m.group()),
                                        text, flags=re.I)
                    hit = re.search(pattern, masked, re.I)
                    competing = other_initiatives(bank, initiative_id, text)
                    section_only = bool(not hit and active_section == initiative_id
                                        and not competing and not other_topic_block
                                        and METRIC_OR_ROLLOUT.search(text))
                    scoped = bool(not hit and not section_only
                                  and initiative_id == document_scope
                                  and scoped_blocks < max_scoped_blocks
                                  and not other_topic_block
                                  and active_section in {"", initiative_id}
                                  and METRIC_OR_ROLLOUT.search(text))
                    if not (hit or section_only or scoped):
                        continue
                    allowed, scope_warning = _product_in_scope(bank, initiative_id, text, section_heading)
                    if scoped and not allowed:
                        continue
                    # A parent brand or one-off name mention cannot prove that
                    # the sentence's numeric performance belongs to it.
                    excerpt = excerpt_from_block(text, hit) if hit else text[:1000]
                    key = (initiative_id, page, squash(excerpt).casefold())
                    if key in seen:
                        continue
                    seen.add(key)
                    flags = []
                    if competing:
                        flags.append("MULTI_INITIATIVE_CONTEXT")
                    if section_only:
                        flags.append("SECTION_ATTRIBUTION_UNVERIFIED")
                    if scoped:
                        flags.append(scope_warning)
                        scoped_blocks += 1
                    if len(excerpt) < 100:
                        flags.append("SHORT_CONTEXT")
                    if re.search(r"\bannouncement\s+(?:\w+\s+){1,8}\d+(?:\.\d+)?%", excerpt, re.I):
                        flags.append("ACCESSIBILITY_TEXT_REVIEW")
                    evidence.append({
                        "evidence_id": f"{sha[:12]}_{part_locator}_{initiative_id}",
                        "bank": bank, "initiative_id": initiative_id,
                        "document": relative, "document_year_guess": year,
                        "document_role_guess": "unassigned", "page": page,
                        "evidence_excerpt": excerpt,
                        "review_status": "PENDING_HUMAN_REVIEW",
                        "sha256": sha, "publication_date": pub_date,
                        "date_basis": date_basis, "source_url": url,
                        "file_type": suffix, "locator": part_locator,
                        "review_flags": ";".join(flags),
                        "section_heading": section_heading if
                            active_section == initiative_id or scoped else "",
                        "attribution_basis": "explicit_name" if hit else
                            ("section_heading" if section_only else "document_title"),
                    })
        if units and not evidence:
            record["extraction_status"] = "NO_TARGET_MENTIONS"
    except Exception as exc:
        record["extraction_status"] = f"ERROR: {type(exc).__name__}: {exc}"
    record["candidate_passages"] = len(evidence)
    return record, evidence


def assign_role_hints(evidence: list[dict]) -> None:
    # Year-only documents are NOT assigned fictional December 31 publication dates.
    # Compare different years reliably; within one year, compare only when all
    # documents have precise dates. Otherwise leave the guess unassigned.
    by_initiative = defaultdict(dict)
    for row in evidence:
        key = (row["bank"], row["initiative_id"])
        stamp = row.get("publication_date") or row.get("document_year_guess", "")
        by_initiative[key][row["document"]] = stamp
    for row in evidence:
        key = (row["bank"], row["initiative_id"])
        stamps = list(by_initiative[key].values())
        stamp = row.get("publication_date") or row.get("document_year_guess", "")
        if not stamp or len(stamps) < 2:
            continue
        years = {s[:4] for s in stamps if re.fullmatch(r"20\d{2}(?:-\d{2}-\d{2})?", s)}
        if len(years) >= 2:
            row["document_role_guess"] = (
                "baseline_guess" if stamp[:4] == min(years) else "followup_guess")
        elif (len(years) == 1 and all(re.fullmatch(r"20\d{2}-\d{2}-\d{2}", s)
                                          for s in stamps)
              and len(set(stamps)) >= 2):
            row["document_role_guess"] = (
                "baseline_guess" if stamp == min(stamps) else "followup_guess")
        # A same-year mix of annual reports and dated press releases stays unassigned.


def save_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def run(data_root: Path, output_root: Path) -> None:
    if not data_root.is_dir():
        raise SystemExit(f"Data directory not found: {data_root}")
    sources = sorted(p for p in data_root.rglob("*")
                     if p.is_file() and p.suffix.lower() in {".pdf", ".html", ".htm", ".mhtml", ".mht"})
    if not sources:
        raise SystemExit("No PDF/HTML/MHTML documents found in data/.")
    inventory = []
    evidence = []
    for path in sources:
        record, passages = scan_document(path, data_root)
        inventory.append(record)
        evidence.extend(passages)
        print(f"{record['document']} | {record['pages']} pages | "
              f"{len(passages)} candidates | {record['extraction_status']}")
    assign_role_hints(evidence)
    save_csv(output_root / "document_inventory.csv", INVENTORY_COLUMNS, inventory)
    save_csv(output_root / "evidence_candidates.csv", EVIDENCE_COLUMNS, evidence)
    print(f"\nProcessed {len(sources)} documents; {len(evidence)} candidate excerpts.")
    print(f"Results: {output_root.resolve()}")
    print("IMPORTANT: Keyword candidates only; NOT verified commitments or outcomes.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    args = parser.parse_args()
    run(args.data, args.output)


if __name__ == "__main__":
    main()
