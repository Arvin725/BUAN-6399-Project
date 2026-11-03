#!/usr/bin/env python3
"""Read-only research views and guarded local analysis orchestration.

This file does not modify the tested extractor, phase2 implementation, review
ledger, or sqlite importer. API requests require an explicit user action.
"""
from __future__ import annotations

import csv
import os
import re
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

import review_store as rs

PROJECT=Path(__file__).resolve().parents[1]
DB=PROJECT/'output'/'research.sqlite3'
SUFFIXES={'.pdf','.html','.htm','.mhtml','.mht'}
PILOTS={'WF_FARGO_ASSISTANT','BAC_CASHPRO_CHAT','CITI_DIRECT_COMMERCIAL','CITI_TOKEN_SERVICES','USB_AVVANCE'}
BANK_FOR={
 'WF_FARGO_ASSISTANT':'Wells_Fargo', 'BAC_CASHPRO_CHAT':'Bank_of_America',
 'CITI_DIRECT_COMMERCIAL':'Citi', 'CITI_TOKEN_SERVICES':'Citi',
 'USB_AVVANCE':'US_Bancorp'
}


def inventory(db:Path=DB)->list[dict]:
    """Show all initiatives with evidence, including those without AI claims."""
    with closing(rs.open_db(db)) as con:
        rows=con.execute('''
        SELECT e.initiative_id,d.bank,
          COUNT(*) AS evidence_count,COUNT(DISTINCT e.document) AS document_count
        FROM evidence e JOIN documents d ON d.document=e.document
        GROUP BY e.initiative_id,d.bank ORDER BY d.bank,e.initiative_id''').fetchall()
    claims=rs.list_claims(db)
    matches=rs.list_matches(db)
    cc=defaultdict(Counter)
    mm=defaultdict(Counter)
    for c in claims: cc[c['initiative_id']][c['review_status']]+=1
    for m in matches: mm[m['initiative_id']][m['review_status']]+=1
    out=[]
    for row in rows:
        iid=row['initiative_id']; n=cc[iid]
        out.append(dict(initiative_id=iid,bank=row['bank'],documents=row['document_count'],evidence=row['evidence_count'],
            claims=sum(n.values()),approved=n['APPROVED'],pending=n['PENDING_HUMAN_REVIEW'],
            approved_matches=mm[iid]['APPROVED'],analyzable=iid in PILOTS,
            status='Not analyzed' if not sum(n.values()) else ('Pending review' if n['PENDING_HUMAN_REVIEW'] else 'Reviewed')))
    return out


def evidence_docs(initiative:str,db:Path=DB)->list[dict]:
    with closing(rs.open_db(db)) as con:
        rows=con.execute('''SELECT d.document,d.publication_date,d.extraction_status,
          COUNT(*) AS evidence_count FROM evidence e JOIN documents d ON e.document=d.document
          WHERE e.initiative_id=? GROUP BY d.document,d.publication_date,d.extraction_status
          ORDER BY d.publication_date,d.document''',(initiative,)).fetchall()
        return [dict(row) for row in rows]


def all_source_docs(db:Path=DB)->list[dict]:
    """List each imported source once, including documents with no evidence.

    An initiative can appear in several source documents, and a single
    document can mention multiple initiatives. Do not count the same
    document once per initiative in the global inventory.
    """
    with closing(rs.open_db(db)) as con:
        rows=con.execute("""
            SELECT d.bank, d.document, d.publication_date, d.extraction_status,
                   COUNT(e.evidence_id) AS evidence_count,
                   GROUP_CONCAT(DISTINCT e.initiative_id) AS initiatives
            FROM documents AS d
            LEFT JOIN evidence AS e ON e.document = d.document
            GROUP BY d.document
            ORDER BY d.bank, d.publication_date, d.document
        """).fetchall()
        return [dict(row) for row in rows]


def approved_view(initiative:str|None,db:Path=DB)->tuple[list[dict],list[dict]]:
    claims=[c for c in rs.list_claims(db,initiative) if c['review_status']=='APPROVED']
    valid={c['claim_id'] for c in claims}
    matches=[m for m in rs.list_matches(db,initiative) if m['review_status']=='APPROVED'
             and m['baseline_claim_id'] in valid and m['followup_claim_id'] in valid]
    return claims,matches


def _run(*args:str,timeout:int=240)->str:
    result=subprocess.run([sys.executable,*args],cwd=str(PROJECT),capture_output=True,text=True,errors='replace',timeout=timeout)
    if result.returncode:
        # The processes intentionally do not print credentials, but do not include
        # exception internals in the public-facing UI on failure.
        raise RuntimeError(f"Command failed ({Path(args[0]).name}, exit {result.returncode}). Check terminal logs before retrying.")
    return result.stdout[-10000:]


def sync()->str:
    _run('code/database.py','audit')
    a=_run('code/database.py','sync','--apply')
    b=_run('code/database.py','verify')
    return a+'\n'+b


def ingest_files(initiative:str,uploads:list[tuple[str,bytes]])->list[str]:
    """Store new documents without overwriting existing ones. No API calls."""
    if initiative not in BANK_FOR: raise ValueError('The bank/initiative is not in the supported pilot set.')
    target=PROJECT/'data'/BANK_FOR[initiative]
    target.mkdir(parents=True,exist_ok=True)
    result=[]
    for name,body in uploads:
        ext=Path(name).suffix.lower()
        if ext not in SUFFIXES: raise ValueError('Only PDF, HTML and MHTML are supported.')
        if not body or len(body)>20*1024*1024: raise ValueError('Upload must be nonempty and at most 20 MB per document.')
        if ext=='.pdf' and not body.startswith(b'%PDF-'): raise ValueError('Invalid PDF header.')
        safe=re.sub(r'[^a-zA-Z0-9._-]+','_',Path(name).stem)[:85].strip('._') or 'document'
        import hashlib
        stamp=hashlib.sha256(body).hexdigest()[:12]
        destination=target/f'{safe}_{stamp}{ext}'
        if destination.exists():
            if destination.read_bytes()!=body: raise ValueError('Hash filename collision; upload not saved.')
        else:
            destination.write_bytes(body)
        result.append(destination.relative_to(PROJECT).as_posix())
    return result


def process(initiative:str,refresh:bool=False,max_groups:int=2,parse:bool=True)->str:
    if initiative not in PILOTS: raise ValueError('This initiative is not yet supported by the Phase 2 extractor.')
    if not 1<=max_groups<=3: raise ValueError('Maximum 3 API document groups per interactive run.')
    logs=[]
    if parse:
        logs.append('PHASE 1\n'+_run('code/extract.py',timeout=180))
    cmd=['code/phase2.py','extract','--initiative',initiative,'--max-groups',str(max_groups)]
    if refresh:cmd.append('--refresh')
    logs.append('PHASE 2 (API)\n'+_run(*cmd,timeout=400))
    logs.append('SQLITE\n'+sync())
    return '\n\n'.join(logs)


def history_counts(db:Path=DB)->dict:
    all_ =inventory(db)
    return {'initiative_count':len(all_),'documents':sum(x['documents'] for x in all_),
            'evidence':sum(x['evidence'] for x in all_),
            'analyzed':sum(x['claims']>0 for x in all_)}


def match_approved(initiative:str,db:Path=DB)->str:
    """Run paid AI matching using the effective review snapshot, never fake approvals.

    Only append newly generated PENDING matches to the original CSV, leaving
    preexisting rows and original CSV review statuses exactly untouched.
    """
    import tempfile
    import shutil
    from datetime import datetime,timezone
    if initiative not in PILOTS: raise ValueError('The initiative is not supported by matching.')
    approved=[c for c in rs.list_claims(db,initiative) if c['review_status']=='APPROVED']
    if len(approved)<2:
        return 'No AI matching attempted: at least two approved claims are required.'
    matches_path=PROJECT/'output'/'ai_matches.csv'
    if not matches_path.is_file(): raise ValueError('Missing ai_matches.csv. Run database sync to inspect project files.')
    with tempfile.TemporaryDirectory(prefix='buan6399_match_') as temp:
        tmp=Path(temp)
        claims_file=tmp/'claims.csv'; matches_file=tmp/'matches.csv'
        claims_file.write_bytes(rs.export_csv(db,'claim'))
        matches_file.write_bytes(rs.export_csv(db,'match'))
        logs=_run('code/phase2.py','match','--initiative',initiative,
                  '--claims',str(claims_file),'--matches',str(matches_file),
                  '--max-groups','1',timeout=400)
        with matches_path.open('r',newline='',encoding='utf-8-sig') as src:
            old_reader=csv.DictReader(src); cols=old_reader.fieldnames or []
            old_rows=list(old_reader)
        with matches_file.open('r',newline='',encoding='utf-8-sig') as src:
            produced=list(csv.DictReader(src))
        seen={r['match_id'] for r in old_rows}
        novel=[]
        for r in produced:
            if r.get('match_id') not in seen:
                if r.get('review_status') != 'PENDING_HUMAN_REVIEW':
                    raise ValueError('Unexpected reviewed status on a new match.')
                novel.append({k:r.get(k,'') for k in cols})
                seen.add(r['match_id'])
        if not novel:
            return logs+'\nNo new AI matching candidates were found.'
        # Crash-safe backup. Do not mutate the imported review events.
        backup=matches_path.with_suffix('.before-app-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.csv')
        shutil.copy2(matches_path,backup)
        replacement=tmp/'combined.csv'
        with replacement.open('w',newline='',encoding='utf-8') as dst:
            writer=csv.DictWriter(dst,fieldnames=cols,extrasaction='ignore')
            writer.writeheader();writer.writerows(old_rows+novel)
        os.replace(replacement,matches_path)
        return logs+f'\n{len(novel)} new preliminary match(es) saved. Backup: {backup.name}\n'+sync()
