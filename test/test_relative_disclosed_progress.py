"""Engineering regression: source-reviewed relative chronology, not model quality."""
from contextlib import closing
import hashlib,json
import pytest
import initiative_store as s

@pytest.fixture
def case():
    with closing(s.open_store()) as db:
        anchors=[]
        for i,text in enumerate(('The assistant launched in April 2023 for customers.',
            'Customers used the assistant 10 million times since its launch.',
            'March 26, 2026')):
            doc='old' if i==0 else 'new';block=str(i)
            if not db.execute('SELECT 1 FROM document WHERE id=?',(doc,)).fetchone():
                s._put(db,'document',dict(id=doc,issuer='ExampleBank',path='synthetic-fixture'))
            s._put(db,'source_block',dict(document_id=doc,block_id=block,block_sha=hashlib.sha256(text.encode()).hexdigest(),ordinal=i,page=1,kind='text_block',parent_id=None,bbox=None,locator=block,text=text))
            anchors.append(s.context_anchor(db,doc,block))
        s._put(db,'anchor_alias',dict(raw_id='date',anchor_id=anchors[2]));s._put(db,'batch',dict(id='later',source='fixture'))
        s._put(db,'disclosure',dict(batch_id='later',document_id='new',metadata=json.dumps(dict(publication=dict(earliest='2026-03-26',latest='2026-03-26',anchor_ids=['date'])))))
        s.add_initiative(db,'program','ExampleBank','AI assistant','AI',actor='fixture',reason='Synthetic scope',evidence=[anchors[0]])
        for i,(kind,statement) in enumerate((('DEPLOYMENT','Launch'),('ADOPTION','Cumulative interactions'))):
            f='f'+str(i);d='d'+str(i)
            s._put(db,'raw_fact',dict(id=f,issuer='ExampleBank',payload=json.dumps(dict(kind=kind,modality='OBSERVED')),raw_identity_id=None));s._put(db,'fact_anchor',dict(fact_id=f,anchor_id=anchors[i]))
            kw=dict(event_start='2023-04-01',event_end='2023-04-30') if i==0 else dict(measurement_basis='CUMULATIVE',measurement_origin='since launch',metric='interactions',unit='interactions',value='10000000')
            s.add_detail(db,d,'program',kind,'OBSERVED',statement,[f],actor='fixture',reason='Synthetic engineering fixture',evidence=[anchors[i]],population='customers',**kw)
        db.commit();yield db,anchors

def add(case,seq=True,**change):
    db,a=case
    kw=dict(actor='fixture',reason='Source-reviewed relative usage after launch',evidence=a[:2],time_basis='DISCLOSED_PROGRESS',scope_verified=True,scope_reason='Same customer assistant',relative_sequence=dict(anchor_id=a[1],quote=s._row(db,'anchor',a[1])['quote'],reason='Later original explicitly says since launch') if seq else None)
    kw.update(change);s.add_followup(db,'d0','d1','OBSERVED_USAGE',**kw)

def test_relative_usage_does_not_fabricate_cutoff(case):
    db,_=case
    with pytest.raises(ValueError,match='No supported disclosure/report sequence'):add(case,seq=False)
    add(case);add(case)
    assert db.execute('SELECT COUNT(*) FROM followup').fetchone()[0]==1
    assert s._row(db,'detail','d1')['observation_end'] is None
    assert s._row(db,'detail','d1')['measurement_end'] is None

@pytest.mark.parametrize('kind',['wrong_anchor','wrong_quote','no_scope_review','missing_date','wrong_basis'])
def test_unsupported_relative_review_is_rejected(case,kind):
    db,a=case;kw={}
    if kind=='wrong_anchor':kw['relative_sequence']=dict(anchor_id=a[0],quote=s._row(db,'anchor',a[0])['quote'],reason='Invalid endpoint')
    elif kind=='wrong_quote':kw['relative_sequence']=dict(anchor_id=a[1],quote='Not in source',reason='Invalid quote')
    elif kind=='no_scope_review':kw['scope_verified']=False
    elif kind=='missing_date':db.execute("DELETE FROM anchor_alias WHERE raw_id='date'");db.commit()
    elif kind=='wrong_basis':kw['time_basis']='EVENT_TO_MEASUREMENT'
    with pytest.raises(ValueError):add(case,**kw)
    assert db.execute('SELECT COUNT(*) FROM followup').fetchone()[0]==0
