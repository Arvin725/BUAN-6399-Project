"""Offline tests of the same ledger quality stage; never provider calls."""
import copy,json,os,zipfile,tempfile
from pathlib import Path
from unittest.mock import Mock
from contextlib import closing
import pytest
import semantic_product_reader as r
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_product_quality as quality
from test_semantic_product_reader import PDF,BANK,MODEL,read_response,provider


def response(q,status=None):
    return dict(request_id=q['request_id'],verdicts=[dict(target=t['target'],status=status or ('SUPPORTED' if t['kind']=='GROUP' else 'CONFIRM_HOLD'),reason='Engineering fixture, not a model judgment.',anchors=list(dict.fromkeys(a for m in t['members'] for a in m['anchors']))) for t in q['payload']['targets']])


def test_new_pdf_pilot_journal_and_resume(tmp_path):
    calls=[]
    def send(w):
        calls.append(w);data=json.loads(w['input'])
        if 'blocks' in data:return provider(w,read_response(w,with_claim=True))
        if 'targets' in data:return provider(w,response(dict(request_id=data['request_id'],payload=data)))
        # Real source, fixture holds an unverified fact rather than inventing AI scope.
        holds=[]
        for packet in data['packets']:
            ref=next(x for x in packet['refs'].values() if data['refs'][x]['type']=='anchor')
            holds.append(dict(member=dict(fact=packet['alias'],reason='Scope uncertain in fixture.',support=[dict(ref=ref,quote=None)],classification_correction=None),status='DEFER'))
        return provider(w,dict(request_id=data['request_id'],initiatives=[],new_groups=[],existing_groups=[],held=holds))
    dbpath=tmp_path/'product.sqlite3'
    with closing(p.open_product(dbpath)) as db:
        h=r.register(db,tmp_path,PDF,BANK,MODEL,quality_pilot=True)
        cap=r.status(db,h)['planned_read_calls']+2
        before=p.product_metrics(db)
        s=r.advance(db,tmp_path,h,'unfamiliar-fixture',cap,send=send)
        assert s['decision_status']=={'PENDING_REVIEW':1},s
        assert len(calls)==cap-1
        parent=db.execute("SELECT request_id FROM semantic_proposal WHERE status='PENDING_REVIEW'").fetchone()[0]
        with pytest.raises(ValueError,match='requires reviewed quality'):d.approve(db,parent,reviewer='TEST')
        q=quality.prepare(db,parent)
        assert q['stage']=='EVENT_QUALITY' and d.fresh_request(db,q)==q
        with pytest.raises(ValueError):quality.validate_review(q,dict(request_id=q['request_id'],verdicts=[]))
    with closing(p.open_product(dbpath)) as db:
        s=r.advance(db,tmp_path,h,'unfamiliar-fixture',cap,send=send)
        assert s['quality_status']=={'QUALITY_PENDING_REVIEW':1},s
        assert len(calls)==cap
        rid=db.execute('SELECT request_id FROM product_quality_link').fetchone()[0]
        assert quality.validate_review(q,d._response(d._get(db,rid))[1])==dict(withhold={},reconsider=[])
        with pytest.raises(ValueError,match='Fixture quality'):quality.apply_review(db,rid,reviewer='TEST')
        s=r.advance(db,tmp_path,h,'unfamiliar-fixture',cap,send=send)
        assert len(calls)==cap and p.product_metrics(db)==before
        with pytest.raises(ValueError,match='original run'):r.advance(db,tmp_path,h,'different',cap,send=send)
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        target=tmp_path/'result.zip';r.export(db,tmp_path,h,target)
        with zipfile.ZipFile(target) as z:
            assert z.testzip() is None
            assert len(json.loads(z.read('journal.json')))==cap
            assert json.loads(z.read('quality_links.json'))[0]['parent_id']==parent
            assert json.loads(z.read('quality_pilot.json')) is True


def test_quality_verdict_contract_real_tenth_receipt():
    source=os.environ.get('BANKAI_IDENTITY_COVERAGE_RESULT')
    if not source:pytest.skip('Set BANKAI_IDENTITY_COVERAGE_RESULT')
    with zipfile.ZipFile(source) as z:
        j=json.loads(z.read('journal.json'))[-1]
    parent=json.loads(j['request']);raw=json.loads(json.loads(j['receipt'])['provider']['raw'])
    targets=list(quality._targets(parent['group'],raw).values());q=dict(request_id='quality_fixture',payload=dict(targets=targets))
    base=response(q)
    # The actual response includes two groups and one held candidate.
    assert len(targets)==3 and len(targets[0]['members'])==2
    for verdict in base['verdicts']:
        if verdict['target']=='group:'+raw['new_groups'][1]['group']:
            verdict.update(status='WITHHOLD',reason='General claimed speed/quality benefit, not a specific observed result.')
    pr=quality.validate_review(q,base);assert len(pr['withhold'])==1 and not pr['reconsider']
    for case in ('missing','wrong_status','missing_member','foreign_anchor','duplicate','wrong_id'):
        bad=copy.deepcopy(base)
        if case=='missing':bad['verdicts'].pop()
        elif case=='wrong_status':bad['verdicts'][0]['status']='CONFIRM_HOLD'
        elif case=='missing_member':bad['verdicts'][0]['anchors']=bad['verdicts'][0]['anchors'][:1]
        elif case=='foreign_anchor':bad['verdicts'][0]['anchors'].append('not-a-real-anchor')
        elif case=='duplicate':bad['verdicts'].append(copy.deepcopy(bad['verdicts'][0]))
        else:bad['request_id']='other'
        with pytest.raises(ValueError):quality.validate_review(q,bad)
