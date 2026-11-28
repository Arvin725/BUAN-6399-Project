"""Offline engineering regression. Fixture answers are NOT model evidence."""
import copy, json, os, tempfile, unittest, zipfile
from pathlib import Path
from contextlib import closing
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
import semantic_product_quality as quality
from semantic_group_plan import V2,V3,V4,compile_plan,journal_request,journal_wire
from semantic_resolution import digest,canonical

TEXT='The bank’s AI assistant recorded 1200 requests and served 400 employees.'
FRAGMENTS={'1200':'1200 requests','400':'400 employees'}

def response(wire,data):
    return dict(status='completed',provider_response_id='fixture_'+digest(wire),reported_model='fixture',raw=json.dumps(data),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))

def read_fixture(wire):
    data=json.loads(wire['input']); rows=[]
    for b in data['blocks']:
        text=b['text']; claims=[]
        for val,fragment in FRAGMENTS.items():
            if fragment not in text:continue
            metric=fragment.split(' ',1)[1]
            detail=dict(kind='ADOPTION',modality='OBSERVED',statement=fragment,**{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric_definition')},metric=metric,unit=metric,value=val)
            claims.append(dict(scope='AI',initiative='Fixture assistant',feature=None,reason='Engineering fixture',claim_quote=text,scope_quotes=['AI assistant'],detail=detail))
        rows.append(dict(slot=b['slot'],disposition='KEEP' if claims else 'EXCLUDE',basis=text,reason='Fixture',claims=claims))
    return response(wire,dict(blocks=rows))

def group_fixture(q,existing=None):
    g=q['group'];raw=dict(request_id=q['request_id'],initiatives=[],new_groups=[],existing_groups=[],held=[])
    if existing is None:
        pk=g['packets'][0];raw['initiatives']=[dict(identity='local:I1',owner_fact=pk['alias'],name='Fixture assistant',scope='AI',reason='Fixture only',support=[dict(ref=pk['refs']['A1'],quote=None)],closest_registry_id=None,distinction_reason='Registry empty')]
    for ix,pk in enumerate(g['packets']):
        a=pk['refs']['A1'];pl=pk['fact']['payload'];val=pl['value'];m=dict(fact=pk['alias'],reason='Fixture only',support=[dict(ref=a,quote=None)],classification_correction=None,claim=[dict(ref=a,quote=FRAGMENTS[val])]);detail={k:v for k,v in pl.items() if k in {'kind','modality','statement','metric','unit','value'}}
        if existing is None:raw['new_groups'].append(dict(group=f'G{ix}',members=[m],initiative_id='local:I1',feature=None,detail=detail))
        else:raw['existing_groups'].append(dict(group=f'G{ix}',members=[m],existing_detail_id=existing[val]))
    return raw

class ContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.db=p.open_product(':memory:');self.addCleanup(self.db.close)
        self.h,self.run=self.read('one.txt',TEXT,'run1')
        self.q=journal_request(p.prepare_batch(self.db,d.plan_document(self.db,self.h)[0]),V3)
        self.raw=group_fixture(self.q)
    def read(self,name,text,run):
        source=self.root/name;source.write_text(text,encoding='utf-8')
        h=r.register(self.db,self.root,source,'Citi','fixture',quality_pilot=True)
        n=len(r._plan(self.db,h));r.advance(self.db,self.root,h,run,n+2,send=read_fixture,stop_at=n)
        self.assertTrue(r.status(self.db,h)['reading_complete'])
        return h,run
    def test_native_group_and_quality_review_boundary(self):
        q,raw=self.q,self.raw
        result=d.submit(self.db,self.run,q,send=lambda w:response(w,raw));self.assertEqual(result['status'],'PENDING_REVIEW',result['error'])
        self.assertEqual(p.product_metrics(self.db)['details'],0)
        qq=quality.prepare(self.db,q['request_id']);self.assertEqual(qq['version'],quality.MODEL_SPAN_VERSION)
        self.assertIn('claim',qq['payload']['proposal']['new_groups'][0]['members'][0])
        def quality_fixture(w):
            payload=json.loads(w['input']);return response(w,dict(request_id=payload['request_id'],verdicts=[dict(target=t['target'],status='SUPPORTED',reason='Fixture only',anchors=sorted({a for m in t['members'] for a in m['anchors']})) for t in payload['targets']]))
        qr=d.submit(self.db,self.run,qq,send=quality_fixture);self.assertEqual(qr['status'],'QUALITY_PENDING_REVIEW',qr['error'])
        with self.assertRaisesRegex(ValueError,'Fixture quality'):quality.apply_review(self.db,qq['request_id'],reviewer='FIXTURE')
        self.assertEqual(p.product_metrics(self.db)['details'],0)
        self.assertEqual(d.submit(self.db,self.run,q,send=lambda w:self.fail('Redispatch'))['receipt'],result['receipt'])
    def test_native_default_and_reader_dispatch(self):
        from semantic_app_run import snapshot
        # Only the native default changes; explicit v3 tests retain the old contract.
        self.q=journal_request(self.q['batch'],V4);self.raw=group_fixture(self.q)
        self.assertEqual(d.next_quality_group(self.db,self.h),self.q)
        result=r.advance(self.db,self.root,self.h,self.run,r.status(self.db,self.h)['planned_read_calls']+2,send=lambda w:response(w,self.raw),stop_at=r.status(self.db,self.h)['planned_read_calls']+1,expected_request_id=self.q['request_id'])
        self.assertEqual(result['decision_status'],{'PENDING_REVIEW':1})
        self.assertEqual(d._get(self.db,self.q['request_id'])['status'],'PENDING_REVIEW')
        self.assertEqual(p.product_metrics(self.db)['details'],0)

    def test_native_writer_and_same_event_claims(self):
        d._apply(self.db,self.q,self.raw,'ENGINEERING_FIXTURE','ENGINEERING_FIXTURE_REVIEW')
        self.assertEqual(p.product_metrics(self.db)['details'],2)
        self.assertEqual({x[0] for x in self.db.execute('SELECT a.quote FROM detail_evidence e JOIN anchor a ON a.id=e.anchor_id')},set(FRAGMENTS.values()))
        prior={x['value']:x['id'] for x in self.db.execute('SELECT * FROM detail')}
        h,_=self.read('two.txt',TEXT+' Another disclosure.', 'run2');q=journal_request(p.prepare_batch(self.db,d.plan_document(self.db,h)[0]),V3);raw=group_fixture(q,prior)
        d._apply(self.db,q,raw,'ENGINEERING_FIXTURE','ENGINEERING_FIXTURE_REVIEW')
        self.assertEqual(p.product_metrics(self.db)['details'],2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM detail_evidence').fetchone()[0],4)
        self.assertFalse(self.db.execute('PRAGMA foreign_key_check').fetchall())
    def test_overlap_still_rejected_and_rolled_back(self):
        raw=copy.deepcopy(self.raw);q=self.q
        for g in raw['new_groups']:
            m=g['members'][0];m['claim'][0]['quote']=q['group']['refs'][m['claim'][0]['ref']]['text']
        result=d.submit(self.db,self.run,q,send=lambda w:response(w,raw));self.assertEqual(result['status'],'VALIDATION_FAILED');self.assertIn('overlaps',result['error'])
        self.assertEqual(p.product_metrics(self.db)['details'],0)
    def test_no_unbound_claims(self):
        for bad in ('foreign','invented','duplicate'):
            with self.subTest(bad=bad):
                raw=copy.deepcopy(self.raw);c=raw['new_groups'][0]['members'][0]['claim']
                if bad=='foreign':c[0]['ref']='unknown'
                elif bad=='invented':c[0]['quote']='not present'
                else:c.append(copy.deepcopy(c[0]))
                with self.assertRaises(ValueError):compile_plan(self.q['batch'],self.q['group'],raw)
    def test_withhold_keeps_other_counted_claims(self):
        # Hold the last group, not the declaration owner (dependent identities cannot be fabricated).
        c=compile_plan(self.q['batch'],self.q['group'],self.raw);last=self.raw['new_groups'][-1];fid=self.q['group']['packets'][-1]['fact']['id']
        rev=d._reviewed_group_projection(self.q,self.raw,c,{last['group']:'Fixture hold'})
        self.assertEqual(len(rev['reviewed_claims']),1);self.assertNotIn(fid,rev['reviewed_claims'])
        p.apply_reviewed_batch(self.db,self.q['batch'],rev,reviewer='FIXTURE',origin='ENGINEERING_FIXTURE_REVIEW',model_claims=True)
        self.assertEqual(p.product_metrics(self.db)['details'],1)
    def test_invalid_new_identity_comparison(self):
        raw=copy.deepcopy(self.raw);raw['initiatives'][0]['closest_registry_id']='not-a-registry-id'
        with self.assertRaisesRegex(ValueError,'closest registry comparison'):compile_plan(self.q['batch'],self.q['group'],raw)
    def test_legacy_wire_and_real_bofa_candidate_projection(self):
        path=os.environ.get('BANKAI_BOFA_GROUP_RESULT')
        self.assertTrue(path,'Set exact BofA result ZIP path')
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip());rows=json.loads(z.read('journal.json'))
        for j in rows:
            q,raw,origin=d._response(j);self.assertEqual(origin,'PROVIDER')
        q,raw,_=d._response(rows[-1]);self.assertEqual(q['group']['version'],V2)
        self.assertEqual(journal_request(q['batch'],V2),q);self.assertEqual(journal_wire(q,'gpt-6-luna'),json.loads(rows[-1]['wire']))
        # Deliberately use the actual frozen packet but developer reference choices.
        # This does NOT claim the provider made these revised choices.
        v=journal_request(q['batch'],V3);a=copy.deepcopy(raw);a['request_id']=v['request_id'];a['initiatives']=[]
        names=[x for x in v['group']['registry']['initiatives'] if x['name']=='Erica (consumer assistant)'];self.assertEqual(len(names),1)
        for g in a['new_groups']:
            g['initiative_id']=names[0]['id'];m=g['members'][0];ref=m['support'][0]['ref'];text=v['group']['refs'][ref]['text'];frag={'F1':text,'F2':'Launched in 2018','F3':'now averaging more than 58\nmillion interactions per month','F4':'assisting nearly 50 million users since launch'}[m['fact']];m['claim']=[dict(ref=ref,quote=frag)]
        out=compile_plan(v['batch'],v['group'],a);self.assertEqual(len(out['decisions']),4);self.assertEqual(len(out['reviewed_claims']),3);self.assertTrue(all(x['initiative']['existing_id']==names[0]['id'] for x in out['decisions']))
        # The previous answer does not silently compile under the new schema.
        with self.assertRaises(ValueError):compile_plan(v['batch'],v['group'],dict(raw,request_id=v['request_id']))

if __name__=='__main__':unittest.main()
