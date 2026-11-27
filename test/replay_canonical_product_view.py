"""Check presentation against actual final result, replayed on an isolated database."""
import argparse, hashlib, json, sqlite3, zipfile
from pathlib import Path
from contextlib import closing
import semantic_product_store as p
import semantic_product_preview as v
import semantic_product_tracking_audit as a
from replay_teammate_quality_binding import run


def verify(final, prior_failed, first_quality, baseline):
    with zipfile.ZipFile(final) as z:
        assert z.testzip() is None
        data={n[:-5]:json.loads(z.read(n)) for n in z.namelist() if n.endswith('.json')}
        assert len(data['journal'])==7 and data['status']['decision_status']=={'APPLIED':2}
        assert data['journal'][-1]['status']=='QUALITY_REVIEW_APPLIED'
        assert hashlib.sha256(z.read('original.pdf')).hexdigest()==data['status']['document_sha']
    with zipfile.ZipFile(prior_failed) as z:
        previous=json.loads(z.read('journal.json'))
        assert len(previous)==7
        for old,new in zip(previous,data['journal']):
            for k in ('request_id','run_id','wire_sha','request','wire','provider_id','receipt'):
                assert old[k]==new[k],k
    def check(db,root,h):
        assert all(db.execute('SELECT status FROM semantic_proposal WHERE request_id=?',(j['request_id'],)).fetchone()[0]==j['status'] for j in data['journal'])
        # Other unapproved Design Assistant upload is absent from this replay.
        for bank in [None,*data['product_metrics']['by_bank']]:
            actual=p.product_metrics(db,bank);local=data['product_metrics']['all' if bank is None else 'by_bank']
            if bank is not None:local=local[bank]
            assert all(actual[k]==local[k] for k in local if k!='imported_documents'),(bank,actual,local)
            assert actual['imported_documents']==local['imported_documents']-(1 if bank in (None,'US_Bancorp') else 0)
        path=root/p.AREA;path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(path)) as out:db.backup(out)
        before=hashlib.sha256(path.read_bytes()).hexdigest();view=v.registry_project(root)
        assert v.counts(view)==dict(documents=14,programs=7,followed_programs=5,details=44,followed_details=7,analyzed=28)
        prog=[x for x in view['programs'] if x['program']=='AI Teammate'];assert len(prog)==1 and len(prog[0]['details'])==5
        assert not prog[0]['links'] and all(d['evidence'] for d in prog[0]['details'])
        assert v.counts(view,'Wells_Fargo')['details']==17
        assert v.registry_project(root)==view and hashlib.sha256(path.read_bytes()).hexdigest()==before
        # Deliberately corrupt only the disposable copy; presentation must stop.
        fid=db.execute("SELECT e.fact_id FROM detail_evidence e JOIN detail d ON d.id=e.detail_id JOIN initiative i ON i.id=d.initiative_id WHERE i.name='AI Teammate' LIMIT 1").fetchone()[0]
        with closing(sqlite3.connect(path)) as out,out:out.execute("UPDATE integration_decision SET status='PENDING' WHERE fact_id=?",(fid,))
        try:v.registry_project(root)
        except ValueError as exc:assert 'unaccepted evidence' in str(exc)
        else:raise AssertionError('Pending evidence incorrectly rendered as accepted')
        print('CANONICAL VIEW PASS: 7 initiatives, 44 details, 14 sources, 5/7 follow-ups; all four banks match actual Windows export except the known unapproved document; readonly/idempotent; pending evidence fail closed.')
    run(prior_failed,first_quality,baseline,after_check=check)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('final','prior_failed','first_quality'):ap.add_argument(name,type=Path)
    ap.add_argument('--baseline',type=Path,required=True);x=ap.parse_args();verify(x.final,x.prior_failed,x.first_quality,x.baseline)
