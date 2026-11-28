"""Development cases on real retained source bytes. No production labels/answers.

IDs below identify test specimens only; production code never uses these names or IDs.
The fixtures express developer-reviewed semantics, not measured LLM accuracy.
"""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
import json
import shutil

from initiative_store import (open_store, import_snapshot, add_initiative, add_feature,
    add_detail, add_followup, raw_anchors, context_anchor, context_blocks, metrics)

ROOT=Path(__file__).resolve().parents[1]
ACTOR='Development source review (not independent)'

class ProductStoreRealCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.path=Path(cls.tmp.name)/'base.sqlite3'
        with closing(open_store(cls.path)) as db:
            cls.imported=import_snapshot(db,ROOT)
            # An independent repeat of the same imported batch cannot multiply facts.
            before=db.execute('SELECT COUNT(*) FROM source_block').fetchone()[0]
            import_snapshot(db,ROOT)
            cls.blocks=before
            assert db.execute('SELECT COUNT(*) FROM source_block').fetchone()[0]==before

    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()

    def setUp(self):
        self.db=open_store()
        with closing(sqlite3.connect(self.path)) as base: base.backup(self.db)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')

    def tearDown(self): self.db.close()

    def ev(self,f): return raw_anchors(self.db,f)
    def ctx(self,f,contains):
        blocks=context_blocks(self.db,f)
        hits=[b for b in blocks if contains in b['text']]
        self.assertEqual(len(hits),1,contains)
        b=hits[0]
        return context_anchor(self.db,b['document_id'],b['block_id'])

    def detail(self,ident,i,f,kind,modality,text,**kw):
        ev=self.ev(f)+kw.pop('extra',[])
        add_detail(self.db,ident,i,kind,modality,text,[f],actor=ACTOR,reason='Read exact source and scoped context.',evidence=ev,**kw)

    def link(self,a,b,kind,fa,fb):
        add_followup(self.db,a,b,kind,actor=ACTOR,reason='Reviewed chronology and matching scope.',evidence=self.ev(fa)+self.ev(fb))

    def fargo(self):
        f1='r2f_df042765d609f800d29c'; f2='r2f_6305fd8a6251e994ac6e'; usage='r2f_0dd9c8f1abe305643c56'
        # The press release headline is outside the narrow fact excerpt; get it
        # from the actual imported source, not a hardcoded product classifier.
        h=self.db.execute('SELECT a.document_id FROM anchor a JOIN fact_anchor f ON a.id=f.anchor_id WHERE f.fact_id=?',(f1,)).fetchone()[0]
        head=context_anchor(self.db,h,'r2b_3528d8d46176fb7cf6a502f5')
        add_initiative(self.db,'fargo','Wells_Fargo','Fargo','AI',actor=ACTOR,reason='2022 press release explicitly identifies AI-powered virtual assistant.',evidence=[head])
        add_feature(self.db,'spanish','fargo','Spanish language support',actor=ACTOR,reason='Spanish-language capability announced, not a second initiative.',evidence=self.ev(f1))
        self.detail('promise','fargo',f1,'CAPABILITY','PROSPECTIVE','Announced Spanish-language support for next year.',feature_id='spanish',population='customers',event_start='2022-10-24',event_end='2022-10-24',extra=[head])
        para=self.ctx(f2,'we expanded its capabilities to allow customers to communicate with Fargo in Spanish')
        # Full paragraph says third quarter; the FY2023 report cover and paragraph
        # context establish the reporting year. Preserve a quarter, not fake day.
        annual_h=self.db.execute('SELECT document_id FROM anchor WHERE id=?',(para,)).fetchone()[0]
        year=context_anchor(self.db,annual_h,'r2b_17b12853a3499488ab4081f6')
        self.detail('spanish-live','fargo',f2,'CAPABILITY','OBSERVED','Spanish-language capability expanded in Q3 2023.',feature_id='spanish',population='customers',event_start='2023-07-01',event_end='2023-09-30',extra=[para,year])
        self.detail('usage','fargo',usage,'ADOPTION','OBSERVED','More than 21 million customer interactions in 2023.',population='customers',event_start='2023-01-01',event_end='2023-12-31',metric='interactions',unit='count',value='over 21 million',extra=[para,year])
        return f1,f2,usage

    def test_full_import_preserves_raw_and_does_not_promote(self):
        self.assertEqual(self.imported['facts'],1021)
        self.assertEqual(self.imported['sources'],25)
        self.assertEqual(self.imported['original_ids'],252)
        self.assertEqual(self.imported['anchors_replayed'],1520)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM raw_fact').fetchone()[0],1021)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM anchor_alias').fetchone()[0],1520)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM raw_identity').fetchone()[0],252)
        self.assertEqual(metrics(self.db),dict(imported_documents=25,initiatives=0,details=0,followed_initiatives=0,followed_details=0))
        self.assertEqual(self.db.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_real_feature_timeline(self):
        f1,f2,usage=self.fargo()
        self.link('promise','spanish-live','FEATURE_PROGRESS',f1,f2)
        self.assertEqual(metrics(self.db,'Wells_Fargo'),dict(imported_documents=5,initiatives=1,details=3,followed_initiatives=1,followed_details=1))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM feature').fetchone()[0],1)
        self.assertEqual(metrics(self.db,'Bank_of_America')['details'],0)
        # The same accepted decision is replayable, not a new event or count.
        self.link('promise','spanish-live','FEATURE_PROGRESS',f1,f2)
        self.assertEqual(metrics(self.db)['followed_details'],1)

    def test_multi_block_claim_requires_all_original_evidence(self):
        from initiative_store import _put
        facts=self.db.execute(
            "SELECT block_id,document_id FROM source_block WHERE page=13 AND locator IN (?,?)",
            ('第 13 頁 · block 11','第 13 頁 · block 12')
        ).fetchall()
        h='34fe9e54663250f008bfcc9369e1d60840b8a2aca5d3ea18aa9261c20ab5d7a1'
        anchors=[context_anchor(self.db,h,r['block_id']) for r in facts if r['document_id']==h]
        self.assertEqual(len(anchors),2)
        payload=dict(kind='OPERATIONAL_VALUE',modality='OBSERVED',claim_requires_all_anchors=True)
        _put(self.db,'raw_fact',dict(id='multiblock-test',issuer='US_Bancorp',payload=json.dumps(payload),raw_identity_id=None))
        for anchor in anchors:
            _put(self.db,'fact_anchor',dict(fact_id='multiblock-test',anchor_id=anchor))
        add_initiative(self.db,'writing','US_Bancorp','Source review specimen','AI',actor=ACTOR,
                       reason='A structural fixture using original source fragments.',evidence=anchors)
        def write(evidence):
            add_detail(self.db,'multiblock','writing','OPERATIONAL_VALUE','OBSERVED',
                       'Engineering test detail',['multiblock-test'],actor=ACTOR,
                       reason='Check original span completeness.',evidence=evidence)
        with self.assertRaisesRegex(ValueError,'All original cross-block'):
            write(anchors[:1])
        self.assertIsNone(self.db.execute("SELECT 1 FROM detail WHERE id='multiblock'").fetchone())
        write(anchors)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM detail_evidence WHERE detail_id='multiblock'").fetchone()[0],2)

    def test_product_usage_not_feature_result(self):
        f1,f2,usage=self.fargo()
        with self.assertRaisesRegex(ValueError,'scope'):
            self.link('promise','usage','OBSERVED_USAGE',f1,usage)
        with self.assertRaisesRegex(ValueError,'later observed'):
            self.link('spanish-live','promise','FEATURE_PROGRESS',f2,f1)
        self.assertEqual(metrics(self.db)['followed_details'],0)

    def test_cashpro_context_recovers_unnamed_metrics(self):
        chat='r2f_4187ffa60911a2f6fa6f'; search='r2f_138a9dffe9e6ebda8fda'
        chat_heading=self.ctx(chat,'CashPro Chat: Real-Time Support')
        search_heading=self.ctx(search,'CashPro Search: Visibility Across Transactions')
        h=self.db.execute('SELECT document_id FROM anchor WHERE id=?',(chat_heading,)).fetchone()[0]
        title_rows=list(self.db.execute("SELECT block_id,text FROM source_block WHERE document_id=? AND lower(text) LIKE '%ai-driven cashpro chat%'",(h,)))
        self.assertTrue(title_rows)
        title=context_anchor(self.db,h,title_rows[0]['block_id'])
        # These are separate product identities for the purpose of this specimen.
        add_initiative(self.db,'chat','Bank_of_America','CashPro Chat','AI',actor=ACTOR,reason='Official title and scoped heading establish AI chat product.',evidence=[title,chat_heading])
        add_initiative(self.db,'search','Bank_of_America','CashPro Search','AI',actor=ACTOR,reason='Official title and scoped heading establish AI transaction search.',evidence=[title,search_heading])
        self.detail('containment','chat',chat,'OPERATIONAL_VALUE','OBSERVED','43% containment rate in Q3 2025.',event_start='2025-07-01',event_end='2025-09-30',metric='containment rate',unit='percent',value='43',extra=[chat_heading])
        self.detail('inquiries','search',search,'OPERATIONAL_VALUE','OBSERVED','20% fewer phone/email inquiries among early adopters.',metric='phone/email inquiries reduction',unit='percent',value='20',population='early adopters',extra=[search_heading])
        self.assertEqual(metrics(self.db)['initiatives'],2)
        self.assertEqual(metrics(self.db)['details'],2)
        # Two outcomes are useful details, not demonstrated follow-up of one another.
        with self.assertRaisesRegex(ValueError,'scope'):
            self.link('containment','inquiries','REPORTED_BENEFIT',chat,search)
        self.assertEqual(metrics(self.db)['followed_details'],0)

    def test_real_reported_transition_without_fake_event_date(self):
        first='r2f_9530cb21a954b4aa2f82'; second='r2f_20144feae3c4d471a26c'
        add_initiative(self.db,'cash','Citi','Citi Token Services for Cash','DIGITAL',actor=ACTOR,reason='Cash-management pilot and subsequent cash commercial service; not the trade pilot.',evidence=self.ev(first)+self.ev(second))
        self.detail('pilot','cash',first,'DEPLOYMENT','OBSERVED','Global cash management pilot.',population='institutional clients')
        self.detail('live','cash',second,'DEPLOYMENT','OBSERVED','Moved from pilot to live commercial service.',population='institutional clients')
        with self.assertRaisesRegex(ValueError,'later observed'):
            self.link('pilot','live','DEPLOYMENT_PROGRESS',first,second)
        add_followup(self.db,'pilot','live','DEPLOYMENT_PROGRESS',actor=ACTOR,reason='2023 pilot disclosure followed by 2024 explicit statement moved from pilot to live commercial solution. Actual launch day not stated.',evidence=self.ev(first)+self.ev(second),time_basis='REPORTED_SEQUENCE')
        self.assertIsNone(self.db.execute("SELECT event_start FROM detail WHERE id='live'").fetchone()[0])
        self.assertEqual(metrics(self.db,scope='DIGITAL')['followed_details'],1)
        self.assertEqual(metrics(self.db)['followed_details'],0)
        decisions_before=self.db.execute('SELECT COUNT(*) FROM decision').fetchone()[0]
        with self.assertRaises(ValueError):
            add_followup(self.db,'live','pilot','DEPLOYMENT_PROGRESS',actor=ACTOR,reason='Wrong ordering.',evidence=self.ev(first)+self.ev(second),time_basis='REPORTED_SEQUENCE')
        self.assertEqual([tuple(row) for row in self.db.execute(
            'SELECT earlier_id,later_id,kind,time_basis FROM followup'
        )],[('pilot','live','DEPLOYMENT_PROGRESS','REPORTED_SEQUENCE')])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM decision').fetchone()[0],decisions_before)
        self.assertIsNone(self.db.execute("SELECT event_start FROM detail WHERE id='live'").fetchone()[0])

    def test_background_and_duplicate_source_spans_excluded(self):
        f1,f2,usage=self.fargo()
        with self.assertRaisesRegex(ValueError,'already assigned'):
            self.detail('duplicate','fargo',f2,'CAPABILITY','OBSERVED','Duplicate.',feature_id='spanish')
        context='r2f_fbff8846857ffae91312'
        with self.assertRaisesRegex(ValueError,'concrete detail'):
            self.detail('bg','fargo',context,'CONTEXT','OBSERVED','Not a product fact.')
        with self.assertRaisesRegex(ValueError,'classification differs'):
            self.detail('wrong','fargo',f1,'CAPABILITY','OBSERVED','Promise incorrectly treated as live.')
        self.assertEqual(metrics(self.db)['details'],3)

    def test_cross_bank_and_same_name_duplicate_rejected_atomically(self):
        f1,f2,usage=self.fargo()
        other='r2f_4187ffa60911a2f6fa6f'
        with self.assertRaisesRegex(ValueError,'Cross-bank'):
            add_initiative(self.db,'bad','Wells_Fargo','Other','AI',actor=ACTOR,reason='Wrong issuer.',evidence=self.ev(other))
        with self.assertRaises(sqlite3.IntegrityError):
            add_initiative(self.db,'dupe','Wells_Fargo',' FARGO ','AI',actor=ACTOR,reason='Duplicate identity.',evidence=self.ev(f1))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM decision WHERE id IN ('initiative:bad','initiative:dupe')").fetchone()[0],0)
        self.assertEqual(metrics(self.db)['initiatives'],1)

    def test_incremental_real_source_import_does_not_multiply_existing_facts(self):
        # Reuse two actual R1 facts/anchors and their original files. This models
        # a later analysis arrival, not an API or the live upload workflow.
        snap=json.loads((ROOT/'docs/corpus_review_evidence/combined_candidate_review.json').read_bytes())
        full={x['fact_id']:x for x in snap['facts']}; anchors={x['anchor_id']:x for x in snap['anchors']}; ids={x['initiative_id']:x for x in snap['initiatives']}; sources={x['file_sha256']:x for x in snap['sources']}
        originals=json.loads((ROOT/'docs/corpus_review_evidence/corpus_integration_result.json').read_bytes())['result']['original_sources']
        wanted=['r2f_df042765d609f800d29c','r2f_6305fd8a6251e994ac6e']
        with tempfile.TemporaryDirectory() as temp, closing(open_store()) as db:
            root=Path(temp)
            (root/'data').mkdir(); (root/'output'/'sources').mkdir(parents=True)
            for n,fid in enumerate(wanted,1):
                f=full[fid]; i=ids[f['initiative_id']]; h=anchors[f['anchor_ids'][0]]['file_sha256']; src=sources[h]
                refs=set(f['anchor_ids']+i['anchor_ids']+i['parent_anchor_ids']+src['publication_record_match_anchor_ids'])
                if src['publication']: refs.update(src['publication']['anchor_ids'])
                for alias in i['aliases']: refs.update(alias['anchor_ids'])
                self.assertTrue(all(anchors[a]['file_sha256']==h for a in refs))
                partial=dict(version=snap['version'],sources=[src],anchors=[anchors[a] for a in sorted(refs)],initiatives=[i],facts=[f],commitments=[],relations=[],searches=[])
                orig=ROOT/originals[h]; shutil.copyfile(orig,root/'data'/orig.name)
                cache=next((ROOT/'output').rglob(h+'.json.gz')); shutil.copyfile(cache,root/'output'/'sources'/cache.name)
                path=root/f'snapshot{n}.json'; path.write_text(json.dumps(partial,ensure_ascii=False),encoding='utf-8')
                import_snapshot(db,root,path.name)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM document').fetchone()[0],n)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM raw_fact').fetchone()[0],n)
                # Importing exactly the same analysis twice is harmless.
                import_snapshot(db,root,path.name)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM raw_fact').fetchone()[0],n)
            self.assertEqual(metrics(db)['initiatives'],0)
            self.assertTrue(context_blocks(db,wanted[0]))
            self.assertTrue(context_blocks(db,wanted[1]))

    def test_historical_database_is_not_a_target(self):
        # Temporary copy only. Never connect read-write to the real historical DB.
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'legacy.sqlite3'
            with closing(sqlite3.connect(p)) as db: db.execute('CREATE TABLE old_table(id INTEGER)');db.commit()
            before=p.read_bytes()
            with self.assertRaisesRegex(ValueError,'Not an initiative-store'): open_store(p)
            self.assertEqual(p.read_bytes(),before)

if __name__=='__main__': unittest.main()
