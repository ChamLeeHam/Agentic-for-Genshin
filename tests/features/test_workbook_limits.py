"""Reject oversized XLSX archives before decompression, preserving normal edits."""
import tempfile,unittest,zipfile,warnings
from pathlib import Path
from unittest.mock import patch
from genshin_assistant.features.cards import core
from genshin_assistant.features.cards.core import WorkbookFile
from tests.paths import REPO_ROOT

SOURCE=REPO_ROOT/'assets'/'塔罗牌.xlsx'

class WorkbookLimitsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def archive(self,extra):
        path=self.root/'input.xlsx'
        with zipfile.ZipFile(SOURCE) as original,zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as output:
            for entry in original.infolist():output.writestr(entry,original.read(entry))
            with warnings.catch_warnings():
                warnings.simplefilter('ignore',UserWarning)
                for name,data in extra:output.writestr(name,data)
        return path
    def rejected_before_decompression(self,path):
        with patch.object(zipfile.ZipFile,'open',side_effect=AssertionError('must preflight before decompression')) as opened:
            with self.assertRaises(ValueError):WorkbookFile(path)
            opened.assert_not_called()
    def test_high_ratio_padding_rejected_before_allocation(self):
        path=self.archive([('unused-padding',b'x'*(8*1024**2))])
        self.assertLess(path.stat().st_size,30000)
        self.rejected_before_decompression(path)
    def test_compressed_file_limit_and_exact_boundary(self):
        size=SOURCE.stat().st_size
        with patch.object(core,'MAX_WORKBOOK_BYTES',size-1):
            self.rejected_before_decompression(SOURCE)
        with patch.object(core,'MAX_WORKBOOK_BYTES',size):self.assertTrue(WorkbookFile(SOURCE).sheets)
    def test_single_part_limit_rejected_before_decompression(self):
        with zipfile.ZipFile(SOURCE) as z:largest=max(i.file_size for i in z.infolist())
        with patch.object(core,'MAX_WORKBOOK_PART_BYTES',largest-1):self.rejected_before_decompression(SOURCE)
    def test_cumulative_limit_rejected_before_decompression(self):
        with zipfile.ZipFile(SOURCE) as z:total=sum(i.file_size for i in z.infolist())
        with patch.object(core,'MAX_WORKBOOK_EXPANDED_BYTES',total-1):self.rejected_before_decompression(SOURCE)
        with patch.object(core,'MAX_WORKBOOK_EXPANDED_BYTES',total):self.assertTrue(WorkbookFile(SOURCE).sheets)
    def test_entry_count_and_duplicate_names_rejected(self):
        with zipfile.ZipFile(SOURCE) as z:count=len(z.infolist())
        with patch.object(core,'MAX_WORKBOOK_ENTRIES',count-1):self.rejected_before_decompression(SOURCE)
        self.rejected_before_decompression(self.archive([('xl/workbook.xml',b'duplicate')]))
    def test_normal_edit_preserves_unknown_parts_and_source(self):
        path=self.archive([('custom/extension.bin',bytes(range(256))*4)])
        original=path.read_bytes();book=WorkbookFile(path);output=self.root/'edited.xlsx'
        book.replace('工作表1','零落',{'魔法师':2},output,self.root/'backup')
        edited=WorkbookFile(output)
        self.assertEqual(edited.inventory('工作表1','零落')['魔法师'],2)
        self.assertEqual(edited.parts['custom/extension.bin'],book.parts['custom/extension.bin'])
        self.assertEqual(path.read_bytes(),original)

if __name__=='__main__':unittest.main()
