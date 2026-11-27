"""Persistent, isolated document-review workspace. No formal promotion.
The document SHA is the durable run identity, and original paid receipts are immutable.
The app and CLI share the same incremental reader; the historical corpus is read-only.
"""
from __future__ import annotations
import argparse, collections, hashlib, json, sqlite3, tempfile, zipfile, os
from pathlib import Path
from contextlib import closing
import semantic_incremental as i

AREA=Path('output/semantic_review/documents')
REFINED=i.REFINED_OUT+'.zip'
REFINED_SHA='f8af108d281c72b02ccfda6bb420cf22a34c87828be7cb83c5a4ef66248387e5'
EVIDENCE=i.p.old.EVIDENCE
APP_COMPARISON='BankAI_App_Comparison_Results.zip'

def database(root):return Path(root)/AREA/'workspace.sqlite3'

def open_store(root):
    p=database(root);p.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(p);db.execute('PRAGMA foreign_keys=ON')
    db.executescript('''CREATE TABLE IF NOT EXISTS document(sha TEXT PRIMARY KEY,bank TEXT NOT NULL,source TEXT NOT NULL,result_sha TEXT NOT NULL,artifact TEXT NOT NULL,payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS card(id TEXT PRIMARY KEY,document_sha TEXT NOT NULL REFERENCES document(sha),payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS receipt(id TEXT PRIMARY KEY,wire_sha TEXT NOT NULL UNIQUE,payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS relation(document_sha TEXT NOT NULL REFERENCES document(sha),candidate_id INTEGER NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(document_sha,candidate_id));
    CREATE TABLE IF NOT EXISTS pending_review(document_sha TEXT PRIMARY KEY REFERENCES document(sha),artifact TEXT NOT NULL,result_sha TEXT NOT NULL,payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS comparison_recheck(document_sha TEXT PRIMARY KEY REFERENCES pending_review(document_sha),result_sha TEXT NOT NULL,payload TEXT NOT NULL);''')
    return db

def json_read(z,name):return json.loads(z.read(name))

def checked_receipts(z,report,history,filename):
    seen={x['provider_response_id'] for x in history};wires={x['request_sha256'] for x in history};rows=[];raw=[]
    for n,a in enumerate(report['attempts'],1):
        name=f'requests/{n:02}.json';rec=json_read(z,name);rc=json_read(z,name.replace('requests/','receipts/'));q=rec['request'];p=rc.get('provider',{});sig=i.digest(rec['wire']);pid=p.get('provider_response_id')
        if a['number']!=n or sig!=rec['request_sha256'] or sig!=rc['request_sha256'] or sig!=a['request_sha256'] or i.digest({k:v for k,v in q.items() if k!='request_id'})!=q['request_id'] or rec['wire']!=i.p.old.wire_for(q,rec['wire']['model']) or p.get('status')!='completed' or not pid or pid in seen or sig in wires or any(a.get(k)!=p.get(k) for k in ('status','usage','provider_response_id','reported_model')):raise ValueError('Receipt or request binding differs; no paid dispatch')
        seen.add(pid);wires.add(sig);rows.append(dict(file=filename,request=name,request_sha256=sig,provider_response_id=pid,usage=p['usage'],reported_model=p['reported_model']));raw.append((q,json.loads(p['raw'])))
    if len([x for x in z.namelist() if x.startswith('requests/') and x.endswith('.json')])!=len(rows) or len([x for x in z.namelist() if x.startswith('receipts/') and x.endswith('.json')])!=len(rows):raise ValueError('Unexpected journal members')
    return rows,raw

def verify_source(z,cfg,source):
    original='original'+Path(cfg['source_name']).suffix.lower()
    if hashlib.sha256(z.read(original)).hexdigest()!=cfg['source_sha'] or i.digest(source)!=cfg['source_index_sha'] or source['document']!=cfg['source_sha'] or source['bank']!=cfg['bank']:raise ValueError('Source bytes or index differs')
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/Path(cfg['source_name']).name;p.write_bytes(z.read(original));local=i.parse_file(p,cfg['bank'],cfg['published'],cfg['url'],exclude_print_metadata='print_metadata' in source)
        def content(s):return [(b['locator'],' '.join(b['text'].split())) for b in s['blocks']]
        if content(local)!=content(source) or local.get('print_metadata')!=source.get('print_metadata'):raise ValueError('Saved source index cannot be reproduced')
    return original

def read_replay(source,raw,*,claim_scope=True):
    blocks={x['id']:x for x in source['blocks']};cards=[];dec=i.layout_decisions(source);pairs=[]
    for q,response in raw:
        if q['stage']==i.READ:
            if any(blocks[k]['text']!=b['text'] for k,b in zip(q['binding']['blocks'],q['payload']['blocks'],strict=True)):raise ValueError('Paid reading does not match source')
            cc,dd=i.evaluate_read(source,q,response,claim_scope=claim_scope);cards+=cc;dec+=dd
        elif q['stage']==i.PAIR:pairs+=i.evaluate_pairs(q,response)
        else:raise ValueError('Unexpected paid stage')
    return cards,dec,pairs


def source_review_audit(path):
    """Reproduce paid outputs and inspect the original PDF. The saved block IDs
    stay authoritative for the paid request; cross-platform text comparison is
    an additional source check, never a replacement of those IDs.
    """
    path=Path(path)
    with zipfile.ZipFile(path) as z, tempfile.TemporaryDirectory() as t:
        if z.testzip():raise ValueError('Result CRC error')
        cfg=json_read(z,'run.json');src=json_read(z,'source_index.json');r=json_read(z,'summary.json')
        original='original'+Path(cfg['source_name']).suffix.lower()
        if hashlib.sha256(z.read(original)).hexdigest()!=cfg['source_sha'] or i.digest(src)!=cfg['source_index_sha'] or src['document']!=cfg['source_sha'] or r['source_sha']!=src['document'] or src['bank']!=cfg['bank'] or r['bank']!=src['bank'] or cfg['history']!=r['history']:raise ValueError('Source or history binding differs')
        if r['status']!='NEW_DOCUMENT_PROPOSALS_NOT_APPROVED':raise ValueError('Document run not complete')
        receipts,raw=checked_receipts(z,r,r['history'],path.name)
        cards,decisions,pairs=read_replay(src,raw)
        if cards!=r['cards'] or order(src,decisions)!=r['read_decisions'] or pairs!=r['pair_decisions']:raise ValueError('Original paid outputs do not replay')
        p=Path(t)/Path(cfg['source_name']).name;p.write_bytes(z.read(original))
        fresh=i.parse_file(p,cfg['bank'],cfg['published'],cfg['url'],exclude_print_metadata=True)
        def page_text(s):
            pages=collections.defaultdict(list)
            for b in s['blocks']:pages[b['page']].append(b['text'])
            return {k:' '.join(' '.join(v).split()) for k,v in pages.items()}
        if page_text(fresh)!=page_text(src):raise ValueError('Page text differs from archived original; no promotion')
        print_units={(b['page'],' '.join(b['text'].split())) for b in fresh['blocks'] if b['id'] in fresh['print_metadata']}
        count=collections.Counter((b['page'],' '.join(b['text'].split())) for b in src['blocks'])
        meta={b['id'] for b in src['blocks'] if (b['page'],' '.join(b['text'].split())) in print_units and count[(b['page'],' '.join(b['text'].split()))]==1}
        blocks={b['id']:b for b in src['blocks']}
        for c in cards:
            for ev in c['evidence']:
                b=blocks[ev['block_id']]
                if b['text'][ev['start']:ev['end']]!=ev['quote'] or ev['document']!=src['document']:raise ValueError('Claim does not match saved source')
        dbpath=Path(t)/'overlay.sqlite3';dbpath.write_bytes(z.read('integration.sqlite3'))
        with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchone()!=('ok',) or db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Staging SQLite integrity failed')
            if db.execute('SELECT value FROM meta WHERE key=?',('manifest',)).fetchone()!=(i.digest([src,r]),):raise ValueError('Staging SQLite manifest differs')
        return dict(source_sha=src['document'],result_sha=i.sha_file(path),receipt_count=len(receipts),total_receipts=len(r['history'])+len(receipts),source=src,report=r,metadata_blocks=sorted(meta),metadata_cards=sorted(c['id'] for c in cards if all(v['block_id'] in meta for v in c['evidence'])),local_layout_units=len(fresh['blocks']),local_read_requests=len(i.read_plan(fresh)),exact_segmentation=([(b['locator'],' '.join(b['text'].split())) for b in src['blocks']]==[(b['locator'],' '.join(b['text'].split())) for b in fresh['blocks']]))



def order(source,dec):
    idx={x['id']:n for n,x in enumerate(source['blocks'])};return sorted(dec,key=lambda x:idx[x['block_id']])

def recover(root,history_loader=i.historical):
    root=Path(root).resolve();path=root/EVIDENCE/REFINED
    if i.sha_file(path)!=REFINED_SHA:raise ValueError('Reviewed refined ZIP hash differs')
    hist,old,known,base=history_loader(root)
    with zipfile.ZipFile(path) as z,tempfile.TemporaryDirectory() as t:
        if z.testzip():raise ValueError('ZIP CRC failed')
        cfg=json_read(z,'run.json');source=json_read(z,'source_index.json');report=json_read(z,'summary.json');original=verify_source(z,cfg,source)
        p=Path(t)/Path(cfg['source_name']).name;p.write_bytes(z.read(original))
        previous,added=i.verify_prior(root/EVIDENCE/i.PRIOR,root,source,hist,base,p)
        full=hist+added
        if cfg['history']!=full or report['history']!=full or cfg['base_sha']!=base or report['status']!='NEW_DOCUMENT_PROPOSALS_NOT_APPROVED' or report['source_sha']!=source['document']:raise ValueError('Prior run does not match reviewed base')
        rows,raw=checked_receipts(z,report,full,REFINED)
        unchanged={b['id'] for b in source['blocks'] if not b.get('parts')}&{x['block_id'] for x in previous['read_decisions']}
        reuse=[c for c in previous['cards'] if c['evidence'][0]['block_id'] in unchanged];rd=[d for d in previous['read_decisions'] if d['block_id'] in unchanged]
        c,d,pairs=read_replay(source,raw,claim_scope=False)
        if reuse+c!=report['cards'] or order(source,rd+d)!=report['read_decisions'] or pairs!=report['pair_decisions']:raise ValueError('Original refined replay differs')
        c,d,_=read_replay(source,raw);cards=reuse+c;dec=order(source,rd+d)
        new=[x for x in cards if x['id'] not in {y['id'] for y in report['cards']}]
        pool,relations,requests=i.pair_plan(new,{**old,**{x['id']:x for x in cards if x not in new}},legacy=True)
        # Keep all prior proposals; new pairs are explicitly pending, never approved.
        endpoints={row[k]:pool[row[k]] for row in relations for k in ('left','right') if row[k] in old}
        result=dict(report,cards=cards,read_decisions=dec,recovered_ids=[x['id'] for x in new],pending_recovery_pairs=relations,pending_recovery_requests=requests,recovery_historical_endpoints=endpoints,review_note='Original paid model answers replayed with claim-local scope reference; scope and relationships remain unapproved.')
        return source,result,added+rows

def install_result(root,path,source,report,receipts):
    root=Path(root).resolve();path=Path(path).resolve();h=source['document'];sig=i.sha_file(path);artifact=str(path.relative_to(root));payload=i.canonical(dict(source=source,report=report))
    with closing(open_store(root)) as db,db:
        prior=db.execute('SELECT result_sha,payload FROM document WHERE sha=?',(h,)).fetchone()
        if prior:
            if prior!=(sig,payload):raise ValueError('Document already stored with different version; no overwrite')
            return False
        db.execute('INSERT INTO document VALUES(?,?,?,?,?,?)',(h,source['bank'],source['source'],sig,artifact,payload))
        db.executemany('INSERT INTO card VALUES(?,?,?)',[(c['id'],h,i.canonical(c)) for c in report['cards']])
        db.executemany('INSERT INTO receipt VALUES(?,?,?)',[(v['provider_response_id'],v['request_sha256'],i.canonical(v)) for v in receipts])
        dd={x['candidate_id']:x for x in report['pair_decisions']}
        db.executemany('INSERT INTO relation VALUES(?,?,?)',[(h,x['candidate_id'],i.canonical(dict(candidate=x,decision=dd.get(x['candidate_id'],dict(status='UNPROCESSED'))))) for x in report['pairs']])
        if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Workspace reference integrity failed')
    return True

def install_seed(root):
    root=Path(root).resolve();source,report,receipts=recover(root)
    install_result(root,root/EVIDENCE/REFINED,source,report,receipts)
    return report

def list_documents(root):
    if not database(root).exists():return []
    with closing(open_store(root)) as db:
        return [dict(sha=h,bank=b,source=n,report=json.loads(p)['report'],artifact=a,pending_result=json.loads(pr) if pr else None,rechecked=json.loads(rr) if rr else None) for h,b,n,p,a,pr,rr in db.execute('SELECT d.sha,d.bank,d.source,d.payload,d.artifact,r.payload,k.payload FROM document d LEFT JOIN pending_review r ON r.document_sha=d.sha LEFT JOIN comparison_recheck k ON k.document_sha=d.sha ORDER BY d.rowid')]

def combined_history(root,history_loader=i.historical):
    hist,old,known,base=history_loader(root);hist=list(hist);old=dict(old);known=set(known)
    with closing(open_store(root)) as db:
        for h,bank,source,sig,artifact,payload in db.execute('SELECT * FROM document ORDER BY rowid'):
            if i.sha_file(Path(root)/artifact)!=sig:raise ValueError('Saved original result changed')
            known.add(h)
        for artifact,sig in db.execute('SELECT artifact,result_sha FROM pending_review'):
            if i.sha_file(Path(root)/artifact)!=sig:raise ValueError('Saved pending comparison result changed')
        for (p,) in db.execute('SELECT payload FROM card ORDER BY id'):
            c=json.loads(p);old[c['id']]=c
        for (p,) in db.execute('SELECT payload FROM receipt ORDER BY rowid'):hist.append(json.loads(p))
    if len({x['provider_response_id'] for x in hist})!=len(hist) or len({x['request_sha256'] for x in hist})!=len(hist):raise ValueError('Duplicate paid history')
    return hist,old,known,base

def _sync_product_if_installed(root,h):
    # Workspace is the durable source/receipt owner. A failure here must not
    # cause another paid reading. Replaying the verified saved ZIP is safe.
    from semantic_product_store import AREA,open_product,sync_workspace
    target=Path(root)/AREA
    if not target.is_file():return {}
    try:
        with closing(open_product(target)) as product:
            n=sync_workspace(product,root,h)
        return dict(product_sync='IMPORTED' if n else 'ALREADY_PRESENT_OR_HISTORICAL')
    except Exception as exc:
        return dict(product_sync='PENDING_RECOVERY',product_sync_error=str(exc)[:1000])


def ingest(root,path,bank,published,url,model,cap,send,*,history_loader=i.historical):
    root=Path(root).resolve();path=Path(path).resolve();h=i.sha_file(path);area=root/AREA;out=area/'runs'/h
    if not database(root).exists():raise ValueError('Install verified workspace first')
    with i.worker_lock(area/'workspace'):
        hist,old,known,base=combined_history(root,history_loader)
        if h in known:return dict(status='ALREADY_PRESENT',source_sha=h,**_sync_product_if_installed(root,h))
        from semantic_product_store import AREA as product_area
        if (root/product_area).is_file():
            with closing(sqlite3.connect((root/product_area).as_uri()+'?mode=ro',uri=True)) as product:
                if product.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reviewed_migration'").fetchone() and product.execute('SELECT 1 FROM reviewed_migration').fetchone():
                    raise ValueError('Common product reader installed; use its controlled entry point for new paid reading')
        # Do not dispatch a new document while a different run has unaccounted receipts.
        complete_pending={x['sha'] for x in list_documents(root) if x['pending_result'] is not None}
        for d in (area/'pending').glob('*'):
            if d.is_dir() and d.name not in complete_pending:raise ValueError('A pending comparison run is unresolved; preserve its receipts before continuing')
        for d in (area/'runs').glob('*'):
            if d.is_dir() and d.name!=h and d.name not in known:raise ValueError('A different document run is unresolved; preserve its receipts before continuing')
        result=i.run(root,path,bank,published,url,model,send,cap,history_loader=lambda _: (hist,old,known,base),output=out)
        with zipfile.ZipFile(result) as z:
            if z.testzip():raise ValueError('Run ZIP invalid')
            cfg=json_read(z,'run.json');source=json_read(z,'source_index.json');report=json_read(z,'summary.json')
            if report['status']!='NEW_DOCUMENT_PROPOSALS_NOT_APPROVED':return dict(status=report['status'],artifact=str(result))
            verify_source(z,cfg,source)
            if cfg['history']!=hist or report['history']!=hist or source['document']!=h:raise ValueError('Run history differs')
            receipts,raw=checked_receipts(z,report,hist,str(result.relative_to(root)));cc,dd,pp=read_replay(source,raw)
            if cc!=report['cards'] or order(source,dd)!=report['read_decisions'] or pp!=report['pair_decisions']:raise ValueError('Run replay differs')
            install_result(root,result,source,report,receipts)
        return dict(status='SAVED_PROPOSALS',source_sha=h,artifact=str(result),**_sync_product_if_installed(root,h))

def review_pending(root,h,model,cap,send,*,history_loader=i.historical):
    """Only compare newly recovered cards, never replay a paid reading request."""
    root=Path(root).resolve();area=root/AREA;out=area/'pending'/h;result=out.with_suffix('.zip')
    with i.worker_lock(area/'workspace'):
        docs=list_documents(root);doc=next((x for x in docs if x['sha']==h),None)
        if not doc:raise ValueError('Unknown document')
        if doc['pending_result'] is not None:return dict(status='ALREADY_PRESENT',source_sha=h)
        hist,old,known,base=combined_history(root,history_loader);qs=doc['report'].get('pending_recovery_requests',[])
        if not qs or not len(qs)<=cap<=i.CAP:raise ValueError('Insufficient or invalid comparison budget; no calls sent')
        for d in (area/'runs').glob('*'):
            if d.is_dir() and d.name not in known:raise ValueError('A document run is unresolved')
        for d in (area/'pending').glob('*'):
            if d.is_dir() and d.name!=h and not any(x['sha']==d.name and x['pending_result'] is not None for x in docs):raise ValueError('Another comparison is unresolved')
        # Frozen requests from the verified recovery; no manual answers.
        for q in qs:
            for pair in q['binding']['candidates']:
                if any(pair[k] not in old or old[pair[k]]['bank']!=doc['bank'] for k in ('left','right')):raise ValueError('Comparison endpoint missing')
        config=dict(source_sha=h,history=hist,base_sha=base,model=model,cap=cap,requests=[q['request_id'] for q in qs])
        if not out.exists():
            out.mkdir(parents=True);(out/'requests').mkdir();(out/'receipts').mkdir();i.write_new(out/'run.json',config)
        elif i.read(out/'run.json')!=config:raise ValueError('Pending comparison settings changed; no calls sent')
        if not (out/'summary.json').exists():
            report=dict(history=hist,attempts=[],pair_decisions=[],source_sha=h)
            j=i.p.Journal(out,model,cap,hist,report,send)
            try:
                for q in qs:report['pair_decisions']+=i.evaluate_pairs(q,j.request(q))
                j.check();report['status']='COMPARISONS_NOT_APPROVED'
            except i.p.old.Halt as ex:report['status']=str(ex)
            except Exception as ex:report.update(status='LOCAL_ERROR',error_type=type(ex).__name__,error=str(ex)[:500])
            i.write_new(out/'summary.json',report)
        if not result.exists():i.package(out,result)
        with zipfile.ZipFile(result) as z:
            if z.testzip():raise ValueError('Comparison ZIP invalid')
            report=json_read(z,'summary.json')
            if report['status']!='COMPARISONS_NOT_APPROVED':return dict(status=report['status'],artifact=str(result))
            if json_read(z,'run.json')!=config or report['history']!=hist:raise ValueError('Comparison history differs')
            receipts,raw=checked_receipts(z,report,hist,str(result.relative_to(root)))
            if [q for q,_ in raw]!=qs or [x for q,r in raw for x in i.evaluate_pairs(q,r)]!=report['pair_decisions']:raise ValueError('Comparison replay differs')
            with closing(open_store(root)) as db,db:
                db.executemany('INSERT INTO receipt VALUES(?,?,?)',[(v['provider_response_id'],v['request_sha256'],i.canonical(v)) for v in receipts])
                db.execute('INSERT INTO pending_review VALUES(?,?,?,?)',(h,str(result.relative_to(root)),i.sha_file(result),i.canonical(report)))
        return dict(status='SAVED_PROPOSALS',source_sha=h,artifact=str(result))


def recheck_app_result(root,*,history_loader=i.historical):
    """Revalidate the two paid App calls without editing the frozen result or receipts."""
    root=Path(root).resolve();path=root/EVIDENCE/APP_COMPARISON
    if not path.is_file():raise ValueError('Missing embedded App comparison evidence')
    hist,old,known,base=combined_history(root,history_loader)
    with zipfile.ZipFile(path) as z:
        if z.testzip():raise ValueError('Comparison ZIP CRC failed')
        cfg=json_read(z,'run.json');report=json_read(z,'summary.json');h=cfg['source_sha']
        doc=next((d for d in list_documents(root) if d['sha']==h),None)
        if not doc or doc['pending_result']!=report or report['status']!='COMPARISONS_NOT_APPROVED':raise ValueError('Local App result missing or differs; do not resend')
        with closing(open_store(root)) as db:
            artifact,sig=db.execute('SELECT artifact,result_sha FROM pending_review WHERE document_sha=?',(h,)).fetchone()
        if i.sha_file(path)!=sig or i.sha_file(root/artifact)!=sig:raise ValueError('App result bytes differ')
        prior=cfg['history'];qs=doc['report']['pending_recovery_requests']
        if cfg['base_sha']!=base or report['history']!=prior or report['source_sha']!=h or cfg['requests']!=[q['request_id'] for q in qs] or hist[:len(prior)]!=prior:raise ValueError('Comparison base differs')
        rows,raw=checked_receipts(z,report,prior,artifact)
        if hist[len(prior):len(prior)+len(rows)]!=rows or [q for q,_ in raw]!=qs or [d for q,r in raw for d in i.evaluate_pairs(q,r)]!=report['pair_decisions']:raise ValueError('Original receipt replay differs')
        for q in qs:
            for row,packet in zip(q['binding']['candidates'],q['payload']['pairs'],strict=True):
                for side in ('left','right'):
                    node=old[row[side]]
                    if node['bank']!=doc['bank'] or node['statement']!=packet[side]['statement'] or [e['quote'] for e in node['evidence']]!=[e['quote'] for e in packet[side]['evidence']]:raise ValueError('Endpoint original evidence differs')
        decisions=[d for q,r in raw for d in i.recheck_pairs(q,r)]
        projection=dict(status='SOURCE_RECHECK_NOT_APPROVED',source_sha=h,source_result_sha256=sig,original=report['pair_decisions'],pair_decisions=decisions,receipt_count=len(prior)+len(rows))
        with closing(open_store(root)) as db,db:
            prior_row=db.execute('SELECT result_sha,payload FROM comparison_recheck WHERE document_sha=?',(h,)).fetchone();payload=i.canonical(projection)
            if prior_row and prior_row!=(sig,payload):raise ValueError('Different existing comparison recheck; no overwrite')
            if not prior_row:db.execute('INSERT INTO comparison_recheck VALUES(?,?,?)',(h,sig,payload))
        return projection

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--verify-installed',action='store_true');ap.add_argument('--archive-reviewed',action='store_true');ap.add_argument('--recheck-app-comparison',action='store_true');a=ap.parse_args();root=Path(__file__).resolve().parents[1]
    if not a.verify_installed:ap.error('Use --verify-installed; no API calls')
    with i.worker_lock(root/AREA/'workspace'):
        report=install_seed(root);hist,_,_,_=combined_history(root)
        print(f'Workspace verified: {len(report["cards"])} new-document candidate cards, {len(report["recovered_ids"])} recovered, {len(hist)} paid receipts. No API calls.')
        if a.recheck_app_comparison:
            result=recheck_app_result(root);print('App source recheck:',dict(collections.Counter(d.get('verdict',d['status']) for d in result['pair_decisions'])), 'No API calls.')
        if a.archive_reviewed:
            extra={i.PRIOR:i.PRIOR_SHA,REFINED:REFINED_SHA}
            if a.recheck_app_comparison:extra[APP_COMPARISON]=result['source_result_sha256']
            i.p.old.archive_retired(root,additional=extra)
    print('Original and production database unchanged. New-document proposals are not approved.')
if __name__=='__main__':main()
