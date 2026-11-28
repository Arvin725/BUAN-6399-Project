"""Quality contextual references never substitute for counted claim evidence."""
from copy import deepcopy
import unittest
import semantic_product_quality as ql

class QualityContextTests(unittest.TestCase):
    def setUp(self):
        self.q=dict(request_id='q',version=ql.MODEL_SPAN_VERSION,document_id='doc',payload=dict(targets=[dict(target='group:a',kind='GROUP',members=[dict(member='F1',anchors=['A']),dict(member='F2',anchors=['B'])]),dict(target='group:c',kind='GROUP',members=[dict(member='F3',anchors=['C'])])],refs={a:dict(type='anchor',document_id='doc') for a in ('A','B','C','D')}))
        self.raw=dict(request_id='q',verdicts=[dict(target='group:a',status='SUPPORTED',reason='Fixture only',anchors=['A','B','C']),dict(target='group:c',status='WITHHOLD',reason='Fixture only',anchors=['C'])])
    def test_context_preserves_verdict_and_raw(self):
        before=deepcopy(self.raw);self.assertEqual(ql.validate_review(self.q,self.raw),dict(withhold={'c':'Fixture only'},reconsider=[]));self.assertEqual(before,self.raw)
    def test_original_strict_validation(self):
        with self.assertRaisesRegex(ValueError,'Quality must reference'):ql.validate_review(self.q,self.raw,allow_context=False)
    def test_missing_required(self):
        self.raw['verdicts'][0]['anchors'].remove('B')
        with self.assertRaises(ValueError):ql.validate_review(self.q,self.raw)
    def test_unlisted_anchor(self):
        self.raw['verdicts'][0]['anchors'].append('D')
        with self.assertRaises(ValueError):ql.validate_review(self.q,self.raw)
    def test_cross_document_context(self):
        self.q['payload']['refs']['C']['document_id']='other'
        with self.assertRaises(ValueError):ql.validate_review(self.q,self.raw)
    def test_block_not_anchor(self):
        self.q['payload']['refs']['C']['type']='block'
        with self.assertRaises(ValueError):ql.validate_review(self.q,self.raw)
    def test_legacy(self):
        for v in (ql.VERSION,ql.SCOPED_VERSION,ql.SPAN_VERSION):
            self.q['version']=v
            with self.assertRaises(ValueError):ql.validate_review(self.q,self.raw)
    def test_wrong_target_or_binding(self):
        for mode in ('target','request_id','duplicate','omitted'):
            v=deepcopy(self.raw)
            if mode=='target':v['verdicts'][0]['target']='group:unknown'
            elif mode=='request_id':v['request_id']='wrong'
            elif mode=='duplicate':v['verdicts'].append(v['verdicts'][0])
            else:v['verdicts'].pop()
            with self.assertRaises(ValueError):ql.validate_review(self.q,v)

if __name__=='__main__':unittest.main()
