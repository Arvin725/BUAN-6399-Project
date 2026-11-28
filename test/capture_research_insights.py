#!/usr/bin/env python3
"""Read-only BankAI UI capture. No API dispatch, uploads, DB edits, or installs."""
import argparse
import json
import re
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

PAGES = [('insights', 'Research Insights', '研究洞察'), ('analysis', 'Analyze Documents', '分析文件'), ('library', 'Document Library', '文件庫')]
URL = 'http://127.0.0.1:8501'

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output', type=Path, default=Path.home()/'Downloads')
    ap.add_argument('--chromium-path', help='Optional existing Chromium executable')
    args = ap.parse_args()
    try:
        with urlopen(URL+'/_stcore/health', timeout=5) as r:
            if r.status != 200: raise RuntimeError('Health check failed')
    except Exception:
        raise SystemExit('STOP: BankAI is not reachable at '+URL+'. Keep the existing Streamlit window running.')
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit('STOP: Playwright is not installed in this Python environment. No changes made.')
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output/('BankAI_UI_Audit_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.zip')
    report = {'scope':'Read-only navigation and layout capture; no upload, analysis, operator action or API dispatch.', 'captures':[], 'errors':[]}
    with tempfile.TemporaryDirectory(prefix='bankai_ui_') as tmp, sync_playwright() as pw:
        folder = Path(tmp)
        browser = None
        options = [{'executable_path':args.chromium_path}] if args.chromium_path else [{}, {'channel':'msedge'}, {'channel':'chrome'}]
        for opt in options:
            try:
                browser = pw.chromium.launch(headless=True, **opt); break
            except Exception: pass
        if browser is None:
            raise SystemExit('STOP: No available Playwright Chromium, Edge or Chrome. No browser installation attempted.')
        try:
            context = browser.new_context(viewport={'width':1440,'height':1000}, device_scale_factor=1)
            # Prevent the capture browser from sending data or navigating outside localhost.
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(URL+'/') else route.abort())
            page = context.new_page()
            page.set_default_timeout(15000)
            page.goto(URL, wait_until='domcontentloaded')
            sidebar = page.locator('[data-testid="stSidebar"]')
            sidebar.wait_for(state='visible')
            sidebar.get_by_role('button',name=re.compile('Research Insights|研究洞察')).first.wait_for(state='visible')
            report['legacy_nav_visible']=sidebar.get_by_role('button',name=re.compile(r'^(?:Dashboard|Research Results|研究總覽|研究結果)$')).count()>0
            if report['legacy_nav_visible']:report['errors'].append({'stage':'navigation','type':'LegacyNavigationVisible'})
            def settle():
                page.wait_for_timeout(1000)
            def nav(en,zh):
                sidebar.get_by_role('button',name=re.compile(r'(?:'+re.escape(en)+'|'+re.escape(zh)+r')$')).first.click()
                page.get_by_role('heading',name=re.compile(r'^(?:'+re.escape(en)+'|'+re.escape(zh)+(r'|Research overview' if en=='Dashboard' else '')+r')$',re.I)).first.wait_for(state='visible')
                settle()
            def capture(name):
                page.evaluate('window.scrollTo(0,0)')
                settle()
                page.screenshot(path=str(folder/(name+'.png')), full_page=True, animations='disabled', timeout=20000)
                info=page.evaluate('''() => ({viewport:{width:innerWidth,height:innerHeight},scrollWidth:document.documentElement.scrollWidth,headings:[...document.querySelectorAll('h1,h2,h3,h4')].filter(e=>e.getClientRects().length).map(e=>e.innerText.trim()).filter(Boolean).slice(0,60),alerts:[...document.querySelectorAll('[data-testid="stException"], [data-testid="stAlert"]')].filter(e=>e.getClientRects().length).map(e=>e.innerText.slice(0,500)).slice(0,20)})''')
                report['captures'].append({'file':name+'.png',**info}); print('CAPTURED:',name,flush=True)
            for lang,label in [('en','EN'),('zh','繁中')]:
                try:
                    sidebar.get_by_text(label,exact=True).first.click();settle()
                except Exception as exc:
                    report['errors'].append({'stage':'language_'+lang,'type':type(exc).__name__});continue
                for slug,en,zh in PAGES:
                    try: nav(en,zh);capture(lang+'_'+slug)
                    except Exception as exc: report['errors'].append({'stage':lang+'_'+slug,'type':type(exc).__name__});print('SKIP:',lang,slug,type(exc).__name__,flush=True)
            try:
                nav('Research Insights','研究洞察')
                page.set_viewport_size({'width':430,'height':932});settle();capture('mobile_insights')
            except Exception as exc: report['errors'].append({'stage':'mobile_insights','type':type(exc).__name__})
        except Exception as exc:
            report['errors'].append({'stage':'browser','type':type(exc).__name__})
        finally: browser.close()
        (folder/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED) as z:
            for f in sorted(folder.iterdir()):z.write(f,f.name)
    print('RESULT:',target,flush=True)
    print('CAPTURES:',len(report['captures']),'ERRORS:',len(report['errors']),flush=True)

if __name__=='__main__':main()
