"""Direct Tencent Docs OpenAPI integration. No cookies or unofficial APIs.

Official schemas: docs.qq.com/open/document/app/openapi/v2/sheet/ and
app/openapi/v3/sheet/get/get_range.html. Authorization is supplied by the user.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse,parse_qs,quote
import json
import re
import time
from genshin_assistant.features.cards.core import CARDS,column_name,column_number,TOTAL_LABELS,numeric_uid,header_targets,validate_header_change

GUIDE='https://docs.qq.com/open/document/app/get_started.html'
READ_RANGE='A1:AX100'

@dataclass(frozen=True)
class Credentials:
    client_id:str
    open_id:str
    access_token:str

    def headers(self):
        values={'Client-Id':self.client_id.strip(),'Open-Id':self.open_id.strip(),'Access-Token':self.access_token.strip()}
        if any(not v or '\r' in v or '\n' in v for v in values.values()):
            raise ValueError('请填写腾讯开放平台授权得到的 Client ID、Open ID 和 Access Token。')
        return values

def parse_link(link):
    url=urlparse(link.strip())
    if url.scheme!='https' or url.hostname!='docs.qq.com' or url.port not in (None,443) or url.username:
        raise ValueError('请输入 https://docs.qq.com/sheet/ 开头的普通在线表格链接。')
    match=re.fullmatch(r'/sheet/([A-Za-z0-9_-]+)',url.path.rstrip('/'))
    if not match:raise ValueError('此功能支持普通在线表格链接，不支持智能表格或文档链接。')
    return match[1],parse_qs(url.query).get('tab',[''])[0]

class TencentClient:
    def __init__(self,credentials,session=None):
        import requests
        self.headers=credentials.headers()
        self.session=session or requests.Session()
        self.bounds={}

    def request(self,method,path,**kwargs):
        try:
            response=self.session.request(method,'https://docs.qq.com'+path,
                headers=self.headers,timeout=(8,25),allow_redirects=False,**kwargs)
        except Exception:
            raise RuntimeError('连接腾讯文档失败，请检查网络后重新读取；未自动重试写入。') from None
        if response.status_code in (401,403):
            raise RuntimeError('腾讯文档授权无效、已过期，或当前账号没有表格权限。请更新授权配置。')
        if response.status_code==429:raise RuntimeError('腾讯文档接口访问过于频繁，请稍后重新读取。')
        if not 200<=response.status_code<300:raise RuntimeError(f'腾讯文档请求失败（HTTP {response.status_code}）。')
        try:body=response.json()
        except Exception:raise RuntimeError('腾讯文档返回内容无法解析，已停止操作。') from None
        if not isinstance(body,dict):raise RuntimeError('腾讯文档响应格式发生变化，已停止操作。')
        code=body.get('ret',body.get('code'))
        if code is None:
            # The live v3 read endpoint returns gridData directly with HTTP 200,
            # without a v2-style ret/data wrapper. Only this verified read shape
            # can bypass the business-code check; writes still require success.
            if method=='GET' and path.startswith('/openapi/spreadsheet/v3/files/') and isinstance(body.get('gridData'),dict):
                return body
            if method=='POST' and path.startswith('/openapi/spreadsheet/v3/files/') and path.endswith('/batchUpdate') and isinstance(body.get('responses'),list):
                return body
            raise RuntimeError('腾讯文档响应缺少可验证的结果，已停止操作。')
        if code!=0:
            # Don't copy remote error bodies into the UI/logs: some responses
            # contain the submitted request, including credentials.
            raise RuntimeError(f'腾讯文档接口未成功（业务码 {code}），请检查授权和编辑权限。')
        return body.get('data',body)

    def resolve(self,link):
        encoded,tab=parse_link(link)
        data=self.request('GET','/openapi/drive/v2/util/converter',params={'type':2,'value':encoded})
        file_id=data.get('fileID')
        if not isinstance(file_id,str) or not re.fullmatch(r'[A-Za-z0-9_$-]+',file_id):
            raise ValueError('未能获取在线表格编号。')
        return file_id,tab

    def sheets(self,file_id):
        data=self.request('GET',f'/openapi/sheetbook/v2/{quote(file_id,safe="")}/sheets-info')
        # The current service uses sheetData/isVisible. Older official examples
        # show getSheet/isVibile; support both without guessing an unknown shape.
        entries=data.get('sheetData',data.get('getSheet'))
        if not isinstance(entries,list):raise ValueError('工作表列表格式无法识别。')
        normalized=[]
        for raw in entries:
            if not isinstance(raw,dict):raise ValueError('工作表列表条目无法识别。')
            entry=dict(raw)
            entry['isVisible']=entry.get('isVisible',entry.get('isVibile',True))
            rows=min(100,max(1,int(entry.get('rowCount',100))))
            cols=min(50,max(1,int(entry.get('columnCount',50))))
            self.bounds[entry.get('sheetID')]=f'A1:{column_name(cols)}{rows}'
            normalized.append(entry)
        return normalized

    def read(self,file_id,sheet_id):
        area=self.bounds.get(sheet_id,READ_RANGE)
        data=self.request('GET',f'/openapi/spreadsheet/v3/files/{quote(file_id,safe="")}/{quote(sheet_id,safe="")}/{area}')
        grid=data.get('gridData')
        if not isinstance(grid,dict) or not isinstance(grid.get('rows'),list):
            raise ValueError('在线表格单元格格式无法识别。')
        cells={}
        first_row=int(grid.get('startRow',0));first_col=int(grid.get('startColumn',0))
        for ri,row in enumerate(grid['rows']):
            for ci,cell in enumerate(row.get('values',[])):
                cells[f'{column_name(first_col+ci+1)}{first_row+ri+1}']=cell or {}
        return OnlineSnapshot(sheet_id,cells)

    def write_cell(self,file_id,sheet_id,address,value,cell_format=None):
        if isinstance(value,str) and value.startswith('='):
            raise ValueError('普通腾讯 OpenAPI 不能按公式类型写入；已阻止公式文本覆盖，请保留原公式。')
        area=quote(sheet_id+'!'+address+':'+address,safe='!:')
        path=f'/openapi/sheetbook/v2/{quote(file_id,safe="")}/values/{area}'
        if value=='':self.request('POST',path+':clear')
        else:
            match=re.fullmatch(r'([A-Z]+)([1-9][0-9]*)',address)
            if not match:raise ValueError('写入单元格位置无效。')
            cell={'cellValue':{'number':value} if type(value)==int else {'text':str(value)}}
            if isinstance(cell_format,dict):cell['cellFormat']=cell_format
            data=self.request('POST',f'/openapi/spreadsheet/v3/files/{quote(file_id,safe="")}/batchUpdate',
                json={'requests':[{'updateRangeRequest':{'sheetId':sheet_id,'gridData':{'startRow':int(match[2])-1,
                    'startColumn':column_number(match[1])-1,'rows':[{'values':[cell]}]}}}]})
            responses=data.get('responses',[])
            if len(responses)!=1 or responses[0].get('updateRangeResponse',{}).get('updatedCells')!=1:
                raise RuntimeError('腾讯没有确认此单元格更新成功，请先只读核对。')

    def write_header(self,file_id,sheet_id,address,name):
        # Header names are plain text. The values-only endpoint deliberately
        # leaves all existing cell/table styles in place. A v3 CellFormat from
        # reads is partial and must not be round-tripped as a full style.
        if not re.fullmatch(r'([B-Z]|[A-Z]{2,3})1',address) or not name or name.startswith('='):
            raise ValueError('列名或表头位置无效。')
        area=quote(sheet_id+'!'+address+':'+address,safe='!:')
        self.request('PUT',f'/openapi/sheetbook/v2/{quote(file_id,safe="")}/values/{area}',json={'values':[[name]]})

def cell_value(cell):
    value=(cell or {}).get('cellValue') or {}
    if not isinstance(value,dict):raise ValueError('在线单元格内容格式发生变化。')
    for key in ('text','number','numberValue','bool','boolean'):
        if key in value:
            result=value[key]
            return None if result=='' else result
    if not value:return None
    if 'formula' in value:
        # A cached formula result, when present, is needed for read-back.
        formula=value['formula']
        if isinstance(formula,dict):
            return formula.get('result',formula.get('value'))
        return formula
    raise ValueError('该单元格包含不支持的类型，无法自动覆盖。')

def same_quantity(value,expected):
    if expected==0:return value in (None,'')
    # A matching text digit still needs replacement with a real number. Read
    # verification must also reject text, or formulas can keep ignoring it.
    return type(value) in (int,float) and value==expected

def same_quantity_uid(value,expected):
    return type(value) in (int,float) and value==expected

class OnlineSnapshot:
    def __init__(self,sheet_id,cells):
        self.sheet_id=sheet_id
        self.cells=cells
        headers={};rows={};total=None;uid_row=None
        for address,cell in cells.items():
            value=cell_value(cell)
            m=re.fullmatch(r'([A-Z]+)1',address)
            if m and m[1]!='A' and value not in (None,''):
                label=str(value).strip()
                if label in headers:raise ValueError('在线表格有重复列名：“'+label+'”。')
                headers[label]=m[1]
            m=re.fullmatch(r'A(\d+)',address)
            if m:
                row=int(m[1])
                if value in CARDS:
                    if value in rows:raise ValueError('在线表格有重复圣牌行：“'+value+'”。')
                    rows[value]=row
                if value in TOTAL_LABELS:
                    if total is not None:raise ValueError('在线表格有多个总和行。')
                    total=row
                if str(value or '').strip().upper()=='UID':
                    if uid_row is not None:raise ValueError('在线表格有多个 UID 行。')
                    uid_row=row
        if not headers or set(rows)!=set(CARDS) or total is None:
            raise ValueError('在线表格需在第一行放角色列名，A 列列出 22 种圣牌，并有“总和”或“种类”行（范围 A1:AX100）。')
        self.layout={'headers':headers,'rows':rows,'total':total,'uid_row':uid_row,'cells':cells}

    def inventory(self,role):
        col=self.layout['headers'].get(role)
        if not col:raise ValueError('在线表格找不到列名：“'+role+'”。')
        return {n:cell_value(self.cells.get(f'{col}{r}')) for n,r in self.layout['rows'].items()}

    def relevant(self,role):
        col=self.layout['headers'][role]
        addresses={f'{col}{r}' for r in self.layout['rows'].values()}
        addresses.add(f'{col}{self.layout["total"]}')
        if self.layout['uid_row']:addresses.add(f'{col}{self.layout["uid_row"]}')
        # Compare role headers and labels as well as target cells. Ignore visual
        # formatting and unrelated columns changed by collaborators.
        addresses.update(a for a in self.cells if re.fullmatch(r'[A-Z]+1',a) or a.startswith('A') and re.fullmatch(r'A\d+',a))
        return {a:(self.cells.get(a) or {}).get('cellValue') for a in sorted(addresses)}

class VerificationPending(RuntimeError):
    """Every write was acknowledged; read-back hasn't confirmed the result yet."""
    def __init__(self,message,backup):
        super().__init__(message);self.backup=str(backup)

def verify_plan(saved,role,plan):
    """Verify quantities as actual numbers and UID in the selected column."""
    layout=saved.layout
    if role not in layout['headers']:raise ValueError('复核时角色列名已发生变化。')
    col=layout['headers'][role]
    if not isinstance(plan,list) or not 1<=len(plan)<=24:raise ValueError('保存计划无效，无法复核。')
    mismatches=[]
    for change in plan:
        address=change.get('address');after=change.get('after')
        if not isinstance(after,str):raise ValueError('保存计划内容无效。')
        value=cell_value(saved.cells.get(address))
        if 'quantity' in change:
            name=change.get('label');quantity=change['quantity']
            if name not in layout['rows'] or address!=f'{col}{layout["rows"][name]}' or type(quantity)!=int or not 0<=quantity<=9999:
                raise ValueError('圣牌行或目标位置已发生变化，无法按旧计划复核。')
            match=same_quantity(value,quantity)
        elif change.get('uid'):
            if not layout['uid_row'] or address!=f'{col}{layout["uid_row"]}' or not re.fullmatch(r'[0-9]{1,20}',after):
                raise ValueError('UID 行或目标位置已发生变化，无法按旧计划复核。')
            match=same_quantity_uid(value,numeric_uid(after.zfill(4)))
        elif after.startswith('=') and address==f'{col}{layout["total"]}':
            # v3 only exposes a value, which cannot prove the cell really has a
            # formula. Old records must not pass on a cached numeric result.
            match=False
        else:raise ValueError('保存计划包含无法验证的项目，已停止复核。')
        if not match:
            # UID content need not be echoed in a dialog or diagnostic history.
            mismatches.append({'address':address,'label':change.get('label',''),'reason':
                'UID 尚未一致' if change.get('uid') else '旧记录包含公式写入；当前接口不能证明公式类型，请在网页恢复原公式' if after.startswith('=') else '数量尚未一致'})
    return mismatches

class OnlineWorkbook:
    online=True
    def __init__(self,client,file_id,link,sheets):
        self.client=client;self.file_id=file_id;self.link=link
        self.snapshots=sheets
        self.sheets={name:s.sheet_id for name,s in sheets.items()}
        self.path=link

    def layout(self,sheet):return self.snapshots[sheet].layout
    def inventory(self,sheet,role):return self.snapshots[sheet].inventory(role.strip())

    def header_limit(self,sheet):
        area=self.client.bounds.get(self.snapshots[sheet].sheet_id,READ_RANGE)
        return column_number(re.search(r':([A-Z]+)\d+$',area)[1])

    def header_targets(self,sheet):
        return header_targets(self.layout(sheet),cell_value,self.header_limit(sheet))

    def add_header_online(self,sheet,name,column,backup_dir,confirmation_seconds=30):
        if getattr(self,'revoked',False):raise ValueError('已清除本机授权，请重新连接并读取表格。')
        source=self.snapshots[sheet];limit=self.header_limit(sheet)
        name,target=validate_header_change(source.layout,name,column,cell_value,limit)
        latest=self.client.read(self.file_id,source.sheet_id)
        if any(source.layout[key]!=latest.layout[key] for key in ('headers','rows','total','uid_row')):
            raise ValueError('在线列名或圣牌行已发生变化，请重新读取后再添加，未写入。')
        validate_header_change(latest.layout,name,column,cell_value,limit)
        # This command updates only the selected first-row header. Existing
        # inventory, UID and total cells (including formulas) are never written.
        address=column+'1';backup_dir=Path(backup_dir);backup_dir.mkdir(parents=True,exist_ok=True)
        backup=backup_dir/f'腾讯文档列名_{time.time_ns()}.json'
        report={'url':self.link,'sheet':sheet,'address':address,'before':target['previous'],'after':name,'status':'准备添加列名'}
        backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        try:self.client.write_header(self.file_id,source.sheet_id,address,name)
        except Exception as exc:
            report['status']='请求未确认，请重新读取查看列名，勿重复添加'
            backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            raise RuntimeError(f'{exc}\n请重新读取表格查看列名是否已经添加，不要重复添加。') from None
        report['status']='已提交，等待读回';deadline=time.monotonic()+max(0,confirmation_seconds)
        while True:
            try:
                saved=self.client.read(self.file_id,source.sheet_id)
                if saved.layout['headers'].get(name)==column:
                    self.snapshots[sheet]=saved;report['status']='列名已写入并读回核对'
                    backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                    return {'name':name,'column':column,'backup':str(backup)}
            except Exception:pass
            remaining=deadline-time.monotonic()
            if remaining<=0:
                report['status']='已提交列名，读回暂未确认'
                backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                raise VerificationPending('列名已提交，读回暂未确认。请重新读取表格查看，不要重复添加。',backup)
            time.sleep(min(.6,remaining))

    def total_formula(self,sheet,role):
        layout=self.layout(sheet)
        if role not in layout['headers']:raise ValueError('在线表格列名不匹配。')
        col=layout['headers'][role];rows=sorted(layout['rows'].values())
        return (f'=COUNTIFS({col}{rows[0]}:{col}{rows[-1]},">0")' if rows==list(range(rows[0],rows[-1]+1)) else
            '='+ '+'.join(f'COUNTIFS({col}{r},">0")' for r in rows))

    def plan(self,sheet,role,updates,uid=''):
        source=self.snapshots[sheet];layout=source.layout
        if role not in layout['headers']:raise ValueError('在线表格列名不匹配。')
        if not updates and not uid:raise ValueError('没有需要覆盖的圣牌或 UID。')
        if uid:uid_number=numeric_uid(uid)
        if uid and not layout['uid_row']:raise ValueError('在线表格 A 列没有 UID 行，未写入。')
        col=layout['headers'][role];plan=[]
        for name,qty in updates.items():
            if name not in CARDS or type(qty)!=int or not 0<=qty<=9999:raise ValueError('圣牌或数量无效。')
            address=f'{col}{layout["rows"][name]}'
            if not same_quantity(cell_value(source.cells.get(address)),qty):
                plan.append({'address':address,'label':name,'before':cell_value(source.cells.get(address)),'after':'' if qty==0 else str(qty),'quantity':qty})
        # Never overwrite the total cell: OpenAPI values cannot create a real
        # formula. Existing online formulas recalculate from numeric quantities.
        if uid and layout['uid_row']:
            address=f'{col}{layout["uid_row"]}'
            if not same_quantity_uid(cell_value(source.cells.get(address)),uid_number):
                plan.append({'address':address,'label':'UID','before':cell_value(source.cells.get(address)),'after':str(uid_number),'uid':True})
        return plan

    def replace_online(self,sheet,role,updates,backup_dir,uid='',progress=None,confirmation_seconds=30):
        if getattr(self,'revoked',False):raise ValueError('已清除本机授权，请重新连接并读取表格。')
        source=self.snapshots[sheet]
        latest=self.client.read(self.file_id,source.sheet_id)
        if role not in latest.layout['headers'] or source.relevant(role)!=latest.relevant(role):
            raise ValueError('在线表格的目标列、列名或圣牌行已经变化。请重新读取后再核对，未写入。')
        plan=self.plan(sheet,role,updates,uid)
        if not plan:
            self.snapshots[sheet]=latest
            return {'updates':len(updates),'backup':None,'plan':[],'unchanged':True,'total_preserved':True}
        backup_dir=Path(backup_dir);backup_dir.mkdir(parents=True,exist_ok=True)
        backup=backup_dir/f'腾讯文档_{time.strftime("%Y%m%d_%H%M%S")}_{time.time_ns()%1000000:06d}.json'
        # No authorization headers or tokens are ever written into the backup.
        report={'url':self.link,'sheet':sheet,'role':role,'original':source.cells,'plan':plan,'applied':[],'status':'准备写入'}
        backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        try:
            for change in plan:
                value=change['quantity'] if change.get('quantity',0)>0 else change['after']
                if change.get('uid'):value=int(change['after'])
                self.client.write_cell(self.file_id,source.sheet_id,change['address'],value,
                    cell_format=(latest.cells.get(change['address']) or {}).get('cellFormat'))
                report['applied'].append(change['address'])
                backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        except Exception as exc:
            report['status']='写入未完成，请核对已写入区域';backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            raise RuntimeError(f'{exc}\n已确认提交 {len(report["applied"])}/{len(plan)} 项；请求中断时当前项也可能已提交。\n请先只读核对，不要重复保存。\n记录：{backup}') from None
        # Only reads are retried here. Tencent's read interface and formula
        # calculation can lag behind the visible edit. Never repeat the writes.
        started=time.monotonic();deadline=started+max(0,confirmation_seconds)
        report['status']='已提交全部写入，等待读回确认';report['read_checks']=[]
        while True:
            elapsed=round(time.monotonic()-started,1)
            if progress:progress(f'已提交 {len(plan)} 项，等待腾讯读回确认（{elapsed:g} 秒）……')
            try:
                saved=self.client.read(self.file_id,source.sheet_id)
                mismatches=verify_plan(saved,role,plan)
                report['read_checks'].append({'elapsed_seconds':elapsed,'mismatches':mismatches})
                confirmed=not mismatches
            except Exception as exc:
                report['read_checks'].append({'elapsed_seconds':elapsed,'read_error':str(exc)})
                confirmed=False
            backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            if confirmed:break
            remaining=deadline-time.monotonic()
            if remaining<=0:
                report['status']='已提交全部写入，读回尚未确认'
                backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                issues=report['read_checks'][-1].get('mismatches',[])
                detail='；'.join(item['address']+'：'+item['reason'] for item in issues)
                raise VerificationPending(f'腾讯已确认提交 {len(plan)} 项，暂时还没有完成读回确认。\n'
                    +(detail+'\n' if detail else '')+'请稍后点击“核对上次保存”；该操作只读取，不会重复写入。\n记录：'+str(backup),backup)
            time.sleep(min(1.5,remaining))
        self.snapshots[sheet]=saved;report['status']='写入并读回核对通过'
        backup.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        return {'updates':len(updates),'backup':str(backup),'plan':plan,'total_preserved':True}

    def recheck_record(self,path):
        path=Path(path);report=json.loads(path.read_text(encoding='utf-8'))
        if parse_link(report['url'])[0]!=parse_link(self.link)[0]:raise ValueError('保存记录属于另一份表格，已停止复核。')
        sheet,role=report['sheet'],report['role']
        if sheet not in self.snapshots:raise ValueError('请先读取保存记录对应的工作表：“'+sheet+'”。')
        saved=self.client.read(self.file_id,self.snapshots[sheet].sheet_id)
        mismatches=verify_plan(saved,role,report['plan'])
        report['recheck']={'mismatches':mismatches,'read_only':True,'time':time.strftime('%Y%m%d_%H%M%S')}
        if mismatches:
            report['status']='已提交，复核仍有不一致项目';path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            detail='；'.join(item['address']+'：'+item['reason'] for item in mismatches)
            raise VerificationPending('仅只读复核，未重复写入。\n'+detail+'\n请查看在线表格后再决定是否修改。',path)
        self.snapshots[sheet]=saved;report['status']='只读复核通过，未重复写入'
        path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        return {'backup':str(path),'sheet':sheet,'role':role,'cells':len(report['plan']),'read_only':True}

def same_quantity_positive(value):
    try:return float(value)>0
    except (ValueError,TypeError):return False
