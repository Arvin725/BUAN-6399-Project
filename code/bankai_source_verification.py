"""Independent original-source audit, read-only; never approves candidates or reading jobs."""
from pathlib import Path
from contextlib import closing
import hashlib, json, sqlite3

AUDIT=Path('docs/BANKAI_SOURCE_VERIFICATION_20261128.json')
DB=Path('output/semantic_review/product.sqlite3')

def fingerprint(db,h):
    queries=(
        ('SELECT id,issuer,path FROM document WHERE id=? ORDER BY id',),
        ('SELECT batch_id,metadata FROM disclosure WHERE document_id=? ORDER BY batch_id',),
        ("""SELECT a.id,a.block_id,a.block_sha,a.start,a.end,a.locator,a.quote,b.text,b.page
            FROM anchor a LEFT JOIN source_block b ON b.document_id=a.document_id
            AND b.block_id=a.block_id AND b.block_sha=a.block_sha
            WHERE a.document_id=? ORDER BY a.id""",),
        ("""SELECT e.detail_id,e.fact_id,e.anchor_id,d.statement,d.kind,d.modality
            FROM detail_evidence e JOIN anchor a ON a.id=e.anchor_id
            JOIN detail d ON d.id=e.detail_id WHERE a.document_id=?
            ORDER BY e.detail_id,e.fact_id,e.anchor_id""",),
    )
    rows=[[tuple(x) for x in db.execute(q[0],(h,))] for q in queries]
    if not rows[0]:raise ValueError('Document not registered')
    return hashlib.sha256(json.dumps(rows,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def source_stat(root,path):
    p=(Path(root)/path.replace(chr(92),'/')).resolve()
    if not p.is_relative_to(Path(root).resolve()) or not p.is_file():raise ValueError('Original unavailable')
    stat=p.stat()
    return {'size':stat.st_size,'mtime_ns':stat.st_mtime_ns}

def records(root, eligible_ids=None):
    """Return only current matching audit receipts. Never infer new approvals."""
    root=Path(root).resolve()
    try:
        audit=json.loads((root/AUDIT).read_text(encoding='utf8'))
        if audit.get('schema')!=1:return {}
        with closing(sqlite3.connect((root/DB).as_uri()+'?mode=ro',uri=True)) as db:
            db.execute('BEGIN')
            paths=dict(db.execute('SELECT id,path FROM document'))
            verified={}
            for h,rec in audit['documents'].items():
                if eligible_ids is not None and h not in eligible_ids:continue
                try:
                    if (h in paths and rec['original_hash']=='MATCH' and rec['accepted_original_matches']==rec['accepted_anchors']
                        and rec['stored_span_matches']==rec['anchors'] and rec['accepted_page_matches']==rec['accepted_page_applicable']
                        and rec['fingerprint']==fingerprint(db,h) and rec['local_file_stat']==source_stat(root,paths[h])):
                        verified[h]=rec
                except (OSError,ValueError,KeyError,TypeError):continue
            return verified
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):return {}

def analysis_state(row):
    """Reading status is about the current job, not migrated evidence."""
    read=row['reading']
    if read is None:return 'HISTORICAL'
    if not read['reading_complete']:
        if read['disposed_units']==0 and not any(read['read_status'].values()):return 'PLANNED'
        return 'INCOMPLETE'
    return 'READ'


def eligible(row):
    """Only surface verification for adopted results with no unfinished current reading job."""
    return analysis_state(row) in ('HISTORICAL','READ') and row['accepted_details']>0


def presentation(row,rec,t):
    phase=analysis_state(row)
    if phase=='PLANNED':
        note=t('已建立閱讀規劃，本輪尚未處理閱讀單元。','Reading plan saved; no reading units processed in this run.')
        if row['accepted_details']:note=t('已有歷史匯入成果；本輪尚未開始分析。','Previously imported results exist; this reading run has not started.')
        return t('尚未開始本輪分析','Current analysis not started'),note
    if phase=='INCOMPLETE':
        return t('分析尚未完成','Analysis incomplete'),t('本輪閱讀尚未完成；已採用成果仍保留。','Current reading is incomplete; previously accepted results remain available.')
    if not row['accepted_details']:
        return t('無已採用引用','No accepted excerpts'),''
    if not rec or not rec.get('accepted_anchors'):
        return t('引用待核對','Excerpts not verified'),t('目前沒有符合此證據版本的核對紀錄。','No matching verification record for this evidence version.')
    n=rec['accepted_anchors']
    return t('已採用引用已核對','Accepted excerpts verified'),t(f'已比對 {n}/{n} 筆已採用引用。',f'{n}/{n} accepted source excerpts matched.')
