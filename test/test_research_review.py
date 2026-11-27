"""Focused offline evidence tests; not semantic accuracy."""
import sys,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'code'))
from research_review import restore_literal
from extraction import ResearchError

def anchor(text,start=0,block='b'):
    return SimpleNamespace(quote=text,file_sha256='f',block_id=block,start=start)
class RecoveryTests(unittest.TestCase):
    def test_exact(self):self.assertEqual(restore_literal('one two',['a'],{'a':anchor('one two')}),('one two',None))
    def test_whitespace(self):self.assertEqual(restore_literal('one two',['a'],{'a':anchor('one \ntwo')}),('one \ntwo','a'))
    def test_overlapping_same_physical_span(self):self.assertEqual(restore_literal('one two',['a','b'],{'a':anchor('one \ntwo',3),'b':anchor('xx one \ntwo')})[0],'one \ntwo')
    def test_distinct_positions_rejected(self):
        with self.assertRaises(ResearchError):restore_literal('one two',['a','b'],{'a':anchor('one\ntwo'),'b':anchor('one\ntwo',100)})
    def test_omitted_text_rejected(self):
        with self.assertRaises(ResearchError):restore_literal('one two',['a'],{'a':anchor('one (ii) two')})
    def test_unknown_reference_rejected(self):
        with self.assertRaises(ResearchError):restore_literal('one two',['a'],{})
if __name__=='__main__':unittest.main()
