"""Read-only product evidence preview, not production or formal research approval.
Uses the existing historical reviewed subset and explicit source-review decisions
on immutable workspace cards. No model dispatch or independent extraction engine.
"""
from __future__ import annotations
import argparse, collections, hashlib, json, sqlite3, tempfile, zipfile
from pathlib import Path
from contextlib import closing
import semantic_documents as w
import semantic_incremental as i

LEDGER='APP_PRODUCT_SOURCE_REVIEW.json'
NEW='BankAI_App_New_Document_Results.zip'


def ledger(root):
    return json.loads((Path(root)/w.EVIDENCE/LEDGER).read_text(encoding='utf-8'))


# Compatibility export; source verification belongs to the document workspace.
source_review_audit=w.source_review_audit


def _read_workspace(root):
    path=w.database(root)
    if not path.is_file():raise ValueError('Document workspace not installed')
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Workspace links invalid')
        documents={h:dict(sha=h,bank=bank,source_name=name,result_sha=sig,artifact=artifact,**json.loads(payload)) for h,bank,name,sig,artifact,payload in db.execute('SELECT * FROM document')}
        receipts={pid:sig for pid,sig in db.execute('SELECT id,wire_sha FROM receipt')}
    return documents,receipts


def project(root):
    """One view over existing evidence and stored new-document cards. No writes.
    The ledger explicitly records developer source review; no auto-merge or
    inference of relationship from matching labels or shared source.
    """
    root=Path(root).resolve();review=ledger(root);docs,receipts=_read_workspace(root)
    if review['reviewer_type']!='AI_DEVELOPER_SOURCE_REVIEW':raise ValueError('Invalid review type')
    oldpath=root/i.e.OUTPUT
    if i.sha_file(oldpath)!=review['historical_review_sha256']:raise ValueError('Historical review differs')
    old=json.loads(oldpath.read_text(encoding='utf-8'))
    if old['status']!='DEVELOPER_REVIEWED_PRODUCT_SUBSET_NOT_APPROVED':raise ValueError('Unexpected historical review state')
    programs={(p['bank'],p['program']):dict(p,details=[dict(v,review_origin='HISTORICAL_REVIEW') for v in p['details']]) for p in old['programs']}
    # Resolve historical links and names against the existing immutable source registry.
    urls={}; inventory={}
    with closing(sqlite3.connect((root/i.r.u.TARGET).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        for h,bank in db.execute('SELECT id,issuer FROM document'):
            inventory[h]=bank
        for h,meta in db.execute('SELECT document_id,metadata FROM disclosure'):
            m=json.loads(meta);urls[h]=m.get('source_url') or m.get('url')
    for h,d in docs.items():
        if h in inventory and inventory[h]!=d['bank']:raise ValueError('Document bank differs across stores')
        if d['report']['status']=='NEW_DOCUMENT_PROPOSALS_NOT_APPROVED':
            if i.sha_file(root/d['artifact'])!=d['result_sha']:raise ValueError('Saved document result differs')
            inventory[h]=d['bank']
    applied=set();verified_docs=[]
    for entry in review['documents']:
        h=entry['source_sha'];d=docs.get(h)
        if not d or d['result_sha']!=entry['result_sha256'] or i.sha_file(root/d['artifact'])!=entry['result_sha256']:raise ValueError('Reviewed document differs from saved workspace; do not rerun')
        archived=root/w.EVIDENCE/entry['file']
        if i.sha_file(archived)!=entry['result_sha256']:raise ValueError('Archived original result differs')
        with zipfile.ZipFile(archived) as z:
            r=w.json_read(z,'summary.json');cfg=w.json_read(z,'run.json')
            for a in r['attempts']:
                if receipts.get(a['provider_response_id'])!=a['request_sha256']:raise ValueError('Workspace paid receipt missing')
            if cfg['source_sha']!=h or i.digest(d['source'])!=cfg['source_index_sha']:raise ValueError('Workspace source index differs')
        urls[h]=d['source'].get('source_url')
        cc={c['id']:c for c in d['report']['cards']};blocks={b['id']:b for b in d['source']['blocks']}
        for item in entry['details']:
            cid=item['card_id'];c=cc.get(cid)
            if not c or c['bank']!=entry['bank'] or i.digest(c)!=item['card_sha256'] or cid in applied or cid in entry.get('excluded_metadata_cards',[]):raise ValueError('Reviewed card differs or repeated')
            for ev in c['evidence']:
                b=blocks[ev['block_id']]
                if b['text'][ev['start']:ev['end']]!=ev['quote'] or ev['document']!=h:raise ValueError('Reviewed quote differs')
            applied.add(cid);key=(entry['bank'],entry['program']);p=programs.setdefault(key,dict(bank=key[0],program=key[1],details=[],links=[],earlier_detail_ids_with_followup=[],has_program_progress=False))
            p['details'].append(dict(id=cid,statement=item['statement_en'],statement_zh=item['statement_zh'],kind=item['kind'],modality=c['modality'],evidence=c['evidence'],review_origin='NEW_DOCUMENT_DEVELOPER_REVIEW'))
        verified_docs.append(h)
    for p in programs.values():
        # Only the already reviewed historical direct links are counted. The new
        # factual disclosures are not a new approved cross-document match.
        for v in p['details']:
            v['evidence']=[dict(ev,source_url=urls.get(ev['document'])) for ev in v['evidence']]
        p['details'].sort(key=lambda v: min(((ev.get('publication') or {}).get('earliest') or (str(ev.get('fiscal_year')) if ev.get('fiscal_year') else '9999')) for ev in v['evidence']))
    return dict(programs=list(programs.values()),reviewed_new_documents=verified_docs,unreviewed_new_documents=sorted(set(docs)-set(verified_docs)),status='REVIEWED_SUBSET_NOT_PRODUCTION',analyzed_documents=inventory)


def registry_project(root):
    """Presentation adapter over the canonical product registry; strictly read-only.

    This is not an alternate evidence store.  Source-document dates are disclosure
    metadata, not event dates. Never fall back to the frozen preview on failure.
    """
    import semantic_product_store as product
    root=Path(root).resolve();path=root/product.AREA
    if not path.is_file():raise ValueError('Canonical product registry not installed')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN')
        if not db.execute("SELECT 1 FROM reviewed_migration").fetchone():raise ValueError('Reviewed baseline not migrated')
        inventory={r['id']:r['issuer'] for r in db.execute('SELECT id,issuer FROM document')}
        disclosures=collections.defaultdict(list)
        for r in db.execute('SELECT document_id,metadata FROM disclosure ORDER BY document_id,batch_id'):
            disclosures[r['document_id']].append(json.loads(r['metadata']))
        def one(h,k):
            values=[x[k] for x in disclosures[h] if x.get(k) is not None]
            return values[0] if values and all(x==values[0] for x in values) else None
        programs=[]
        for i in product.product_records(db):
            details=[]
            for d in i['details']:
                # Fail closed if a detail has an evidence member without the
                # accepted product disposition; do not count candidates as facts.
                if db.execute("""SELECT 1 FROM detail_evidence e LEFT JOIN integration_decision s ON s.fact_id=e.fact_id
                       WHERE e.detail_id=? AND (s.status IS NULL OR s.status<>'ACCEPTED')""",(d['id'],)).fetchone():
                    raise ValueError('Product detail contains unaccepted evidence')
                evidence=[]
                for a in d['evidence']:
                    h=a['document_id'];block=db.execute('SELECT text FROM source_block WHERE document_id=? AND block_id=? AND block_sha=?',(h,a['block_id'],a['block_sha'])).fetchone()
                    if not block or block[0][a['start']:a['end']]!=a['quote']:raise ValueError('Product evidence span differs')
                    pub=one(h,'publication');year=product.store._annual_year(db,h)
                    evidence.append(dict(document=h,source=one(h,'source_name') or Path(a['source_path'].replace('\\','/')).name,
                        locator=a['locator'],quote=a['quote'],publication=pub,fiscal_year=year,source_url=one(h,'source_url')))
                # Preserve a reviewed translation only when present in the canonical
                # migration provenance; never synthesize a translation in this UI.
                row=db.execute('SELECT payload FROM reviewed_detail WHERE detail_id=?',(d['id'],)).fetchone()
                original=json.loads(row[0])['reviewed_detail'] if row else {}
                details.append(dict(id=d['id'],statement=d['statement'],statement_zh=original.get('statement_zh') or d['statement'],
                    kind=d['kind'],modality=d['modality'],evidence=evidence,review_origin='MIGRATED_SOURCE_REVIEW' if row else 'PRODUCT_SOURCE_REVIEW'))
            links=[]
            for l in i['links']:
                if l['origin']=='MIGRATED_SOURCE_REVIEW':
                    reason=json.loads(l['provenance']).get('reason','')
                elif l['origin']=='STRICT_FOLLOWUP':
                    row=db.execute('SELECT reason FROM decision WHERE id=?',(l['provenance'],)).fetchone()
                    if not row:raise ValueError('Missing follow-up decision')
                    reason=row[0]
                else:raise ValueError('Unknown relation provenance')
                links.append(dict(earlier_id=l['earlier_id'],later_id=l['later_id'],relation=l['relation'],reason=reason,origin=l['origin']))
            details.sort(key=lambda d:min((str((a.get('publication') or {}).get('earliest') or a.get('fiscal_year') or '9999') for a in d['evidence']),default='9999'))
            programs.append(dict(bank=i['issuer'],program=i['name'],details=details,links=links,
                has_program_progress=any(l['relation'] in ('DETAIL_FOLLOWUP','PROGRAM_PROGRESS') for l in links)))
        pending=sorted({r[0] for r in db.execute("""SELECT DISTINCT a.document_id FROM candidate_input c JOIN fact_anchor f ON f.fact_id=c.fact_id
            JOIN anchor a ON a.id=f.anchor_id LEFT JOIN integration_decision s ON s.fact_id=c.fact_id
            WHERE s.status='PENDING' OR (s.status IS NULL AND c.input_status<>'EXCLUDE')""")})
        # Document Library uses the same read snapshot and evidence population.
        from semantic_product_reader import status as read_status
        from semantic_release_readiness import document_queue
        used=collections.defaultdict(set)
        for program in programs:
            for detail in program['details']:
                for ev in detail['evidence']:used[ev['document']].add(detail['id'])
        jobs={r[0] for r in db.execute('SELECT document_id FROM product_read_job')}
        catalog=[]
        for row in db.execute('SELECT id,issuer,path FROM document ORDER BY issuer,path,id'):
            h=row['id']; reading=read_status(db,h,include_page_diagnostics=True) if h in jobs else None
            catalog.append(dict(document=h,bank=row['issuer'],name=one(h,'source_name') or Path(row['path'].replace('\\','/')).name, path=row['path'],
                publication=one(h,'publication'),fiscal_year=product.store._annual_year(db,h),source_url=one(h,'source_url'),
                accepted_details=len(used[h]),pending=h in pending,reading=reading,
                candidate_queue=document_queue(db,h) if reading is not None else None))
        v=dict(programs=programs,analyzed_documents=inventory,unreviewed_new_documents=pending,catalog=catalog,status='ACCEPTED_PRODUCT_REGISTRY')
        for bank in ['ALL',*sorted(set(inventory.values()))]:
            m=product.product_metrics(db,None if bank=='ALL' else bank)
            expected={k:m[z] for k,z in [('documents','source_documents'),('programs','initiatives'),('followed_programs','followed_initiatives'),('details','details'),('followed_details','followed_details'),('analyzed','imported_documents')]}
            if counts(v,bank)!=expected:raise ValueError('Registry view and canonical metrics differ')
        return v


BANK_LABELS={'Bank_of_America':'Bank of America','US_Bancorp':'U.S. Bancorp','Wells_Fargo':'Wells Fargo','Citi':'Citigroup'}


def counts(v,bank='ALL'):
    """One reviewed population for all five cards; document processing coverage separate.
    Recompute from displayed records and accepted direct/progress links, not cached totals.
    """
    programs=[p for p in v['programs'] if bank=='ALL' or p['bank']==bank]
    docs=set();details=set();direct=set();followed=set();keys=set()
    for p in programs:
        key=(p['bank'],p['program'])
        if key in keys:raise ValueError('Repeated reviewed program')
        keys.add(key);ids={d['id'] for d in p['details']}
        if len(ids)!=len(p['details']) or ids&details:raise ValueError('Repeated reviewed detail')
        details.update(ids)
        for d in p['details']:
            if not d['evidence']:raise ValueError('Reviewed detail lacks source')
            for ev in d['evidence']:
                h=ev['document']
                if v['analyzed_documents'].get(h)!=p['bank']:raise ValueError('Reviewed source outside document scope')
                docs.add(h)
        for l in p['links']:
            if l['earlier_id'] not in ids or l['later_id'] not in ids or l['earlier_id']==l['later_id']:raise ValueError('Invalid reviewed relationship endpoints')
            if l['relation']=='DETAIL_FOLLOWUP':direct.add(l['earlier_id'])
            if l['relation'] in ('DETAIL_FOLLOWUP','PROGRAM_PROGRESS'):followed.add(key)
    analyzed={h for h,b in v['analyzed_documents'].items() if bank=='ALL' or b==bank}
    return dict(documents=len(docs),programs=len(keys),followed_programs=len(followed),details=len(details),followed_details=len(direct),analyzed=len(analyzed))


def bank_filter(st,lang,v):
    from research_archive import localized_select
    banks=sorted(set(v['analyzed_documents'].values()))
    t=lambda zh,en:zh if lang=='zh' else en
    from prism_zh_tw import bank_label
    return localized_select(st,t('銀行','Bank'),['ALL',*banks],lang=lang,key='reviewed_product_bank',format_func=lambda k:t('全部銀行','All banks') if k=='ALL' else bank_label(k,BANK_LABELS.get(k,k),lang))


def scope_caption(st,lang,v,bank):
    t=lambda zh,en:zh if lang=='zh' else en
    n=counts(v,bank)
    if v.get('status')=='ACCEPTED_PRODUCT_REGISTRY':
        st.caption(t(f"已匯入 {n['analyzed']} 份文件（不代表均已完整分析）；以下是已核准的產品 AI 資訊，並非正式研究樣本。",f"{n['analyzed']} documents imported (not necessarily fully analyzed). Accepted product AI evidence only, not formal study samples."))
    else:
        st.caption(t(f"已處理 {n['analyzed']} 份文件（含部分完成）；以下僅統計已核對的 AI 資料子集，並非完整研究結果。",f"{n['analyzed']} documents processed (including partial analyses). Figures below cover only the reviewed AI subset, not the full study."))


def followup_showcase(v, bank='ALL'):
    """Verified relationships only; not a coverage denominator or new approval."""
    counts(v, bank)  # Keep canonical evidence and endpoint checks.
    cases=[]; earlier=set(); later=set(); direct_count=0; progress_count=0
    for p in v['programs']:
        if bank!='ALL' and p['bank']!=bank: continue
        links=[l for l in p['links'] if l['relation'] in ('DETAIL_FOLLOWUP','PROGRAM_PROGRESS')]
        if not links: continue
        cases.append(dict(program=p,links=links))
        for l in links:
            if l['relation']=='DETAIL_FOLLOWUP':
                earlier.add(l['earlier_id']); later.add(l['later_id']); direct_count+=1
            else: progress_count+=1
    return dict(cases=cases, earlier=len(earlier), later=len(later), direct=direct_count, progress=progress_count)


def render_followup_showcase(st,lang,v,bank):
    t=lambda zh,en:zh if lang=='zh' else en
    n=counts(v,bank); f=followup_showcase(v,bank)
    from bankai_results_view import CSS, evidence_atlas_html
    st.html(CSS)
    if not f['cases']:
        st.info(t('此銀行目前沒有已核准的後續關係。','No approved follow-up relationships for this bank.'));return
    st.subheader(t('追蹤案例','Evidence spotlight'))
    # Sort by available verified links, not invented performance scores.
    cases=sorted(f['cases'],key=lambda c:(-len(c['links']),c['program']['bank'],c['program']['program']))
    labels=[BANK_LABELS.get(c['program']['bank'],c['program']['bank'])+' · '+c['program']['program'] for c in cases]
    from research_archive import localized_select
    choose_case,choose_pair=st.columns([1,2],gap='medium')
    with choose_case:
        index=localized_select(st,t('選擇已追蹤計畫','Select a tracked initiative'),list(range(len(cases))),key='verified_showcase_case_'+bank,lang=lang,format_func=lambda k:labels[k])
    if index is None:return
    case=cases[index]; by={d['id']:d for d in case['program']['details']}
    from bankai_results_view import render_evidence_pair, _statement
    links=case['links']
    with choose_pair:
        ix=localized_select(st,t('選擇後續關係','Choose an evidence pair'),list(range(len(links))),key='dashboard_pair_'+bank+'_'+str(index),lang=lang,format_func=lambda i:f'{i+1:02d} · '+_statement(by[links[i]['later_id']],lang)[:100])
    l=links[ix]
    render_evidence_pair(st,lang,by[l['earlier_id']],by[l['later_id']],l,program=case['program']['program'],bank=BANK_LABELS.get(case['program']['bank'],case['program']['bank']))

    st.subheader(t('已驗證的追蹤成果','Verified follow-up evidence'))
    st.caption(t('僅展示已有核准後續關係的案例，不代表整體追蹤率。','Cases with approved follow-up relationships only; not an overall coverage rate.'))
    st.html(evidence_atlas_html(f['cases'],BANK_LABELS,lang))
    with st.expander(t('完整資料清冊與統計口徑','Full inventory & counting notes')):
        st.caption(t(f"直接後續關係涉及 {f['earlier']} 項較早細節及 {f['later']} 項較後細節（各自去重）。完整清冊：{n['programs']} 個 AI 計畫、{n['details']} 項已核對細節；其中 {n['followed_programs']} 個計畫及 {n['followed_details']} 項較早細節具有後續證據。",f"Direct links connect {f['earlier']} distinct earlier details with {f['later']} distinct later details. Full inventory: {n['programs']} AI initiatives and {n['details']} reviewed details; {n['followed_programs']} initiatives and {n['followed_details']} earlier details have follow-up evidence."))


def render_dashboard(st,lang,root,*,canonical=False):
    from research_archive import render_dashboard_metrics
    from ui_pages import action
    t=lambda zh,en:zh if lang=='zh' else en
    v=registry_project(root) if canonical else project(root);b=bank_filter(st,lang,v)
    if not canonical:scope_caption(st,lang,v,b)
    names=[t('已核對來源文件','Reviewed source documents'),t('已核對 AI 計畫','Reviewed AI initiatives'),t('具有後續證據的計畫','Initiatives with follow-up evidence'),t('已核對計畫細節','Reviewed initiative details'),t('具有後續證據的細節','Details with follow-up evidence')]
    fields=['documents','programs','followed_programs','details','followed_details']
    help_texts=[t('此檢視中至少一項已核對細節的不同原始文件。','Distinct documents supporting at least one displayed reviewed detail.'),t('此檢視中的不同 AI 計畫或具體用途。','Distinct AI programs or specific uses in this view.'),t('具有已核對的直接後續或計畫層級實際進展。','Programs with a reviewed direct follow-up or actual program-level progress.'),t('此檢視中的不重複已核對細節。','Distinct reviewed details in this view.'),t('具有已核對直接後續的較早細節，每項僅計一次。','Distinct earlier details with reviewed direct follow-up, counted once.')]
    n=counts(v,b)
    if canonical:
        render_followup_showcase(st,lang,v,b)
    else:
        render_dashboard_metrics(st,names,[n[k] for k in fields],help_texts)
    left,right=st.columns(2)
    with left:action(st,t('分析新文件','Analyze new documents'),'analyze','reviewed_dashboard_analyze',primary=True)
    with right:action(st,t('查看研究結果','Explore research results'),'results','reviewed_dashboard_results',**({} if canonical else {'research_lane_product_results' if (Path(root)/'output/semantic_review/product.sqlite3').is_file() else 'research_lane_v5_results':'reviewed_timeline'}))
    rows=[]
    for bank in sorted(set(v['analyzed_documents'].values())):
        if b!='ALL' and b!=bank:continue
        m=counts(v,bank);rows.append({t('銀行','Bank'):BANK_LABELS.get(bank,bank),(t('已匯入文件','Imported documents') if canonical else t('已處理文件','Processed documents')):m['analyzed'],**{label:m[k] for label,k in zip(names,fields)}})
    st.dataframe(rows,hide_index=True,width='stretch')


def render(st,lang,root,*,canonical=False):
    if canonical:
        from bankai_prism import render_insights
        return render_insights(st,lang,root)
    t=lambda zh,en:zh if lang=='zh' else en
    v=registry_project(root) if canonical else project(root);st.subheader(t('已核對的計畫歷程','Reviewed program timelines'))
    b=bank_filter(st,lang,v);scope_caption(st,lang,v,b)
    n=counts(v,b)
    st.caption(t(f"{n['programs']} 個計畫 · {n['details']} 項細節 · {n['followed_details']} 項有直接後續證據",f"{n['programs']} initiatives · {n['details']} details · {n['followed_details']} with direct follow-up"))
    labels=BANK_LABELS

    for p in v['programs']:
        if b!='ALL' and p['bank']!=b:continue
        with st.expander(labels.get(p['bank'],p['bank'])+' · '+p['program'],expanded=False):
            st.caption(t('有已核對的後續證據' if p['has_program_progress'] else '目前為計畫揭露，尚無已核對的後續成果','Reviewed follow-up available' if p['has_program_progress'] else 'Program disclosures; no reviewed follow-up yet'))
            by={x['id']:x for x in p['details']}
            for x in p['details']:
                first=x['evidence'][0];date=(first.get('publication') or {}).get('earliest') or first.get('fiscal_year') or t('日期待確認','Date unconfirmed')
                st.caption((t('揭露／報告：','Disclosure / report: ') if canonical else '')+str(date)+' · '+(t('規劃／預期','Planned / prospective') if x['modality']=='PROSPECTIVE' else t('已揭露資訊','Reported information')))
                st.write(x.get('statement_zh',x['statement']) if lang=='zh' else x['statement'])
                if st.checkbox(t('查看原始來源','Show original source'),key='preview_source_'+x['id']):
                    for ev in x['evidence']:
                        when=(ev.get('publication') or {}).get('earliest') or ev.get('fiscal_year') or t('日期待確認','Date unconfirmed')
                        st.caption(labels.get(p['bank'],p['bank'])+' · '+ev['source']+' · '+str(when)+' · '+ev['locator']);st.write(ev['quote'])
                        if ev.get('source_url'):st.write(ev['source_url'])
            direct=[l for l in p['links'] if l['relation']=='DETAIL_FOLLOWUP']
            progress=[l for l in p['links'] if l['relation']=='PROGRAM_PROGRESS']
            if direct:
                st.markdown('**'+t('已核對的直接後續關係','Reviewed direct follow-up')+'**')
                for l in direct:
                    st.write(by[l['earlier_id']]['statement']+' → '+by[l['later_id']]['statement']);st.caption(l['reason'])
            if progress:
                st.markdown('**'+t('已核對的計畫層級進展','Reviewed program-level progress')+'**')
                for l in progress:
                    st.write(by[l['earlier_id']]['statement']+' → '+by[l['later_id']]['statement']);st.caption(l['reason'])
    if v['unreviewed_new_documents']:st.caption(t('仍有候選資訊待核對，未計入上述成果。','Unreviewed candidates remain and are not included in the results.') if canonical else t('其他新文件仍保留待核對資料。','Other new documents remain available as review proposals.'))


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--verify-installed',action='store_true');ap.add_argument('--archive-reviewed',action='store_true');args=ap.parse_args();root=Path(__file__).resolve().parents[1]
    if not args.verify_installed:ap.error('Use --verify-installed; no API calls')
    with i.worker_lock(root/w.AREA/'workspace'):
        audit=source_review_audit(root/w.EVIDENCE/NEW);v=project(root)
        reviewed=next(x for x in ledger(root)['documents'] if x['file']==NEW)
        if audit['metadata_cards']!=reviewed['excluded_metadata_cards']:raise ValueError('Print metadata review differs; no automatic promotion')
        hist,_,_,_=w.combined_history(root)
        if len(hist)<audit['total_receipts']:raise ValueError('Paid history incomplete')
        print('Reviewed preview:',len(v['programs']),'programs in reviewed subset,',len(v['reviewed_new_documents']),'reviewed new documents,',len(hist),'paid receipts. No API calls.')
        print('Citi original paid responses replayed:',audit['receipt_count'],'; print metadata blocks:',len(audit['metadata_blocks']))
        if args.archive_reviewed:i.p.old.archive_retired(root,additional={NEW:audit['result_sha']})
    print('Reviewed dashboard:',json.dumps(counts(v),sort_keys=True));print('Original workspace and production data unchanged. Preview is not production approval.')
if __name__=='__main__':main()
