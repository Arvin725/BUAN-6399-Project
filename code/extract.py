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
    "review_flags", "section_heading",
]

MONTH = (
    r"January|February|March|April|May|June|July|August|September|"
    r"October|November|December"
)
DATE_PATTERNS = [
    (re.compile(rf"\b({MONTH})\s+\d{{1,2}},?\s+20\d{{2}}\b", re.I), "%B %d %Y"),
    (re.compile(rf"\b\d{{1,2}}\s+({MONTH})\s+20\d{{2}}\b", re.I), "%d %B %Y"),
    (re.compile(r"\b\d{1,2}/\d{1,2}/20\d{2}\b"), None),
    (re.compile(r"\b20\d{2}-\d{2}-\d{2}\b"), "%Y-%m-%d"),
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
    r"^(?:About (?:Wells Fargo|Bank of America|Citi|U\.S\. Bank)|"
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


def read_pdf(path: Path) -> tuple[list[tuple[int | str, str, str]], int, str]:
    """Return page-local paragraphs, not merged whole-page keyword clusters."""
    units: list[tuple[int | str, str, str]] = []
    with fitz.open(path) as doc:
        pages = len(doc)
        url = source_url_from_pdf(doc)
        is_web_print = "annual" not in path.name.lower() and "report" not in path.name.lower()
        article_ended = False
        for page_num, page in enumerate(doc, 1):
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
                segments.append((block_no, x0, y0, y1, text))

            # 網頁列印 PDF 常把一個段落拆成數個文字區塊。
            # Merge adjacent wrapped lines only, keeping section boundaries.
            if not is_web_print:
                for block_no, _, _, _, text in segments:
                    units.append((page_num, f"p{page_num}_b{block_no}", text))
                continue

            merged = []
            for block_no, x0, y0, y1, text in segments:
                if merged:
                    last = merged[-1]
                    gap = y0 - last["bottom"]
                    continuation = (
                        -2 <= gap <= 9 and abs(x0 - last["left"]) < 14
                        and not last["text"].rstrip().endswith((".", "!", "?", ":", "”"))
                    )
                    if continuation:
                        last["text"] += " " + text
                        last["bottom"] = y1
                        continue
                merged.append({"block_no": block_no, "left": x0,
                               "bottom": y1, "text": text})
            for item in merged:
                units.append((page_num, f"p{page_num}_b{item['block_no']}", item["text"]))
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
    content = next((t for t in (soup.find("article"), soup.find("main"), soup.body)
                    if t and len(t.get_text(" ", strip=True)) > 150), soup)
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
        if tag.name in {"h1", "h2", "h3", "h4", "h5"} and key in {
            "bank of america", "about bank of america", "about wells fargo",
            "about citi", "about u.s. bank", "about us",
        }:
            break
        if len(text) < 20 or key in seen or END_OF_ARTICLE_RE.match(text):
            continue
        seen.add(key)
        units.append(("", f"paragraph_{idx}", text))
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
        value = parse_date(html_meta_date[:10])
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
    parts = re.split(r'(?<=[.!?])\s+(?=[“"A-Z])', text)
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
        metric_hint = re.compile(
            r"(?:\b\d+(?:\.\d+)?\s*%|\b\d+(?:,\d{3})*\s*"
            r"(?:seconds?|minutes?|hours?|million|billion)\b)", re.I
        )
        for page, locator, original_text in units:
            # A heading carries its context into immediately following metric lists.
            # E.g. "CashPro Chat enabled by ... Erica" -> "41%" and "16%".
            heading = heading_initiative(bank, original_text)
            if heading:
                active_section = heading
                section_heading = original_text
            elif resets_product_section(original_text):
                active_section = ""
                section_heading = ""

            # Split multi-brand paragraphs BEFORE keyword attribution. In the
            # 2025 announcement, Chat statistics precede Search statistics.
            parts = split_into_sentences(original_text)
            for part_number, text in enumerate(parts, 1):
                part_locator = f"{locator}_s{part_number}" if len(parts) > 1 else locator
                for initiative_id, pattern in patterns.items():
                    masked = text
                    if initiative_id == "WF_FARGO_ASSISTANT":
                        masked = re.sub(r"\bWells\s+Fargo\b", lambda m: " " * len(m.group()),
                                        text, flags=re.I)
                    match = re.search(pattern, masked, re.I)
                    competing = other_initiatives(bank, initiative_id, text)
                    section_only = (
                        not match and active_section == initiative_id
                        and not competing and metric_hint.search(text) is not None
                    )
                    if not match and not section_only:
                        continue
                    excerpt = excerpt_from_block(text, match) if match else text[:650]
                    key = (initiative_id, page, squash(excerpt).casefold())
                    if key in seen:
                        continue
                    seen.add(key)
                    mixed = other_initiatives(bank, initiative_id, excerpt)
                    flags = ["MULTI_INITIATIVE_CONTEXT"] if mixed else []
                    if section_only:
                        flags.append("SECTION_CONTEXT_UNVERIFIED")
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
                        "section_heading": section_heading if active_section == initiative_id else "",
                    })
        if units and not evidence:
            record["extraction_status"] = "NO_TARGET_MENTIONS"
    except Exception as exc:
        record["extraction_status"] = f"ERROR: {type(exc).__name__}: {exc}"
    record["candidate_passages"] = len(evidence)
    return record, evidence


def assign_role_hints(evidence: list[dict]) -> None:
    # 依日期提供候選先後順序；不宣稱是實際的首次承諾。
    # Chronology is a review hint, not proof of first commitment.
    dates = defaultdict(set)
    for row in evidence:
        key = (row["bank"], row["initiative_id"])
        stamp = row["publication_date"] or row["document_year_guess"]
        if stamp:
            dates[key].add(stamp)
    for row in evidence:
        key = (row["bank"], row["initiative_id"])
        stamp = row["publication_date"] or row["document_year_guess"]
        ordered = sorted(dates[key])
        if len(ordered) >= 2 and stamp:
            row["document_role_guess"] = ("baseline_guess" if stamp == ordered[0]
                                          else "followup_guess")
        elif "_announcement" in row["document"].lower():
            row["document_role_guess"] = "baseline_guess"
        elif "_followup" in row["document"].lower() or "annual_report" in row["document"].lower():
            row["document_role_guess"] = "followup_guess"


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
