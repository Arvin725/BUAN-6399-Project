"""Selector regression against a browser DOM fixture, not a live Streamlit app."""
import shutil
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import sys, zipfile, json
from browser_check import select_label, set_checkbox, output_paths, main


@unittest.skipUnless(shutil.which('chromium'), 'Local Chromium not installed')
class SelectLabelTests(unittest.TestCase):
    def test_selected_and_changed(self):
        from playwright.sync_api import sync_playwright, expect
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=shutil.which('chromium'), headless=True)
            try:
                page = browser.new_page()
                page.set_content('''<div class="st-key-issuer"><div data-baseweb="select"><span id="selected">Register new issuer</span><input role="combobox" onclick="document.getElementById('menu').hidden=false; window.opens++"></div></div><div id="menu" hidden><div role="option" onclick="document.getElementById('selected').textContent=this.textContent; document.getElementById('menu').hidden=true">Existing issuer</div></div><script>window.opens=0</script>''')
                widget=page.locator('.st-key-issuer')
                self.assertFalse(select_label(widget,page,'Register new issuer'))
                self.assertEqual(page.evaluate('window.opens'),0)
                self.assertTrue(select_label(widget,page,'Existing issuer'))
                expect(widget.get_by_text('Existing issuer',exact=True)).to_be_visible()
                self.assertEqual(page.evaluate('window.opens'),1)
                self.assertFalse(select_label(widget,page,'Existing issuer'))
                self.assertEqual(page.evaluate('window.opens'),1)
            finally:
                browser.close()

    def test_accessible_named_control_without_baseweb(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=shutil.which('chromium'),headless=True)
            try:
                page=browser.new_page()
                # Contract observed in third real browser report; deliberately
                # no data-baseweb attribute, selected value on input itself.
                page.set_content("""<div class="st-key-issuer"><input role="combobox" aria-label="Confirm document issuer" value="Register new issuer" onclick="window.opens++; document.getElementById('opts').hidden=false"><button aria-label="Open" onclick="window.opens++; document.getElementById('opts').hidden=false">Open</button></div><div id="opts" hidden><div role="option" onclick="document.querySelector('input').value=this.textContent; document.getElementById('opts').hidden=true">Existing issuer</div></div><script>window.opens=0</script>""")
                widget=page.locator('.st-key-issuer')
                self.assertFalse(select_label(widget,page,'Register new issuer','Confirm document issuer'))
                self.assertEqual(page.evaluate('window.opens'),0)
                self.assertTrue(select_label(widget,page,'Existing issuer','Confirm document issuer'))
                self.assertEqual(page.evaluate('window.opens'),1)
                self.assertFalse(select_label(widget,page,'Existing issuer','Confirm document issuer'))
            finally:browser.close()


    def test_checkbox_with_intercepting_label_and_idempotent_keyboard(self):
        from playwright.sync_api import sync_playwright, expect
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=shutil.which('chromium'),headless=True)
            try:
                page=browser.new_page()
                # Native control is focusable but overlapped by its visible label,
                # matching the pointer interception in the fourth browser return.
                page.set_content("""<style>.wrap{position:relative;width:300px;height:48px}input{position:absolute;left:4px;top:4px;width:22px;height:22px}label{position:absolute;inset:0;background:white;cursor:pointer}</style><div class=wrap><input id=confirm type=checkbox aria-label="Confirm identity"><label for=confirm>Confirm identity</label></div><button disabled>Add</button><script>window.changes=0;document.querySelector('input').addEventListener('change',e=>{window.changes++;document.querySelector('button').disabled=!e.target.checked})</script>""")
                c=page.get_by_role('checkbox',name='Confirm identity')
                self.assertEqual(c.evaluate("el=>document.elementFromPoint(el.getBoundingClientRect().x+5,el.getBoundingClientRect().y+5).tagName"),'LABEL')
                expect(page.get_by_role('button',name='Add')).to_be_disabled()
                set_checkbox(c,True);expect(page.get_by_role('button',name='Add')).to_be_enabled()
                set_checkbox(c,True);self.assertEqual(page.evaluate('window.changes'),1)
                set_checkbox(c,False);expect(page.get_by_role('button',name='Add')).to_be_disabled()
                set_checkbox(c,False);self.assertEqual(page.evaluate('window.changes'),2)
            finally:browser.close()


class OutputTests(unittest.TestCase):
    def test_default_root_archive_and_preserve_existing(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out,archive,temporary=output_paths(root)
            try:
                self.assertTrue(temporary);self.assertEqual(archive,root/'BankAI_Browser_Results.zip');self.assertFalse(out.is_relative_to(root))
                archive.write_bytes(b'old');out2,archive2,_=output_paths(root)
                try:self.assertNotEqual(archive,archive2);self.assertEqual(archive.read_bytes(),b'old');self.assertEqual(archive2.parent,root)
                finally:out2.rmdir()
            finally:out.rmdir()

    def test_cleanup_inventory_is_read_only_and_excludes_secrets(self):
        from browser_check import cleanup_inventory
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            files={'.env':b'SECRET', '.venv/private':b'PRIVATE',
                   'output/validation/a/report.json':b'{}',
                   'output/jobs/job_x/paid_receipt.json':b'private receipt',
                   'BankAI_Previous_Update/payload/code.py':b'code',
                   'BankAI_Browser_Results.zip':b'old'}
            for rel,raw in files.items():
                f=root/rel;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(raw)
            report=cleanup_inventory(root);text=json.dumps(report)
            self.assertEqual(report['output_sections']['validation']['files'],1)
            self.assertEqual(report['output_sections']['jobs']['files'],1)
            self.assertEqual(len(report['root_update_artifacts']),2)
            for value in ('.env','.venv','SECRET','PRIVATE','paid_receipt.json','private receipt'):
                self.assertNotIn(value,text)
            self.assertEqual({p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob('*') if p.is_file()},files)

    def test_failure_report_still_packaged(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with patch.object(sys,'argv',['browser_check.py','--root',d]),patch('browser_check.browser',side_effect=RuntimeError('fixture failure')):
                self.assertEqual(main(),2)
            with zipfile.ZipFile(root/'BankAI_Browser_Results.zip') as z:
                self.assertIsNone(z.testzip());report=json.loads(z.read('browser_report.json'));self.assertFalse(report['passed']);self.assertIn('fixture failure',report['failure'])

if __name__=='__main__':unittest.main()
