"""Six actual receipts and a source-based engineering fixture, no network.
PYTHONPATH=code python test/replay_group_plan.py <result ZIP> --root <project>
"""
import argparse, copy, json, tempfile, zipfile
from pathlib import Path
from contextlib import closing
import semantic_product_store as p
import semantic_product_reader as r
import semantic_product_decisions as d
from semantic_product_migration import migrate_reviewed
from semantic_group_plan import group_request, compile_plan
from semantic_resolution import canonical


def verify(result,root):
    with tempfile.TemporaryDirectory() as tmp,zipfile.ZipFile(result) as z:
        assert z.testzip() is None
        work=Path(tmp);source=json.loads(z.read('source_index.json'));journal=json.loads(z.read('journal.json'));auth=json.loads(z.read('authorizations.json'))[0]
        original=work/Path(source['source']).name;original.write_bytes(z.read('original.pdf'))
        assert len(journal)==6
        with closing(p.open_product(work/'product.sqlite3')) as db:
            p.import_history(db,root);p.sync_workspace(db,root);migrate_reviewed(db,root)
            h=r.register(db,work,original,source['bank'],auth['model'],url=source['source_url'])
            assert r._plan(db,h)==json.loads(z.read('read_plan.json'))
            with p.store.transaction(db):
                p.store._put(db,'semantic_run',auth);p.store._put(db,'product_document_run',dict(run_id=auth['id'],document_id=h))
            for j in journal[:3]:
                with p.store.transaction(db):p.store._put(db,'semantic_proposal',dict(j,status='RECEIVED',error=None))
                assert d.check_proposal(db,j['request_id'])['status']==j['status']
            for j in journal[3:]:
                q=json.loads(j['request']);assert d.fresh_request(db,q)==q
                assert d.wire_for(q,auth['model'])==json.loads(j['wire'])
                with p.store.transaction(db):
                    p.store._put(db,'semantic_proposal',j)
                    for fid in q['fact_ids']:p.store._put(db,'semantic_proposal_fact',dict(request_id=j['request_id'],fact_id=fid))
            assert d.check_proposal(db,journal[-1]['request_id'])['error']=='Split claim overlaps an existing detail'
            assert r.status(db,h)==json.loads(z.read('status.json'))
            before=p.product_metrics(db); snapshot=list(db.execute('SELECT request_id,wire,receipt,status FROM semantic_proposal ORDER BY request_id'))
            batch=json.loads(journal[-1]['request']); req=group_request(batch)
            # These are independently source-reviewed engineering inputs only;
            # never passed to a model, never counted as autonomous analysis.
            def member(i,reason):
                packet=req['packets'][i-1];return dict(fact=f'F{i}',reason=reason,support=[dict(ref=packet['refs']['A1'])],classification_correction=None)
            a=member(1,'Source reports the launch.');b=member(2,'Repeated heading, same launch.');c=member(3,'Qualitative benefit without measured effect; needs review.');e=member(4,'Coherent design quality functionality.')
            plan=dict(request_id=req['request_id'],new_groups=[
                dict(group='G1',members=[a,b],initiative=dict(name='Design Assistant',scope='AI',reason='Named AI solution in the original heading.',support=a['support']),feature=None,detail=dict(kind='DEPLOYMENT',modality='OBSERVED',statement='U.S. Bank launched Design Assistant.')),
                dict(group='G2',members=[e],initiative=dict(existing_id='local:G1'),feature=None,detail=dict(kind='CAPABILITY',modality='OBSERVED',statement='Design Assistant detects design-standard issues, suggests compliant replacements and supports one-click fixes.'))],existing_groups=[],held=[dict(member=c,status='DEFER')])
            compiled=compile_plan(batch,req,plan)
            assert [x['action'] for x in compiled['decisions']]==['NEW_DETAIL','SAME_EVENT','DEFER','NEW_DETAIL']
            with closing(p.open_product(':memory:')) as scratch:
                db.backup(scratch)
                result=p.apply_reviewed_batch(scratch,batch,compiled,reviewer='ENGINEERING_FIXTURE_ONLY',origin='ENGINEERING_FIXTURE_REVIEW')
                after=p.product_metrics(scratch); print('Fixture only',before,after)
                assert after['initiatives']==before['initiatives']+1 and after['details']==before['details']+2
                assert result[0]['detail_id']==result[1]['detail_id']
                assert scratch.execute('PRAGMA foreign_key_check').fetchall()==[]
            # Guard conditions: partition, evidence, local identity, not semantic truth.
            for case in ('duplicate','missing','foreign_evidence','forward','invented_quote','wrong_binding'):
                bad=copy.deepcopy(plan)
                if case=='duplicate':bad['new_groups'][1]['members'].append(copy.deepcopy(a))
                if case=='missing':bad['held']=[]
                if case=='foreign_evidence':bad['new_groups'][0]['members'][1]['support']=a['support']
                if case=='forward':bad['new_groups'][0]['initiative']={'existing_id':'local:G2'}
                if case=='invented_quote':bad['new_groups'][0]['members'][0]['support'][0]['quote']='Invented'
                if case=='wrong_binding':bad['request_id']='wrong'
                try:compile_plan(batch,req,bad)
                except ValueError:pass
                else:raise AssertionError(case)
            held=copy.deepcopy(plan);held['held'][0]['status']='NEEDS_ATOMIZATION'
            assert compile_plan(batch,req,held)['decisions'][2]['reason'].startswith('NEEDS_ATOMIZATION:')
            assert p.product_metrics(db)==before and snapshot==list(db.execute('SELECT request_id,wire,receipt,status FROM semantic_proposal ORDER BY request_id'))
            assert db.execute('SELECT COUNT(*) FROM semantic_proposal').fetchone()[0]==6
            # Compare like-for-like engineering fixture output (not actual API tokens).
            print('Fixture JSON characters: writer',len(canonical(compiled)),'group',len(canonical(plan)))
            # Explicit revision, same run cap; no prior receipt or wire changes.
            from semantic_group_plan import journal_request
            import semantic_product_supplement as supplement
            from test_semantic_product_reader import provider
            old=journal[-1]['request_id'];d.release_group_revision(db,old,h);d.release_group_revision(db,old,h)
            assert d._get(db,old)['receipt']==journal[-1]['receipt']
            # Actual source window; selected solely by source, no answer in request.
            blocks=[b for b in source['blocks'] if b['id'] not in source['print_metadata']]
            idx=next(i for i,b in enumerate(blocks) if b['text'].endswith('a third of the'))
            selected=[x['id'] for x in blocks[idx:idx+2]]
            sq=supplement.prepare(db,h,selected);assert supplement.prepare(db,h,selected)==sq
            original_plan=r._plan(db,h);original_dispositions=list(db.execute('SELECT * FROM product_read_disposition'))
            def send_read(wire):
                assert wire==supplement.wire_for(sq,auth['model'])
                text=json.loads(wire['input'])['blocks'][0]['text']
                quote=text[text.index('estimates show'):text.index('risk.')+5]
                detail=dict(kind='OPERATIONAL_VALUE',modality='PROSPECTIVE',statement='Estimated qualification time for compliant specs is one third of usual time; risk is lower.',**{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric','metric_definition','unit','value')})
                return provider(wire,dict(blocks=[dict(slot=1,disposition='KEEP',basis=quote,reason='Source-based engineering fixture.',claims=[dict(scope='AI',initiative='Design Assistant',feature=None,reason='Explicit estimate; not measured.',claim_quote=quote,scope_quotes=['Design Assistant'],detail=detail)])]))
            astate=r.advance(db,work,h,auth['id'],auth['cap'],send=send_read,stop_at=7);print('Supplement',astate['status'],astate['attempts_used']);assert astate['status']=='SUPPLEMENT_SAVED_NOT_APPROVED' and astate['attempts_used']==7
            result=json.loads(db.execute('SELECT payload FROM product_supplement_result WHERE request_id=?',(sq['request_id'],)).fetchone()[0]);child=result['children'][0]
            anchors=[dict(x) for x in db.execute('SELECT a.* FROM anchor a JOIN fact_anchor f ON f.anchor_id=a.id WHERE f.fact_id=?',(child,))]
            assert {x['block_id'] for x in anchors}==set(selected)
            assert r._plan(db,h)==original_plan and list(db.execute('SELECT * FROM product_read_disposition'))==original_dispositions
            # A second invocation cannot exceed the explicit diagnostic stop limit.
            paused=r.advance(db,work,h,auth['id'],auth['cap'],send=lambda w: (_ for _ in ()).throw(AssertionError('unexpected dispatch')),stop_at=7);assert paused['status']=='PAUSED_PILOT_LIMIT' and paused['attempts_used']==7
            # Group dispatch uses same ledger, preserving raw and compiled separately.
            q=journal_request(p.prepare_batch(db,d.plan_document(db,h)[0]));assert q['fact_ids']==batch['fact_ids']
            def send_group(wire):
                assert wire==d.wire_for(q,auth['model']);assert json.loads(wire['input'])['request_id']==q['request_id']
                return provider(wire,dict(plan,request_id=q['request_id']))
            state=r.advance(db,work,h,auth['id'],auth['cap'],send=send_group,stop_at=8);print('Group',state['status'],state['attempts_used']);assert state['attempts_used']==8
            row=d._get(db,q['request_id']);assert row['status']=='PENDING_REVIEW',row['error']
            raw=json.loads(row['receipt'])['provider']['raw'];derived=db.execute('SELECT * FROM product_group_derivative WHERE request_id=?',(q['request_id'],)).fetchone();assert json.loads(derived['compiled'])['request_id']==batch['request_id'] and json.loads(raw)['request_id']==q['request_id']
            assert p.product_metrics(db)==before
            state=r.advance(db,work,h,auth['id'],auth['cap'],send=lambda w: (_ for _ in ()).throw(AssertionError('unexpected dispatch')));assert state['attempts_used']==8
            target=work/'export.zip';r.export(db,work,h,target)
            with zipfile.ZipFile(target) as out:
                assert len(json.loads(out.read('journal.json')))==8 and len(json.loads(out.read('group_derivatives.json')))==1 and len(json.loads(out.read('supplements.json')))==1
            # explicit review of fixture on isolated DB only
            outcome=d.approve(db,q['request_id'],reviewer='ENGINEERING_FIXTURE_ONLY');assert p.product_metrics(db)['details']==before['details']+2
            assert db.execute('PRAGMA foreign_key_check').fetchall()==[]
            # Refuse an incomplete cross-page claim when grouping the supplemental candidate.
            cross=journal_request(p.prepare_batch(db,[child]));packet=cross['group']['packets'][0]
            aa=[v for k,v in packet['refs'].items() if k.startswith('A')];assert len(aa)==2
            cross_plan=dict(request_id=cross['request_id'],new_groups=[],existing_groups=[],held=[dict(status='DEFER',member=dict(fact='F1',reason='Fixture',support=[dict(ref=aa[0])]))])
            try:compile_plan(cross['batch'],cross['group'],cross_plan)
            except ValueError as ex:assert 'All original cross-block' in str(ex)
            else:raise AssertionError('Incomplete cross-page evidence allowed')
            cross_plan['held'][0]['member']['support'].append(dict(ref=aa[1]));compile_plan(cross['batch'],cross['group'],cross_plan)
            cross_plan['held']=[];cross_plan['new_groups']=[dict(group='estimate',members=[dict(fact='F1',reason='Engineering fixture: both original spans support a qualified estimate.',support=[dict(ref=x) for x in aa])],initiative=dict(existing_id=next(x['id'] for x in cross['group']['registry']['initiatives'] if x['name']=='Design Assistant')),feature=None,detail=dict(kind='OPERATIONAL_VALUE',modality='PROSPECTIVE',statement='Estimated qualification time for compliant specifications is one third; lower risk is reported as an estimate.'))]
            with closing(p.open_product(':memory:')) as scratch:
                db.backup(scratch)
                p.apply_reviewed_batch(scratch,cross['batch'],compile_plan(cross['batch'],cross['group'],cross_plan),reviewer='ENGINEERING_FIXTURE_ONLY',origin='ENGINEERING_FIXTURE_REVIEW')
                assert p.product_metrics(scratch)['details']==before['details']+3
                assert {x[0] for x in scratch.execute('SELECT a.block_id FROM detail_evidence e JOIN anchor a ON a.id=e.anchor_id WHERE e.fact_id=?',(child,))}==set(selected)
            # True compound original candidate: human decision authority and engineering rework claim.
            cards=json.loads(z.read('cards.json'));parent=next(c for c in cards if c['statement'].startswith('Design Assistant keeps designers in control'))
            parent_id=parent['id'];pq=journal_request(p.prepare_batch(db,[parent_id]));packet=pq['group']['packets'][0]
            hp=dict(request_id=pq['request_id'],new_groups=[],existing_groups=[],held=[dict(status='NEEDS_ATOMIZATION',member=dict(fact='F1',reason='Distinct human controls and engineering rework benefit require separate source interpretation.',support=[dict(ref=packet['refs']['A1'])]))])
            rr=d.submit(db,auth['id'],pq,send=lambda w:provider(w,hp));assert rr['status']=='PENDING_REVIEW',rr['error'];d.approve(db,pq['request_id'],reviewer='ENGINEERING_FIXTURE_ONLY')
            assert not db.execute('SELECT 1 FROM product_supplement_packet WHERE parent_fact=?',(parent_id,)).fetchone()
            def send_atom(w):
                text=json.loads(w['input'])['blocks'][0]['text'];boundary=text.index('This AI-powered quality control')
                spans=[text[:boundary].strip(),text[boundary:].strip()]
                def claim(t,kind,mod,statement):
                    return dict(scope='UNVERIFIED',initiative='Design Assistant',feature=None,reason='Engineering fixture only.',claim_quote=t,scope_quotes=['Design Assistant'],detail=dict(kind=kind,modality=mod,statement=statement,**{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric','metric_definition','unit','value')}))
                return provider(w,dict(blocks=[dict(slot=1,disposition='KEEP',basis=text,reason='Engineering fixture only.',claims=[claim(spans[0],'CAPABILITY','OBSERVED','Designers retain decision authority and supply feedback.'),claim(spans[1],'OPERATIONAL_VALUE','PROSPECTIVE','Source describes expected reductions in engineering rework, defects and risk.')])]))
            rr=r.advance(db,work,h,auth['id'],auth['cap'],send=send_atom);assert rr['attempts_used']==10 and rr['status']=='SUPPLEMENT_SAVED_NOT_APPROVED',rr
            atom=db.execute('SELECT request_id FROM product_supplement_packet WHERE parent_fact=?',(parent_id,)).fetchone()[0]
            children=json.loads(db.execute('SELECT payload FROM product_supplement_result WHERE request_id=?',(atom,)).fetchone()[0])['children'];assert len(children)==2
            assert db.execute('SELECT status FROM integration_decision WHERE fact_id=?',(parent_id,)).fetchone()[0]=='PENDING'
            assert all(x in p.pending_facts(db) for x in children)
            assert p.product_metrics(db)['details']==before['details']+2
            print('PASS: compound parent preserved, two source-bound pending children, complete cross-page anchor enforcement.')
            print('PASS: same capped journal, cross-page evidence on both original blocks, immutable original plan, independent group derivative, no auto-approval, no duplicate dispatch, export and explicit fixture review.')
            print('PASS: six exact receipts, real rejection, source-bound grouping fixture, six rejection guards, original provider receipts unchanged; no real dispatch.')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('result',type=Path);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a=ap.parse_args();verify(a.result,a.root)
