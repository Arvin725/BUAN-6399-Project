"""Actual reader/journal exercised with explicit engineering fixtures, no provider."""
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import hashlib,json,sqlite3,zipfile
import pytest
import semantic_app_run as app
import semantic_document_ui as ui
import semantic_product_store as p
import semantic_product_reader as reader
import semantic_product_quality as quality
from semantic_resolution import canonical


def setup(root):
    path=root/p.AREA;path.parent.mkdir(parents=True)
    f=root/'example.txt';f.write_text('The bank introduced a new AI assistant for customer inquiries.',encoding='utf-8')
    with closing(p.open_product(path)) as db:
        h=reader.register(db,root,f,'Citi','engineering_fixture',quality_pilot=True)
    return h,path


def fixture(wire):
    data=json.loads(wire['input'])
    if 'blocks' in data:
        rows=[]
        for b in data['blocks']:
            text=b['text'];claim=[];disp='EXCLUDE'
            if 'AI assistant' in text:
                detail=dict(kind='CAPABILITY',modality='OBSERVED',statement=text,**{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric','metric_definition','unit','value')})
                claim=[dict(scope='UNVERIFIED',initiative='Example assistant',feature='Customer inquiries',reason='Engineering fixture only.',claim_quote=text,scope_quotes=['AI assistant'],detail=detail)];disp='KEEP'
            rows.append(dict(slot=b['slot'],disposition=disp,basis=text,reason='Engineering fixture only.',claims=claim))
        result=dict(blocks=rows)
    elif 'targets' in data:
        result=dict(request_id=data['request_id'],verdicts=[dict(target=t['target'],status='CONFIRM_HOLD',reason='Engineering fixture only.',anchors=list(dict.fromkeys(a for m in t['members'] for a in m['anchors']))) for t in data['targets']])
    else:
        held=[]
        for packet in data['packets']:
            ref=next(x for x in packet['refs'].values() if data['refs'][x]['type']=='anchor')
            held.append(dict(member=dict(fact=packet['alias'],reason='Engineering fixture only.',support=[dict(ref=ref,quote=None)],classification_correction=None),status='DEFER'))
        result=dict(request_id=data['request_id'],initiatives=[],new_groups=[],existing_groups=[],held=held)
    return dict(status='completed',provider_response_id='fixture_'+hashlib.sha256(canonical(wire).encode()).hexdigest(),reported_model='engineering_fixture',raw=json.dumps(result),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))


def test_one_step_durable_and_stale_click(tmp_path):
    h,path=setup(tmp_path);calls=[]
    def send(w):calls.append(w);return fixture(w)
    # Existing workspace guard has a separate actual baseline test; isolated
    # fixture deliberately has no historical workspace. Do not mock advance.
    with patch.object(reader,'prepare_workspace'):
        s=app.inspect(tmp_path,h);assert s['stage']=='NEW_DOCUMENT_READ' and not s['authorized']
        with pytest.raises(ValueError,match='Explicit'):app.execute(tmp_path,h,s['ticket'],send=send)
        assert not calls
        for stage in ('NEW_DOCUMENT_READ','EVENT_GROUP','EVENT_QUALITY'):
            old=app.inspect(tmp_path,h);assert old['stage']==stage,old
            out=app.execute(tmp_path,h,old['ticket'],confirmed=True,send=send)
            assert out['new_attempts']==1,out
            with pytest.raises(ValueError,match='Stale'):app.execute(tmp_path,h,old['ticket'],confirmed=True,send=send)
        s=app.inspect(tmp_path,h);assert s['used']==3 and s['cap']==3 and s['reason']=='QUALITY_REVIEW'
        with pytest.raises(ValueError,match='No eligible'):app.execute(tmp_path,h,s['ticket'],confirmed=True,send=send)
        assert len(calls)==3
    with closing(p.open_product(path)) as db:
        assert p.product_metrics(db)['details']==0
        qid=db.execute('SELECT request_id FROM product_quality_link').fetchone()[0]
        with pytest.raises(ValueError,match='Fixture quality'):quality.apply_review(db,qid,reviewer='TEST')
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
    target=tmp_path/'result.zip';app.export_result(tmp_path,h,target)
    with zipfile.ZipFile(target) as z:assert len(json.loads(z.read('journal.json')))==3


def test_unknown_dispatch_and_external_run_block(tmp_path):
    h,path=setup(tmp_path)
    with patch.object(reader,'prepare_workspace'):
        s=app.inspect(tmp_path,h)
        def fail(w):raise TimeoutError()
        a=app.execute(tmp_path,h,s['ticket'],confirmed=True,max_attempts=2,send=fail)
        assert a['new_attempts']==1 and a['next']['reason']=='UNRESOLVED_DISPATCH'
        with pytest.raises(ValueError,match='No eligible'):app.execute(tmp_path,h,a['next']['ticket'],confirmed=True,send=lambda w:pytest.fail('No resend'))
    with closing(p.open_product(path)) as db:
        assert db.execute('SELECT COUNT(*) FROM semantic_proposal').fetchone()[0]==1


def test_external_authorization_never_taken_over(tmp_path):
    h,path=setup(tmp_path)
    with closing(p.open_product(path)) as db:
        reader.advance(db,tmp_path,h,'external',1,send=fixture)
    assert app.inspect(tmp_path,h)['reason']=='BACKEND_MANAGED'


def test_mixed_state_wording():
    row={'reading':{'reading_has_issues':False,'reading_complete':True},'pending':True,'accepted_details':5}
    assert '已有成果' in ui._state(row,lambda zh,en:zh)


def test_bounded_read_batch_stops_on_stage_or_issue(tmp_path):
    import os
    if 'BANKAI_TEAMMATE_PLAN' not in os.environ:pytest.skip('Actual frozen plan fixture required')
    with zipfile.ZipFile(os.environ['BANKAI_TEAMMATE_PLAN']) as z:
        raw=z.read('original.pdf')
    path=tmp_path/p.AREA;path.parent.mkdir(parents=True);f=tmp_path/'original.pdf';f.write_bytes(raw)
    with closing(p.open_product(path)) as db:
        h=reader.register(db,tmp_path,f,'Wells_Fargo','engineering_fixture',quality_pilot=True)
    calls=[]
    def send(w):
        calls.append(w);data=json.loads(w['input']);assert 'blocks' in data
        result=dict(blocks=[dict(slot=b['slot'],disposition='EXCLUDE',basis=b['text'],reason='Engineering fixture only.',claims=[]) for b in data['blocks']])
        return dict(status='completed',provider_response_id='fixture_'+hashlib.sha256(canonical(w).encode()).hexdigest(),reported_model='engineering_fixture',raw=json.dumps(result),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))
    with patch.object(reader,'prepare_workspace'):
        old=app.inspect(tmp_path,h);assert old['cap']==5
        a=app.execute(tmp_path,h,old['ticket'],confirmed=True,max_attempts=5,send=send)
        assert a['new_attempts']==3 and a['next']['reason']=='NO_CANDIDATES' and len(calls)==3
