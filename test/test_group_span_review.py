"""Offline tests for explicit source-span recovery; no live dispatch or approvals."""
from contextlib import closing
import copy, json, os, zipfile, hashlib
from pathlib import Path
from unittest.mock import Mock
import pytest
import semantic_product_reader as r
import semantic_product_store as p
import semantic_product_decisions as d
import semantic_product_quality as quality
import semantic_group_span_review as spans
from semantic_group_plan import compile_plan
from semantic_resolution import digest,canonical

TEXT='The bank’s AI assistant recorded 1200 requests and served 400 employees.'
CLAUSES=[('1200 requests','requests','1200'),('400 employees','employees','400')]


def fixture_answer(wire):
    data=json.loads(wire['input'])
    if 'blocks' in data:
        rows=[]
        for b in data['blocks']:
            text=b['text']; claims=[]
            for fragment,metric,value in CLAUSES:
                if fragment not in text:continue
                detail=dict(kind='ADOPTION',modality='OBSERVED',statement=fragment,
                    **{k:None for k in ('event_when','measurement_start','measurement_end','observation_when','measurement_basis','cumulative_since','period_grain','population','metric_definition')},metric=metric,unit=metric,value=value)
                claims.append(dict(scope='AI',initiative='Fixture assistant',feature=None,reason='Engineering fixture',claim_quote=text,scope_quotes=['AI assistant'],detail=detail))
            rows.append(dict(slot=b['slot'],disposition='KEEP' if claims else 'EXCLUDE',basis=text,reason='Fixture',claims=claims))
        result=dict(blocks=rows)
    else:
        groups=[]; initiative=None
        for ix,packet in enumerate(data['packets']):
            ref=packet['refs']['A1']; member=dict(fact=packet['alias'],reason='Fixture',support=[dict(ref=ref,quote=None)],classification_correction=None)
            if ix==0:initiative=dict(identity='local:I1',owner_fact=packet['alias'],name='Fixture assistant',scope='AI',reason='Fixture',support=[dict(ref=ref,quote=None)])
            payload=packet['fact']['payload'];detail={k:v for k,v in payload.items() if k in {'kind','modality','statement','metric','unit','value'}}
            groups.append(dict(group=f'G{ix+1}',members=[member],initiative_id='local:I1',feature=None,detail=detail))
        result=dict(request_id=data['request_id'],initiatives=[initiative],new_groups=groups,existing_groups=[],held=[])
    return dict(status='completed',provider_response_id='fixture_'+digest(wire),reported_model='fixture',raw=json.dumps(result),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))


@pytest.fixture
def scenario(tmp_path):
    source=tmp_path/'example.txt';source.write_text(TEXT,encoding='utf-8')
    with closing(p.open_product(':memory:')) as db:
        h=r.register(db,tmp_path,source,'Citi','fixture',quality_pilot=True)
        send=Mock(side_effect=fixture_answer)
        # Exercise the historical v2 recovery explicitly. The current native
        # default is v3; this fixture must not masquerade as its response schema.
        from semantic_group_plan import journal_request,V2
        n=r.status(db,h)['planned_read_calls']
        r.advance(db,tmp_path,h,'fixture',4,send=send,stop_at=n)
        q=journal_request(p.prepare_batch(db,d.plan_document(db,h)[0]),V2)
        d.submit(db,'fixture',q,send=send)
        row=dict(db.execute("SELECT * FROM semantic_proposal WHERE status='VALIDATION_FAILED'").fetchone())
        assert row['error']==spans.ERROR
        q,raw,_=d._response(row)
        claims={}
        for packet in q['group']['packets']:
            value=packet['fact']['payload']['value']; fragment=next(f for f,m,v in CLAUSES if v==value)
            claims[packet['alias']]=[dict(ref=packet['refs']['A1'],quote=fragment)]
        review=dict(reviewer='ENGINEERING_FIXTURE_NOT_HUMAN',reason='Exact distinct fixture clauses',claims=claims,defer_groups={})
        yield db,h,row,q,raw,review,send,tmp_path


def test_explicit_spans_keep_full_context_and_atomicity(scenario):
    db,h,row,q,raw,review,send,root=scenario
    recovered=spans.project(q,raw,review)
    assert recovered['decisions']==compile_plan(q['batch'],q['group'],raw)['decisions']
    with closing(p.open_product(':memory:')) as scratch:
        db.backup(scratch)
        with pytest.raises(ValueError,match='overlaps'):d._apply(scratch,q,raw,'FIXTURE','ENGINEERING_FIXTURE_REVIEW')
        assert p.product_metrics(scratch)['details']==0
        with pytest.raises(ValueError,match='Explicit local claim'):p.apply_reviewed_batch(scratch,q['batch'],recovered,reviewer='FIXTURE',origin='MODEL_PROPOSAL_REVIEW')
        p.apply_reviewed_batch(scratch,q['batch'],recovered,reviewer='FIXTURE',origin='ENGINEERING_FIXTURE_REVIEW')
        assert {x[0] for x in scratch.execute('SELECT a.quote FROM detail_evidence e JOIN anchor a ON a.id=e.anchor_id')}=={f for f,m,v in CLAUSES}
        for dec in scratch.execute("SELECT evidence FROM decision WHERE id LIKE 'detail:%'"):
            quotes=[p.store._row(scratch,'anchor',aid)['quote'] for aid in json.loads(dec[0])]
            assert TEXT in quotes
        assert p.apply_reviewed_batch(scratch,q['batch'],recovered,reviewer='FIXTURE',origin='ENGINEERING_FIXTURE_REVIEW')=='ALREADY_APPLIED'
        assert not scratch.execute('PRAGMA foreign_key_check').fetchall()
    assert p.product_metrics(db)['details']==0 and send.call_count==2
    assert d._get(db,row['request_id'])==row


@pytest.mark.parametrize('issue',['foreign','invented','full','overlap','wrong_group','held'])
def test_invalid_recovery_stays_blocked(scenario,issue):
    db,h,row,q,raw,review,send,root=scenario
    bad=copy.deepcopy(review);a,b=list(bad['claims']);ref=bad['claims'][a][0]['ref']
    if issue=='foreign':bad['claims'][a][0]['ref']='unknown'
    elif issue=='invented':bad['claims'][a][0]['quote']='not present'
    elif issue=='full':bad['claims'][a][0]['quote']=TEXT
    elif issue=='overlap':bad['claims'][a][0]['quote']=bad['claims'][b][0]['quote']
    elif issue=='wrong_group':bad['defer_groups']={'unknown':'Hold'}
    else:bad['claims']['F999']=bad['claims'][a]
    with pytest.raises(ValueError):
        ans=spans.project(q,raw,bad)
        with closing(p.open_product(':memory:')) as scratch:
            db.backup(scratch);p.apply_reviewed_batch(scratch,q['batch'],ans,reviewer='FIXTURE',origin='ENGINEERING_FIXTURE_REVIEW')
    assert d._get(db,row['request_id'])==row and p.product_metrics(db)['details']==0


def test_recovery_guard_and_quality_plan(scenario):
    db,h,row,q,raw,review,send,root=scenario;rid=row['request_id']
    with pytest.raises(ValueError,match='provider'):spans.recover(db,root,rid,h,digest(row['receipt']),review)
    # Exercise the provider-shaped journal branch on a disposable engineering
    # fixture only. This is NOT a provider receipt, and never leaves this DB.
    envelope=json.loads(row['receipt']);envelope['origin']='PROVIDER'
    with p.store.transaction(db):db.execute('UPDATE semantic_proposal SET receipt=? WHERE request_id=?',(canonical(envelope),rid))
    before=d._get(db,rid);receipt_sha=digest(before['receipt'])
    with pytest.raises(ValueError,match='receipt binding'):spans.recover(db,root,rid,h,'wrong',review)
    result=spans.recover(db,root,rid,h,receipt_sha,review)
    assert result['status']=='PENDING_REVIEW' and result['receipt']==before['receipt']
    assert p.product_metrics(db)['details']==0 and send.call_count==2
    assert spans.recover(db,root,rid,h,receipt_sha,review)==result
    assert d.check_proposal(db,rid)==result
    qquality=quality.prepare(db,rid)
    assert qquality['version']==quality.SPAN_VERSION and qquality['payload']['source_span_review']['claims']==review['claims']
    assert qquality['payload']['proposal']==raw
    with pytest.raises(ValueError,match='Quality pilot'):d.approve(db,rid,reviewer='FIXTURE')
    # The local hold remains even if quality supports that group.
    held=copy.deepcopy(review);held['defer_groups']={'G2':'Fixture hold'}
    assert [x['action'] for x in spans.project(q,raw,held)['decisions']]==['NEW_DETAIL','DEFER']
    assert len(spans.project(q,raw,held)['reviewed_claims'])==1
    assert not db.execute('PRAGMA foreign_key_check').fetchall()


@pytest.fixture(scope='module')
def archive():
    path=os.environ.get('BANKAI_CITI_EVIDENCE')
    if not path:pytest.skip('Exact Citi export not supplied')
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        source=json.loads(z.read('source_index.json'));original=z.read('original.html');journal=json.loads(z.read('journal.json'))
    assert hashlib.sha256(original).hexdigest()==source['document']
    for row in journal:d._response(row)
    row=journal[-1];q,raw,_=d._response(row)
    assert row['error']==spans.ERROR
    return source,original,journal,row,q,raw


def test_actual_citi_saved_request_and_source(archive,tmp_path):
    source,original,journal,row,q,raw=archive
    path=tmp_path/source['source'];path.write_bytes(original)
    from semantic_incremental import parse_file
    assert parse_file(path,source['bank'],source['publication']['earliest'],source['source_url'],exclude_print_metadata=True)==source
    review=json.loads(Path(__file__).with_name('citi_group_span_review_fixture.json').read_text(encoding='utf-8'))['review']
    ans=spans.project(q,raw,review)
    assert [x['action'] for x in ans['decisions']]==['NEW_DETAIL','NEW_DETAIL','DEFER','DEFER']
    assert len(ans['reviewed_claims'])==2
    # Reconstruct ONLY the four actual source facts and the target identity for
    # the real writer test. The whole historical registry was not exported.
    # This tests actual receipt clauses, not full original SQLite recovery.
    with closing(p.open_product(':memory:')) as db:
        h=r.register(db,tmp_path,path,source['bank'],'gpt-6-luna',source['publication']['earliest'],source['source_url'],quality_pilot=True)
        for packet in q['group']['packets']:
            f=packet['fact'];fid=f['id'];p.store._put(db,'raw_fact',dict(id=fid,issuer=f['issuer'],payload=canonical(f['payload']),raw_identity_id=None))
            for k,v in packet['refs'].items():
                if not k.startswith('A'):continue
                ref=q['group']['refs'][v];block=next(x for x in source['blocks'] if x['id']==ref['block_id']);off=block['text'].index(ref['text']);a=p.store.context_anchor(db,h,ref['block_id'],off,off+len(ref['text']));assert a==ref['id'];p.store._put(db,'fact_anchor',dict(fact_id=fid,anchor_id=a))
        first=ans['decisions'][0];iid=first['initiative']['existing_id'];i=next(x for x in q['batch']['registry']['initiatives'] if x['id']==iid)
        ref=q['batch']['packets'][0]['refs']['A1'];a=q['batch']['refs'][ref]['id']
        p.store.add_initiative(db,iid,'Citi',i['name'],i['scope'],actor='RECONSTRUCTED_ENGINEERING_FIXTURE',reason='Actual existing identity, fixture context only',evidence=[a])
        normal=compile_plan(q['batch'],q['group'],raw)
        with pytest.raises(ValueError,match='overlaps'):
            with p.store.transaction(db):
                known={}
                for packet,decision in zip(q['batch']['packets'],normal['decisions']):p.batch._apply_fact(db,q['batch'],packet,decision,known,'FIXTURE')
        assert p.product_metrics(db)['details']==0
        with p.store.transaction(db):
            known={}
            for packet,decision in zip(q['batch']['packets'],ans['decisions']):p.batch._apply_fact(db,q['batch'],packet,decision,known,'FIXTURE',reviewed_claim=ans.get('reviewed_claims',{}).get(decision['fact_id']))
        assert p.product_metrics(db)['details']==2
        assert {x[0] for x in db.execute('SELECT a.quote FROM detail_evidence e JOIN anchor a ON a.id=e.anchor_id')}=={x['quote'] for claims in review['claims'].values() for x in claims}
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_quality_cannot_lift_source_hold(scenario):
    db,h,row,q,raw,review,send,root=scenario;rid=row['request_id']
    # Provider-shaped envelopes are synthetic on this disposable test DB.
    # The original fixture cannot be promoted by the real approval path.
    env=json.loads(row['receipt']);env['origin']='PROVIDER'
    with p.store.transaction(db):db.execute('UPDATE semantic_proposal SET receipt=? WHERE request_id=?',(canonical(env),rid))
    before=d._get(db,rid);review['defer_groups']={'G2':'Source reviewer cannot approve second group'}
    spans.recover(db,root,rid,h,digest(before['receipt']),review)
    qquality=quality.prepare(db,rid)
    answer=dict(request_id=qquality['request_id'],verdicts=[dict(target=t['target'],status='SUPPORTED',reason='Fixture only',anchors=list(dict.fromkeys(a for m in t['members'] for a in m['anchors']))) for t in qquality['payload']['targets']])
    def fake(w):return dict(status='completed',provider_response_id='synthetic_quality_'+digest(w),reported_model='fixture',raw=json.dumps(answer),usage=dict(input_tokens=0,output_tokens=0,total_tokens=0))
    qr=d.submit(db,before['run_id'],qquality,send=fake)
    assert qr['status']=='QUALITY_PENDING_REVIEW'
    with pytest.raises(ValueError,match='Fixture quality'):quality.apply_review(db,qr['request_id'],reviewer='FIXTURE')
    env=json.loads(qr['receipt']);env['origin']='PROVIDER'
    with p.store.transaction(db):db.execute('UPDATE semantic_proposal SET receipt=? WHERE request_id=?',(canonical(env),qr['request_id']))
    # Test only the mechanics of a quality-approved fixture; no real approval.
    result=quality.apply_review(db,qr['request_id'],reviewer='ENGINEERING_FIXTURE_ONLY')
    assert [x['action'] for x in result]==['NEW_DETAIL','DEFER']
    assert p.product_metrics(db)['details']==1
    assert d._get(db,rid)['receipt']==before['receipt']
    recorded=json.loads(db.execute('SELECT response FROM semantic_review WHERE request_id=?',(q['batch']['request_id'],)).fetchone()[0]);assert len(recorded['reviewed_claims'])==1
    assert not db.execute('PRAGMA foreign_key_check').fetchall()
