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


def test_one_step_durable_and_stale_click(tmp_path, monkeypatch):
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
    target=tmp_path/'result.zip'
    monkeypatch.delenv('BANKAI_LOCAL_SOURCE_REVIEWER',raising=False)
    with pytest.raises(ValueError,match='operator'):
        app.export_result(tmp_path,h,target)
    assert not target.exists()
    monkeypatch.setenv('BANKAI_LOCAL_SOURCE_REVIEWER','Isolated App acceptance')
    app.export_result(tmp_path,h,target)
    with zipfile.ZipFile(target) as z:assert len(json.loads(z.read('journal.json')))==3


def test_fee_approval_is_usable_only_in_local_operator_mode(tmp_path, monkeypatch):
    h,_=setup(tmp_path)
    s=app.inspect(tmp_path,h)
    monkeypatch.setenv('BANKAI_OWNER_APPROVED_APP_REQUEST',s['request_id'])
    monkeypatch.delenv('BANKAI_LOCAL_SOURCE_REVIEWER',raising=False)
    assert not app.owner_dispatch_allowed(s)
    with pytest.raises(ValueError,match='Project Owner'):
        app.execute(tmp_path,h,s['ticket'],confirmed=True)
    monkeypatch.setenv('BANKAI_LOCAL_SOURCE_REVIEWER','Isolated App acceptance')
    assert app.owner_dispatch_allowed(s)
    assert not app.owner_dispatch_allowed(dict(s,request_id='some-other-request'))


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


@pytest.mark.parametrize('stage', ['NEW_DOCUMENT_READ', 'EVENT_GROUP', 'EVENT_QUALITY'])
def test_app_recovers_saved_receipt_without_another_request(tmp_path, stage):
    import semantic_product_decisions as decisions

    h, path = setup(tmp_path)
    calls = []

    def send(wire):
        calls.append(wire)
        return fixture(wire)

    with patch.object(reader, 'prepare_workspace'):
        before = app.inspect(tmp_path, h)
        while before['stage'] != stage:
            app.execute(tmp_path, h, before['ticket'], confirmed=True, send=send)
            before = app.inspect(tmp_path, h)
        with patch.object(decisions, 'check_proposal', side_effect=RuntimeError('Stopped after receipt commit')):
            with pytest.raises(RuntimeError, match='Stopped after receipt commit'):
                app.execute(tmp_path, h, before['ticket'], confirmed=True, send=send)

        with closing(p.open_product(path)) as db:
            saved = db.execute("SELECT request_id, receipt FROM semantic_proposal WHERE status='RECEIVED'").fetchone()
        interrupted = app.inspect(tmp_path, h)
        assert interrupted['stage'] is None
        assert interrupted['reason'] == 'RECEIPT_RECOVERY'
        attempt_count = len(calls)
        with pytest.raises(ValueError, match='No eligible'):
            app.execute(tmp_path, h, interrupted['ticket'], confirmed=True, send=send)
        with patch('semantic_intake_pilot.dispatch', side_effect=AssertionError('Recovery must stay offline')):
            after = app.recover_receipt(tmp_path, h, interrupted['ticket'])
        assert after['used'] == attempt_count == len(calls)
        with pytest.raises(ValueError, match='Stale'):
            app.recover_receipt(tmp_path, h, interrupted['ticket'])

    with closing(p.open_product(path)) as db:
        status, receipt = db.execute(
            'SELECT status, receipt FROM semantic_proposal WHERE request_id=?', (saved[0],)
        ).fetchone()
        expected = dict(NEW_DOCUMENT_READ='READ_APPLIED', EVENT_GROUP='PENDING_REVIEW',
                        EVENT_QUALITY='QUALITY_PENDING_REVIEW')[stage]
        assert (status, receipt) == (expected, saved[1])
        assert p.product_metrics(db)['details'] == 0


def test_mixed_state_wording():
    row={'reading':{'reading_has_issues':False,'reading_complete':True},'pending':True,'accepted_details':5}
    assert '已有成果' in ui._state(row,lambda zh,en:zh)


@pytest.mark.parametrize(('failure','issue'), [
    ('schema','SCHEMA'), ('anchor','REFERENCES'), ('unverified_id','REFERENCES'),
    ('stopped','PROVIDER_STOPPED'),
])
def test_quality_failure_keeps_receipt_and_blocks_continuation(tmp_path, failure, issue):
    h,path=setup(tmp_path)
    with patch.object(reader,'prepare_workspace'):
        for stage in ('NEW_DOCUMENT_READ','EVENT_GROUP'):
            state=app.inspect(tmp_path,h)
            assert state['stage']==stage
            app.execute(tmp_path,h,state['ticket'],confirmed=True,send=fixture)
        state=app.inspect(tmp_path,h)
        assert state['stage']=='EVENT_QUALITY'

        def send(wire):
            provider=fixture(wire)
            result=json.loads(provider['raw'])
            if failure=='schema':
                result['verdicts']='not an array'
            elif failure=='anchor':
                result['verdicts'][0]['anchors']=['unknown-source-anchor']
            elif failure=='unverified_id':
                result['request_id']='not-this-request-or-its-parent'
            else:
                provider['status']='incomplete'
            return dict(provider,raw=json.dumps(result))

        failed=app.execute(tmp_path,h,state['ticket'],confirmed=True,send=send)['next']
    assert failed['reason']=='QUALITY_ERROR' and failed['issue']==issue and failed['used']==3
    with pytest.raises(ValueError,match='No eligible'):
        app.recover_receipt(tmp_path,h,failed['ticket'])
    with pytest.raises(ValueError,match='No eligible'):
        app.authorize_next_group(tmp_path,h,failed['ticket'],confirmed=True)
    with closing(p.open_product(path)) as db:
        row=db.execute('SELECT receipt FROM semantic_proposal WHERE request_id=?',(state['request_id'],)).fetchone()
        assert json.loads(row['receipt'])['provider']['raw']
        assert p.product_metrics(db)['details']==0


def test_oversize_quality_keeps_group_receipt_and_blocks_dispatch(tmp_path):
    h,path=setup(tmp_path)
    with patch.object(reader,'prepare_workspace'):
        state=app.inspect(tmp_path,h)
        grouping=app.execute(tmp_path,h,state['ticket'],confirmed=True,send=fixture)['next']
        assert grouping['stage']=='EVENT_GROUP'
        with patch.object(quality,'prepare',side_effect=app.RequestCapacityError('Fixture quality capacity')):
            blocked=app.execute(tmp_path,h,grouping['ticket'],confirmed=True,send=fixture)['next']
            assert blocked['stage'] is None and blocked['reason']=='CONTEXT_LIMIT_REVIEW'
            assert blocked['issue']=='QUALITY_CAPACITY' and blocked['used']==2
            with pytest.raises(ValueError,match='No eligible'):
                app.execute(tmp_path,h,blocked['ticket'],confirmed=True,send=lambda _:pytest.fail('Paid dispatch'))
    with closing(p.open_product(path)) as db:
        status, receipt=db.execute('SELECT status,receipt FROM semantic_proposal WHERE request_id=?',
                                  (grouping['request_id'],)).fetchone()
        assert status=='PENDING_REVIEW' and json.loads(receipt)['provider']['raw']


def test_reviewed_group_continues_with_one_frozen_grant(tmp_path):
    import semantic_product_decisions as decisions

    path = tmp_path / p.AREA
    path.parent.mkdir(parents=True)
    original = tmp_path / 'multi.html'
    original.write_text(''.join(
        f'<p>The fictional bank introduced an AI assistant for process number {n}.</p>'
        for n in range(5)
    ), encoding='utf-8')
    with closing(p.open_product(path)) as db:
        h = reader.register(db, tmp_path, original, 'Citi', 'engineering_fixture', quality_pilot=True)

    calls = []

    def send(wire):
        calls.append(wire)
        return fixture(wire)

    with patch.object(reader, 'prepare_workspace'):
        for stage in ('NEW_DOCUMENT_READ', 'EVENT_GROUP', 'EVENT_QUALITY'):
            before = app.inspect(tmp_path, h)
            assert before['stage'] == stage
            app.execute(tmp_path, h, before['ticket'], confirmed=True, send=send)

        blocked = app.inspect(tmp_path, h)
        assert blocked['reason'] == 'QUALITY_REVIEW'
        with pytest.raises(ValueError, match='No eligible continuation'):
            app.authorize_next_group(tmp_path, h, blocked['ticket'], confirmed=True)

        # Set up the already-reviewed journal state to exercise the App
        # continuation boundary. Fixture receipts must still fail real approval.
        with closing(p.open_product(path)) as db:
            qid = db.execute('SELECT request_id FROM product_quality_link').fetchone()[0]
            with pytest.raises(ValueError, match='Fixture quality'):
                quality.apply_review(db, qid, reviewer='TEST')
            with p.store.transaction(db):
                db.execute("UPDATE semantic_proposal SET status='APPLIED' WHERE status='PENDING_REVIEW'")
                db.execute("UPDATE semantic_proposal SET status='QUALITY_REVIEW_APPLIED' WHERE request_id=?", (qid,))

        available = app.inspect(tmp_path, h)
        assert available['reason'] == 'CONTINUATION_AVAILABLE'
        assert available['used'] == available['cap'] == len(calls) == 3
        with pytest.raises(ValueError, match='Explicit continuation'):
            app.authorize_next_group(tmp_path, h, available['ticket'])
        granted = app.authorize_next_group(tmp_path, h, available['ticket'], confirmed=True)
        assert granted['stage'] == 'EVENT_GROUP'
        assert granted['request_id'] == available['request_id']
        assert granted['cap'] == 5 and granted['used'] == len(calls) == 3
        with pytest.raises(ValueError, match='Stale'):
            app.authorize_next_group(tmp_path, h, available['ticket'], confirmed=True)

        for stage in ('EVENT_GROUP', 'EVENT_QUALITY'):
            current = app.inspect(tmp_path, h)
            assert current['stage'] == stage
            assert app.execute(tmp_path, h, current['ticket'], confirmed=True, send=send)['new_attempts'] == 1

    after = app.inspect(tmp_path, h)
    assert after['reason'] == 'QUALITY_REVIEW'
    assert after['used'] == after['cap'] == len(calls) == 5
    with closing(p.open_product(path)) as db:
        assert decisions.effective_cap(db, after['run_id']) == 5
        grant = db.execute('SELECT group_request FROM product_continuation_grant').fetchone()
        assert grant[0] == available['request_id']
        assert db.execute('SELECT COUNT(*) FROM product_quality_link').fetchone()[0] == 2
        assert p.product_metrics(db)['details'] == 0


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
