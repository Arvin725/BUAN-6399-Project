"""BankAI local release preflight. No Git writes, no model/API dispatch.
Run using the project venv from its Git root. --prepare-docs writes release-facing documentation and installs this
reusable checker, after creating a reversible local backup.
"""
from __future__ import annotations
import argparse, datetime as dt, hashlib, importlib.util, json, os, re, shutil, sqlite3, subprocess, sys, tempfile, zipfile
from pathlib import Path
from contextlib import closing

CORE_TESTS = ['test_semantic_app_run.py','test_product_followup_v2.py','test_preauthorization.py','test_batch_lifecycle.py','test_group_contract_v3.py','test_candidate_queue_guard.py','test_release_readiness_batch.py']
# Recognize likely credentials without ever printing the matched string.
SECRET = {
 'openai_key': re.compile(rb'(?<![A-Za-z0-9])sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{30,}'),
 'github_token': re.compile(rb'(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{50,})'),
 'private_key': re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----'),
 'aws_key': re.compile(rb'(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])'),
 'url_credentials': re.compile(rb'https?://[^\s/:@]+:[^\s/@]+@[^\s/]+'),
}
LOCAL_DIRS={'data','output','pdf_data','somefiles','bankai_archive','originals','.venv','venv','node_modules','__pycache__','.pytest_cache','.git'}
DB_EXT={'.sqlite','.sqlite3','.db','.sqlite-wal','.sqlite-shm','.sqlite-journal','.sqlite3-wal','.sqlite3-shm','.sqlite3-journal','.db-wal','.db-shm','.db-journal'}
ARCHIVE_EXT={'.zip','.7z','.rar','.tar','.gz','.pdf','.mhtml','.mht'}
RELEASE_DOC='''# BankAI — GitHub release / local demo

BankAI is a local financial research intelligence application for tracing publicly disclosed bank AI initiatives and verified follow-up evidence. The main pages are Research Insights, Analyze Documents, and Document Library, in English and Traditional Chinese. The desktop workflow is the supported demo target.

## Run the existing local demo

Use Python 3.12 and the repository's `uv.lock` (`uv sync --locked` in the repository). If the existing Windows `.venv` is already provisioned, launch from the project root:

```powershell
.\\.venv\\Scripts\\python.exe -m streamlit run demo/bankai.py --server.address 127.0.0.1
```

Capture the actual desktop UI with:

```powershell
.\\.venv\\Scripts\\python.exe test/capture_prism_ui.py
```

No API key is needed merely to display an installed registry. Paid analysis is controlled by the existing local owner authorization and request journal. Never enable it for release checks. The app is intentionally local-only; a GitHub source repository is not a publicly deployed web service.

## Data boundary and installation

The canonical research registry lives in `output/semantic_review/product.sqlite3`; the original files remain at their registered local paths. These local research assets, receipts, credentials, and backups are **not** part of the normal code repository. Keep them in a separate access-controlled backup. A clean clone without a compatible registry cannot display the populated demo; the app intentionally refuses to fall back to fake or stale results. Do not rebuild or overwrite the canonical registry to fix this. For a separate distributable demo, curate and validate an explicitly approved, sanitized data bundle with its original-source provenance and rights review.

## Release checks

Run `python test/github_preflight.py` in the provisioned project environment before staging/committing. It does not stage, commit, push, or dispatch paid requests. Review the report for SQLite integrity, current registry projection, original file hashes, isolated offline regression tests, local-only path exposure, candidate and staged content, and history path warnings. It is a limited secret-pattern screen, not a guarantee that no sensitive data exists in Git history. Inspect the Git diff and repository visibility before publication. Some real provider-replay tests need original local archives; a missing archive is not a passing test. The frozen dev environment must include pytest for pytest-style tests; use `uv add --dev pytest` if it is absent from the manifest and lock, and review the resulting dependency diff.

The current source-verification display distinguishes accepted excerpt verification from analysis completion; pending candidates and incomplete reading jobs remain explicit. Research completeness and formal sponsor qualification are not implied by this demo. For design and engineering history, see `BANKAI_EDITORIAL_SAND.md`, `PROJECT_STATE.md`, and `HANDOFF.md`.

The UI design process uses Unslop by Damir Sokolovsky, CC BY 4.0: https://github.com/heydamir/unslop .
'''
README_INTRO='''<!-- BANKAI-GITHUB-RELEASE-INTRO -->
# BankAI — Banking AI Research Intelligence

BankAI links public bank AI disclosures to traceable follow-up evidence. It supports desktop research exploration, controlled document analysis, and source browsing in English and Traditional Chinese.

- [GitHub release and local demo setup](docs/GITHUB_RELEASE.md)
- [Current design and verification history](docs/BANKAI_EDITORIAL_SAND.md)

## Local demo

Python 3.12, dependencies locked with `uv.lock`. Use `uv sync --locked` in a provisioned checkout. Launch the existing local workspace:

```powershell
.\\.venv\\Scripts\\python.exe -m streamlit run demo/bankai.py --server.address 127.0.0.1
```

The application is local-only. The populated research registry and original documents are local assets, not part of the standard GitHub code checkout. The release guide explains the required data boundary, verification, and limitations. A fresh clone alone cannot display the populated research results. No API calls are necessary for browsing an installed registry.

## Verification and design

Run `test/github_preflight.py` in the project environment before releasing. Desktop screenshots use `test/capture_prism_ui.py`. See [release checks](docs/GITHUB_RELEASE.md) for the distinction between verified excerpts and completed analysis. The previous README is preserved in the local release backup; project engineering history remains in `docs/`.

UI design informed by Unslop by Damir Sokolovsky, CC BY 4.0: https://github.com/heydamir/unslop .

<!-- /BANKAI-GITHUB-RELEASE-INTRO -->
'''

def git(root,*args,check=True):
    p=subprocess.run(['git','-C',str(root),*args],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if check and p.returncode:raise RuntimeError('Git command failed: '+args[0])
    return p

def paths(raw):return [os.fsdecode(x) for x in raw.split(b'\0') if x]

def sensitive_path(name):
    p=Path(name.replace('\\','/')); parts=[x.lower() for x in p.parts]; leaf=p.name.lower()
    if any(x in LOCAL_DIRS for x in parts):return 'local_only_directory'
    if leaf=='.env' or leaf.startswith('.env.') and leaf not in ('.env.example','.env.template','.env.sample'):return 'environment_file'
    if leaf in ('secrets.toml','credentials.json') or leaf.startswith('service-account') and leaf.endswith('.json'):return 'credentials_file'
    if p.suffix.lower() in DB_EXT or p.suffix.lower() in {'.pem','.key','.p12','.pfx'}:return 'database_or_key_file'
    return None

def secret_types(data):return sorted(k for k,v in SECRET.items() if v.search(data))

def scan_git(root):
    tracked=set(paths(git(root,'ls-files','-z','--cached').stdout)); untracked=set(paths(git(root,'ls-files','-z','--others','--exclude-standard').stdout))
    staged=set(paths(git(root,'diff','--cached','--name-only','--diff-filter=ACMRT','-z').stdout))
    candidates=sorted(tracked|untracked)
    out={'tracked_count':len(tracked),'untracked_candidate_count':len(untracked),'staged_change_count':len(staged),'sensitive_paths':[],'large_files':[],'archives_review':[],'secret_pattern_hits':[],'history_sensitive_paths':[],'unscanned':[]}
    for name in candidates:
        p=root/name; risk=sensitive_path(name)
        if risk:out['sensitive_paths'].append({'path':name,'risk':risk,'tracked':name in tracked});continue
        if p.is_symlink():out['unscanned'].append({'path':name,'reason':'symlink; review target separately'});continue
        if not p.is_file():continue
        try:
            if not p.resolve().is_relative_to(root):out['unscanned'].append({'path':name,'reason':'outside root'});continue
            size=p.stat().st_size
            if size>=50*1024*1024:out['large_files'].append({'path':name,'bytes':size,'blocks_github':size>=100*1024*1024})
            if p.suffix.lower() in ARCHIVE_EXT:out['archives_review'].append({'path':name,'bytes':size})
            if size>10*1024*1024:out['unscanned'].append({'path':name,'reason':'over 10 MiB; content not scanned'});continue
            data=p.read_bytes(); hits=secret_types(data)
            if hits:out['secret_pattern_hits'].append({'path':name,'location':'working_tree','types':hits})
        except OSError:out['unscanned'].append({'path':name,'reason':'unreadable'})
    # A staged version can differ from the working file. Never report raw content.
    for name in sorted(staged):
        if sensitive_path(name):continue
        p=git(root,'cat-file','-s',':'+name,check=False)
        if p.returncode:out['unscanned'].append({'path':name,'reason':'staged blob unavailable'});continue
        if int(p.stdout)>10*1024*1024:out['unscanned'].append({'path':name,'reason':'staged blob over 10 MiB'});continue
        data=git(root,'show',':'+name,check=False)
        if data.returncode:out['unscanned'].append({'path':name,'reason':'staged content unavailable'});continue
        hits=secret_types(data.stdout)
        if hits:out['secret_pattern_hits'].append({'path':name,'location':'index','types':hits})
    # Path history, not a full historical-blob scanner. Detect removed .env/DB etc.
    history=git(root,'log','--all','--format=','--name-only','-z',check=False)
    if not history.returncode:
        for name in sorted(set(paths(history.stdout))):
            name=name.strip('\n'); risk=sensitive_path(name)
            if risk:out['history_sensitive_paths'].append({'path':name,'risk':risk})
    else:out['history_path_check']='unavailable'
    out['has_remote']=bool(git(root,'remote').stdout.strip())
    out['head_exists']=git(root,'rev-parse','--verify','HEAD',check=False).returncode==0
    out['branch']=git(root,'branch','--show-current').stdout.decode(errors='replace').strip()
    # No remote URLs, environment values or diff bodies exported.
    out['history_content_scan']='NOT_PERFORMED'
    return out

def check_registry(root):
    out={}; p=root/'output/semantic_review/product.sqlite3'
    if not p.is_file():return {'error':'canonical registry not installed'}
    with closing(sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA query_only=ON');db.execute('BEGIN')
        out['integrity_check']=db.execute('PRAGMA integrity_check').fetchall()==[('ok',)]
        out['foreign_key_violations']=len(db.execute('PRAGMA foreign_key_check').fetchall())
        out['journal_statuses']=dict(db.execute('SELECT status,COUNT(*) FROM semantic_proposal GROUP BY status'))
        rows=db.execute('SELECT id,path FROM document').fetchall()
    sys.path.insert(0,str(root/'code'))
    try:
        from semantic_product_preview import registry_project,counts,followup_showcase
        from semantic_product_store import original_bytes
        v=registry_project(root);out['metrics']=counts(v);out['tracked_cases']=len(followup_showcase(v)['cases']);out['source_hashes']={'matched':0,'total':len(rows),'unavailable':[]}
        for h,path in rows:
            try:original_bytes(root,path,h);out['source_hashes']['matched']+=1
            except (OSError,ValueError,KeyError,zipfile.BadZipFile):out['source_hashes']['unavailable'].append(h)
    except Exception as e:out['projection_error_type']=type(e).__name__
    finally:sys.path.pop(0)
    return out

def check_tests(root):
    if importlib.util.find_spec('pytest') is None:return {'status':'PYTEST_NOT_INSTALLED','note':'Use uv add --dev pytest and review dependency changes.'}
    with tempfile.TemporaryDirectory(prefix='bankai-release-') as td:
        work=Path(td)
        for d in ('code','test'):
            shutil.copytree(root/d,work/d,ignore=shutil.ignore_patterns('__pycache__','*.pyc','.pytest_cache'))
        env=os.environ.copy()
        for key in list(env):
            if key.upper().startswith(('OPENAI_','AZURE_OPENAI_','BANKAI_OWNER_APPROVED_','BANKAI_LOCAL_SOURCE_REVIEWER','BANKAI_APP_REPLAY_ARCHIVE','BANKAI_BOFA_GROUP_RESULT')):env.pop(key,None)
        env.update(PYTHONPATH=os.pathsep.join((str(work/'code'),str(work/'test'))),PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTHONDONTWRITEBYTECODE='1',PYTHONIOENCODING='utf-8')
        # Exclude the explicitly archive-bound test, not a failing implementation.
        # The real replay tests remain unverified by this portable gate.
        cmd=[sys.executable,'-m','pytest','-q','--disable-warnings','-k','not test_legacy_wire_and_real_bofa_candidate_projection',*[str(work/'test'/x) for x in CORE_TESTS]]
        try:
            p=subprocess.run(cmd,cwd=work,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf-8',errors='replace',timeout=300)
            # Do not export raw exceptions, fixtures or possibly sensitive payloads.
            summary=[s.strip() for s in p.stdout.splitlines() if re.search(r'\b\d+ (passed|failed|skipped|deselected|errors?)\b',s) and (' in ' in s or s.startswith('='))]
            return {'status':'PASS' if p.returncode==0 else 'FAIL','exit_code':p.returncode,'summary':summary[-1:] or ['See local test command for details.'],'archive_replays':'NOT_RUN: real BofA receipt and optional local historical archive','tests':CORE_TESTS}
        except subprocess.TimeoutExpired:return {'status':'TIMEOUT'}

def prepare_docs(root,stamp):
    target=root/'docs/GITHUB_RELEASE.md';readme=root/'README.md';backup=root/'BankAI_Archive'/('GitHub_Release_Docs_Backup_'+stamp)
    if not readme.is_file():raise RuntimeError('README missing; refusing to create replacement')
    old=readme.read_text(encoding='utf-8-sig'); marker='<!-- BANKAI-GITHUB-RELEASE-INTRO -->'
    if marker in old and '<!-- /BANKAI-GITHUB-RELEASE-INTRO -->' not in old:raise RuntimeError('Incomplete README marker')
    checker=root/'test/github_preflight.py'
    new=README_INTRO
    changes=[]
    for path,text in ((target,RELEASE_DOC),(readme,new),(checker,Path(__file__).read_text(encoding='utf8'))):
        if path.is_file() and path.read_text(encoding='utf-8-sig')==text:continue
        if path.exists():
            dst=backup/path.relative_to(root);dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dst)
        else:
            backup.mkdir(parents=True,exist_ok=True);(backup/'NEW_FILES.txt').open('a',encoding='utf8').write(str(path.relative_to(root))+'\n')
        path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_name(path.name+'.release-tmp');tmp.write_text(text,encoding='utf8');os.replace(tmp,path);changes.append(path.relative_to(root).as_posix())
    return {'changed':changes,'backup':backup.relative_to(root).as_posix() if changes else None}

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,default=Path.cwd());ap.add_argument('--prepare-docs',action='store_true');a=ap.parse_args();root=a.root.resolve()
    if not (root/'demo/bankai.py').is_file() or not (root/'code/semantic_product_store.py').is_file():ap.error('Not the BankAI project root')
    if Path(os.fsdecode(git(root,'rev-parse','--show-toplevel').stdout).strip()).resolve()!=root:ap.error('Use the BankAI Git root')
    stamp=dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f'); report={'scope':'local code release only; no Git staging, commit, push or paid API','timestamp':dt.datetime.now().astimezone().isoformat()}
    if a.prepare_docs:report['documentation']=prepare_docs(root,stamp)
    report['git']=scan_git(root);report['registry']=check_registry(root);report['tests']=check_tests(root)
    lock=root/'uv.lock'; manifest=root/'pyproject.toml';report['reproducibility']={'uv_lock_present':lock.is_file(),'pytest_in_lock':bool(lock.is_file() and re.search(r'^name = "pytest"',lock.read_text(encoding='utf8'),re.M)),'pytest_in_manifest':bool(manifest.is_file() and re.search(r'"pytest(?:[<>=~!;\[]|\")',manifest.read_text(encoding='utf8'))),'clean_clone_has_demo_data':False}
    g=report['git'];r=report['registry']; blockers=[]
    if g['sensitive_paths'] or g['history_sensitive_paths'] or g['secret_pattern_hits']:blockers.append('Review sensitive Git paths/pattern matches before push; do not expose them.')
    if any(x['blocks_github'] for x in g['large_files']):blockers.append('GitHub file-size limit exceeded.')
    if not r.get('integrity_check') or r.get('foreign_key_violations') or 'projection_error_type' in r or not r.get('metrics'):blockers.append('Registry integrity/projection not confirmed.')
    if r.get('source_hashes',{}).get('matched')!=r.get('source_hashes',{}).get('total') or 'source_hashes' not in r:blockers.append('One or more original sources not confirmed.')
    if any(r.get('journal_statuses',{}).get(s,0) for s in ('STARTED','UNKNOWN_DISPATCH')):blockers.append('Unresolved provider dispatch; preserve journal and do not retry.')
    if report['tests']['status']!='PASS':blockers.append('Focused offline gate not passed.')
    if not report['reproducibility']['pytest_in_lock'] or not report['reproducibility']['pytest_in_manifest']:blockers.append('Declare pytest in dev dependencies and refresh the lock before final release.')
    report['blockers']=blockers;report['manual_review']=['Review Git diff and repository visibility.','Review archive files and unscanned content; inspect historical blobs with a dedicated secret scanner if publishing.','Source code checkout is not a standalone populated demo.','Historical provider replays not run by this portable gate.']
    out=root/'output'/'release-preflight';out.mkdir(parents=True,exist_ok=True);dest=out/('BankAI_GitHub_Preflight_'+stamp+'.json');dest.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print('Report:',dest);print('Result:', 'REVIEW REQUIRED' if blockers else 'LOCAL CHECKS PASSED; manual release review still required');print('Tests:',report['tests'].get('summary',report['tests']['status']));print('Blockers:',len(blockers))
    for b in blockers:print('-',b)
    return 1 if blockers else 0

if __name__=='__main__':raise SystemExit(main())
