"""Real source bytes, explicitly injected engineering fixtures; never paid model tests."""
import json, re, tempfile, unittest
from collections import defaultdict
from pathlib import Path
from contextlib import closing
from unittest.mock import Mock,patch
import semantic_incremental as i
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
import pymupdf
from semantic_resolution import canonical

ROOT=Path(__file__).resolve().parents[1]
PDF=next((ROOT/'data/Wells_Fargo').glob('*Newsroom*.pdf'))
ANNUAL=ROOT/'data/Wells_Fargo/Wells_Fargo_2025_Annual_Report.pdf'
BANK='Wells_Fargo';MODEL='engineering_fixture'

def read_response(wire,*,with_claim=False):
    payload=json.loads(wire['input']);rows=[]
    for b in payload['blocks']:
        text=b['text'];claim=[];disp='UNCERTAIN'
        if with_claim and text.startswith('At launch, Fargo will provide'):
            detail=dict(kind='COMMITMENT',modality='PROSPECTIVE',statement='Fargo will support debit-card controls, credit-limit checks and transaction searches.',**{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric','metric_definition','unit','value')})
            claim=[dict(scope='UNVERIFIED',initiative='Fargo',feature='Account servicing',reason='Explicit planned banking tasks; AI scope not stated within this block.',claim_quote=text,scope_quotes=['At launch, Fargo'],detail=detail)];disp='KEEP'
        rows.append(dict(slot=b['slot'],disposition=disp,basis=text,reason='Engineering fixture; not autonomous source classification.',claims=claim))
    return {'blocks':rows}

def provider(wire,result):
    import hashlib
    return dict(status='completed',provider_response_id='fixture_'+hashlib.sha256(canonical(wire).encode()).hexdigest(),reported_model=MODEL,raw=json.dumps(result),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))

class CommonReader(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.dbpath=self.root/'product.sqlite3';self.db=p.open_product(self.dbpath)
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def reopen(self):self.db.close();self.db=p.open_product(self.dbpath)
    def test_large_plan_and_budget_resume(self):
        h=r.register(self.db,self.root,ANNUAL,BANK,MODEL);s=r.status(self.db,h)
        self.assertEqual(h,'e6d20cbcb280b77f4628ee400b3c9e8c9eb818fb0ed8ce5ddefe3f5bf659aad6')
        source=r._source(self.db,h);qs=r._plan(self.db,h)
        # MuPDF releases regroup the same native lines. Check conservative
        # content coverage and capacity, then require exact frozen-plan reuse.
        self.assertFalse(source['print_metadata'])
        self.assertFalse(source['layout_fallback_pages'])
        planned_ids=[block for q in qs for block in q['binding']['blocks']]
        self.assertEqual(planned_ids,[block['id'] for block in source['blocks']])
        self.assertEqual(s['source_units'],len(set(planned_ids)))
        self.assertEqual(s['planned_read_calls'],len(qs))
        self.assertLess(len(qs),(len(planned_ids)+5)//6)
        text_by_page=defaultdict(list)
        for q in qs:
            self.assertLessEqual(len(q['payload']['blocks']),24)
            self.assertLessEqual(len(canonical(q['payload']['blocks'])),24_000)
            for block in q['payload']['blocks']:
                match=re.match(r'第 (\d+) 頁',block['locator'])
                self.assertIsNotNone(match)
                text_by_page[int(match[1])].append(block['text'])
        with pymupdf.open(ANNUAL) as pdf:
            self.assertEqual(len(pdf),200)
            for number,page in enumerate(pdf,1):
                native=page.get_text('text',flags=pymupdf.TEXTFLAGS_TEXT,sort=False)
                self.assertEqual(re.sub(r'\s+','',native),re.sub(r'\s+','',''.join(text_by_page[number])),
                                 f'Primary plan differs on PDF page {number}')
        sender=Mock(side_effect=lambda w:provider(w,read_response(w)))
        a=r.advance(self.db,self.root,h,'tranche1',2,send=sender);self.assertEqual(a['status'],'PAUSED_BUDGET');self.assertEqual(sender.call_count,2)
        self.reopen();self.assertEqual(r._plan(self.db,h),qs)
        a=r.advance(self.db,self.root,h,'tranche1',2,send=sender);self.assertEqual(sender.call_count,2)
        a=r.advance(self.db,self.root,h,'tranche2',1,send=sender);self.assertEqual(sender.call_count,3);self.assertEqual(a['read_status'],{'READ_WITH_ISSUES':3});self.assertEqual(a['disposed_units'],sum(len(q['binding']['blocks']) for q in qs[:3])+len(source['print_metadata']))
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_real_pdf_to_common_decision_and_export(self):
        h=r.register(self.db,self.root,PDF,BANK,MODEL);read_calls=r.status(self.db,h)['planned_read_calls']
        def send(w):
            data=json.loads(w['input'])
            if 'blocks' in data:return provider(w,read_response(w,with_claim=True))
            # Source-linked DEFER fixture: no false approval or invented target.
            ds=[]
            for packet in data['packets']:
                f=packet['fact']['id'];ref=next(x for x in packet['refs'].values() if data['refs'][x]['type']=='anchor')
                ds.append(dict(fact_id=f,action='DEFER',reason='Engineering fixture; source scope requires review.',evidence=[dict(ref=ref,quote=data['refs'][ref]['text'])]))
            return provider(w,dict(request_id=data['request_id'],decisions=ds))
        sender=Mock(side_effect=send)
        a=r.advance(self.db,self.root,h,'read-only',read_calls,send=sender);self.assertEqual(a['status'],'PAUSED_BUDGET');self.assertTrue(a['reading_complete']);self.assertEqual(len(p.pending_facts(self.db)),1)
        self.reopen();a=r.advance(self.db,self.root,h,'resolve',2,send=sender)
        self.assertEqual(a['status'],'PROPOSALS_SAVED_NOT_APPROVED',a);self.assertEqual(a['decision_status'],{'PENDING_REVIEW':1});self.assertEqual(sender.call_count,read_calls+1);self.assertEqual(p.product_metrics(self.db)['details'],0)
        self.assertEqual(r.register(self.db,self.root,PDF,BANK,MODEL),h);a=r.advance(self.db,self.root,h,'resolve',2,send=sender);self.assertEqual(sender.call_count,read_calls+1)
        target=self.root/'result.zip';r.export(self.db,self.root,h,target)
        import zipfile
        with zipfile.ZipFile(target) as z:self.assertIsNone(z.testzip());self.assertEqual(len(json.loads(z.read('journal.json'))),read_calls+1)
    def test_receipt_saved_before_local_write_and_unknown_dispatch(self):
        h=r.register(self.db,self.root,PDF,BANK,MODEL);sender=Mock(side_effect=lambda w:provider(w,read_response(w)))
        with patch.object(r,'apply_read',side_effect=RuntimeError('simulated process failure')):
            with self.assertRaises(RuntimeError):r.advance(self.db,self.root,h,'run',1,send=sender)
        self.assertEqual(sender.call_count,1);self.assertEqual(r.status(self.db,h)['read_status'],{'RECEIVED':1})
        self.reopen();a=r.advance(self.db,self.root,h,'run',1,send=sender);self.assertEqual(sender.call_count,1);self.assertEqual(a['read_status'],{'READ_WITH_ISSUES':1})
        broken=Mock(side_effect=TimeoutError());a=r.advance(self.db,self.root,h,'next',1,send=broken);self.assertEqual(a['status'],'READ_REVIEW_REQUIRED');self.reopen();a=r.advance(self.db,self.root,h,'third',1,send=sender);self.assertEqual(a['status'],'UNRESOLVED_DISPATCH');self.assertEqual(sender.call_count,1)
    def test_historical_identity_guard(self):
        h=i.sha_file(PDF)
        with p.store.transaction(self.db):p.store._put(self.db,'document',dict(id=h,issuer=BANK,path='historical'))
        with self.assertRaisesRegex(ValueError,'Already imported'):r.register(self.db,self.root,PDF,BANK,MODEL)

if __name__=='__main__':unittest.main()
