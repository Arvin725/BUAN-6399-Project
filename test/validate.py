"""Unified offline release gate. Run from the project root with uv.

Creates a new report directory and a SQLite backup; runs current tests on an
isolated copy. Never calls a paid model or approves research records.
"""
from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'code'))
from integrity import backup_database, file_digest, inventory, source_traceability, discovery_traceability, table_fingerprints, write_json
from tracking import current_registry, read_report, read_discovery, source_inventory_summary
from analytics import export_bundle
from evaluation import evaluate, load_batches_from_db, read_cases, verify_source_anchors
from models import ResearchBatch
from ui_pages import PAGES, context, diagnostics


def run_isolated_tests(root, backup, report_dir):
    """Copy only active code, configuration, source data and the immutable DB.
    No .env, historical output, or paid API credentials are passed to tests.
    """
    with tempfile.TemporaryDirectory(prefix='bankai-validation-') as directory:
        work = Path(directory)
        for name in ('code', 'test', 'data', 'demo', '.streamlit'):
            source = root / name
            if not source.is_dir():
                raise FileNotFoundError(f'Required project folder missing: {source}')
            shutil.copytree(source, work / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.bak'))
        if not (work / '.streamlit' / 'config.toml').is_file():
            raise FileNotFoundError('Required .streamlit/config.toml was not copied')
        (work / 'docs').mkdir()
        shutil.copy2(root/'docs'/'source_registry.json', work/'docs'/'source_registry.json')
        # Aggregate release-draft checks run on the same isolated copy.
        for name in ('SPONSOR_CODED_SUMMARY.csv','SPONSOR_FINDINGS.md'):
            if (root/'docs'/name).is_file():shutil.copy2(root/'docs'/name,work/'docs'/name)
        # Current archive and study regressions depend on frozen research evidence.
        evidence=root/'docs'/'corpus_review_evidence'
        if evidence.is_dir():
            shutil.copytree(evidence,work/'docs'/'corpus_review_evidence',ignore=shutil.ignore_patterns('__pycache__','*.pyc','.env','*.bak'))
        (work / 'output').mkdir()
        shutil.copy2(backup, work / 'output' / 'research.sqlite3')
        if (root/'output/workspace/issuer_catalog.json').is_file():
            (work/'output/workspace').mkdir()
            shutil.copy2(root/'output/workspace/issuer_catalog.json',work/'output/workspace/issuer_catalog.json')
            if (root/'output/workspace/issuer_receipts').is_dir():shutil.copytree(root/'output/workspace/issuer_receipts',work/'output/workspace/issuer_receipts')
        env = os.environ.copy()
        for key in list(env):
            if key.startswith(('OPENAI_', 'AZURE_OPENAI_')):
                env.pop(key, None)
        env['PYTHONIOENCODING'] = 'utf-8'
        env['PYTHONPATH'] = os.pathsep.join([str(work/'code'),str(work/'test')])
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        command = [sys.executable, '-m', 'unittest', 'discover', '-s', 'test', '-p', 'test_*.py', '-v']
        try:
            result = subprocess.run(command, cwd=work, env=env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, encoding='utf-8', errors='replace', timeout=900)
        except subprocess.TimeoutExpired as exc:
            output=exc.stdout or ''
            if isinstance(output,bytes): output=output.decode('utf8',errors='replace')
            (report_dir/'test_log.txt').write_text(output,encoding='utf8')
            return {'current_gate_passed':False,'timeout':True,'tests_run':None,'unexpected_failures':['Test execution timed out']}
    log = result.stdout
    (report_dir / 'test_log.txt').write_text(log, encoding='utf-8')
    ran = re.search(r'^Ran (\d+) tests? in ', log, re.M)
    if not ran:
        return {'current_gate_passed':False,'tests_run':None,'unexpected_failures':['Incomplete test runner output']}
    failures = []
    for typ, method, cls in re.findall(r'^(FAIL|ERROR): (\S+) \(([^)]+)\)', log, re.M):
        failures.append({'kind':typ,'test_id':cls if cls.endswith('.'+method) else cls+'.'+method})
    skipped = len(re.findall(r' \.\.\. skipped ',log))
    count = int(ran.group(1))
    # A unittest method may report multiple failing subtests. Those events
    # must not be subtracted repeatedly from the number of test methods run.
    # On a failed run, report the count of events but do not infer a pass count
    # (setUpClass errors and skipped subtests can also be outside that count).
    passed=count-skipped if result.returncode==0 and not failures and skipped==0 else None
    smoke = any('test_all_routes_bilingual_headless (test_ui.M4Tests.test_all_routes_bilingual_headless) ... ok' in line for line in log.splitlines())
    return {'tests_run':count,'passed':passed,'failed_or_errored':len(failures),
            'failure_count_unit':'reported_error_or_failure_events_including_subtests',
            'distinct_failure_test_ids':len({f['test_id'] for f in failures}),
            'skipped':skipped,'unexpected_failures':failures,'runner_exit_code':result.returncode,
            'headless_route_smoke_passed':smoke,'current_gate_passed':result.returncode==0 and not failures and smoke}


def run_corpus_preflight(root, report_dir):
    """Run the existing acquisition tool in local-only mode; preserve its full CSV."""
    started = perf_counter()
    csv_path = report_dir / 'corpus_preflight.csv'
    log_path = report_dir / 'corpus_preflight_log.txt'
    command = [sys.executable, str(root / 'download_corpus.py'), '--project', str(root),
               '--check-only', '--preflight', '--compare-modes', '--report', str(csv_path)]
    env = {k: v for k, v in os.environ.items() if not k.startswith(('OPENAI_', 'AZURE_OPENAI_'))}
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    result = {'requested': True, 'passed': False, 'report': str(csv_path), 'log': str(log_path)}
    try:
        with (root / 'docs' / 'corpus_manifest.csv').open(encoding='utf-8-sig', newline='') as f:
            expected = [r['target_path'] for r in csv.DictReader(f) if r['source_type'] == 'annual']
        completed = subprocess.run(command, cwd=root, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, encoding='utf-8', errors='replace', timeout=1800)
        log_path.write_text(completed.stdout, encoding='utf-8')
        result['runner_exit_code'] = completed.returncode
        with csv_path.open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        ok = [r for r in rows if r.get('preflight_status') == 'OK' and
              r.get('status') in {'EXISTING', 'DOWNLOADED'}]
        problems = [r['target_path'] for r in rows if r not in ok or r.get('duplicate_of')]
        complete = (bool(expected) and len(set(expected)) == len(expected) and
                    sorted(expected) == sorted(r['target_path'] for r in rows))
        result.update(expected_documents=len(expected), checked_documents=len(rows),
                      preflight_ok=len(ok), full_baseline_calls=sum(int(r['baseline_calls']) for r in ok),
                      focused_baseline_calls=sum(int(r['focused_calls']) for r in ok),
                      unsubmitted_sections=sum(int(r['focused_omitted_sections']) for r in ok),
                      unresolved_pages=[{'document': r['target_path'], 'pages': r['unresolved_pages']}
                                        for r in ok if r.get('unresolved_pages')],
                      failures=problems, manifest_coverage_complete=complete)
        result['passed'] = completed.returncode == 0 and complete and not problems and len(ok) == len(expected)
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or ''
        if isinstance(output, bytes): output = output.decode('utf-8', errors='replace')
        log_path.write_text(output, encoding='utf-8')
        result['error'] = 'Corpus preflight timed out'
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        result['error'] = str(exc)
    result['seconds'] = round(perf_counter() - started, 3)
    return result


def run_r2_preflight(root, report_dir):
    """Verify the new engine against every registered original, not just annuals."""
    started = perf_counter()
    target = report_dir / 'registered_corpus_preflight.json'
    log = report_dir / 'registered_corpus_preflight_log.txt'
    result = {'requested': True, 'passed': False, 'report': str(target), 'log': str(log)}
    env = {k: v for k, v in os.environ.items() if not k.startswith(('OPENAI_', 'AZURE_OPENAI_'))}
    env.update(PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
    try:
        from issuers import registered_rows
        registry = registered_rows(root,json.loads((root/'docs/source_registry.json').read_text(encoding='utf-8'))['sources'])
        expected = sorted((r['path'], r['file_sha256']) for r in registry)
        child = subprocess.run([sys.executable, str(root/'code/jobs.py'), 'r2-preflight',
            '--project', str(root), '--report', str(target)], cwd=root, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace', timeout=1800)
        log.write_text(child.stdout, encoding='utf-8')
        result['runner_exit_code'] = child.returncode
        report = json.loads(target.read_text(encoding='utf-8'))
        actual = sorted((r['path'], r['sha256']) for r in report['source_files'])
        complete = bool(expected) and len(set(expected)) == len(expected) and expected == actual
        result.update({k:v for k,v in report.items() if k not in ('passed','source_files')})
        result['registry_coverage_complete'] = complete
        result['passed'] = bool(child.returncode == 0 and complete and report['passed'] is True
            and report['documents'] == len(expected) and report['api_calls'] == 0
            and all(r['text_layer_conserved'] is True for r in report['source_files']))
    except subprocess.TimeoutExpired as exc:
        output=exc.stdout or ''
        log.write_text(output.decode('utf-8',errors='replace') if isinstance(output,bytes) else output,encoding='utf-8')
        result['error']='R2 corpus preflight timed out'
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result['error']=str(exc)
    result['seconds']=round(perf_counter()-started,3)
    return result


def run_all_corpus_preflight(root, out):
    legacy=run_corpus_preflight(root,out)
    r2=run_r2_preflight(root,out)
    return {**legacy,'legacy_passed':legacy['passed'],'r2':r2,'passed':bool(legacy['passed'] and r2['passed'])}


def run_release_checks(root, backup, out, *, corpus=False, serial=False):
    """Independent read-only checks may overlap; no test result is cached or skipped."""
    started = perf_counter()
    if corpus and not serial:
        with ThreadPoolExecutor(max_workers=2) as pool:
            regression = pool.submit(run_isolated_tests, root, backup, out)
            preflight = pool.submit(run_all_corpus_preflight, root, out)
            tests, corpus_result = regression.result(), preflight.result()
    else:
        tests = run_isolated_tests(root, backup, out)
        corpus_result = (run_all_corpus_preflight(root, out) if corpus else
                         {'requested': False, 'passed': None, 'status': 'NOT_REQUESTED'})
    return tests, corpus_result, {'execution': 'parallel' if corpus and not serial else 'serial',
                                 'seconds': round(perf_counter() - started, 3)}


def run_browser_check(root,out):
    """Use the current isolated browser runner, not the retired R2 report schema."""
    from browser_check import isolated_env
    folder=out/'browser'
    report={'requested':True,'passed':False,'report':str(folder/'browser_report.json')}
    expected={(p,l) for p in PAGES for l in ('zh','en')}
    expected.update((p,l) for p in ('archive_search_export','authorization_gate','new_candidate_export') for l in ('zh','en'))
    expected.update({('upload_and_prepare','en'),('injected_result_and_fresh_consent','zh')})
    try:
        # Runner creates its own output directory. The standalone ZIP is transient
        # here because the parent validation report already retains the raw results.
        with tempfile.TemporaryDirectory(prefix='bankai-browser-report-') as tmp:
            result=subprocess.run([sys.executable,str(root/'test/browser_check.py'),'--root',str(root),'--out',str(folder),'--archive',str(Path(tmp)/'browser.zip')],cwd=root,env=isolated_env(),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf8',errors='replace',timeout=900)
        (out/'browser_runner_log.txt').write_text(result.stdout,encoding='utf8')
        data=json.loads((folder/'browser_report.json').read_text(encoding='utf8'))
        checks=data.get('checks',[])
        actual={(x.get('check'),x.get('language')) for x in checks if x.get('passed') is True}
        report.update(data,requested=True,runner_exit_code=result.returncode)
        report['passed']=bool(result.returncode==0 and data.get('passed') is True and data.get('provider_attempts')==0 and data.get('injected_attempts')==2 and data.get('copied_originals')==25 and data.get('page_errors')==[] and actual==expected and len(checks)==len(expected))
    except (OSError,ValueError,TypeError,subprocess.TimeoutExpired) as exc:
        report['failure']=str(exc)
    return report


def compact_validation_artifacts(out, *, keep=False):
    """Record exact disposable smoke bytes before pruning. Never touch production data."""
    out=Path(out).resolve()
    raw=out/'live'/'http'
    snapshot=out/'research_snapshot.sqlite3'
    if raw.is_symlink() or snapshot.is_symlink() or (out/'live').is_symlink():
        raise ValueError('Refusing symlink in validation artifacts')
    candidates=([snapshot] if snapshot.is_file() else [])
    if raw.is_dir():
        for path in raw.rglob('*'):
            if path.is_symlink():raise ValueError('Refusing symlink in validation raw store')
            if path.is_file():candidates.append(path)
    entries=[{'path':path.relative_to(out).as_posix(),'bytes':path.stat().st_size,'sha256':file_digest(path)} for path in sorted(candidates)]
    write_json(out/'artifact_manifest.json',{'retention':'full' if keep else 'compact','artifacts':entries,'bytes':sum(x['bytes'] for x in entries),'note':'Smoke-only artifacts, not production research evidence. Use --keep-artifacts for full reproducibility.'})
    if not keep:
        if raw.is_dir():shutil.rmtree(raw)
        if snapshot.is_file():snapshot.unlink()
    return {'retention':'full' if keep else 'compact','artifact_count':len(entries),'artifact_bytes':sum(x['bytes'] for x in entries)}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',type=Path,default=ROOT/'output'/'research.sqlite3')
    p.add_argument('--out',type=Path,default=None)
    p.add_argument('--as-of',default=date.today().isoformat())
    p.add_argument('--corpus',action='store_true',help='Also check annual reports and every registered R2 original offline')
    p.add_argument('--serial',action='store_true',help='Run regression and corpus checks sequentially (low-memory or slow disk)')
    p.add_argument('--browser',action='store_true',help='Run isolated real Streamlit browser acceptance; requires Playwright and Edge on Windows')
    p.add_argument('--live','--r6-live',dest='r6_live',action='store_true',help='Run free SEC and local embedding smoke tests; no paid calls')
    p.add_argument('--keep-artifacts',action='store_true',help='Retain raw smoke HTTP payloads and validation DB snapshot')
    p.add_argument('--download-embedding',action='store_true',help='Explicitly download the pinned free model to local cache')
    p.add_argument('--embedding-dir',type=Path,help='Existing local model directory; defaults to pinned cached model')
    p.add_argument('--sec-contact',help='Optional explicit contact for SEC fair access; otherwise require configured SEC_CONTACT_EMAIL (no prompt)')
    a=p.parse_args(argv)
    if a.download_embedding and not a.r6_live:p.error('--download-embedding requires --live')
    out=(a.out or ROOT/'output'/'validation'/datetime.now().strftime('%Y%m%d_%H%M%S_%f')).resolve()
    out.mkdir(parents=True,exist_ok=False)
    db=a.db.resolve(strict=True)
    initial=table_fingerprints(db); original_hash=file_digest(db)
    snap=out/'research_snapshot.sqlite3'
    checks=backup_database(db,snap)
    write_json(out/'inventory.json',inventory(ROOT))
    registry=current_registry(snap);write_json(out/'commitment_candidates.json',registry)
    catalog=read_cases(ROOT/'data'/'annotations'/'research_evaluation_cases.json')
    anchors=verify_source_anchors(catalog,ROOT/'data');write_json(out/'source_anchor_check.json',anchors)
    batches=load_batches_from_db(snap)
    pilot=ROOT/'test'/'fixtures'/'pilot'/'cashpro_reviewed_extraction.json'
    if not pilot.is_file():raise FileNotFoundError(f'Missing historical pilot fixture: {pilot}')
    batches.append(ResearchBatch.model_validate_json(pilot.read_text(encoding='utf8')))
    evaluation=evaluate(catalog,batches);write_json(out/'pilot_evaluation.json',evaluation)
    report=read_report(snap,a.as_of);trace=source_traceability(ROOT,snap,report)
    write_json(out/'source_traceability.json',trace)
    ds,stats=context(snap,ROOT,a.as_of);export_bundle(ds,out/'research_export')
    diag=diagnostics(snap,ROOT,a.as_of);write_json(out/'system_diagnostics.json',diag)
    leads=read_discovery(snap,report['rows'],a.as_of)
    write_json(out/'discovery_leads.json',leads)
    discovery_trace=discovery_traceability(ROOT,snap,leads)
    write_json(out/'discovery_traceability.json',discovery_trace)
    coverage=source_inventory_summary(snap);write_json(out/'group_coverage.json',coverage)
    tests,corpus_result,timing=run_release_checks(ROOT,snap,out,corpus=a.corpus,serial=a.serial)
    write_json(out/'corpus_preflight_summary.json',corpus_result)
    browser={'requested':False,'passed':None,'status':'NOT_REQUESTED'}
    if a.browser:
        browser=run_browser_check(ROOT,out)
    from issuers import audit_catalog
    issuer_audit=audit_catalog(ROOT);write_json(out/'issuer_catalog_check.json',issuer_audit)
    from quality import audit_release, live_probe
    try:r6=audit_release(ROOT)
    except Exception as exc:r6={'passed':False,'error':str(exc),'api_calls':0}
    write_json(out/'quality_audit.json',r6)
    live={'requested':False,'passed':None,'status':'NOT_REQUESTED'}
    if a.r6_live:
        try:
            from retrieval import require_sec_contact
            contact=require_sec_contact(a.sec_contact,ROOT)
            live={'requested':True,**live_probe(ROOT,out/'live',contact,a.embedding_dir,a.download_embedding)}
        except Exception as exc:live={'requested':True,'passed':False,'error':str(exc),'api_calls':0}
    counts=ds['counts'];consistent=counts['tracked']==sum(counts[k] for k in ('approved','pending','excluded')) and counts['approved']==stats['approved_summary']['n'] and all(r['success'] is None and r['roi'] is None and (r['approval_status']=='APPROVED' or r['public_signal_observed'] is None) for r in ds['rows'])
    unchanged=initial==table_fingerprints(db); bytes_unchanged=original_hash==file_digest(db)
    gate=bool(checks['integrity_check']==['ok'] and not checks['foreign_key_violations'] and tests['current_gate_passed'] and anchors['passed'] and trace['passed'] and discovery_trace['passed'] and unchanged and bytes_unchanged and consistent and issuer_audit['passed'] and r6['passed'] and (not a.r6_live or live['passed']) and not ds['missing_source_hashes'] and (not a.corpus or corpus_result['passed']) and (not a.browser or browser['passed']))
    summary={'current_gate_passed':gate,'baseline_tests':tests,'source_anchor_check':anchors,'pilot_result_counts':evaluation['result_counts'],
             'traceability':{k:trace[k] for k in ('passed','checked','failures')},
             'corpus_preflight':corpus_result,'issuer_catalog':issuer_audit,'r6_quality':r6,'r6_live':live,'browser':browser,'check_timing':timing,
             'discovery_traceability':discovery_trace,
             'navigation':{'pages':list(PAGES),'languages':['zh','en'],'headless_route_smoke_passed':tests.get('headless_route_smoke_passed',False),'browser_visual_verification':('PASSED' if browser['passed'] else 'FAILED' if a.browser else 'REQUIRES_LOCAL_STREAMLIT_CHECK')},
             'dataset':counts,'tracking':report['counts'],'source_corpus':{k:v for k,v in ds['source_corpus'].items() if k!='original_documents'},
             'data_status':stats['data_status'],'dataset_consistent':consistent,'live_database_tables_unchanged':unchanged,
             'live_database_sha256_unchanged':bytes_unchanged,'formal_research_approvals_created':0,'api_calls':0,
             'retired_legacy_tests':'See output/validation/history_index.json and original source archive. Not counted as passing.',
             'limitations':['Offline tests and source traceability are not an AI precision/recall evaluation.','Legacy workflows retired; no historical data migrated or deleted.','Browser acceptance uses an isolated synthetic workspace, not real model or network results.' if browser['passed'] else 'Actual Streamlit browser acceptance not yet passed.']}
    # Write the gate first; compaction failure must never erase acceptance evidence.
    summary['artifact_retention']='full' if a.keep_artifacts else 'compact'
    write_json(out/'acceptance_summary.json',summary)
    try:compact_validation_artifacts(out,keep=a.keep_artifacts)
    except (OSError,ValueError) as exc:print('Artifact compaction warning: '+str(exc),file=sys.stderr)
    print(json.dumps(summary,ensure_ascii=False,indent=2));return 0 if gate else 2

if __name__=='__main__':raise SystemExit(main())
