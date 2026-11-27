"""Integrated BankAI browser acceptance. Isolated clone; no live model or SEC calls."""
from __future__ import annotations
import argparse,csv,hashlib,io,json,os,re,shutil,socket,subprocess,sys,tempfile,time,urllib.request,zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
RAW=b'<html><body><h1>BankAI UAT Example Financial Holdings Inc.</h1><p>The bank will deploy an AI platform.</p><p>Initial rollout will be phased.</p><p>The bank deployed a payment service.</p></body></html>'
H=hashlib.sha256(RAW).hexdigest()
NAME='bankai_uat_fixture.html'
ISSUER='BankAI UAT Example Financial Holdings Inc.'
HEADINGS={'overview':('Research overview','研究總覽'),'analyze':('Analyze documents','分析文件'),'results':('Research results','研究結果'),'library':('Document library','文件庫'),'review':('Research review','研究審核'),'diagnostics':('Settings & diagnostics','設定與診斷')}


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()


def isolated_env():
    env={k:v for k,v in os.environ.items() if not (k.upper().startswith(('OPENAI_','AZURE_OPENAI_','SEC_CONTACT_','ANTHROPIC_','GOOGLE_API_')) or any(t in k.upper() for t in ('API_KEY','ACCESS_TOKEN','SECRET')))}
    env.update(PYTHONIOENCODING='utf-8',STREAMLIT_BROWSER_GATHER_USAGE_STATS='false',OPENAI_API_KEY='',SEC_CONTACT_EMAIL='')
    return env


def clone(root,dst):
    for folder in ('code','demo','docs','.streamlit'):
        if (root/folder).is_dir():shutil.copytree(root/folder,dst/folder,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    # Only the original registered 25-source corpus. No credentials, historical output,
    # live SQLite, catalog, or unrelated local uploads are copied.
    rows=json.loads((root/'docs/source_registry.json').read_text(encoding='utf-8'))['sources']
    if len(rows)!=25:raise ValueError('Expected original 25-source registry for this acceptance run')
    for r in rows:
        p=root/r['path'];q=dst/r['path']
        if not p.resolve().is_relative_to(root/'data') or p.is_symlink() or digest(p)!=r['file_sha256']:raise ValueError('Original source mismatch')
        q.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,q)
    return len(rows)


def worker(root,action):
    # Runs only in a credential-free isolated subprocess. Explicit injected callable;
    # never invokes provider transport or the live app dispatch entry point.
    if not (root/'__browser_isolation__').is_file() or (root/'.env').exists() or os.getenv('OPENAI_API_KEY'):raise ValueError('Unsafe worker environment')
    sys.path.insert(0,str(root/'code'))
    from compact_workspace import CompactWorkspace
    import analysis_pipeline as ap
    cw=CompactWorkspace(root)
    def fake(model,prompt,payload,max_tokens):
        if prompt==ap.DISCOVER:
            u=next(x for x in payload['units'] if 'will deploy' in x['text']);d={'candidates':[[{'id':u['id'],'phrase':None}]],'unresolved_target_ids':[]}
        elif prompt==ap.CLASSIFY:
            d={'decisions':[{'candidate_id':c['candidate_id'],'decision':'FACT','rationale':'Synthetic explicit future action','fact':{'kind':'COMMITMENT','modality':'PROSPECTIVE','issuer_attribution':'ISSUER'}} for c in payload['candidates']]}
        else:raise AssertionError('Unexpected coding call in two-call fixture')
        return {'status':'completed','raw':json.dumps(d),'usage':{'total_tokens':100},'seconds':0.01}
    if action=='inject':
        assert cw.status(H)['attempts']==0 and not cw.status(H)['dispatch']
        t=cw.authorize(H,2,True);s=cw.execute(H,t['nonce'],injected=fake)
        assert s['injected_attempts']==2 and s['provider_attempts']==0 and s['facts']==1
    s=cw.status(H);out={'attempts':s['attempts'],'dispatch':s['dispatch'],'source_count':len(cw.ws.originals())}
    if s['dispatch'].get('status')=='FINISHED':
        summary,snap=cw.result(H);out.update(provider_attempts=summary['provider_attempts'],injected_attempts=summary['injected_attempts'],facts=len(snap.facts),csv=cw.csv(H))
    print(json.dumps(out,ensure_ascii=False))


def run_worker(root,action):
    p=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--worker',action,'--root',str(root)],cwd=root,env=isolated_env(),capture_output=True,text=True,encoding='utf-8',timeout=120)
    if p.returncode:raise RuntimeError('Isolated fixture worker failed: '+p.stderr[-2000:])
    return json.loads(p.stdout.strip().splitlines()[-1])


def select_label(widget,page,label,control_name=None):
    """Select by accessible role/name, without depending on framework internals."""
    from playwright.sync_api import expect
    combo=(page.get_by_role('combobox',name=control_name,exact=True)
           if control_name else widget.get_by_role('combobox'))
    expect(combo).to_be_visible(timeout=15000)

    def current():
        # Modern controls expose the selected value on the combobox itself.
        value=combo.evaluate("el => typeof el.value === 'string' ? el.value : ''")
        if value==label:return True
        # The real browser report exposes a non-input combobox value in its
        # accessible snapshot. Scope the check to the combobox, not its options.
        snapshot=combo.aria_snapshot()
        for line in snapshot.splitlines():
            if line.lstrip().startswith('- combobox') and line.rstrip().endswith(': '+label):
                return True
        # Older controls render the value separately within the closed widget.
        return widget.get_by_text(label,exact=True).is_visible()

    if current():return False
    opener=widget.get_by_role('button',name='Open',exact=True)
    if opener.is_visible():opener.click()
    else:combo.click()
    option=page.get_by_role('option',name=label,exact=True)
    expect(option).to_be_visible(timeout=15000)
    option.click()
    expect(option).not_to_be_visible(timeout=15000)
    # Rerendering may replace the input; locators are resolved on every check.
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        if current():return True
        page.wait_for_timeout(100)
    raise AssertionError(f'Selected value not confirmed: {label!r} in {control_name!r}')


def set_checkbox(control, checked):
    """Use the real accessible keyboard action, not a pointer through the label.

    React Aria's native checkbox may be covered by its visible label. Space on
    the focused input activates the normal widget handler; verify the state
    after any rerender and never blindly toggle an already-correct value.
    """
    from playwright.sync_api import expect
    expect(control).to_be_enabled(timeout=15000)
    if control.is_checked() != checked:
        control.press('Space', timeout=15000)
    if checked:
        expect(control).to_be_checked(timeout=15000)
    else:
        expect(control).not_to_be_checked(timeout=15000)


def browser(root,out,channel,report):
    from playwright.sync_api import sync_playwright,expect
    with tempfile.TemporaryDirectory(prefix='bankai-browser-uat-') as temp:
        iso=Path(temp);report['copied_originals']=clone(root,iso);(iso/'__browser_isolation__').write_text('isolated')
        fixture=iso/NAME;fixture.write_bytes(RAW)
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        url=f'http://127.0.0.1:{port}'
        with (out/'streamlit.log').open('w',encoding='utf-8') as log:
            server=subprocess.Popen([sys.executable,'-m','streamlit','run','demo/bankai.py','--server.headless=true','--server.address=127.0.0.1',f'--server.port={port}','--browser.gatherUsageStats=false'],cwd=iso,env=isolated_env(),stdout=log,stderr=subprocess.STDOUT)
            try:
                deadline=time.monotonic()+90
                while time.monotonic()<deadline:
                    if server.poll() is not None:raise RuntimeError('Streamlit exited; see log')
                    try:
                        with urllib.request.urlopen(url+'/_stcore/health',timeout=1) as r:
                            if r.status==200:break
                    except OSError:time.sleep(.5)
                else:raise RuntimeError('Streamlit startup timed out')
                with sync_playwright() as pw:
                    kwargs={'headless':True}
                    if channel!='chromium':kwargs['channel']=channel
                    elif shutil.which('chromium'):kwargs['executable_path']=shutil.which('chromium')
                    b=pw.chromium.launch(**kwargs)
                    try:
                        page=b.new_page(viewport={'width':1440,'height':1050},device_scale_factor=1,accept_downloads=True);page.set_default_timeout(60000)
                        page.route('**/*',lambda route:route.continue_() if route.request.url.startswith(url+'/') else route.abort())
                        errors=[];page.on('pageerror',lambda exc:errors.append(str(exc)))
                        page.goto(url,wait_until='domcontentloaded',timeout=60000)
                        def key(k):return page.locator('.st-key-'+k)
                        def btn(k):return key(k).get_by_role('button')
                        def text(en,zh,lang):return en if lang=='en' else zh
                        def clean():
                            expect(page.locator('[data-testid="stException"]:visible')).to_have_count(0)
                            expect(page.get_by_text('Unable to complete this operation:',exact=False)).to_have_count(0)
                            expect(page.get_by_text('無法完成目前操作：',exact=False)).to_have_count(0)
                        def record(name,lang=None):
                            clean();report['checks'].append({'check':name,'language':lang,'passed':True});page.screenshot(path=str(out/(name+('_'+lang if lang else '')+'.png')),full_page=True,timeout=30000)
                        def route(lang,name):
                            nav=btn('nav_'+name)
                            if name in ('review','diagnostics') and not nav.is_visible():page.get_by_text(text('Advanced tools','進階工具',lang),exact=True).click()
                            nav.click();expect(page.locator('.bankai-page-heading h1')).to_have_text(HEADINGS[name][lang=='zh'])
                            # Wait for route-specific interactive content, not just an early heading.
                            if name=='analyze':expect(btn('compact_prepare')).to_be_visible()
                            elif name=='results':
                                lane=key('research_lane_results')
                                expect(page.get_by_text(text('Data view','資料檢視',lang),exact=True)).to_be_visible()
                                if not lane.is_visible():page.get_by_text(text('Data view','資料檢視',lang),exact=True).click()
                                expect(lane).to_be_visible()
                            elif name=='library':expect(page.get_by_role('checkbox',name=text('Show supplemental document inventory','顯示補充文件管理清單',lang))).to_be_visible();expect(key('archive_query')).to_have_count(0)
                            elif name=='review':expect(page.get_by_text(text('Import candidates for review','接收候選資料',lang),exact=True)).to_be_visible()
                            elif name=='diagnostics':expect(page.get_by_role('heading',name=text('Issuer identity and official sources','企業身分與官方來源',lang))).to_be_visible()
                            clean()
                        def select(k,label,control_name):
                            return select_label(key(k),page,label,control_name)
                        def metric(label,value):
                            box=page.get_by_test_id('stMetric').filter(has=page.get_by_text(label,exact=True));expect(box.get_by_test_id('stMetricValue')).to_have_text(re.compile(r'^'+re.escape(str(value)).replace('1021','1,?021')+r'$'))
                        def language(lang):
                            key('m4_language_v4').get_by_text('EN' if lang=='en' else '繁中',exact=True).click()
                        def gate(lang):
                            run=btn('compact_run_'+H);expect(run).to_be_disabled()
                            c=page.get_by_role('checkbox',name=text('Authorize paid analysis for this run (up to the request limit above).','同意本輪付費分析（最多上述請求數）。',lang));set_checkbox(c,True);expect(run).to_be_enabled();set_checkbox(c,False);expect(run).to_be_disabled()
                            record('authorization_gate',lang)
                        for lang in ('en','zh'):
                            language(lang)
                            for name in HEADINGS:
                                route(lang,name)
                                if name=='overview':
                                    metric(text('Analyzed Documents','已分析文件',lang),'25');metric(text('Identified Initiative Details','已辨識計畫細節',lang),'1021');metric(text('Identified AI Initiatives','已辨識 AI 計畫',lang),'8');metric(text('Initiatives with Follow-up Evidence','具有後續證據的計畫',lang),'3');metric(text('Initiative Details with Follow-up Evidence','具有後續證據的計畫細節',lang),'6')
                                    cards=key('archive_dashboard_metrics').get_by_test_id('stMetric');expect(cards).to_have_count(5)
                                    bounds=[card.bounding_box() for card in cards.all()]
                                    if key('archive_dashboard_region').bounding_box()['width']>=750:
                                        doc,ai,details,follow,fd=bounds
                                        assert abs(doc['y']-ai['y'])<3 and abs(ai['y']-details['y'])<3 and abs(follow['y']-fd['y'])<3
                                        assert abs(doc['y']+doc['height']-follow['y']-follow['height'])<3 and abs(ai['x']-follow['x'])<3 and abs(details['x']-fd['x'])<3
                                        assert doc['x']<ai['x']<details['x'] and follow['y']>ai['y']
                                    expect(btn('archive_start')).to_be_visible();expect(btn('archive_results')).to_be_visible()
                                record(name,lang)
                            route(lang,'results');expect(key('archive_query')).to_have_count(0)
                            with page.expect_download() as dl:btn('archive_cases_export').click()
                            csvpath=out/f'exploratory_{lang}.csv';dl.value.save_as(str(csvpath));rows=list(csv.DictReader(io.StringIO(csvpath.read_text(encoding='utf-8-sig'))));assert len(rows)==22 and all(not r['positive_value_signal'] and r['formal_eligible']=='False' for r in rows)
                            select('archive_issuer_'+lang,'Wells Fargo',text('Bank','銀行',lang))
                            raw=page.get_by_role('checkbox',name=text('Show raw candidate evidence (advanced)','顯示原始候選證據（進階）',lang));set_checkbox(raw,True)
                            query=key('archive_query').locator('input');query.fill('no-such-bankai-evidence-84f6');query.press('Enter');metric(text('Matching candidate facts','符合條件的候選事實',lang),0)
                            query.fill('');query.press('Enter')
                            archive=json.loads((iso/'docs/corpus_review_evidence/combined_candidate_review.json').read_text(encoding='utf-8'))
                            bank_count=sum(f['issuer_id']=='Wells_Fargo' for f in archive['facts'])
                            metric(text('Matching candidate facts','符合條件的候選事實',lang),bank_count)
                            record('archive_search_export',lang)
                            set_checkbox(raw,False);select('archive_issuer_'+lang,text('All banks','全部銀行',lang),text('Bank','銀行',lang))
                        language('en');route('en','analyze');page.get_by_text('Upload documents and add banks',exact=True).click();key('r51_upload').locator('input[type=file]').set_input_files(str(fixture))
                        prefix='r51_upload_'+H[:24];expect(btn(prefix+'_add')).to_be_disabled();select(prefix+'_issuer','Add new bank','Confirm document bank');name_input=key(prefix+'_name').locator('input');expect(name_input).to_be_visible()
                        if name_input.input_value()!=ISSUER:name_input.fill(ISSUER);name_input.press('Tab')
                        expect(name_input).to_have_value(ISSUER)
                        set_checkbox(key(prefix+'_confirm').get_by_role('checkbox'),True);expect(btn(prefix+'_add')).to_be_enabled();btn(prefix+'_add').click();select('compact_path',NAME,'Select registered document');btn('compact_prepare').click();expect(btn('compact_run_'+H)).to_be_visible();record('upload_and_prepare','en')
                        gate('en');language('zh');route('zh','analyze');gate('zh')
                        before=run_worker(iso,'status');assert before['attempts']==0 and before['source_count']==26 and not before['dispatch']
                        injected=run_worker(iso,'inject');assert injected['provider_attempts']==0 and injected['injected_attempts']==2 and injected['facts']==1
                        # External injected worker starts while UI is idle, not via App launch.
                        # Reload once to observe its terminal result; this is not a polling test.
                        page.reload();language('zh');route('zh','analyze');expect(btn('compact_refresh')).to_have_count(0)
                        expect(btn('compact_export_'+H)).to_be_visible();expect(btn('compact_run_'+H)).to_be_disabled();record('injected_result_and_fresh_consent','zh')
                        for lang in ('en','zh'):
                            language(lang);route(lang,'results');key('research_lane_results').get_by_text(text('New document analysis results','新文件分析結果',lang),exact=True).click();metric(text('Identified Initiative Details','已辨識計畫細節',lang),1)
                            expect(page.get_by_text(text('Injected test data, not research.','注入測試資料，非研究結果。',lang),exact=True)).to_be_visible()
                            with page.expect_download() as dl:btn('archive_new_export').click()
                            cp=out/f'injected_{lang}.csv';dl.value.save_as(str(cp));rr=list(csv.DictReader(io.StringIO(cp.read_text(encoding='utf-8-sig'))));assert len(rr)==1 and rr[0]['execution_kind']=='INJECTED_TEST' and 'will deploy' in rr[0]['original_quote']
                            record('new_candidate_export',lang)
                        after=run_worker(iso,'status');assert after==injected and not errors,errors
                        report.update(provider_attempts=0,injected_attempts=2,page_errors=errors,passed=True)
                    except Exception:
                        try:page.screenshot(path=str(out/'failure.png'),full_page=True,timeout=5000);(out/'failure_text.txt').write_text(page.locator('body').inner_text(timeout=5000),encoding='utf-8')
                        except Exception:pass
                        raise
                    finally:b.close()
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:server.wait(timeout=10)
                    except subprocess.TimeoutExpired:server.kill();server.wait()


def output_paths(root,out=None,archive=None):
    """Keep returned ZIP in the project root; allocate disposable work outside it."""
    root=Path(root).resolve()
    if archive is None:
        archive=root/'BankAI_Browser_Results.zip'
        if archive.exists():
            from datetime import datetime
            archive=root/f'BankAI_Browser_Results_{datetime.now():%Y%m%d_%H%M%S_%f}.zip'
    archive=Path(archive).resolve()
    if archive.exists():raise SystemExit('Existing UAT archive; do not overwrite')
    temporary=out is None
    if temporary:out=Path(tempfile.mkdtemp(prefix='bankai-browser-results-'))
    else:
        out=Path(out).resolve()
        if out.exists():raise SystemExit('Existing UAT output; do not overwrite')
        out.mkdir(parents=True)
    return out,archive,temporary


def cleanup_inventory(root):
    """Read-only, metadata-only inventory for the later archive/cleanup decision.

    Deliberately exclude credentials, virtual environments, and individual source
    or paid-receipt filenames. Never follow links or Windows junctions.
    """
    root=Path(root)
    def linked(p):
        return p.is_symlink() or getattr(p,'is_junction',lambda:False)()
    def usage(path):
        count=size=skipped=0
        for directory,dirs,files in os.walk(path,followlinks=False):
            current=Path(directory)
            keep=[d for d in dirs if not linked(current/d)]
            skipped+=len(dirs)-len(keep);dirs[:]=keep
            for name in files:
                item=current/name
                if linked(item):skipped+=1;continue
                count+=1;size+=item.stat().st_size
        return {'files':count,'bytes':size,'skipped_links':skipped}
    # The returned names identify only existing standard project directories and
    # BankAI update/result artifacts. No .env, .venv, raw file names or contents.
    output=root/'output';sections={}
    if output.is_dir() and not linked(output):
        for child in sorted(output.iterdir()):
            if child.is_dir() and not linked(child):sections[child.name]=usage(child)
    artifacts=[]
    for child in sorted(root.glob('BankAI_*')):
        if linked(child):continue
        if child.is_dir() and child.name.endswith('_Update'):
            artifacts.append({'name':child.name,'type':'update_directory',**usage(child)})
        elif child.is_file() and child.suffix.lower()=='.zip':
            artifacts.append({'name':child.name,'type':'zip','bytes':child.stat().st_size})
    return {'output_sections':sections,'root_update_artifacts':artifacts,
            'purpose':'Inventory only; no move/delete authorization or dependency determination.'}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=ROOT);p.add_argument('--out',type=Path);p.add_argument('--channel',choices=['msedge','chrome','chromium'],default='msedge' if os.name=='nt' else 'chromium');p.add_argument('--worker',choices=['status','inject']);p.add_argument('--archive',type=Path);a=p.parse_args();root=a.root.resolve()
    if a.worker:worker(root,a.worker);return 0
    out,archive,temporary=output_paths(root,a.out,a.archive)
    print('Return archive (planned):',archive,flush=True)
    report={'passed':False,'checks':[],'mode':'actual browser, isolated original corpus and synthetic injected test; no live provider','provider_attempts':0}
    try:
        try:report['cleanup_inventory']=cleanup_inventory(root)
        except OSError as exc:report['cleanup_inventory_error']=type(exc).__name__
        browser(root,out,a.channel,report)
    except Exception as exc:report['passed']=False;report['failure']=f'{type(exc).__name__}: {exc}'
    finally:
        (out/'browser_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
            for f in sorted(out.iterdir()):
                if f.is_file():z.write(f,f.name)
        with zipfile.ZipFile(archive) as z:
            if z.testzip() is not None:raise RuntimeError('Return archive CRC validation failed')
        if temporary:shutil.rmtree(out)
        print(json.dumps(report,ensure_ascii=False,indent=2));print('Return archive:',archive,flush=True)
    return 0 if report['passed'] else 2
if __name__=='__main__':raise SystemExit(main())
