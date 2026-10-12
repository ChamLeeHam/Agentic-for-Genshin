"""OpenAPI contract simulations; these do not claim live account validation."""
from tests.paths import REPO_ROOT
import copy
import json
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlparse,unquote
from genshin_assistant.features.cards.core import CARDS,column_name
from genshin_assistant.integrations.tencent_docs import Credentials,TencentClient,OnlineWorkbook,OnlineSnapshot,VerificationPending,parse_link,cell_value,verify_plan

HERE=REPO_ROOT
LINK='https://docs.qq.com/sheet/DTestFixture?tab=sheet1'

def fixture():
    def cell(value):return {'cellValue':{'number':value} if isinstance(value,int) else {'text':value},'cellFormat':{'textFormat':{'bold':True}}}
    cells={'A1':cell('月谕圣牌'),'B1':cell('呱'),'C1':cell('呱2'),'A24':cell('总和'),'B24':cell(22),'C24':cell(22),'A25':cell('UID'),'B25':cell('000111222')}
    for i,name in enumerate(CARDS,2):cells[f'A{i}']=cell(name);cells[f'B{i}']=cell(1);cells[f'C{i}']=cell(1)
    return cells

def fixture_uid_row_two():
    old=fixture();cells={}
    for address,cell in old.items():
        col,row=re.fullmatch(r'([A-Z]+)(\d+)',address).groups();row=int(row)
        if row==25:continue
        cells[f'{col}{row+1 if row>=2 else row}']=copy.deepcopy(cell)
    cells['A2']=copy.deepcopy(old['A25']);cells['B2']=copy.deepcopy(old['B25'])
    cells['C2']={'cellValue':{'text':'110298043'}}
    cells['A25']['cellValue']={'text':'种类'};cells['B1']['cellValue']={'text':'零落'};cells['C1']['cellValue']={'text':'七七'}
    return cells

class Response:
    def __init__(self,body,status=200):self.body=body;self.status_code=status
    def json(self):return self.body

class SimulatedSession:
    def __init__(self):
        self.cells=fixture();self.calls=[];self.writes=[];self.fail_address=None;self.literal_formula=False
        self.sheets_key='sheetData';self.visibility_key='isVisible'
        self.wrapped_grid=False
        self.partial_header_format=False
        self.lag_reads=0;self.lag_cells=copy.deepcopy(self.cells);self.read_errors=0
        self.formulas={'B24':'=COUNTIFS(B2:B23,">0")','C24':'=COUNTIFS(C2:C23,">0")'}

    def recalculate_existing_formulas(self):
        for address,formula in self.formulas.items():
            col,start,end=re.search(r'COUNTIFS\(([A-Z]+)(\d+):[A-Z]+(\d+)',formula).groups()
            values=[cell_value(self.cells.get(f'{col}{r}')) for r in range(int(start),int(end)+1)]
            self.cells[address]['cellValue']={'number':sum(type(value) in (int,float) and value>0 for value in values)}
    def request(self,method,url,**kwargs):
        assert url.startswith('https://docs.qq.com/openapi/')
        assert kwargs['headers']=={'Client-Id':'test-client','Open-Id':'test-user','Access-Token':'test-secret'}
        assert kwargs['allow_redirects'] is False
        self.calls.append((method,url,kwargs));path=unquote(urlparse(url).path)
        if path.endswith('/converter'):
            assert kwargs['params']=={'type':2,'value':'DTestFixture'}
            return Response({'ret':0,'data':{'fileID':'300000000$test'}})
        if path.endswith('/sheets-info'):
            return Response({'ret':0,'data':{self.sheets_key:[{'sheetID':'sheet1','title':'工作表1','rowCount':25,'columnCount':3,self.visibility_key:True}]}})
        if method=='GET' and '/spreadsheet/v3/' in path:
            assert path.endswith('/sheet1/A1:C25')
            if self.writes and self.read_errors>0:
                self.read_errors-=1;raise OSError('simulated read timeout')
            cells=self.cells
            if self.writes and self.lag_reads>0:self.lag_reads-=1;cells=self.lag_cells
            rows=[{'values':[copy.deepcopy(cells.get(f'{column_name(ci)}{ri}',{})) for ci in range(1,4)]} for ri in range(1,26)]
            if self.partial_header_format:
                rows[0]['values'][2]['cellFormat']={'textFormat':copy.deepcopy(rows[0]['values'][2]['cellFormat'].get('textFormat',{}))}
            result={'gridData':{'startRow':0,'startColumn':0,'rows':rows},'version':'test-version','header':None}
            return Response({'ret':0,'data':result} if self.wrapped_grid else result)
        if method=='POST' and path.endswith('/batchUpdate'):
            payload=kwargs['json'];operations=payload['requests']
            assert len(operations)==1
            operation=operations[0]['updateRangeRequest'];assert operation['sheetId']=='sheet1'
            grid=operation['gridData'];assert len(grid['rows'])==1 and len(grid['rows'][0]['values'])==1
            address=f'{column_name(grid["startColumn"]+1)}{grid["startRow"]+1}'
            if address==self.fail_address:return Response({'ret':400005,'msg':'secret test-secret should never be exposed'})
            assert address not in self.formulas,'Existing total formulas must never be overwritten'
            cell=copy.deepcopy(grid['rows'][0]['values'][0]);self.writes.append((method,address,payload))
            self.cells.setdefault(address,{})['cellValue']=cell['cellValue']
            if 'cellFormat' in cell:self.cells[address]['cellFormat']=cell['cellFormat']
            self.recalculate_existing_formulas()
            return Response({'responses':[{'updateRangeResponse':{'updatedCells':1}}]})
        if '/values/' in path:
            suffix=path.split('/values/')[1];match=re.fullmatch(r'sheet1!([A-Z]+\d+):\1(:clear)?',suffix)
            assert match, suffix
            address=match[1]
            if address==self.fail_address:return Response({'ret':400005,'msg':'secret test-secret should never be exposed'})
            self.writes.append((method,address,copy.deepcopy(kwargs.get('json'))))
            if match[2]:
                assert method=='POST' and 'json' not in kwargs
                self.cells[address]['cellValue']={}
                self.recalculate_existing_formulas()
            else:
                assert method=='PUT'
                value=kwargs['json']['values'][0][0]
                if value.startswith('=') and not self.literal_formula:
                    col,start,end=re.search(r'COUNTIFS\(([A-Z]+)(\d+):[A-Z]+(\d+)',value).groups()
                    count=sum(float(cell_value(self.cells.get(f'{col}{r}')) or 0)>0 for r in range(int(start),int(end)+1))
                    self.cells[address]['cellValue']={'number':count}
                else:self.cells[address]['cellValue']={'text':value}
            return Response({'ret':0})
        raise AssertionError((method,path))

class TencentTests(unittest.TestCase):
    def setUp(self):
        self.session=SimulatedSession();self.client=TencentClient(Credentials('test-client','test-user','test-secret'),self.session)
        file_id,tab=self.client.resolve(LINK);self.client.sheets(file_id)
        self.book=OnlineWorkbook(self.client,file_id,LINK,{'工作表1':self.client.read(file_id,tab)})
        (HERE/'tmp').mkdir(exist_ok=True)

    def test_replace_blank_uid_and_unique_total(self):
        other={a:copy.deepcopy(v) for a,v in self.session.cells.items() if a.startswith('C') or a.startswith('A')}
        updates={n:0 for n in CARDS};updates['恋人']=2
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            result=self.book.replace_online('工作表1','呱',updates,td,'267480196')
            inv=self.book.inventory('工作表1','呱')
            self.assertEqual(inv['恋人'],2);self.assertTrue(all(v is None for n,v in inv.items() if n!='恋人'))
            self.assertEqual(cell_value(self.session.cells['B24']),1)
            self.assertEqual(self.session.cells['B25']['cellValue'],{'number':267480196})
            self.assertEqual(other,{a:v for a,v in self.session.cells.items() if a.startswith('C') or a.startswith('A')})
            self.assertEqual(self.session.cells['B7']['cellFormat'],{'textFormat':{'bold':True}})
            report=Path(result['backup']).read_text(encoding='utf-8')
            self.assertNotIn('test-secret',report)
            self.assertIn('写入并读回核对通过',report)
            self.session.writes.clear()
            self.book.replace_online('工作表1','呱',updates,td,'267480196')
            self.assertEqual(self.session.writes,[])
            self.assertEqual(self.book.inventory('工作表1','呱')['恋人'],2)

    def test_stale_target_and_label_block_all_writes(self):
        for address,value in [('B7',9),('B1','错误角色'),('A7','错误圣牌')]:
            with self.subTest(address=address):
                original=self.session.cells[address];self.session.cells[address]={'cellValue':{'text':str(value)}}
                with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
                    with self.assertRaises(ValueError):self.book.replace_online('工作表1','呱',{'恋人':2},td)
                self.assertEqual(self.session.writes,[]);self.session.cells[address]=original

    def test_other_column_concurrent_edit_preserved(self):
        self.session.cells['C7']['cellValue']={'number':7}
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:self.book.replace_online('工作表1','呱',{'恋人':2},td)
        self.assertEqual(cell_value(self.session.cells['C7']),7)
        self.assertEqual(cell_value(self.session.cells['B7']),2)

    def test_partial_failure_records_exact_progress(self):
        self.session.fail_address='B7'
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            with self.assertRaises(RuntimeError) as error:self.book.replace_online('工作表1','呱',{'魔法师':0,'恋人':2},td)
            self.assertNotIn('test-secret',str(error.exception))
            report=json.loads(next(Path(td).glob('*.json')).read_text(encoding='utf-8'))
            self.assertEqual(report['applied'],['B2']);self.assertIn('未完成',report['status'])
            self.assertIsNone(cell_value(self.session.cells['B2']))
            self.assertEqual(cell_value(self.session.cells['B7']),1)

    def test_formula_write_is_blocked_and_total_formula_preserved(self):
        calls=len(self.session.calls)
        with self.assertRaises(ValueError):self.client.write_cell(self.book.file_id,'sheet1','B24','=COUNTIFS(B2:B23,">0")')
        self.assertEqual(len(self.session.calls),calls)
        plan=self.book.plan('工作表1','呱',{'恋人':2},'267480196')
        self.assertNotIn('B24',[p['address'] for p in plan])
        self.assertEqual(self.book.total_formula('工作表1','呱'),'=COUNTIFS(B2:B23,">0")')
        before=dict(self.session.formulas)
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:self.book.replace_online('工作表1','呱',{'恋人':2},td)
        self.assertEqual(self.session.formulas,before)
        self.assertEqual(self.session.cells['B7']['cellValue'],{'number':2})
        legacy=[{'address':'B24','label':'总和（去重公式）','after':'=COUNTIFS(B2:B23,">0")'}]
        self.assertTrue(verify_plan(self.book.snapshots['工作表1'],'呱',legacy))

    def test_slow_read_visibility_waits_without_duplicate_writes(self):
        self.session.lag_reads=7
        clock=[0.]
        def sleep(seconds):clock[0]+=seconds
        messages=[]
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td,patch("genshin_assistant.integrations.tencent_docs.time.monotonic",side_effect=lambda:clock[0]),patch("genshin_assistant.integrations.tencent_docs.time.sleep",side_effect=sleep):
            result=self.book.replace_online('工作表1','呱',{},td,'267480196',progress=messages.append)
            report=json.loads(Path(result['backup']).read_text(encoding='utf-8'))
        self.assertGreater(clock[0],2)
        self.assertEqual(len(self.session.writes),1)
        self.assertEqual(len(report['read_checks']),8)
        self.assertTrue(report['read_checks'][0]['mismatches'])
        self.assertEqual(report['read_checks'][-1]['mismatches'],[])
        self.assertTrue(messages)

    def test_confirmation_timeout_then_read_only_recheck(self):
        self.session.lag_reads=100
        clock=[0.]
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            with patch("genshin_assistant.integrations.tencent_docs.time.monotonic",side_effect=lambda:clock[0]),patch("genshin_assistant.integrations.tencent_docs.time.sleep",side_effect=lambda seconds:clock.__setitem__(0,clock[0]+seconds)):
                with self.assertRaises(VerificationPending) as pending:
                    self.book.replace_online('工作表1','呱',{},td,'267480196',confirmation_seconds=3)
            path=Path(pending.exception.backup)
            report=json.loads(path.read_text(encoding='utf-8'))
            self.assertIn('已提交全部写入',report['status'])
            self.assertEqual(len(self.session.writes),1)
            writes=copy.deepcopy(self.session.writes);self.session.lag_reads=0
            result=self.book.recheck_record(path)
            self.assertTrue(result['read_only']);self.assertEqual(result['cells'],1)
            self.assertEqual(self.session.writes,writes)
            self.assertIn('只读复核通过',json.loads(path.read_text(encoding='utf-8'))['status'])
            report['plan'][-1]['address']='C25'
            path.write_text(json.dumps(report),encoding='utf-8')
            with self.assertRaises(ValueError):self.book.recheck_record(path)
            self.assertEqual(self.session.writes,writes)

    def test_read_timeout_after_successful_writes_is_retried_only_as_read(self):
        self.session.read_errors=2;clock=[0.]
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td,patch("genshin_assistant.integrations.tencent_docs.time.monotonic",side_effect=lambda:clock[0]),patch("genshin_assistant.integrations.tencent_docs.time.sleep",side_effect=lambda seconds:clock.__setitem__(0,clock[0]+seconds)):
            result=self.book.replace_online('工作表1','呱',{},td,'267480196')
            report=json.loads(Path(result['backup']).read_text(encoding='utf-8'))
        self.assertEqual(len(self.session.writes),1)
        self.assertEqual(len(report['read_checks']),3)
        self.assertIn('read_error',report['read_checks'][0])

    def test_link_credentials_and_duplicate_headers(self):
        for bad in ('https://evil.example/sheet/a','http://docs.qq.com/sheet/a','https://docs.qq.com.evil/sheet/a','https://docs.qq.com/smartsheet/a'):
            with self.assertRaises(ValueError):parse_link(bad)
        with self.assertRaises(ValueError):Credentials('','','').headers()
        with self.assertRaises(ValueError):self.book.plan('工作表1','呱',{'恋人':True})
        cells=fixture();cells['C1']['cellValue']={'text':'呱'}
        with self.assertRaises(ValueError):OnlineSnapshot('sheet1',cells)

    def test_current_and_legacy_sheet_lists(self):
        for key,visible_key in [('sheetData','isVisible'),('getSheet','isVibile')]:
            self.session.sheets_key=key;self.session.visibility_key=visible_key
            entries=self.client.sheets(self.book.file_id)
            self.assertEqual(entries[0]['sheetID'],'sheet1')
            self.assertIs(entries[0]['isVisible'],True)
            self.assertEqual(self.client.bounds['sheet1'],'A1:C25')

    def test_direct_and_wrapped_grid_responses(self):
        for wrapped in (False,True):
            self.session.wrapped_grid=wrapped
            snapshot=self.client.read(self.book.file_id,'sheet1')
            self.assertEqual(snapshot.layout['uid_row'],25)
            self.assertEqual(len(snapshot.inventory('呱')),22)
        with patch.object(self.session,'request',return_value=Response({'unexpected':'not success'})):
            with self.assertRaises(RuntimeError):self.client.read(self.book.file_id,'sheet1')
            with self.assertRaises(RuntimeError):self.client.write_cell(self.book.file_id,'sheet1','B2','1')

    def test_uid_row_two_replaces_exact_selected_column(self):
        self.session.cells=fixture_uid_row_two()
        self.session.formulas={'B25':'=COUNTIFS(B3:B24,">0")','C25':'=COUNTIFS(C3:C24,">0")'}
        self.book.snapshots['工作表1']=self.client.read(self.book.file_id,'sheet1')
        before=copy.deepcopy(self.session.cells)
        plan=self.book.plan('工作表1','七七',{'恋人':2},'267480196')
        self.assertEqual(next(p['address'] for p in plan if p.get('uid')),'C2')
        self.assertNotIn('C25',[p['address'] for p in plan])
        self.assertEqual(self.book.total_formula('工作表1','七七'),'=COUNTIFS(C3:C24,">0")')
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:self.book.replace_online('工作表1','七七',{'恋人':2},td,'267480196')
        self.assertEqual(self.session.cells['C2']['cellValue'],{'number':267480196})
        self.assertEqual(cell_value(self.session.cells['C8']),2)
        self.assertEqual(cell_value(self.session.cells['C25']),22)
        for address,cell in before.items():
            if address in ('C2','C8','C25'):continue
            self.assertEqual(self.session.cells[address],cell,address)
        self.session.writes.clear()
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:self.book.replace_online('工作表1','七七',{},td,'001234567')
        self.assertEqual(self.session.cells['C2']['cellValue'],{'number':1234567})
        self.assertEqual({a for _,a,_ in self.session.writes},{'C2'})

    @unittest.skipUnless((HERE/'app.py').is_file(),'Legacy Tk desktop is not shipped in the WinUI repository')
    def test_desktop_online_preview_and_async_write(self):
        import tkinter as tk
        from tkinterdnd2 import TkinterDnD
        from app import App
        from genshin_assistant.features.cards.core import Recognition,Evidence,combine
        root=TkinterDnD.Tk();root.withdraw();app=App(root)
        try:
            app.workbook=self.book;app.sheetbox['values']=['工作表1'];app.sheetvar.set('工作表1');app.select_sheet()
            app.rolevar.set('呱')
            result=Recognition([Evidence(n,2 if n=='恋人' else 0,'fixture','fixture',(0,0,1,1)) for n in CARDS],uids={'267480196'})
            app.merged=combine([result]);app.show_uids(result.uids);app.refresh_rows();app.verified.set(True);app.refresh_save()
            self.assertEqual(str(app.savebtn['state']),'normal')
            app.open_tencent();window=app.tencent_window;window.window.winfo_toplevel().withdraw();window.write_uid.set(True)
            with patch('tencent_ui.messagebox.showinfo') as info,patch('tencent_ui.messagebox.showerror') as error:
                window.prepare();self.assertIsNotNone(window.preview)
                self.assertEqual(str(window.writebtn['state']),'normal')
                with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
                    window.data=Path(td)
                    window.write()
                    deadline=time.monotonic()+5
                    while window.busy and time.monotonic()<deadline:root.update();time.sleep(.02)
                    self.assertFalse(window.busy);self.assertFalse(error.called);self.assertTrue(info.called)
                self.assertEqual(self.book.inventory('工作表1','呱')['恋人'],2)
                self.assertEqual(app.tree.item('魔法师','values')[2],'')
                self.assertEqual(app.uidvar.get(),'267480196')
                self.assertFalse(app.verified.get())
                self.assertIsNone(window.preview)
                info.reset_mock()
                with patch.object(window.window,'clipboard_clear'),patch.object(window.window,'clipboard_append') as clipboard:
                    window.copy_formula();clipboard.assert_called_once_with('=COUNTIFS(B2:B23,">0")')
                self.assertTrue(info.called)
                self.assertIn('B24',window.status.get())
            window.close()
        finally:root.destroy()

    def test_typed_number_write_and_success_count_validation(self):
        self.client.write_cell(self.book.file_id,'sheet1','B7',2)
        payload=self.session.writes[-1][2]
        self.assertEqual(payload['requests'][0]['updateRangeRequest']['gridData']['rows'][0]['values'][0]['cellValue'],{'number':2})
        with patch.object(self.session,'request',return_value=Response({'responses':[{'updateRangeResponse':{'updatedCells':0}}]})):
            with self.assertRaises(RuntimeError):self.client.write_cell(self.book.file_id,'sheet1','B7',3)

    def test_matching_text_quantity_is_converted_and_type_verified(self):
        self.session.cells=fixture_uid_row_two()
        self.session.formulas={'B25':'=COUNTIFS(B3:B24,">0")','C25':'=COUNTIFS(C3:C24,">0")'}
        self.session.cells['C8']['cellValue']={'text':'2'}
        self.session.cells['C3']['cellValue']={'text':'1'}
        self.book=OnlineWorkbook(self.client,self.book.file_id,LINK,{'工作表1':self.client.read(self.book.file_id,'sheet1')})
        formulas=copy.deepcopy(self.session.formulas)
        updates={'魔法师':1,'恋人':2,'女皇':0}
        plan=self.book.plan('工作表1','七七',updates,'267480196')
        self.assertEqual({item['address'] for item in plan},{'C3','C8','C5','C2'})
        self.assertTrue(verify_plan(self.book.snapshots['工作表1'],'七七',plan))
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            result=self.book.replace_online('工作表1','七七',updates,td,'267480196')
        self.assertEqual(self.session.cells['C3']['cellValue'],{'number':1})
        self.assertEqual(self.session.cells['C8']['cellValue'],{'number':2})
        self.assertIsNone(cell_value(self.session.cells['C5']))
        self.assertEqual(self.session.cells['C2']['cellValue'],{'number':267480196})
        self.assertEqual(self.session.formulas,formulas)
        self.assertFalse(any(address.endswith('25') for _,address,_ in self.session.writes))
        self.assertFalse(verify_plan(self.book.snapshots['工作表1'],'七七',result['plan']))
        self.session.cells['C8']['cellValue']={'text':'2'}
        saved=self.client.read(self.book.file_id,'sheet1')
        self.assertIn('C8',[item['address'] for item in verify_plan(saved,'七七',result['plan'])])

    def test_matching_text_uid_is_converted_and_numeric_zero_is_kept(self):
        self.session.cells['B25']['cellValue']={'text':'267480196'}
        self.book.snapshots['工作表1']=self.client.read(self.book.file_id,'sheet1')
        plan=self.book.plan('工作表1','呱',{},'267480196')
        self.assertEqual(len(plan),1)
        self.assertTrue(verify_plan(self.book.snapshots['工作表1'],'呱',plan))
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            self.book.replace_online('工作表1','呱',{},td,'267480196')
            self.assertEqual(self.session.cells['B25']['cellValue'],{'number':267480196})
            self.assertEqual(self.book.plan('工作表1','呱',{},'267480196'),[])
            self.book.replace_online('工作表1','呱',{},td,'0000')
            self.assertEqual(self.session.cells['B25']['cellValue'],{'number':0})
            self.assertEqual(self.book.plan('工作表1','呱',{},'0000'),[])
        with self.assertRaises(ValueError):self.book.plan('工作表1','呱',{},'1234567890123456')

    def test_add_header_reuses_empty_default_column_and_preserves_formula(self):
        self.session.cells=fixture_uid_row_two()
        self.session.formulas={'B25':'=COUNTIFS(B3:B24,">0")','C25':'=COUNTIFS(C3:C24,">0")'}
        self.session.cells['C1']['cellValue']={'text':'列6'}
        self.session.cells['C1']['cellFormat']={'textFormat':{'font':'Microsoft YaHei','fontSize':11,'bold':True,'color':{'red':255,'green':255,'blue':255,'alpha':255}},'horizontalAlignment':'CENTER','verticalAlignment':'CENTER','backgroundColor':{'red':0,'green':170,'blue':255},'borders':{'left':'THIN'},'padding':{'left':4}}
        self.session.partial_header_format=True
        self.session.cells['C2']['cellValue']={}
        for row in range(3,25):self.session.cells[f'C{row}']['cellValue']={}
        self.session.recalculate_existing_formulas()
        self.book.snapshots['工作表1']=self.client.read(self.book.file_id,'sheet1')
        before=copy.deepcopy(self.session.cells);formulas=copy.deepcopy(self.session.formulas)
        self.assertEqual(self.book.header_targets('工作表1')[0]['column'],'C')
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            result=self.book.add_header_online('工作表1',' 新朋友 ','C',td)
        self.assertEqual(result['name'],'新朋友')
        self.assertEqual(self.book.layout('工作表1')['headers']['新朋友'],'C')
        self.assertEqual([address for _,address,_ in self.session.writes],['C1'])
        self.assertEqual(self.session.writes[0][0],'PUT')
        self.assertEqual(self.session.writes[0][2],{'values':[['新朋友']]})
        self.assertEqual(self.session.cells['C1']['cellFormat'],before['C1']['cellFormat'])
        self.assertEqual(self.session.formulas,formulas)
        for address,cell in before.items():
            if address!='C1':self.assertEqual(self.session.cells[address],cell,address)

    def test_add_header_rejects_duplicate_busy_column_and_concurrent_edit(self):
        with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td:
            for name,column in [('呱','C'),('新朋友','C'),('=A1','C'),('','C')]:
                with self.subTest(name=name),self.assertRaises(ValueError):
                    self.book.add_header_online('工作表1',name,column,td)
            self.session.cells['C1']['cellValue']={'text':'列6'}
            for row in range(2,24):self.session.cells[f'C{row}']['cellValue']={}
            self.book.snapshots['工作表1']=self.client.read(self.book.file_id,'sheet1')
            self.session.cells['C7']['cellValue']={'number':1}
            with self.assertRaises(ValueError):self.book.add_header_online('工作表1','新朋友','C',td)
        self.assertEqual(self.session.writes,[])

    @unittest.skipUnless((HERE/'app.py').is_file(),'Legacy Tk desktop is not shipped in the WinUI repository')
    def test_new_header_dialog_and_async_online_selection(self):
        import tkinter as tk
        from tkinter import ttk
        from tkinterdnd2 import TkinterDnD
        from app import App
        self.session.cells=fixture_uid_row_two()
        self.session.formulas={'B25':'=COUNTIFS(B3:B24,">0")','C25':'=COUNTIFS(C3:C24,">0")'}
        self.session.cells['C1']['cellValue']={'text':'列6'}
        for row in range(2,25):self.session.cells['C'+str(row)]['cellValue']={}
        self.session.recalculate_existing_formulas()
        self.book.snapshots['工作表1']=self.client.read(self.book.file_id,'sheet1')
        root=TkinterDnD.Tk();root.withdraw()
        try:
            app=App(root);app.workbook=self.book;app.sheetvar.set('工作表1');app.select_sheet()
            app.addcolumnbtn.invoke()
            dialog=next(child for child in root.winfo_children() if isinstance(child,tk.Toplevel))
            dialog.withdraw()
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child;yield from descendants(child)
            widgets=list(descendants(dialog))
            entry=next(widget for widget in widgets if isinstance(widget,ttk.Entry) and not isinstance(widget,ttk.Combobox))
            entry.insert(0,'我的新列')
            with tempfile.TemporaryDirectory(dir=HERE/'tmp') as td,patch('tencent_ui.messagebox.showinfo'),patch('tencent_ui.messagebox.showerror') as error:
                with patch('app.DATA',Path(td)):
                    next(widget for widget in widgets if isinstance(widget,ttk.Button) and widget.cget('text')=='添加到表格').invoke()
                window=app.tencent_window;window.window.winfo_toplevel().withdraw()
                deadline=time.monotonic()+5
                while window.busy and time.monotonic()<deadline:root.update();time.sleep(.02)
                self.assertFalse(window.busy);self.assertFalse(error.called)
                self.assertEqual(app.rolevar.get(),'我的新列')
                self.assertIn('我的新列',app.rolebox['values'])
                self.assertEqual([address for _,address,_ in self.session.writes],['C1'])
            window.close()
        finally:root.destroy()

if __name__=='__main__':unittest.main(verbosity=2)
