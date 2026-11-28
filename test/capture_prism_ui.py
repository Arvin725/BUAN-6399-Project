"""Capture the three BankAI pages on a running loopback server at two desktop sizes."""
import argparse
import json
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import expect, sync_playwright

PAGES = [('insights','Research Insights','研究洞察'), ('analyze','Analyze Documents','分析文件'), ('library','Document Library','文件庫')]


def capture(url, output, executable=None):
    parsed = urlsplit(url)
    if parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1','localhost','::1'} or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError('Use the loopback origin of the running application')
    output.mkdir(parents=True, exist_ok=True)
    destination = output / ('BankAI_Desktop_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.zip')
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        folder = Path(tmp)
        options = {'executable_path':executable} if executable else {'channel':'chrome'}
        browser = pw.chromium.launch(headless=True, chromium_sandbox=True, **options)
        errors = []
        try:
            for width, height in [(1366,768),(1920,1080)]:
                ctx = browser.new_context(viewport={'width':width,'height':height}, service_workers='block')
                ctx.route('**/*',lambda route: route.continue_() if route.request.url.startswith(url+'/') else route.abort())
                ctx.route_web_socket('**/*',lambda ws: ws.connect_to_server() if ws.url.startswith(url.replace('http:', 'ws:')+'/') else ws.close())
                page = ctx.new_page()
                page.on('pageerror',lambda exc: errors.append(str(exc)))
                page.goto(url)
                nav = page.locator('.st-key-prism_topbar')
                for lang, switch in [('en','EN'),('zh','繁中')]:
                    nav.get_by_text(switch,exact=True).click()
                    for slug, en, zh in PAGES:
                        name = en if lang=='en' else zh
                        nav.get_by_role('button',name=name,exact=True).click()
                        frame = page.frame_locator('iframe[title*="bankai_prism_insights"]')
                        if slug=='insights':
                            expect(frame.locator('html')).to_have_attribute('lang','en' if lang=='en' else 'zh-Hant')
                            frame.locator('h1').wait_for()
                            if frame.locator('.totals summary').count():
                                selector=frame.locator('#bank');selector.select_option('ALL')
                                totals=frame.locator('.totals');summary=totals.locator('summary')
                                if totals.get_attribute('open') is not None:summary.click()
                                summary.click();expect(totals).to_have_attribute('open','')
                                expect(totals.locator(':scope > div')).to_have_count(selector.locator('option').count()-1)
                                expect(totals.locator(':scope > p')).to_be_visible()
                                for option in selector.locator('option').evaluate_all('(xs)=>xs.map(x=>x.value).filter(x=>x!=="ALL")'):
                                    selector.select_option(option);expect(totals).to_have_attribute('open','')
                                    expect(totals.locator(':scope > div')).to_have_count(1)
                                selector.select_option('ALL');expect(totals).to_have_attribute('open','')
                                expect(totals.locator(':scope > div')).to_have_count(selector.locator('option').count()-1)
                                summary.click();expect(totals).not_to_have_attribute('open','')
                        else:
                            page.get_by_role('heading',name=name,exact=False).first.wait_for()
                            if slug=='library':page.locator('.st-key-bk_library_query').wait_for()
                            else:page.locator('.st-key-sand_upload').wait_for()
                        page.wait_for_timeout(850)  # Streamlit fades the previous view during a rerun.
                        expect(page.locator('[data-stale=true]:visible')).to_have_count(0)
                        expect(page.get_by_test_id('stException')).to_have_count(0)
                        page.screenshot(path=folder/f'{width}-{lang}-{slug}.png',animations='disabled')
                        if slug=='insights' and frame.locator('#evidence').count():
                            button = frame.locator('#evidence')
                            button.click()
                            expect(frame.locator('#drawer blockquote').first).to_be_visible()
                            page.screenshot(path=folder/f'{width}-{lang}-sources.png',animations='disabled')
                            frame.locator('#close').press('Escape')
                            expect(button).to_be_focused()
                ctx.close()
        finally:
            browser.close()
        if errors:
            raise RuntimeError(errors)
        (folder/'report.json').write_text(json.dumps({'screens':sorted(p.name for p in folder.glob('*.png')),'page_errors':errors},indent=2),encoding='utf-8')
        with zipfile.ZipFile(destination,'x',zipfile.ZIP_DEFLATED) as z:
            for path in sorted(folder.iterdir()):
                z.write(path,path.name)
    return destination


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',default='http://127.0.0.1:8501')
    parser.add_argument('--output',type=Path,default=Path('output/desktop-captures'))
    parser.add_argument('--chromium-path')
    args=parser.parse_args()
    print(capture(args.url.rstrip('/'),args.output,args.chromium_path))
