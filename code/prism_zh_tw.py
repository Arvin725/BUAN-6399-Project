"""Traditional Chinese display-only translations. Exact source text is the lookup key.
Untranslated new entries remain visible and explicitly labeled; no model calls or DB writes.
"""
import json
import re
from pathlib import Path
from functools import lru_cache

@lru_cache(maxsize=1)
def translations():
    return json.loads(Path(__file__).with_name('prism_zh_tw.json').read_text(encoding='utf-8'))

def bank_label(key, original=None, lang='zh'):
    # Bank names are English in both interface languages.
    return translations()['banks'].get(key,original if original is not None else key)


def file_label(name,lang='zh'):
    if lang!='zh':return name
    return translations()['files'].get(name,name)

def localized_payload(payload):
    """Adds only display fields; original statements, reasons, identifiers and quotes remain unchanged."""
    tr=translations()
    payload['banks_zh']={k:bank_label(k,v) for k,v in payload['banks'].items()}
    for p in payload['programs']:
        p['program_zh']=tr['programs'].get(p['program'],p['program'])
        for d in p['details']:
            text=d['statement']; existing=d.get('statement_zh') or ''
            zh=tr['statements'].get(text) or (existing if re.search(r'[\u3400-\u9fff]',existing) else '')
            d['display_zh']=zh or ('尚無中文摘要：'+text)
            d['metric_zh']=tr['metrics'].get(text,'')
            for e in d['evidence']:
                e['source_zh']=file_label(e.get('source') or '')
                e['locator_zh']=re.sub(r'\bblock\s+(\d+)',r'文字區塊 \1',e.get('locator') or '',flags=re.I)
        for l in p['links']:
            l['reason_zh']=tr['reasons'].get(l['reason'],'尚無中文配對說明：'+l['reason'])
    return payload
