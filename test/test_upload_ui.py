"""Exercise the real upload/review widget path, with a real isolated workspace."""
from pathlib import Path
import io,tempfile,unittest
from unittest.mock import patch
from browser_check import RAW, H, NAME, ISSUER
from jobs import _r2_write
from workspace import Workspace
from test_b2 import RAW as EXISTING, setup_source
from test_ui import WidgetDouble
from ui_pages import _r51_documents
from compact_ui import render_route
from compact_workspace import CompactWorkspace

class Upload(io.BytesIO):
    def __init__(self,name,raw):
        super().__init__(raw); self.name=name; self.size=len(raw)

class UploadUI(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        _,self.row,*_=setup_source();(self.root/'data').mkdir();(self.root/self.row['path']).write_bytes(EXISTING)
        _r2_write(self.root/'docs/source_registry.json',{'version':'r2-source-registry-1','sources':[self.row]})
        self.ws=Workspace(self.root);self.prefix='r51_upload_'+H[:24]
    def uploaded(self,**values):
        return WidgetDouble({'r51_upload':[Upload(NAME,RAW)],**values})
    def checks(self,st,prefix):
        return [k for n,a,k in st.seen if n=='button' and k.get('key')==prefix+'_add']
    def test_bilingual_real_upload_and_consent_gate(self):
        for lang in ('en','zh'):
            with self.subTest(lang=lang):
                st=self.uploaded(**{self.prefix+'_add':True})
                with patch.object(CompactWorkspace,'launch',side_effect=AssertionError('Unexpected dispatch')):
                    render_route(st,lang,None,self.root)
                self.assertTrue(self.checks(st,self.prefix)[0]['disabled']);self.assertEqual(len(self.ws.originals()),1)
                self.assertFalse(any(n=='error' for n,a,k in st.seen))
    def test_confirm_new_issuer_register_and_deduplicate(self):
        st=self.uploaded(**{self.prefix+'_issuer':'NEW',self.prefix+'_name':ISSUER,self.prefix+'_kind':'OTHER',self.prefix+'_confirm':True,self.prefix+'_add':True})
        _r51_documents(st,'en',self.ws)
        self.assertFalse(self.checks(st,self.prefix)[0]['disabled']);rows=self.ws.originals();self.assertEqual(len(rows),2)
        new=next(r for r in rows if r['file_sha256']==H);self.assertEqual((self.root/new['path']).read_bytes(),RAW)
        again=self.uploaded();_r51_documents(again,'zh',self.ws);self.assertEqual(len(self.ws.originals()),2)
        self.assertFalse(self.checks(again,self.prefix));self.assertFalse(any(n=='error' for n,a,k in again.seen))
    def test_duplicate_in_same_batch_and_cache(self):
        st=WidgetDouble({'r51_upload':[Upload(NAME,RAW),Upload('copy.html',RAW)]})
        with patch.object(self.ws,'inspect',wraps=self.ws.inspect) as inspect:
            _r51_documents(st,'en',self.ws);self.assertEqual(inspect.call_count,1)
            _r51_documents(st,'en',self.ws);self.assertEqual(inspect.call_count,1)
        self.assertEqual(len(self.checks(st,self.prefix)),2);self.assertEqual(len(self.ws.originals()),1)
    def test_local_sync_hash_validation_and_confirmation(self):
        p=self.root/'data'/NAME;p.write_bytes(RAW);prefix='r51_local_'+H[:24];st=WidgetDouble()
        _r51_documents(st,'en',self.ws);self.assertTrue(self.checks(st,prefix)[0]['disabled'])
        # Force stale proposal to exercise the second hash call; don't let a changed
        # file silently pass an earlier proposal when metadata scan is unchanged.
        p.write_bytes(RAW+b'changed')
        with patch.object(self.ws,'pending_local_paths',return_value=st.session_state['r51_local_signature']):
            _r51_documents(st,'zh',self.ws)
        self.assertTrue(any(n=='warning' and '檔案已變更' in a[0] for n,a,k in st.seen));self.assertEqual(len(self.ws.originals()),1)
        p.write_bytes(RAW);st=WidgetDouble({prefix+'_issuer':'NEW',prefix+'_name':ISSUER,prefix+'_kind':'OTHER',prefix+'_confirm':True,prefix+'_add':True})
        _r51_documents(st,'en',self.ws);self.assertEqual(next(r for r in self.ws.originals() if r['file_sha256']==H)['path'],'data/'+NAME)
    def test_batch_rejected_before_any_inspection(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from sources import MAX_FILE_BYTES
        def declared(name,size):
            return SimpleNamespace(name=name,size=size,getbuffer=lambda:nullcontext(SimpleNamespace(nbytes=size)))
        mismatch=Upload(NAME,RAW);mismatch.size=1
        cases=[[Upload('empty.txt',b'')],[Upload('bad.exe',RAW)],[mismatch],
               [declared('large.pdf',MAX_FILE_BYTES+1)],
               [declared(f'{i}.pdf',MAX_FILE_BYTES) for i in range(4)],
               [declared(f'{i}.txt',1) for i in range(26)]]
        for uploads in cases:
            with self.subTest(count=len(uploads),first=uploads[0].name):
                st=WidgetDouble({'r51_upload':uploads})
                with patch.object(self.ws,'inspect',side_effect=AssertionError('Rejected batch must not parse any file')):
                    _r51_documents(st,'en',self.ws)
                self.assertTrue(any(n=='error' for n,a,k in st.seen));self.assertEqual(len(self.ws.originals()),1)

    def test_blank_new_issuer_cannot_register(self):
        st=self.uploaded(**{self.prefix+'_issuer':'NEW',self.prefix+'_name':'   ',self.prefix+'_confirm':True,self.prefix+'_add':True})
        _r51_documents(st,'zh',self.ws);self.assertTrue(self.checks(st,self.prefix)[0]['disabled']);self.assertEqual(len(self.ws.originals()),1)

if __name__=='__main__':unittest.main()
