"""BankAI single-repository release preparation and data restoration.
No model requests, no Git writes, no production database mutations.
The generated data asset contains internal research history; review before sharing.
"""
from __future__ import annotations
import argparse, contextlib, hashlib, io, json, os, re, shutil, socket, sqlite3, subprocess, sys, tempfile, time, urllib.request, zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

DB='output/semantic_review/product.sqlite3'
WORK='output/semantic_review/documents/workspace.sqlite3'
AUDIT='docs/BANKAI_SOURCE_VERIFICATION_20261128.json'
MANIFEST='BANKAI_DATA_MANIFEST.json'
TOOL='bankai_release_data.py'
PATTERNS=[re.compile(x) for x in (rb'sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{30,}',rb'gh[pousr]_[A-Za-z0-9]{30,}',rb'github_pat_[A-Za-z0-9_]{35,}',rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',rb'AKIA[A-Z0-9]{16}')]
ORIGINAL_NAMES={'original.pdf','original.html','original.htm','original.mhtml','original.mht','original.txt'}

def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def write_json(p,x):
    p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')
def relpath(x):
    x=str(x).replace('\\','/');p=PurePosixPath(x)
    if not x or p.is_absolute() or '..' in p.parts or ':' in x or str(p)=='.':raise ValueError('Unsafe relative path')
    return p.as_posix()
def path(root,r):
    r=relpath(r);p=root/r
    if not p.resolve().is_relative_to(root.resolve()) or p.is_symlink():raise ValueError('Unsafe path: '+r)
    return p

def forbidden(r):
    parts=PurePosixPath(r).parts; name=parts[-1].lower()
    return any(v.lower() in {'.git','.venv','__pycache__','.pytest_cache','.mypy_cache','node_modules'} for v in parts) or name=='.env' or (name.startswith('.env.') and name!='.env.example') or name in {'secrets.toml','credentials.json','id_rsa','id_ed25519'} or name.endswith(('.pem','.key','.pfx','.p12','.pyc','.sqlite3-wal','.sqlite3-shm','.sqlite3-journal','.lockfile','.worker.lock')) or name.endswith(('.wal','.shm','.lock')) and name!='uv.lock'

def source_sha(p):
    if p.suffix.lower()=='.zip':
        with zipfile.ZipFile(p) as z:
            names=[n for n in z.namelist() if n in ORIGINAL_NAMES]
            if len(names)!=1:raise ValueError('Original member not unique: '+p.name)
            with z.open(names[0]) as f:return hashlib.file_digest(f,'sha256').hexdigest()
    return sha(p)

def db_open(p):return sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True)
def db_check(p):
    with contextlib.closing(db_open(p)) as c:
        if c.execute('PRAGMA integrity_check').fetchone()!=('ok',) or c.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('SQLite integrity failed: '+p.name)

def copy_file(src,dst,*,sqlite_snapshot=False):
    dst.parent.mkdir(parents=True,exist_ok=True)
    if sqlite_snapshot:
        with contextlib.closing(db_open(src)) as a, contextlib.closing(sqlite3.connect(dst)) as b:a.backup(b)
        db_check(dst)
    else:shutil.copy2(src,dst)

def scan_bytes(raw,label,hits):
    for pat in PATTERNS:
        for m in pat.finditer(raw):
            # Previously reviewed public CashPro MHTML contains an image-encoding false positive.
            if hashlib.sha256(raw).hexdigest()=='ff8375d5965f113b9a50e83e638b2309048a65bb2e14e6eb7e0e01b0fa5b285c' and hashlib.sha256(m[0]).hexdigest()=='d04a353dd399961e4d95fe526662c02c65f5988cdc9a1c5216121bdff2ee97bc':continue
            hits.add(label)

def scan_file(p,label,hits,review,depth=0):
    if forbidden(label.split('!')[0]):hits.add(label);return
    if p.stat().st_size>512*1024*1024:review.add('Oversized, not scanned: '+label);return
    if p.suffix.lower()=='.zip':
        review.add('Historical archive (review sharing rights/receipts): '+label)
        with zipfile.ZipFile(p) as z:
            if sum(i.file_size for i in z.infolist())>1024*1024*1024:review.add('Archive exceeds scan budget: '+label);return
            for i in z.infolist():
                if i.is_dir():continue
                try:r=relpath(i.filename)
                except ValueError:hits.add(label+'!unsafe archive member');continue
                if forbidden(r):hits.add(label+'!'+r);continue
                if i.file_size>256*1024*1024 or r.lower().endswith('.zip'):review.add('Nested/large member not scanned: '+label+'!'+r);continue
                scan_bytes(z.read(i),label+'!'+r,hits)
    else:scan_bytes(p.read_bytes(),label,hits)
    if p.suffix.lower() in {'.sqlite3','.db'}:review.add('Database may contain internal provenance/receipts: '+label)

def git(root,*a):return subprocess.check_output(['git','-C',str(root),*a],stderr=subprocess.DEVNULL)
def git_names(root,*a):return {relpath(x) for x in git(root,*a).decode('utf-8','strict').split('\0') if x}

def history_scan(root):
    """Local reachable Git blob scan. Pattern-based only; never writes history."""
    items={}
    for line in git(root,'rev-list','--objects','--all').splitlines():
        oid,_,label=line.partition(b' ');items[oid.decode('ascii')]=label.decode('utf-8','replace') or '(unnamed)'
    hits=set();review=set();scanned=0;skipped=[]
    with subprocess.Popen(['git','-C',str(root),'cat-file','--batch'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
        for oid,label in items.items():
            proc.stdin.write((oid+'\n').encode());proc.stdin.flush();head=proc.stdout.readline().decode('ascii').split()
            if len(head)!=3:skipped.append(oid);continue
            _,kind,size=head;size=int(size)
            if size>256*1024*1024 or kind!='blob':
                remaining=size
                while remaining:
                    chunk=proc.stdout.read(min(remaining,1024*1024))
                    if not chunk:raise ValueError('Incomplete Git object stream')
                    remaining-=len(chunk)
                proc.stdout.read(1)
                if kind=='blob':skipped.append(oid)
                continue
            raw=proc.stdout.read(size);end=proc.stdout.read(1)
            if len(raw)!=size or end!=b'\n':raise ValueError('Incomplete Git object stream')
            scanned+=1;key=label+' ['+oid[:12]+']';scan_bytes(raw,key,hits)
            if label.lower().endswith('.zip'):
                review.add(key)
                try:
                    with zipfile.ZipFile(io.BytesIO(raw)) as z:
                        if sum(v.file_size for v in z.infolist())>512*1024*1024:skipped.append(oid);continue
                        for v in z.infolist():
                            if v.is_dir():continue
                            if v.file_size>128*1024*1024 or v.filename.lower().endswith('.zip'):skipped.append(oid+':nested_or_large');continue
                            scan_bytes(z.read(v),key+'!'+v.filename,hits)
                except (RuntimeError,zipfile.BadZipFile,NotImplementedError):skipped.append(oid+':archive')
        proc.stdin.close();proc.wait(timeout=20)
    return {'blobs_scanned':scanned,'secret_pattern_paths':sorted(hits),'historical_archives_for_review':sorted(review),'unscanned':sorted(set(skipped)),'scope':'All locally reachable refs; signature scan only, not a guarantee of secret absence'}

def source_files(root):
    tracked=git_names(root,'ls-files','-z');candidates=tracked|git_names(root,'ls-files','--others','--exclude-standard','-z')
    # Code is never pruned by role. Local state and archives go in a separate asset.
    excluded=[];out=[]
    for r in sorted(candidates):
        p=path(root,r)
        if forbidden(r) or r==AUDIT or r.startswith(('output/','data/','BankAI_Archive/')) or p.suffix.lower() in {'.zip','.sqlite3','.db'}:
            if r in tracked:excluded.append(r)
            continue
        if not p.is_file():
            if r in tracked:excluded.append(r)
            continue
        out.append(r)
    return out,excluded

def collect(root,report):
    """Find exact runtime dependencies. Do not invent missing historical inputs."""
    files={};required=set();immutable={};originals={};archive_index=None
    def add(r,why,needed=True,expected=None):
        r=relpath(r)
        if forbidden(r):raise ValueError('Credential or transient path referenced: '+r)
        if needed:required.add(r)
        if expected:
            if not re.fullmatch('[0-9a-f]{64}',str(expected)):raise ValueError('Invalid expected hash: '+r)
            if r in immutable and immutable[r]!=expected:raise ValueError('Conflicting immutable hash: '+r)
            immutable[r]=expected
        files.setdefault(r,set()).add(why)
    def tree(r,why):
        p=path(root,r)
        if p.is_dir():
            for f in p.rglob('*'):
                if f.is_file():
                    q=f.relative_to(root).as_posix()
                    if not forbidden(q) and not f.name.endswith(('.tmp','.bak','.log')):add(q,why,False)
    add(DB,'canonical registry');add(WORK,'legacy workspace');add(AUDIT,'source verification')
    for r in ('output/semantic_review','output/workspace'):
        tree(r,'active workspace state')
    for r in ('output/research.sqlite3','docs/source_registry.json'):
        if path(root,r).is_file():add(r,'existing operator workspace')
    with contextlib.closing(db_open(path(root,DB))) as c:
        for h,r in c.execute('SELECT id,path FROM document'):
            r=relpath(r);originals[r]=h;add(r,'canonical original')
        for h,r,payload in c.execute('SELECT id,path,payload FROM input_artifact'):
            if not r:continue
            r=relpath(r);meta=json.loads(payload)
            # Artifact IDs are sometimes semantic digests, NOT file SHA-256.
            expected=meta.get('database_sha256') or meta.get('sha256')
            if meta.get('kind')=='COMMON_ORIGINAL':expected=meta['source_sha']
            elif 'report_sha' in meta and 'source_index_sha' in meta:expected=h
            elif r in originals and not r.lower().endswith('.zip'):expected=originals[r]
            add(r,'immutable input artifact',expected=expected)
    with contextlib.closing(db_open(path(root,WORK))) as c:
        for t in ('document','pending_review'):
            for r,h in c.execute('SELECT artifact,result_sha FROM '+t):add(r,'legacy '+t,expected=h)
    registry=path(root,'docs/source_registry.json')
    if registry.is_file():
        rows=json.loads(registry.read_text(encoding='utf8'))['sources']; cat=path(root,'output/workspace/issuer_catalog.json')
        if cat.is_file():rows+= [v['row'] for v in json.loads(cat.read_text(encoding='utf8'))['sources'].values()]
        for v in rows:add(v['path'],'registered original',expected=v['file_sha256'])
    corpus=path(root,'output/semantic_review/corpus.json')
    if corpus.is_file():
        m=json.loads(corpus.read_text(encoding='utf8'));add('output/semantic_review/corpus.sqlite3','immutable corpus',expected=m.get('database_sha256'))
        for n,h in m.get('evidence_files',{}).items():add('docs/corpus_review_evidence/semantic_pilot/'+n,'historical corpus evidence',expected=h)
        if m.get('source_batch'):add('docs/corpus_review_evidence/combined_candidate_review.json','historical corpus source',expected=m['source_batch'])
    # Preserve exact source archives at the paths required by the existing replay code.
    # Historical references may have been moved to BankAI_Archive. Reuse only exact SHA matches.
    resolved={};missing=[];bad=[];recovered=[]
    for r in sorted(files):
        p=path(root,r);expected=immutable.get(r);h=originals.get(r)
        if not p.is_file() and (expected or h):
            if archive_index is None:
                archive_index={}
                for f in (root/'BankAI_Archive').rglob('*'):
                    if f.is_file() and not f.is_symlink():archive_index.setdefault(f.name,[]).append(f)
            matches=[]
            for f in archive_index.get(Path(r).name,[]):
                if not f.resolve().is_relative_to(root.resolve()) or forbidden(f.relative_to(root).as_posix()):continue
                if expected and sha(f)!=expected:continue
                if h and source_sha(f)!=h:continue
                matches.append(f)
            if matches:p=matches[0];recovered.append(r)
        if not p.is_file():
            if r in required:missing.append(r)
            continue
        if expected and sha(p)!=expected:bad.append(r);continue
        if h and source_sha(p)!=h:bad.append(r);continue
        resolved[r]=p
    report.update(originals=len(originals),missing_dependencies=missing,hash_mismatches=bad,recovered_from_archive=recovered,dependency_count=len(resolved),data_paths=sorted(resolved))
    if missing or bad:raise ValueError('Required dependency missing or changed; see report')
    return resolved,originals,immutable

def source_verify(root,manifest):
    """Rebind only existing exact source receipts to restored file stats; never approve evidence."""
    sys.path.insert(0,str(root/'code'))
    from bankai_source_verification import fingerprint,source_stat
    receipt=path(root,AUDIT);a=json.loads(receipt.read_text(encoding='utf8'));changed=False
    with contextlib.closing(db_open(path(root,DB))) as db:
        rows=dict(db.execute('SELECT id,path FROM document'))
        for h,r in rows.items():
            if source_sha(path(root,r))!=h:raise ValueError('Restored original hash differs: '+h)
        for h,rec in a['documents'].items():
            if h not in rows or rec['fingerprint']!=fingerprint(db,h):continue
            if not manifest['verified_receipts'].get(h):continue
            stat=source_stat(root,rows[h])
            if rec.get('local_file_stat')!=stat:rec['local_file_stat']=stat;changed=True
    if changed:
        temp=receipt.with_suffix('.restore.tmp');write_json(temp,a);os.replace(temp,receipt)
    return len(rows)

def runtime_digest(p):
    raw=p.read_bytes()
    if p.suffix.lower() in {'.py','.html','.js','.css','.json','.toml','.md','.txt','.svg','.lock','.ps1'} or p.name=='.python-version':raw=raw.replace(b'\r\n',b'\n')
    return hashlib.sha256(raw).hexdigest()

def runtime_files(root,files):
    return {r:runtime_digest(path(root,r)) for r in files if r.startswith(('code/','demo/','recovery_authoring/','.streamlit/')) or r in {'pyproject.toml','uv.lock','.python-version','download_corpus.py','run_remaining_annuals.ps1'}}

def unpack(asset,target):
    """Validate every member before writing. Never overwrite an existing different file."""
    with zipfile.ZipFile(asset) as z:
        names=z.namelist()
        if len(names)!=len(set(names)) or MANIFEST not in names:raise ValueError('Invalid archive manifest')
        m=json.loads(z.read(MANIFEST));entries=m['files']
        if m.get('schema')!=1 or set(names)!={MANIFEST,*entries}:raise ValueError('Archive inventory mismatch')
        for r,h in m.get('runtime_sha256',{}).items():
            p=path(target,r)
            if not p.is_file() or runtime_digest(p)!=h:raise ValueError('Code/data version mismatch: '+r)
        for r,v in entries.items():
            if relpath(r)!=r or forbidden(r) or not r.startswith(('data/','output/','docs/','BankAI_Archive/')):raise ValueError('Unsafe asset entry: '+r)
            p=path(target,r)
            if z.getinfo(r).file_size!=v['bytes']:raise ValueError('Asset length mismatch: '+r)
            with z.open(r) as f:
                if hashlib.file_digest(f,'sha256').hexdigest()!=v['sha256']:raise ValueError('Asset hash mismatch: '+r)
            if p.exists() and (not p.is_file() or sha(p)!=v['sha256']):raise ValueError('Existing different file; restore into a fresh checkout: '+r)
        for r,v in entries.items():
            p=path(target,r)
            if p.exists():continue
            p.parent.mkdir(parents=True,exist_ok=True)
            with z.open(r) as f,p.open('xb') as g:shutil.copyfileobj(f,g)
    return m

def validate_copy(root,report):
    sys.path.insert(0,str(root/'code'))
    from semantic_product_preview import registry_project,counts
    from semantic_document_ui import register_common
    from semantic_app_run import local_reviewer,owner_dispatch_allowed
    from semantic_product_reader import prepare_workspace
    from semantic_product_store import open_product
    from bankai_source_verification import records
    for k in list(os.environ):
        if k.startswith(('OPENAI_','BANKAI_OWNER_','BANKAI_LOCAL_')):os.environ.pop(k)
    assert not local_reviewer() and not owner_dispatch_allowed({'request_id':'unapproved'})
    with contextlib.closing(open_product(root/DB)) as db:prepare_workspace(db,root)
    metrics=counts(registry_project(root));verified=len(records(root))
    # Exercise the real registration path in the disposable checkout only.
    with contextlib.closing(db_open(root/DB)) as c:h,bank,r=c.execute('SELECT id,issuer,path FROM document ORDER BY id LIMIT 1').fetchone()
    p=root/r.replace('\\','/')
    if p.suffix.lower()=='.zip':
        with zipfile.ZipFile(p) as z:n=next(n for n in z.namelist() if n in ORIGINAL_NAMES);raw=z.read(n)
    else:n=p.name;raw=p.read_bytes()
    duplicate=register_common(root,n,raw,bank)
    if duplicate.get('status')!='ALREADY_IMPORTED' or duplicate.get('paid_calls')!=0:raise ValueError('Duplicate registration guard failed')
    new=register_common(root,'BankAI_Release_Smoke_Test.txt',b'Bank of America release validation. This temporary file is a test fixture, not research evidence.', 'Bank_of_America')
    if new.get('status')!='PLAN_SAVED' or new.get('paid_calls')!=0:raise ValueError('Free registration failed')
    # Positive owner guard test uses dummy local variables only, no dispatch.
    os.environ['BANKAI_LOCAL_SOURCE_REVIEWER']='ReleaseTest';os.environ['BANKAI_OWNER_APPROVED_APP_REQUEST']='test-request'
    assert local_reviewer() and owner_dispatch_allowed({'request_id':'test-request'}) and not owner_dispatch_allowed({'request_id':'other'})
    os.environ.pop('BANKAI_LOCAL_SOURCE_REVIEWER');os.environ.pop('BANKAI_OWNER_APPROVED_APP_REQUEST')
    return {'metrics':metrics,'source_receipts':verified,'workspace_guard':'PASS','duplicate_registration':'PASS','new_free_registration':'PASS','owner_authorization':'PASS','paid_calls':0}

def isolated_env():
    e={k:v for k,v in os.environ.items() if not k.startswith(('OPENAI_','BANKAI_OWNER_','BANKAI_LOCAL_')) and k not in {'VIRTUAL_ENV','UV_PROJECT_ENVIRONMENT','PYTHONPATH'}}
    e.update(PYTHONDONTWRITEBYTECODE='1',STREAMLIT_BROWSER_GATHER_USAGE_STATS='false');return e

def prepare_original_download(page, expect, root):
    """Click the visible Streamlit label (not its visually hidden ARIA input).
    Verify the normal pointer interaction; never force-click or set DOM state.
    Bind the actual downloaded bytes to the selected document's canonical SHA.
    """
    title=page.locator('.st-key-sand_document_detail .sand-doc-title')
    expect(title).to_be_visible()
    selected=title.inner_text().strip()
    sys.path.insert(0,str(root/'code'))
    from semantic_product_preview import registry_project
    from prism_zh_tw import file_label
    matches=[r['document'] for r in registry_project(root)['catalog'] if file_label(r['name'],'en')==selected]
    if len(matches)!=1:raise ValueError('Cannot uniquely identify selected original: '+selected)
    cb=page.get_by_role('checkbox',name='Verify and prepare original download',exact=True)
    expect(cb).to_be_attached()
    # React Aria renders a visually hidden input within its clickable label.
    label=cb.locator('xpath=ancestor::label[1]')
    expect(label).to_be_visible()
    if not cb.is_checked():label.click(timeout=10000)
    expect(cb).to_be_checked(timeout=15000)
    button=page.get_by_role('button',name='Download original',exact=True)
    expect(button).to_be_visible(timeout=15000)
    with page.expect_download(timeout=30000) as dl:button.click()
    actual=sha(dl.value.path())
    if actual!=matches[0]:raise ValueError('Downloaded original SHA-256 differs from selected source')
    return {'status':'PASS','document_sha256':actual,'bytes':dl.value.path().stat().st_size}


def browser(root,owner,out,*,capture=True,report=None):
    uv=shutil.which('uv')
    if not uv:raise ValueError('uv not found')
    env=isolated_env();py=root/('.venv/Scripts/python.exe' if os.name=='nt' else '.venv/bin/python')
    with (out/'clean-install.log').open('w',encoding='utf8') as log:subprocess.run([uv,'sync','--locked','--no-dev','--python','3.12'],cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=900)
    # The owner Playwright environment is reused; it is not a runtime requirement.
    with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    url=f'http://127.0.0.1:{port}'
    with (out/'clean-server.log').open('w',encoding='utf8') as log:
        proc=subprocess.Popen([str(py),'-m','streamlit','run','demo/bankai.py','--server.address','127.0.0.1','--server.port',str(port),'--server.headless','true'],cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT)
        try:
            for _ in range(120):
                if proc.poll() is not None:raise RuntimeError('Streamlit exited')
                try:
                    if urllib.request.urlopen(url+'/_stcore/health',timeout=1).status==200:break
                except OSError:time.sleep(.5)
            else:raise RuntimeError('Server startup timed out')
            if capture:subprocess.run([sys.executable,str(owner/'test/capture_prism_ui.py'),'--url',url,'--output',str(out/'screenshots')],cwd=owner,env=env,check=True,timeout=300)
            from playwright.sync_api import sync_playwright,expect
            with sync_playwright() as pw:
                b=pw.chromium.launch(channel='chrome',headless=True,chromium_sandbox=True)
                try:
                    ctx=b.new_context(accept_downloads=True,service_workers='block');ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(url+'/') else route.abort())
                    page=ctx.new_page();page.goto(url);nav=page.locator('.st-key-prism_topbar');nav.get_by_text('EN',exact=True).click()
                    nav.get_by_role('button',name='Document Library',exact=True).click();expect(page.locator('.st-key-bk_library_query')).to_be_visible()
                    expect(page.get_by_text('Local operator tools',exact=True)).to_have_count(0)
                    download=prepare_original_download(page,expect,root)
                    if report is not None:report['original_download']=download
                    expect(page.get_by_test_id('stException')).to_have_count(0)
                    nav.get_by_role('button',name='Analyze Documents',exact=True).click();expect(page.locator('.st-key-sand_upload')).to_be_visible();expect(page.get_by_text('Local operator tools',exact=True)).to_have_count(0)
                finally:b.close()
        finally:
            proc.terminate()
            try:proc.wait(timeout=15)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
    return 'PASS'

def install_docs(root,out):
    """Only installation documentation and this shared tool change. Preserve originals."""
    backup=root/'BankAI_Archive'/('Release_Data_Docs_'+out.name)
    sections={
      'README.md':('### Launch BankAI','### Restore the included research\n\nIn the repository\'s **Releases** section, download `BankAI_Research_Data.zip` from the release matching the source code you downloaded. Keep it outside the project folder, then run the following command from the project folder (replace the path with your actual download location):\n\n```sh\nuv run --locked --no-dev --python 3.12 python bankai_release_data.py restore "/path/to/BankAI_Research_Data.zip"\n```\n\nThis restores the research database and original documents without re-running AI analysis. Use a fresh project folder; the restore tool refuses to overwrite different existing data. The same application and permission checks are used for everyone.\n\n### Launch BankAI'),
      'README.zh-TW.md':('### 啟動 BankAI','### 還原既有研究資料\n\n在 GitHub 儲存庫的 **Releases** 頁面，下載與程式版本相符的 `BankAI_Research_Data.zip`。將 ZIP 放在專案資料夾外，再於專案資料夾執行下列指令（請換成實際下載位置）：\n\n```sh\nuv run --locked --no-dev --python 3.12 python bankai_release_data.py restore "/path/to/BankAI_Research_Data.zip"\n```\n\n這會還原既有研究資料庫與原始文件，不需要重新付費分析。請使用新的專案資料夾；工具不會覆蓋不同版本的現有資料。所有使用者使用相同的網站及權限機制。\n\n### 啟動 BankAI')}
    changed=[]
    for r,(anchor,replacement) in sections.items():
        p=root/r;old=p.read_text(encoding='utf8');new=old if 'bankai_release_data.py restore' in old else old.replace(anchor,replacement,1)
        if new==old and 'bankai_release_data.py restore' not in old:raise ValueError('README anchor absent: '+r)
        if r=='README.md':
            new=new.replace('The complete project must contain the included research database and source documents to display the existing findings. If you received only the code without those files, ask the project owner for the complete project rather than starting a new analysis.','If the existing findings are missing, restore the research data as described above. You do not need to re-run the analysis.').replace('Confirm that you downloaded the complete project, including the research data and original documents.','Restore the matching research data ZIP as described above.')
        else:
            new=new.replace('完整專案需包含現有研究資料庫與原始文件，才能顯示既有研究成果。若取得的只有程式碼，請向專案擁有人索取完整專案，不需要自行重新分析所有文件。','如果網站沒有顯示既有研究成果，請按照上面的步驟還原研究資料，不需要重新分析。').replace('確認下載的是包含研究資料與原始文件的完整專案。','依照上面的步驟還原與程式版本相符的研究資料 ZIP。')
        if new!=old:
            b=backup/r;b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,b);p.write_text(new,encoding='utf8');changed.append(r)
    p=root/TOOL;src=Path(__file__).resolve()
    if p.resolve()!=src and (not p.exists() or p.read_bytes()!=src.read_bytes()):
        if p.exists():b=backup/TOOL;b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,b)
        shutil.copy2(src,p);changed.append(TOOL)
    d=root/'docs/BANKAI_RELEASE_DATA.md';txt='''# Single BankAI release\n\nOne repository and one application. Preserve all source, tests, role checks, and analysis controls. Release data is a versioned operational snapshot, not a separate edition. Build with `python bankai_release_data.py prepare` on the owner machine with the app and workers stopped. Review the generated report, credential-pattern findings, source redistribution rights, and historical receipt scope before publishing. A successful scan does not prove absence of secrets. The archive may contain provider receipts required for replay and registration; do not publish them without authorization. Keep personal `.env`, operator approval values, private recovery archives and other unshared state in separate secure backups. Restore only into a fresh matching checkout. Never force-add entire output/data/archive directories. Do not change the existing Git history without explicit approval.\n'''
    if not d.exists() or d.read_text(encoding='utf8')!=txt:
        if d.exists():b=backup/d.relative_to(root);b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(d,b)
        d.write_text(txt,encoding='utf8');changed.append(d.relative_to(root).as_posix())
    return changed

def prepare(root,skip_browser):
    out=root/'output/release-preflight'/('Single_Release_Data_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));out.mkdir(parents=True,exist_ok=False)
    report={'status':'NOT_READY','scope':'One repository, same application and permissions, no Git writes or API calls','browser':'NOT_RUN'}
    try:
        for r in (DB,WORK,AUDIT,'demo/bankai.py','code/semantic_product_reader.py','pyproject.toml','uv.lock'):
            if not path(root,r).is_file():raise ValueError('Required file missing: '+r)
        # Read-only source snapshots; immutable archives retain exact bytes.
        deps,originals,immutable=collect(root,report)
        files,excluded=source_files(root);report['tracked_excluded_review']=excluded
        with tempfile.TemporaryDirectory(prefix='bankai-release-') as td:
            stage=Path(td)/'data';stage.mkdir();fresh=Path(td)/'checkout';fresh.mkdir()
            for r,p in deps.items():copy_file(p,stage/r,sqlite_snapshot=r in {DB,WORK,'output/research.sqlite3'} or (p.suffix.lower() in {'.sqlite3','.db'} and r not in immutable))
            sys.path.insert(0,str(root/'code'))
            from bankai_source_verification import records
            from semantic_product_preview import registry_project,counts
            before=counts(registry_project(root));verified={h:True for h in records(root)}
            report['original_metrics']=before;report['source_receipts_before']=len(verified)
            manifest={'schema':1,'created_at':datetime.now().isoformat(),'git_head':git(root,'rev-parse','HEAD').decode().strip(),'verified_receipts':verified,'runtime_sha256':runtime_files(root,files),'files':{r:{'bytes':(stage/r).stat().st_size,'sha256':sha(stage/r)} for r in deps},'metrics':before}
            # Bind the actual working source bytes; a later commit must match this inventory.
            for r in files:copy_file(path(root,r),fresh/r)
            hits=set();review=set()
            for r in sorted(deps):scan_file(stage/r,r,hits,review)
            for r in files:scan_file(fresh/r,r,hits,review)
            report['secret_pattern_paths']=sorted(hits);report['sharing_review']=sorted(review)
            report['git_history_scan']=history_scan(root)
            if hits or report['git_history_scan']['secret_pattern_paths']:raise ValueError('Credential-pattern findings require review (values omitted)')
            asset=out/'BankAI_Research_Data.zip'
            with zipfile.ZipFile(asset,'x',zipfile.ZIP_DEFLATED,compresslevel=5) as z:
                for r in sorted(deps):z.write(stage/r,r)
                z.writestr(MANIFEST,json.dumps(manifest,ensure_ascii=False,indent=2))
            report['asset']={'name':asset.name,'bytes':asset.stat().st_size,'sha256':sha(asset),'sharing_status':'REVIEW_REQUIRED'}
            # Existing same-path tracked docs may be present; the exact snapshot must match.
            unpack(asset,fresh);source_verify(fresh,manifest)
            # Use a subprocess with clean imports and credentials absent; test only the copy.
            smoke_root=Path(td)/'smoke-checkout';shutil.copytree(fresh,smoke_root)
            source_verify(smoke_root,manifest)
            outtxt=subprocess.check_output([sys.executable,str(Path(__file__).resolve()),'smoke','--root',str(smoke_root)],cwd=smoke_root,env=isolated_env(),text=True,encoding='utf8',timeout=180)
            smoke=json.loads(outtxt.strip().splitlines()[-1]);report['smoke']=smoke
            if smoke['metrics']!=before or smoke['source_receipts']!=len(verified):raise ValueError('Restored registry/verification differs')
            if not skip_browser:
                report['browser']='IN_PROGRESS'
                report['browser']=browser(fresh,root,out,report=report)
        report['docs_updated']=install_docs(root,out)
        files,excluded=source_files(root);report['tracked_excluded_review']=excluded
        report['source_candidate_count']=len(files)
        write_json(out/'Git_Source_Manifest.json',{'files':{r:sha(path(root,r)) for r in files},'tracked_excluded_review':excluded})
        report['status']='READY_FOR_SHARING_REVIEW' if report['browser']=='PASS' else 'LOCAL_DATA_TEST_PASS_BROWSER_PENDING'
    except Exception as e:
        report['error']=str(e);report['status']='BLOCKED'
        if report['browser']=='IN_PROGRESS':report['browser']='FAILED'
    finally:
        write_json(out/'Single_Release_Data_Report.json',report);print('Report:',out/'Single_Release_Data_Report.json');print('Status:',report['status'])
    return 0 if report['status']!='BLOCKED' else 1

def resume(root,report_path=None):
    """Reuse an already generated, smoke-tested asset; repeat only the failed browser gate."""
    if report_path is None:
        paths=sorted((root/'output/release-preflight').glob('Single_Release_Data_*/Single_Release_Data_Report.json'),key=lambda p:p.stat().st_mtime_ns,reverse=True)
        if not paths:raise ValueError('No previous release report found; use prepare')
        report_path=paths[0]
    report_path=Path(report_path).resolve();out=report_path.parent
    if not out.is_relative_to((root/'output/release-preflight').resolve()) or report_path.name!='Single_Release_Data_Report.json':raise ValueError('Select the original release-preflight report')
    report=json.loads(report_path.read_text(encoding='utf8'))
    if report.get('status')!='BLOCKED' or not report.get('asset') or not report.get('smoke'):raise ValueError('Resume requires a blocked release with completed data smoke test')
    if report['smoke'].get('metrics')!=report.get('original_metrics') or report['smoke'].get('source_receipts')!=report.get('source_receipts_before') or report['smoke'].get('paid_calls')!=0 or any(report['smoke'].get(k)!='PASS' for k in ('workspace_guard','duplicate_registration','new_free_registration','owner_authorization')):raise ValueError('Previous data smoke did not pass; use prepare')
    if report.get('missing_dependencies') or report.get('hash_mismatches') or report.get('secret_pattern_paths') or report.get('git_history_scan',{}).get('secret_pattern_paths'):raise ValueError('Prior data or credential gate failed; use prepare after resolving it')
    asset=out/'BankAI_Research_Data.zip'
    if not asset.is_file() or asset.stat().st_size!=report['asset']['bytes'] or sha(asset)!=report['asset']['sha256']:raise ValueError('Existing data asset differs; use prepare')
    previous=out/('Single_Release_Data_Report.before_resume_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.json');shutil.copy2(report_path,previous)
    report['resume']={'previous_report':previous.name,'reused_asset':True,'prior_error':report.pop('error',None)}
    report['browser']='NOT_RUN';report['status']='NOT_READY'
    try:
        with zipfile.ZipFile(asset) as z:manifest=json.loads(z.read(MANIFEST))
        files,excluded=source_files(root);report['tracked_excluded_review']=excluded
        if runtime_files(root,files)!=manifest['runtime_sha256']:raise ValueError('Runtime changed since packaging; use prepare to regenerate matching snapshot')
        if git(root,'rev-parse','HEAD').decode().strip()!=manifest['git_head']:raise ValueError('Git HEAD changed since packaging; use prepare')
        # Check current code and Git history again. The existing data asset has the exact previously scanned SHA.
        hits=set();review=set(report.get('sharing_review',[]))
        for r in files:scan_file(path(root,r),r,hits,review)
        report['secret_pattern_paths']=sorted(hits);report['sharing_review']=sorted(review);report['git_history_scan']=history_scan(root)
        if hits or report['git_history_scan']['secret_pattern_paths']:raise ValueError('Credential-pattern findings require review (values omitted)')
        with tempfile.TemporaryDirectory(prefix='bankai-release-resume-') as td:
            fresh=Path(td)/'checkout';fresh.mkdir()
            for r in files:copy_file(path(root,r),fresh/r)
            unpack(asset,fresh);source_verify(fresh,manifest)
            # The first run completed capture_prism_ui.py before the checkbox failure. Reuse
            # those screenshots only when they exist; the new interactive check is still real.
            prior_capture=(out/'screenshots').exists() and any((out/'screenshots').rglob('*.zip')) and ('Locator.check:' in str(report['resume']['prior_error']) or 'original download' in str(report['resume']['prior_error']))
            report['resume']['reused_capture']=bool(prior_capture)
            report['browser']='IN_PROGRESS'
            report['browser']=browser(fresh,root,out,capture=not prior_capture,report=report)
        report['docs_updated']=install_docs(root,out)
        files,excluded=source_files(root);report['tracked_excluded_review']=excluded;report['source_candidate_count']=len(files)
        write_json(out/'Git_Source_Manifest.json',{'files':{r:sha(path(root,r)) for r in files},'tracked_excluded_review':excluded})
        report['status']='READY_FOR_SHARING_REVIEW'
    except Exception as e:
        report['error']=str(e);report['status']='BLOCKED'
        if report['browser']=='IN_PROGRESS':report['browser']='FAILED'
    finally:
        write_json(report_path,report);print('Report:',report_path);print('Status:',report['status'])
    return 0 if report['status']!='BLOCKED' else 1

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',nargs='?',default='prepare',choices=['prepare','restore','smoke','resume']);p.add_argument('asset',nargs='?',type=Path);p.add_argument('--root',type=Path,default=Path.cwd());p.add_argument('--skip-browser',action='store_true');a=p.parse_args();root=a.root.resolve()
    if a.action=='prepare':return prepare(root,a.skip_browser)
    if a.action=='resume':return resume(root,a.asset)
    if a.action=='smoke':
        if root.name!='smoke-checkout' or not (root.parent/'checkout').is_dir() or (root/'.git').exists():raise ValueError('Smoke is internal and only runs in a disposable release copy')
        print(json.dumps(validate_copy(root,{}),ensure_ascii=False));return 0
    if not a.asset or not (root/'demo/bankai.py').is_file():p.error('Restore in a fresh BankAI checkout with a data ZIP path')
    m=unpack(a.asset.resolve(),root);n=source_verify(root,m);db_check(root/DB);db_check(root/WORK);print('Restored',n,'originals. No API requests.');return 0
if __name__=='__main__':sys.exit(main())
