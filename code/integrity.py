"""Read-only provenance, file hashes and SQLite backup utilities."""
from __future__ import annotations
import hashlib, json, sqlite3
from pathlib import Path
from contextlib import closing
SOURCE_EXTS={'.pdf','.html','.htm','.mhtml','.mht','.txt'}

def file_digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()

def write_json(path,data):
    with Path(path).open('x',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2);f.write('\n')

def backup_database(db,destination):
    db=Path(db).resolve(strict=True);destination=Path(destination)
    if destination.exists():raise FileExistsError(destination)
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as source, closing(sqlite3.connect(destination)) as target:
        source.backup(target)
        checks=[r[0] for r in target.execute('PRAGMA integrity_check')]
        fk=target.execute('PRAGMA foreign_key_check').fetchall()
        tables={r[0] for r in target.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        counts={name:target.execute('SELECT count(*) FROM "'+name.replace('"','""')+'"').fetchone()[0] for name in sorted(tables) if name.startswith('app_')}
    return {'integrity_check':checks,'foreign_key_violations':len(fk),'app_table_counts':counts,
            'backup_sha256':file_digest(destination)}

def inventory(root):
    sources=[];code=[]
    for p in sorted((root/'data').rglob('*')):
        if not p.is_file() or p.is_symlink() or p.suffix.lower() not in SOURCE_EXTS:continue
        rel=p.relative_to(root);category=rel.parts[1] if len(rel.parts)>2 else 'data'
        if category=='annotations':continue
        sources.append({'path':rel.as_posix(),'category':category,'bytes':p.stat().st_size,'sha256':file_digest(p)})
    for folder in ('code','demo'):
        for p in sorted((root/folder).glob('*.py')):
            if '.bak' not in p.name:code.append({'path':p.relative_to(root).as_posix(),'sha256':file_digest(p)})
    for name in ('pyproject.toml','uv.lock'):
        p=root/name
        if p.is_file():code.append({'path':name,'sha256':file_digest(p)})
    originals=[s for s in sources if s['category']!='uploads']
    return {'source_files':sources,'original_document_files':len(originals),'unique_original_documents':len({s['sha256'] for s in originals}),
            'code_files':code}

def table_fingerprints(db):
    with closing(sqlite3.connect(Path(db).resolve().as_uri()+'?mode=ro',uri=True)) as con:
        con.execute('BEGIN')
        tables=[r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        fingerprints={}
        for table in sorted(tables):
            quoted='"'+table.replace('"','""')+'"'
            # Sorting digests handles arbitrary row types and preserves multiplicity.
            hashes=sorted(hashlib.sha256(repr(row).encode('utf-8')).hexdigest() for row in con.execute('SELECT * FROM '+quoted))
            fingerprints[table]={'rows':len(hashes),'sha256':hashlib.sha256(''.join(hashes).encode()).hexdigest()}
        return fingerprints

def source_traceability(root,db,report):
    """Verify referential traceability separately from truth of interpretation.
    Every emitted commitment anchor and candidate link points to the latest
    immutable batch, original file hash, exact section, quote and coding IDs.
    """
    from evaluation import source_inventory, source_file, sha
    from tracking import _readonly, _read_snapshots
    from extraction import prepare
    inv=source_inventory(root); failures=[]; sources={}; checked={'documents':0,'commitment_anchors':0,'link_pairs':0,'coding_references':0}
    with closing(_readonly(db)) as con:
        con.execute('BEGIN'); snaps={s[0]:s for s in _read_snapshots(con)}
    def need(ok,detail):
        if not ok:failures.append(detail)
        return ok
    def find_source(h):
        if h not in sources:
            if h not in inv:raise ValueError('Original document missing: '+h)
            p,raw=source_file(root,inv[h]);prep=prepare([(p.name,raw)])
            sources[h]=(prep.documents[0],{s.section_id:s for s in prep.sections},prep.pdf_diagnostics.get(prep.documents[0].document_id))
        return sources[h]
    document_checks=[]
    for d in report['documents']:
        checked['documents']+=1
        try:
            h=d['file_sha256'];new,sections,diag=find_source(h); snap=snaps[d['job_id']];batch=snap[3]
            saved=next(x for x in batch.documents if x.document_id==d['document_id'])
            same=({s.section_id:(s.source_locator,s.text) for s in batch.source_sections if s.document_id==saved.document_id}==
                  {k:(s.source_locator,s.text) for k,s in sections.items()})
            need(same and saved.file_sha256==h and snap[1]==d['revision'] and snap[4]==d['batch_sha256'],{'document':d['document_ref'],'problem':'Source text, hash or revision differs'})
            document_checks.append({'filename':d['filename'],'file_sha256':h,'stored_parser_status':saved.parser_status.value,
                'current_text_coverage_status':new.parser_status.value,'source_sections_unchanged':same,'pdf_diagnostics':diag,
                'historical_status_changed':False})
        except Exception as exc:failures.append({'document':d.get('document_ref'),'problem':str(exc)})
    def early(anchor):
        checked['commitment_anchors']+=1; e=anchor['evidence_id']; ctx={'evidence_id':e,'job_id':anchor['job_id']}
        try:
            snap=snaps[anchor['job_id']];b=snap[3];ev=next(x for x in b.evidence if x.evidence_id==e)
            doc=next(d for d in b.documents if d.document_id==ev.document_id); sec=next(s for s in b.source_sections if s.section_id==ev.section_id)
            _,orig,_=find_source(doc.file_sha256); src=orig[sec.section_id]
            need(snap[1]==anchor['revision'] and snap[4]==anchor['batch_sha256'] and b.batch_id==anchor['batch_id'] and doc.file_sha256==anchor['file_sha256'] and doc.document_id==anchor['document_id'],{**ctx,'problem':'Commitment batch/document mismatch'})
            need(ev.verbatim_quote==anchor['original_quote'] and ev.verbatim_quote in src.text and sec.text==src.text and sec.source_locator==anchor['source_locator']==src.source_locator and sha(src.text.encode())==anchor['section_sha256'],{**ctx,'problem':'Commitment quote/section mismatch'})
            lo,hi=anchor['quote_start'],anchor['quote_end']
            need(isinstance(lo,int) and isinstance(hi,int) and 0<=lo<hi<=len(ev.verbatim_quote) and ev.verbatim_quote[lo:hi]==anchor['selected_quote'],{**ctx,'problem':'Commitment subspan mismatch'})
            refs={c.coding_id:c.model_dump(mode='json') for c in b.coding if c.evidence_id==e}
            for c in anchor['coding_references']:
                checked['coding_references']+=1;need(refs.get(c['coding_id'])==c,{**ctx,'problem':'Coding reference mismatch'})
        except Exception as exc:failures.append({**ctx,'problem':str(exc)})
    for row in report['rows']:
        for a in row['source_anchors']:early(a)
        for link in row['links']:
            for p in link['pairs']:
                checked['link_pairs']+=1; a=p['later_anchor']; ctx={'link_id':link['link_id'],'commitment_id':row['commitment_id']}
                try:
                    d=a['document'];snap=snaps[d['job_id']]; b=snap[3]; ev=next(e for e in b.evidence if e.evidence_id==a['evidence']['evidence_id']); sec=next(s for s in b.source_sections if s.section_id==a['section_id']); _,orig,_=find_source(d['file_sha256']);src=orig[sec.section_id]
                    need(p['earlier_anchor'] in row['source_anchors'] and snap[1]==d['revision'] and snap[4]==d['batch_sha256'] and ev.document_id==d['document_id'] and ev.section_id==a['section_id'] and ev.model_dump(mode='json')==a['evidence'] and ev.verbatim_quote==a['original_quote'] and ev.verbatim_quote in src.text and sec.text==src.text and sec.source_locator==a['source_locator']==src.source_locator and sha(src.text.encode())==a['section_sha256'],{**ctx,'problem':'Link provenance mismatch'})
                except Exception as exc:failures.append({**ctx,'problem':str(exc)})
    return {'passed':not failures,'checked':checked,'failures':failures,'documents':document_checks,
            'limitation':'Referential source traceability only, not semantic correctness or proof of outcomes.'}


def discovery_traceability(root,db,leads):
    """Verify every retained occurrence of a deduplicated discovery lead.

    This verifies source fidelity, not whether the suggested relation is true.
    """
    from evaluation import source_inventory, source_file
    from tracking import _readonly, _read_snapshots
    from extraction import prepare
    inv=source_inventory(root); cache={}; failures=[]; count=0
    with closing(_readonly(db)) as con:
        con.execute('BEGIN');snaps={s[0]:s for s in _read_snapshots(con)}
    for cid,items in leads.items():
        for item in items:
            occurrences=item.get('source_occurrences') or [item]
            for o in occurrences:
                count+=1
                try:
                    job,rev,status,batch,_=snaps[o['job_id']]
                    doc=next(d for d in batch.documents if d.document_id==o['document_id'])
                    sec=next(s for s in batch.source_sections if s.section_id==o['section_id'])
                    if not (rev==o['revision'] and doc.file_sha256==o['file_sha256'] and sec.document_id==doc.document_id):raise ValueError('Revision/document mismatch')
                    if not (sec.source_locator==o['source_locator'] and o['quote'] in sec.text):raise ValueError('Saved quote/location mismatch')
                    if o.get('evidence_id'):
                        ev=next(e for e in batch.evidence if e.evidence_id==o['evidence_id'])
                        if not (ev.verbatim_quote==o['quote'] and ev.section_id==sec.section_id):raise ValueError('Evidence mismatch')
                    if doc.file_sha256 not in cache:
                        p,raw=source_file(root,inv[doc.file_sha256]); prep=prepare([(p.name,raw)])
                        cache[doc.file_sha256]={s.section_id:s for s in prep.sections}
                    original=cache[doc.file_sha256][sec.section_id]
                    if not (original.text==sec.text and original.source_locator==sec.source_locator and o['quote'] in original.text):raise ValueError('Original source mismatch')
                except Exception as exc:
                    failures.append({'commitment_id':cid,'job_id':o.get('job_id'),'evidence_id':o.get('evidence_id'),'problem':str(exc) or 'Source mismatch'})
    return {'passed':not failures,'leads':sum(map(len,leads.values())),'source_occurrences_checked':count,'failures':failures}
