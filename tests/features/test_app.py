from tests.paths import REPO_ROOT
import tempfile
import unittest
from pathlib import Path
import zipfile
import xml.etree.ElementTree as ET
from PIL import Image
from genshin_assistant.features.cards.core import WorkbookFile,Recognizer,Recognition,Evidence,combine,CARDS,Q,classify_slot,extract_uids
from tests.fixtures.uid_fixture import make_uid_fixture

HERE=REPO_ROOT
EXPECTED={CARDS[i]:(1 if i in {0,1,2,3,5,7,8,10,12,13,15,19,20} else 0) for i in range(21)}

class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ocr=Recognizer()
        cls.result=cls.ocr.recognize(HERE/'assets'/'reference.jpg','魔法师',['零落','七七','呱','呱2'])

    def test_actual_user_image(self):
        values={e.name:e.quantity for e in self.result.evidence}
        self.assertEqual(values,EXPECTED)
        self.assertNotIn('愚者',values)

    def test_actual_quantity_badge_and_unique_total(self):
        result=self.ocr.recognize(HERE/'assets'/'quantity-reference.png','魔法师',[])
        values={e.name:e.quantity for e in result.evidence}
        owned={'女祭司','圣职者','恋人','战车','力量','隐者','命运之轮','正义','倒吊人','死神','星','月亮'}
        expected={name:(2 if name=='恋人' else 1 if name in owned else 0) for name in CARDS}
        self.assertEqual(values,expected)
        self.assertEqual(result.uids,{'267480196'})
        self.assertEqual(combine([result,result])['恋人'][0],2)
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            source=WorkbookFile(HERE/'assets'/'塔罗牌.xlsx')
            target=Path(td)/'quantity.xlsx'
            source.replace('工作表1','零落',values,target,Path(td)/'backup')
            updated=WorkbookFile(target)
            self.assertEqual(updated.inventory('工作表1','零落')['恋人'],2)
            self.assertEqual(updated.cell_value(updated.layout('工作表1')['cells']['B24']),12)
            updated.replace('工作表1','零落',values,target,Path(td)/'backup')
            self.assertEqual(WorkbookFile(target).inventory('工作表1','零落')['恋人'],2)

    def test_badge_at_resized_resolution(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            with Image.open(HERE/'assets'/'quantity-reference.png') as im:
                path=Path(td)/'small.png'
                im.resize((320,round(im.height/2))).save(path)
            result=self.ocr.recognize(path,'魔法师',[])
            self.assertEqual(next(e.quantity for e in result.evidence if e.name=='恋人'),2)
            self.assertEqual(result.uids,{'267480196'})

    def test_uid_prefix_and_digits(self):
        for text in ('UID：001234567','Lv.60 | UID:001234567','uid : 001234567','ＵＩＤ：００１２３４５６７'):
            self.assertEqual(extract_uids(text),{'001234567'})
        for text in ('267480196','Lv.60 | 已解锁12/22','GUID:001234567','UID:26748O196'):
            self.assertEqual(extract_uids(text),set())
        self.assertEqual(extract_uids('UID:001234567 UID:999888777'),{'001234567','999888777'})

    def test_uid_only_cropped_header(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            path=Path(td)/'header.png'
            with Image.open(HERE/'assets'/'quantity-reference.png') as im:im.crop((0,0,640,190)).save(path)
            result=self.ocr.recognize(path,'魔法师',[])
            self.assertEqual(result.uids,{'267480196'})
            self.assertEqual(result.evidence,[])

    def test_uid_row_two_selected_column_and_total_excludes_uid(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            fixture=make_uid_fixture(HERE/'assets'/'塔罗牌.xlsx',Path(td)/'uid-row2.xlsx')
            source=WorkbookFile(fixture);layout=source.layout('工作表1')
            self.assertEqual(layout['uid_row'],2);self.assertEqual(layout['total'],25)
            self.assertEqual(layout['rows']['魔法师'],3);self.assertEqual(layout['rows']['愚者'],24)
            before=source.inventory('工作表1','零落')
            target=Path(td)/'updated.xlsx'
            source.replace('工作表1','七七',{'恋人':2,'魔法师':0},target,Path(td)/'backup',uid='001234567')
            updated=WorkbookFile(target);after=updated.layout('工作表1')['cells']
            self.assertEqual(updated.cell_value(after['C2']),1234567)
            self.assertNotIn(after['C2'].attrib.get('t'),('inlineStr','s','str'))
            self.assertEqual(updated.cell_value(after['B2']),'000111222')
            self.assertEqual(updated.inventory('工作表1','零落'),before)
            self.assertEqual(updated.inventory('工作表1','七七')['恋人'],2)
            self.assertEqual(after['C25'].find(Q('f')).text,'COUNTIFS(C3:C24,">0")')
            self.assertEqual(updated.cell_value(after['C25']),sum(v>0 for v in updated.inventory('工作表1','七七').values() if v is not None))
            original_parts=dict(updated.parts)
            updated.replace('工作表1','七七',{'恋人':2,'魔法师':0},target,Path(td)/'backup',uid='001234567')
            self.assertEqual(original_parts,WorkbookFile(target).parts)

    def test_uid_only_write_preserves_inventory_and_other_column(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            fixture=make_uid_fixture(HERE/'assets'/'塔罗牌.xlsx',Path(td)/'uid-row2.xlsx')
            source=WorkbookFile(fixture);target=Path(td)/'uid-only.xlsx'
            source.replace('工作表1','七七',{},target,Path(td)/'backup',uid='267480196')
            updated=WorkbookFile(target);self.assertEqual(updated.inventory('工作表1','七七'),source.inventory('工作表1','七七'))
            self.assertEqual(updated.cell_value(updated.layout('工作表1')['cells']['C2']),267480196)
            old=source.layout('工作表1')['cells'];new=updated.layout('工作表1')['cells']
            for address,cell in old.items():
                if address in ('C2','C25'):continue
                self.assertEqual(ET.tostring(cell),ET.tostring(new[address]),address)
            with self.assertRaises(ValueError):WorkbookFile(HERE/'assets'/'塔罗牌.xlsx').replace('工作表1','七七',{},target,Path(td)/'backup',uid='267480196')

    def test_add_local_header_preserves_every_existing_cell_and_other_parts(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            fixture=make_uid_fixture(HERE/'assets'/'塔罗牌.xlsx',Path(td)/'columns.xlsx')
            source=WorkbookFile(fixture);before=source.layout('工作表1')['cells']
            column=source.header_targets('工作表1')[0]['column']
            result=source.add_header('工作表1','新朋友 & 测试',column,fixture,Path(td)/'backup')
            updated=WorkbookFile(fixture);after=updated.layout('工作表1')['cells']
            self.assertEqual(updated.layout('工作表1')['headers']['新朋友 & 测试'],column)
            self.assertTrue(Path(result['backup']).is_file())
            for address,cell in before.items():self.assertEqual(ET.tostring(cell),ET.tostring(after[address]),address)
            for part,value in source.parts.items():
                if part!=source.sheets['工作表1']:self.assertEqual(updated.parts[part],value,part)
            with self.assertRaises(ValueError):updated.add_header('工作表1','七七',column,fixture,Path(td)/'backup')

    def test_local_default_empty_header_can_be_renamed(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            path=Path(td)/'headers.xlsx';source=WorkbookFile(HERE/'assets'/'塔罗牌.xlsx')
            column=source.header_targets('工作表1')[0]['column']
            source.add_header('工作表1','列6',column,path,Path(td)/'backup')
            source=WorkbookFile(path);before=source.layout('工作表1')['cells']
            self.assertEqual(source.header_targets('工作表1')[0]['previous'],'列6')
            source.add_header('工作表1','新角色',column,path,Path(td)/'backup')
            updated=WorkbookFile(path);after=updated.layout('工作表1')['cells']
            self.assertEqual(updated.layout('工作表1')['headers']['新角色'],column)
            for address,cell in before.items():
                if address!=column+'1':self.assertEqual(ET.tostring(cell),ET.tostring(after[address]),address)

    def test_right_blank_header_copies_left_style_even_when_blank_cell_exists(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            template=WorkbookFile(HERE/'assets'/'塔罗牌.xlsx');layout=template.layout('工作表1')
            target=template.header_targets('工作表1')[0]['column']
            row=layout['root'].find(Q('sheetData')).find(Q('row'))
            ET.SubElement(row,Q('c'),{'r':target+'1','s':'0'})
            fixture=Path(td)/'blank-style.xlsx'
            with zipfile.ZipFile(fixture,'w') as archive:
                for info in template.infos:
                    archive.writestr(info,ET.tostring(layout['root'],encoding='utf-8') if info.filename==template.sheets['工作表1'] else template.parts[info.filename])
            source=WorkbookFile(fixture)
            source.add_header('工作表1','新表头',target,fixture,Path(td)/'backup')
            result=WorkbookFile(fixture).layout('工作表1')['cells']
            previous=__import__('genshin_assistant.features.cards.core',fromlist=['column_name']).column_name(__import__('genshin_assistant.features.cards.core',fromlist=['column_name']).column_number(target)-1)
            self.assertEqual(result[target+'1'].attrib.get('s'),result[previous+'1'].attrib.get('s'))

    def test_gray_background_empty_slots(self):
        import cv2,numpy as np
        for name in ('empty-wheel','empty-justice'):
            with Image.open(HERE/'assets'/(name+'.png')) as im:array=np.asarray(im.convert('RGB'))
            quantity,_=classify_slot(cv2.cvtColor(array,cv2.COLOR_RGB2HSV))
            self.assertEqual(quantity,0,name)
        with Image.open(HERE/'assets'/'owned-hanged.png') as im:array=np.asarray(im.convert('RGB'))
        self.assertEqual(classify_slot(cv2.cvtColor(array,cv2.COLOR_RGB2HSV))[0],1)

    def test_reported_grid_row(self):
        result=self.ocr.recognize(HERE/'assets'/'gray-background-row.png','命运之轮',[])
        self.assertEqual({e.name:e.quantity for e in result.evidence},
            {'命运之轮':0,'正义':0,'倒吊人':1})

    def test_gray_corner_margin_variants(self):
        import cv2,numpy as np
        for name in ('empty-wheel','empty-justice'):
            with Image.open(HERE/'assets'/(name+'.png')) as im:array=np.asarray(im.convert('RGB'))
            height,width=array.shape[:2]
            for scale in (1,2,4):
                bigger=cv2.resize(array,(width*scale,height*scale))
                self.assertEqual(classify_slot(cv2.cvtColor(bigger,cv2.COLOR_RGB2HSV))[0],0)
            # Different rectangular corner/background proportions may surround
            # the same blue interior panel; they must not create ambiguity.
            yy,xx=np.mgrid[:height,:width]
            nx=abs((xx+.5)/width-.5)*2;ny=abs((yy+.5)/height-.5)*2
            corners=(ny>.68)&(nx>(1.0-(ny-.68)*1.2))
            modified=array.copy();modified[corners]=(43,45,56)
            self.assertEqual(classify_slot(cv2.cvtColor(modified,cv2.COLOR_RGB2HSV))[0],0)

    def test_scaled_and_cropped_screenshot(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            path=Path(td)/'crop.png'
            with Image.open(HERE/'assets'/'reference.jpg') as im:
                crop=im.crop((0,211,im.width,im.height))
                crop.resize((428,crop.height*4)).save(path)
            result=self.ocr.recognize(path,'战车',[])
            self.assertEqual({e.name:e.quantity for e in result.evidence},{name:EXPECTED[name] for name in CARDS[6:21]})

    def test_duplicate_and_conflicting_images(self):
        merged=combine([self.result,self.result])
        self.assertEqual({n:r[0] for n,r in merged.items()},EXPECTED)
        conflict=Recognition([Evidence('魔法师',0,'empty','other',(0,0,1,1))])
        self.assertIsNone(combine([self.result,conflict])['魔法师'][0])

    def test_replacement_preservation_and_backup(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            target=Path(td)/'current.xlsx'
            source=HERE/'assets'/'塔罗牌.xlsx'
            original=WorkbookFile(source)
            # A name like 呱2 must not be matched as 呱.
            original.replace('工作表1','呱2',{'恋人':1},target,Path(td)/'backups')
            updated=WorkbookFile(target)
            self.assertEqual(updated.inventory('工作表1','呱2')['恋人'],1)
            old_i=original.inventory('工作表1','呱')
            self.assertEqual(updated.inventory('工作表1','呱'),old_i)
            first=dict(updated.parts)
            outcome=updated.replace('工作表1','呱2',{'恋人':1},target,Path(td)/'backups')
            self.assertTrue(Path(outcome['backup']).exists())
            second=WorkbookFile(target)
            self.assertEqual(second.inventory('工作表1','呱2')['恋人'],1)
            self.assertEqual(first,second.parts)
            for part in original.parts:
                if part!='xl/worksheets/sheet1.xml':
                    self.assertEqual(original.parts[part],updated.parts[part],part)
            before=original.layout('工作表1')['cells']
            after=updated.layout('工作表1')['cells']
            for address,cell in before.items():
                if address=='I7' or address in {c+'24' for c in 'BCDEFGHI'}:continue
                self.assertEqual(ET.tostring(cell),ET.tostring(after[address]),address)

    def test_zero_new_cell_and_formula_cache(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            source=WorkbookFile(HERE/'assets'/'塔罗牌.xlsx')
            target=Path(td)/'updated.xlsx'
            source.replace('工作表1','零落',EXPECTED,target,Path(td)/'backup')
            wb=WorkbookFile(target)
            actual=wb.inventory('工作表1','零落')
            self.assertEqual({n:actual[n] for n in EXPECTED},{n:(None if v==0 else v) for n,v in EXPECTED.items()})
            self.assertEqual(actual['愚者'],1)  # Not displayed: preserved.
            total=wb.layout('工作表1')['cells']['B24']
            self.assertEqual(wb.cell_value(total),14)
            self.assertEqual(total.find(Q('f')).text,'COUNTIFS(B2:B23,">0")')
            self.assertEqual(total.attrib.get('s'),'7')

    def test_absence_clears_owned_cell_and_preserves_format(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            source=WorkbookFile(HERE/'assets'/'塔罗牌.xlsx')
            target=Path(td)/'cleared.xlsx'
            source.replace('工作表1','零落',{'魔法师':0},target,Path(td)/'backup')
            updated=WorkbookFile(target)
            layout=updated.layout('工作表1')
            self.assertIsNone(updated.inventory('工作表1','零落')['魔法师'])
            self.assertIsNone(layout['cells']['B2'].find(Q('v')))
            self.assertIsNone(layout['cells']['B2'].find(Q('f')))
            self.assertEqual(layout['cells']['B2'].attrib['s'],source.layout('工作表1')['cells']['B2'].attrib['s'])
            self.assertEqual(updated.cell_value(layout['cells']['B24']),12)
            self.assertEqual(updated.inventory('工作表1','零落')['愚者'],1)
            self.assertEqual(updated.inventory('工作表1','七七'),source.inventory('工作表1','七七'))
            first=dict(updated.parts)
            updated.replace('工作表1','零落',{'魔法师':0},target,Path(td)/'backup')
            self.assertEqual(first,WorkbookFile(target).parts)

    def test_invalid_inputs_and_stale_workbook(self):
        source=WorkbookFile(HERE/'assets'/'塔罗牌.xlsx')
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            target=Path(td)/'updated.xlsx'
            for header,updates in [('不存在',{'魔法师':1}),('零落',{'未知牌':1}),('零落',{'魔法师':-1}),('零落',{'魔法师':1.5})]:
                with self.assertRaises(ValueError):source.replace('工作表1',header,updates,target,Path(td)/'backup')
            target.write_bytes(source.content)
            stale=WorkbookFile(target)
            with target.open('ab') as f:f.write(b'changed')
            with self.assertRaises(ValueError):stale.replace('工作表1','零落',{'魔法师':1},target,Path(td)/'backup')

if __name__=='__main__':
    (HERE/'tmp').mkdir(exist_ok=True)
    unittest.main(verbosity=2)
