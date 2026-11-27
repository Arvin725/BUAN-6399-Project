"""One-time FV-A4 acquisition tool; no API, no DB access, no overwrite."""
import argparse
import csv
import hashlib
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

import pymupdf

MAX_BYTES = 300 * 1024 * 1024


def inspect_pdf(path):
    with path.open('rb') as stream:
        if b'%PDF-' not in stream.read(1024):
            raise ValueError('Not a PDF (possibly an access-denied page)')
    with pymupdf.open(path) as doc:
        if doc.needs_pass or doc.page_count < 1:
            raise ValueError('Encrypted or empty PDF')
        pages = doc.page_count
        text_pages = sum(bool(page.get_text().strip()) for page in doc)
    if not text_pages:
        raise ValueError('No selectable text; manual OCR/review required')
    with path.open('rb') as stream:
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'pages': pages, 'text_pages': text_pages, 'bytes': path.stat().st_size, 'sha256': sha}


def acquire(row, root):
    target = root / row['target_path']
    if not target.resolve().is_relative_to((root / 'data').resolve()):
        raise ValueError('Unsafe target outside data/')
    if target.exists():
        return 'EXISTING', inspect_pdf(target)
    if row['status_at_inventory'] == 'existing' or row['method'] != 'pdf':
        return 'MANUAL_REQUIRED', {}
    target.parent.mkdir(parents=True, exist_ok=True)
    request = Request(row['source_url'], headers={'User-Agent': 'BankAI academic document collection/1.0', 'Accept': 'application/pdf,*/*;q=0.5'})
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.part', delete=False) as out:
            temp = Path(out.name)
            with urlopen(request, timeout=90) as response:
                total = 0
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise ValueError('File exceeds 300 MiB limit')
                    out.write(chunk)
                resolved_url = response.geturl()
        info = inspect_pdf(temp)
        # Exclusive create prevents overwriting even if another process added the file.
        with target.open('xb') as out:
            try:
                with temp.open('rb') as source:
                    while chunk := source.read(1024 * 1024):
                        out.write(chunk)
            except Exception:
                out.close()
                target.unlink(missing_ok=True)
                raise
        return 'DOWNLOADED', {**info, 'resolved_url': resolved_url}
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=Path.cwd())
    parser.add_argument('--include-supplement-pdfs', action='store_true')
    parser.add_argument('--preflight', action='store_true', help='Run actual BankAI preparation on each selected file, without an LLM call')
    parser.add_argument('--compare-modes', action='store_true', help='Compare full and focused plans offline (requires --preflight)')
    parser.add_argument('--check-only', action='store_true', help='Check local files without downloading')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--report', type=Path, default=None, help='Write CSV to an explicit new file (never overwrite)')
    args = parser.parse_args()
    if args.compare_modes and not args.preflight:parser.error('--compare-modes requires --preflight')
    root = args.project.resolve()
    if not (root / 'code/extraction.py').is_file() or not (root / 'data').is_dir():
        parser.error('Run in BankAI project root (or specify --project).')
    with (root / 'docs/corpus_manifest.csv').open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    selected = [r for r in rows if r['source_type'] == 'annual' or (args.include_supplement_pdfs and r['method'] == 'pdf')]
    if args.dry_run:
        for r in selected:
            print(('EXISTS' if (root/r['target_path']).exists() else 'MISSING'), r['target_path'])
        return 0
    if args.preflight:
        sys.path.insert(0, str(root / 'code'))
        from extraction import prepare
    results = []
    for row in selected:
        result = dict(row, checked_at_utc=datetime.now(timezone.utc).isoformat())
        try:
            target = root / row['target_path']
            if args.check_only and not target.exists():
                status, info = 'MISSING', {}
            else:
                status, info = acquire(row, root)
            result.update(status=status, **info)
            if args.preflight and status in {'EXISTING','DOWNLOADED'}:
                try:
                    prepared = prepare([(target.name, target.read_bytes())])
                    from extraction import partition_work_units, select_analysis_scope
                    report=prepared.pdf_diagnostics.get(prepared.documents[0].document_id,{})
                    result.update(preflight_status='OK', input_chars=sum(len(s.text) for s in prepared.sections), baseline_calls=len(prepared.call_groups),
                                  work_units=len(partition_work_units(prepared.call_groups)),
                                  blank_pages=','.join(map(str,report.get('blank_visible_pages',[]))),
                                  decorative_pages=','.join(map(str,report.get('decorative_pages',[]))),
                                  unresolved_pages=','.join(map(str,report.get('unresolved_pages',[]))))
                    if args.compare_modes:
                        focus=select_analysis_scope(prepared,'focused').selection
                        result.update(focused_calls=focus['selected_calls'],focused_characters=focus['selected_characters'],focused_omitted_sections=len(focus['omitted_section_ids']))
                except Exception as exc:
                    result.update(preflight_status='FAILED', preflight_error=str(exc))
        except Exception as exc:
            result.update(status='FAILED', error=str(exc))
        results.append(result)
        print(f"[{result['status']}] {row['target_path']} {result.get('error','')} {result.get('preflight_error','')}")
        if result.get('preflight_status') == 'OK':
            print(f"  Preflight OK | {result['input_chars']:,} characters | {result['baseline_calls']:,} calls | {result['work_units']} work units")
            if args.compare_modes:
                print(f"  Focused: {result['focused_calls']:,}/{result['baseline_calls']:,} baseline calls | {result['focused_omitted_sections']:,} unsubmitted sections")
            if result.get('unresolved_pages'):
                print(f"  REVIEW (not a download failure): page(s) {result['unresolved_pages']} need manual/OCR review")
    # A duplicate is a review flag, not permission to delete anything.
    seen = {}
    for result in results:
        if digest := result.get('sha256'):
            if digest in seen:
                result['duplicate_of'] = seen[digest]
            else:
                seen[digest] = result['target_path']
    fields = list(dict.fromkeys(k for row in results for k in row))
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    log = args.report.resolve() if args.report else root / 'output' / 'validation' / stamp / 'corpus_acquisition.csv'
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader(); writer.writerows(results)
    valid = sum(r['status'] in {'EXISTING','DOWNLOADED'} for r in results)
    print(f'\nReadable PDFs: {valid}/{len(results)}; log: {log}')
    if args.preflight:
        ok=[r for r in results if r.get('preflight_status')=='OK']
        print(f'Preflight OK: {len(ok)}/{len(results)}; sum of individual baseline calls: {sum(r["baseline_calls"] for r in ok):,}; documents with unresolved pages: {sum(bool(r.get("unresolved_pages")) for r in ok)}')
    if args.compare_modes:
        print(f"Focused baseline (individual): {sum(r['focused_calls'] for r in ok):,}; full baseline: {sum(r['baseline_calls'] for r in ok):,}. Exploratory only, not validated recall.")
    return int(valid != len(results) or any(r.get('duplicate_of') or r.get('preflight_status') == 'FAILED' for r in results))


if __name__ == '__main__':
    sys.exit(main())
