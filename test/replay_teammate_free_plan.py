"""Verify uploaded frozen plan and exercise the same 5-call cap offline.
Run with BANKAI_TEAMMATE_PLAN set to the verified exported plan ZIP.
No provider dispatch: all responses are explicitly engineering fixtures.
"""
import hashlib, json, os, tempfile, zipfile
from pathlib import Path
from contextlib import closing
import semantic_product_reader as reader
import semantic_product_store as store
import semantic_product_decisions as decisions
import semantic_product_quality as quality
from semantic_resolution import canonical


def provider(wire,result):
    return dict(status='completed',provider_response_id='fixture_'+hashlib.sha256(canonical(wire).encode()).hexdigest(),reported_model='engineering_fixture',raw=json.dumps(result),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))


def main():
    with zipfile.ZipFile(os.environ['BANKAI_TEAMMATE_PLAN']) as z:
        assert z.testzip() is None
        original=z.read('original.pdf')
        source=json.loads(z.read('source_index.json'))
        plan=json.loads(z.read('read_plan.json'))
        disposed=json.loads(z.read('dispositions.json'))
        assert not json.loads(z.read('journal.json')) and not json.loads(z.read('authorizations.json'))
        assert json.loads(z.read('quality_pilot.json')) is True
    h=hashlib.sha256(original).hexdigest();assert h==source['document']
    ids=[b['id'] for b in source['blocks']]; planned=[b for q in plan for b in q['binding']['blocks']]; excluded=[d['block_id'] for d in disposed]
    assert len(ids)==len(set(ids))==61 and len(planned)==len(set(planned))==55 and len(excluded)==6
    assert not set(planned)&set(excluded) and set(planned+excluded)==set(ids)
    assert [len(q['binding']['blocks']) for q in plan]==[22,24,9]
    calls=[]
    def send(w):
        calls.append(w); data=json.loads(w['input'])
        if 'blocks' in data:
            rows=[]
            for b in data['blocks']:
                text=b['text']; claims=[]; disp='UNCERTAIN'
                if text.startswith('SAN FRANCISCO') and 'AI Teammate' in text and 'Advisor Gateway' in text:
                    # One source-anchored fixture to exercise routing, not a quality answer.
                    detail=dict(kind='CAPABILITY',modality='OBSERVED',statement='AI Teammate is embedded within Advisor Gateway.',**{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric','metric_definition','unit','value')})
                    claims=[dict(scope='UNVERIFIED',initiative='AI Teammate',feature='Advisor Gateway',reason='Engineering fixture only.',claim_quote=text,scope_quotes=['AI Teammate'],detail=detail)];disp='KEEP'
                rows.append(dict(slot=b['slot'],disposition=disp,basis=text,reason='Engineering fixture only.',claims=claims))
            return provider(w,dict(blocks=rows))
        if 'targets' in data:
            return provider(w,dict(request_id=data['request_id'],verdicts=[dict(target=t['target'],status='CONFIRM_HOLD',reason='Engineering fixture only.',anchors=list(dict.fromkeys(a for m in t['members'] for a in m['anchors']))) for t in data['targets']]))
        holds=[]
        for packet in data['packets']:
            ref=next(x for x in packet['refs'].values() if data['refs'][x]['type']=='anchor')
            holds.append(dict(member=dict(fact=packet['alias'],reason='Engineering fixture only.',support=[dict(ref=ref,quote=None)],classification_correction=None),status='DEFER'))
        return provider(w,dict(request_id=data['request_id'],initiatives=[],new_groups=[],existing_groups=[],held=holds))
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); f=root/source['source'];f.write_bytes(original);dbpath=root/'product.sqlite3'
        with closing(store.open_product(dbpath)) as db:
            assert reader.register(db,root,f,source['bank'],'engineering_fixture',source['publication']['earliest'],source['source_url'],quality_pilot=True)==h
            assert reader._source(db,h)==source, 'Independent parser result differs'
            assert reader._plan(db,h)==plan, 'Independent reading plan differs'
            before=store.product_metrics(db)
            s=reader.advance(db,root,h,'teammate-fixture',5,send=send,stop_at=4)
            assert len(calls)==4 and s['decision_status']=={'PENDING_REVIEW':1},s
            assert store.product_metrics(db)==before
        with closing(store.open_product(dbpath)) as db:
            s=reader.advance(db,root,h,'teammate-fixture',5,send=send,stop_at=5)
            assert len(calls)==5 and s['quality_status']=={'QUALITY_PENDING_REVIEW':1},s
            s=reader.advance(db,root,h,'teammate-fixture',5,send=send,stop_at=5)
            assert len(calls)==5 and store.product_metrics(db)==before
            rid=db.execute('SELECT request_id FROM product_quality_link').fetchone()[0]
            try:quality.apply_review(db,rid,reviewer='TEST')
            except ValueError as exc:assert 'Fixture quality' in str(exc)
            else:raise AssertionError('Fixture approved')
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
            result=root/'fixture.zip';reader.export(db,root,h,result)
            with zipfile.ZipFile(result) as z:assert len(json.loads(z.read('journal.json')))==5
    print('Exact source and plan replay; 3 read + 1 group + 1 quality fixtures; reopen and cap enforced; no product approval; zero provider calls.')

if __name__=='__main__':main()
