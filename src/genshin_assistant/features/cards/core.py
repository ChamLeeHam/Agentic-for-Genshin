"""Offline recognition and lossless, replacement-only XLSX updates."""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import math
import os
import posixpath
import re
import shutil
import tempfile
import time
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

CARDS = ['魔法师','女祭司','女皇','皇帝','圣职者','恋人','战车','力量','隐者','命运之轮','正义','倒吊人','死神','节制','魔鬼','塔','星','月亮','太阳','审判','世界','愚者']
TOTAL_LABELS=('总和','合计','总计','种类','种类总数')
NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
ET.register_namespace('', NS)
ET.register_namespace('r', REL)
Q = lambda name: f'{{{NS}}}{name}'

def clean(text):
    return re.sub(r'[\s·:：,，。._\-]+','',unicodedata.normalize('NFKC',str(text or ''))).strip()

def column_number(name):
    value=0
    for ch in name:
        value=value*26+ord(ch)-64
    return value

def column_name(n):
    text=''
    while n:
        n,r=divmod(n-1,26)
        text=chr(65+r)+text
    return text

def numeric_uid(uid):
    if not isinstance(uid,str) or not re.fullmatch(r'[0-9]{4,20}',uid):
        raise ValueError('UID 应为识别出的数字。')
    value=int(uid)
    if value>999999999999999:
        raise ValueError('UID 超过表格数字的精确范围，已停止写入以避免数字被改变。')
    return value

def header_targets(layout,reader,max_column=16384):
    """Offer unused default-name columns first, then an empty column on the right."""
    cells=layout['cells'];targets=[]
    for label,col in layout['headers'].items():
        if not re.fullmatch(r'列\d+',label):continue
        values=[reader(cells.get(f'{col}{row}')) for row in layout['rows'].values()]
        uid=reader(cells.get(f'{col}{layout["uid_row"]}')) if layout['uid_row'] else None
        if all(value in (None,'',0) for value in values) and uid in (None,''):
            targets.append({'column':col,'previous':label,'title':f'{col} 列（原名：{label}）'})
    used=[1]
    for address,cell in cells.items():
        has_formula=(cell.find(Q('f')) is not None) if isinstance(cell,ET.Element) else 'formula' in ((cell or {}).get('cellValue') or {})
        if reader(cell) not in (None,'') or has_formula:
            used.append(column_number(re.match(r'[A-Z]+',address)[0]))
    next_column=max(used)+1
    if next_column<=max_column:
        col=column_name(next_column)
        targets.append({'column':col,'previous':'','title':f'{col} 列（右侧空白列）'})
    return targets

def validate_header_change(layout,name,column,reader,max_column=16384):
    name=name.strip()
    if not name or len(name)>80 or re.search(r'[\x00-\x1f]',name) or name.startswith('='):
        raise ValueError('请输入 1 至 80 个字符的列名，不要包含换行或以 = 开头。')
    if name in layout['headers']:raise ValueError('这个列名已经存在，请使用不同的名字。')
    target=next((item for item in header_targets(layout,reader,max_column) if item['column']==column),None)
    if not target:raise ValueError('所选列已不是空列，请重新读取表格后再添加。')
    return name,target

MAX_WORKBOOK_BYTES = 32 * 1024**2
MAX_WORKBOOK_ENTRIES = 2048
MAX_WORKBOOK_PART_BYTES = 16 * 1024**2
MAX_WORKBOOK_EXPANDED_BYTES = 64 * 1024**2
MAX_WORKBOOK_COMPRESSION_RATIO = 200


class WorkbookFile:
    def __init__(self,path):
        self.path=Path(path).resolve()
        if self.path.suffix.lower()!='.xlsx':
            raise ValueError('请选择 .xlsx 表格。')
        with self.path.open('rb') as source:
            self.content=source.read(MAX_WORKBOOK_BYTES+1)
        if len(self.content)>MAX_WORKBOOK_BYTES:
            raise ValueError('表格文件过大，请选择不超过 32MB 的 XLSX 文件。')
        self.fingerprint=hashlib.sha256(self.content).hexdigest()
        import io
        with zipfile.ZipFile(io.BytesIO(self.content)) as z:
            self.infos=z.infolist()
            if len(self.infos)>MAX_WORKBOOK_ENTRIES or len({i.filename for i in self.infos})!=len(self.infos):
                raise ValueError('表格压缩包条目过多或包含重复名称。')
            total=0
            for info in self.infos:
                total+=info.file_size
                if (info.file_size>MAX_WORKBOOK_PART_BYTES or total>MAX_WORKBOOK_EXPANDED_BYTES
                        or info.file_size>max(1,info.compress_size)*MAX_WORKBOOK_COMPRESSION_RATIO):
                    raise ValueError('表格解压大小或压缩比例超出安全限制。')
            self.parts={}
            total=0
            for info in self.infos:
                with z.open(info) as part:
                    value=part.read(min(MAX_WORKBOOK_PART_BYTES,MAX_WORKBOOK_EXPANDED_BYTES-total)+1)
                total+=len(value)
                if len(value)>MAX_WORKBOOK_PART_BYTES or total>MAX_WORKBOOK_EXPANDED_BYTES:
                    raise ValueError('表格实际解压大小超出安全限制。')
                self.parts[info.filename]=value
        root=ET.fromstring(self.parts['xl/workbook.xml'])
        rels=ET.fromstring(self.parts['xl/_rels/workbook.xml.rels'])
        relationships={r.attrib['Id']:r.attrib['Target'] for r in rels}
        self.sheets={}
        for s in root.findall(Q('sheets')+'/'+Q('sheet')):
            target=relationships[s.attrib[f'{{{REL}}}id']]
            name=posixpath.normpath('xl/'+target) if not target.startswith('/') else target.lstrip('/')
            self.sheets[s.attrib['name']]=name
        self.strings=[]
        if 'xl/sharedStrings.xml' in self.parts:
            self.strings=[''.join(si.itertext()) for si in ET.fromstring(self.parts['xl/sharedStrings.xml'])]

    def cell_value(self,c):
        if c is None:
            return None
        if c.attrib.get('t')=='inlineStr':
            return ''.join(c.find(Q('is')).itertext()) if c.find(Q('is')) is not None else None
        v=c.find(Q('v'))
        if v is None or v.text is None:
            return None
        if c.attrib.get('t')=='s':
            return self.strings[int(v.text)]
        if c.attrib.get('t') in ('str','e'):
            return v.text
        try:
            return float(v.text) if '.' in v.text else int(v.text)
        except ValueError:
            return v.text

    def layout(self,sheet_name):
        if sheet_name not in self.sheets:
            raise ValueError('工作表不存在。')
        root=ET.fromstring(self.parts[self.sheets[sheet_name]])
        cells={c.attrib['r']:c for c in root.iter(Q('c'))}
        headers={}
        for address,c in cells.items():
            m=re.fullmatch(r'([A-Z]+)1',address)
            value=self.cell_value(c)
            if m and m[1]!='A' and value not in (None,''):
                label=str(value).strip()
                if label in headers:
                    raise ValueError(f'列名“{label}”重复，请先改成不同的列名。')
                headers[label]=m[1]
        rows={}
        total=None;uid_row=None
        for address,c in cells.items():
            m=re.fullmatch(r'A(\d+)',address)
            if not m:
                continue
            value=self.cell_value(c)
            if value in CARDS:
                if value in rows:
                    raise ValueError(f'圣牌“{value}”出现多行，不能确定写入位置。')
                rows[value]=int(m[1])
            if value in TOTAL_LABELS:
                if total is not None:raise ValueError('表格有多个总和或种类行，无法确定统计位置。')
                total=int(m[1])
            if str(value or '').strip().upper()=='UID':
                if uid_row is not None:raise ValueError('表格有多个 UID 行，无法确定回写位置。')
                uid_row=int(m[1])
        if not headers or not rows or total is None:
            raise ValueError('表格应为：第一行是角色列名，A 列是圣牌名称，并有“总和”或“种类”行。')
        return {'root':root,'cells':cells,'headers':headers,'rows':rows,'total':total,'uid_row':uid_row}

    def inventory(self,sheet_name,header):
        layout=self.layout(sheet_name)
        if header.strip() not in layout['headers']:
            raise ValueError(f'找不到列名“{header}”。请从下拉列表选择，或输入完全一致的列名。')
        col=layout['headers'][header.strip()]
        return {name:self.cell_value(layout['cells'].get(f'{col}{row}')) for name,row in layout['rows'].items()}

    def header_targets(self,sheet_name):
        return header_targets(self.layout(sheet_name),self.cell_value)

    def add_header(self,sheet_name,name,column,destination,backup_dir):
        if hashlib.sha256(self.path.read_bytes()).hexdigest()!=self.fingerprint:
            raise ValueError('表格已发生变化，请重新载入后再添加列名。')
        layout=self.layout(sheet_name)
        name,target=validate_header_change(layout,name,column,self.cell_value)
        address=column+'1';text=self.parts[self.sheets[sheet_name]].decode('utf-8')
        pattern=rf'<c\b[^>]*\br="{address}"[^>]*(?:/>|>.*?</c>)'
        found=re.search(pattern,text,re.S)
        content=f'<is><t>{escape(name)}</t></is>'
        if found:
            opening=re.match(r'<c\b[^>]*',found[0])[0].rstrip('/')
            opening=re.sub(r'\s+t="[^"]*"','',opening)
            if not target['previous']:
                previous=layout['cells'].get(column_name(column_number(column)-1)+'1')
                if previous is not None:
                    opening=re.sub(r'\s+s="[^"]*"','',opening)
                    if 's' in previous.attrib:opening+=f' s="{previous.attrib["s"]}"'
            text=text[:found.start()]+opening+' t="inlineStr">'+content+'</c>'+text[found.end():]
        else:
            row=re.search(r'(<row\b[^>]*\br="1"[^>]*>)(.*?)(</row>)',text,re.S)
            if row is None:raise ValueError('表格第一行缺失，无法添加列名。')
            previous=layout['cells'].get(column_name(column_number(column)-1)+'1')
            style=f' s="{previous.attrib["s"]}"' if previous is not None and 's' in previous.attrib else ''
            new=f'<c r="{address}"{style} t="inlineStr">'+content+'</c>'
            position=len(row[2])
            for cell in re.finditer(r'<c\b[^>]*\br="([A-Z]+)\d+"',row[2]):
                if column_number(cell[1])>column_number(column):position=cell.start();break
            text=text[:row.start(2)]+row[2][:position]+new+row[2][position:]+text[row.end(2):]
        dimension=re.search(r'<dimension\b[^>]*\bref="([^"]+)"',text)
        if dimension:
            last=re.fullmatch(r'([A-Z]+)(\d+)',dimension[1].split(':')[-1])
            if last and column_number(column)>column_number(last[1]):
                start=dimension[1].split(':')[0]
                text=text[:dimension.start(1)]+start+':'+column+last[2]+text[dimension.end(1):]
        destination=Path(destination).resolve()
        if destination.suffix.lower()!='.xlsx':raise ValueError('保存文件应以 .xlsx 结尾。')
        destination.parent.mkdir(parents=True,exist_ok=True);backup=None
        if destination.exists():
            backup_dir=Path(backup_dir);backup_dir.mkdir(parents=True,exist_ok=True)
            backup=backup_dir/f'{destination.stem}_列名_{time.time_ns()}.xlsx'
            shutil.copy2(destination,backup)
        handle,temporary=tempfile.mkstemp(suffix='.xlsx',prefix='saint-header-',dir=destination.parent)
        os.close(handle)
        try:
            with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED) as archive:
                for info in self.infos:
                    archive.writestr(info,text.encode('utf-8') if info.filename==self.sheets[sheet_name] else self.parts[info.filename])
            saved=WorkbookFile(temporary)
            if saved.layout(sheet_name)['headers'].get(name)!=column:raise ValueError('列名保存检查失败。')
            os.replace(temporary,destination)
        finally:
            if os.path.exists(temporary):os.unlink(temporary)
        return {'path':str(destination),'name':name,'column':column,'backup':str(backup) if backup else None}

    def replace(self,sheet_name,header,updates,destination,backup_dir,uid=''):
        if hashlib.sha256(self.path.read_bytes()).hexdigest()!=self.fingerprint:
            raise ValueError('表格在识别期间发生了变化。请重新载入表格后再保存。')
        layout=self.layout(sheet_name)
        if header.strip() not in layout['headers']:
            raise ValueError('列名与表格不一致，已停止保存。')
        if not updates and not uid:
            raise ValueError('没有选择要替换的圣牌。')
        if uid:
            uid_number=numeric_uid(uid)
            if layout['uid_row'] is None:raise ValueError('A 列没有 UID 行，请添加 UID 行并重新载入表格。')
        for name,value in updates.items():
            if name not in layout['rows']:
                raise ValueError(f'表格内找不到“{name}”。')
            if not isinstance(value,int) or isinstance(value,bool) or not 0<=value<=9999:
                raise ValueError(f'“{name}”的数量应为 0 至 9999 的整数。')
        col=layout['headers'][header.strip()]
        # Edit the original sheet text locally. All unmodified workbook parts and
        # all unmodified cells retain their exact original bytes and namespaces.
        text=self.parts[self.sheets[sheet_name]].decode('utf-8')
        cells=layout['cells']
        def set_cell(address,value=None,formula=None,as_text=False):
            nonlocal text
            # Quantities of zero are true blank cells. Keep numeric zero for
            # formula totals, where a zero result is meaningful.
            body=(f'<f>{formula.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")}</f><v>{value}</v>'
                if formula else ('' if value==0 else f'<v>{value}</v>'))
            if as_text:body=f'<is><t>{value}</t></is>'
            pattern=rf'<c\b[^>]*\br="{address}"[^>]*(?:/>|>.*?</c>)'
            m=re.search(pattern,text,flags=re.S)
            if m:
                old=m[0]
                opening=re.match(r'<c\b[^>]*',old)[0].rstrip('/')
                opening=re.sub(r'\s+t="[^"]*"','',opening)
                if as_text:opening+=' t="inlineStr"'
                new=opening+'>'+body+'</c>'
                text=text[:m.start()]+new+text[m.end():]
            else:
                if not body:return  # An already missing cell is already blank.
                row_number=int(re.search(r'\d+',address)[0])
                rowpat=rf'(<row\b[^>]*\br="{row_number}"[^>]*>)(.*?)(</row>)'
                rm=re.search(rowpat,text,flags=re.S)
                style=cells.get(f'A{row_number}')
                sty=f' s="{style.attrib["s"]}"' if style is not None and 's' in style.attrib else ''
                datatype=' t="inlineStr"' if as_text else ''
                new=f'<c r="{address}"{sty}{datatype}>'+body+'</c>'
                if rm:
                    content=rm[2]
                    wanted=column_number(re.match('[A-Z]+',address)[0])
                    insertion=len(content)
                    for cm in re.finditer(r'<c\b[^>]*\br="([A-Z]+)\d+"',content):
                        if column_number(cm[1])>wanted:
                            insertion=cm.start(); break
                    content=content[:insertion]+new+content[insertion:]
                    text=text[:rm.start(2)]+content+text[rm.end(2):]
                else:
                    # The card labels guarantee that data rows normally exist.
                    raise ValueError(f'第 {row_number} 行缺失，无法写入。')
        for name,value in updates.items():
            set_cell(f'{col}{layout["rows"][name]}',value)
        if uid:
            # Unlike empty card quantities, a numeric UID of zero is a value.
            set_cell(f'{col}{layout["uid_row"]}',str(uid_number))
        # Normalize legacy zero quantities in the selected role column only.
        for name,row in layout['rows'].items():
            if updates and name not in updates and self.cell_value(cells.get(f'{col}{row}'))==0:
                set_cell(f'{col}{row}',0)
        for role,role_col in layout['headers'].items():
            if not updates and role_col!=col:continue
            total=0
            for name,row in layout['rows'].items():
                v=updates.get(name) if role_col==col and name in updates else self.cell_value(cells.get(f'{role_col}{row}'))
                if isinstance(v,(int,float)) and v>0: total+=1
            rows=sorted(layout['rows'].values())
            if rows==list(range(rows[0],rows[-1]+1)):
                formula=f'COUNTIFS({role_col}{rows[0]}:{role_col}{rows[-1]},">0")'
            else:
                formula='+'.join(f'COUNTIFS({role_col}{r},">0")' for r in rows)
            set_cell(f'{role_col}{layout["total"]}',total,formula)
        target=Path(destination).resolve()
        if target.suffix.lower()!='.xlsx':
            raise ValueError('保存文件应以 .xlsx 结尾。')
        target.parent.mkdir(parents=True,exist_ok=True)
        backup=None
        if target.exists():
            backup_dir=Path(backup_dir)
            backup_dir.mkdir(parents=True,exist_ok=True)
            backup=backup_dir/f'{target.stem}_{time.strftime("%Y%m%d_%H%M%S")}_{time.time_ns()%1000000:06d}.xlsx'
            shutil.copy2(target,backup)
        handle,temp=tempfile.mkstemp(suffix='.xlsx',prefix='saint-',dir=target.parent)
        os.close(handle)
        try:
            with zipfile.ZipFile(temp,'w',compression=zipfile.ZIP_DEFLATED) as z:
                for info in self.infos:
                    z.writestr(info,text.encode('utf-8') if info.filename==self.sheets[sheet_name] else self.parts[info.filename])
            with zipfile.ZipFile(temp) as z:
                if z.testzip(): raise ValueError('保存检查失败。')
                actual=ET.fromstring(z.read(self.sheets[sheet_name]))
                ac={c.attrib['r']:c for c in actual.iter(Q('c'))}
                for name,value in updates.items():
                    expected=None if value==0 else value
                    if self.cell_value(ac.get(f'{col}{layout["rows"][name]}'))!=expected:
                        raise ValueError('数量写入检查失败。')
                if uid and (type(self.cell_value(ac.get(f'{col}{layout["uid_row"]}'))) not in (int,float) or self.cell_value(ac.get(f'{col}{layout["uid_row"]}'))!=uid_number):
                    raise ValueError('UID 回写检查失败。')
            os.replace(temp,target)
        finally:
            if os.path.exists(temp): os.unlink(temp)
        return {'path':str(target),'backup':str(backup) if backup else None,'updates':len(updates),
            'uid_cell':f'{col}{layout["uid_row"]}' if uid else None}

@dataclass
class Evidence:
    name:str
    quantity:int|None
    note:str
    image:str
    rect:tuple[int,int,int,int]
    method:str='grid'

@dataclass
class Recognition:
    evidence:list[Evidence]=field(default_factory=list)
    roles:set[str]=field(default_factory=set)
    warnings:list[str]=field(default_factory=list)
    text:list[str]=field(default_factory=list)
    uids:set[str]=field(default_factory=set)

def extract_uids(text):
    """Only accept decimal digits explicitly following UID, preserving zeros."""
    text=unicodedata.normalize('NFKC',str(text or ''))
    return {re.sub(r'\s+','',m[1]) for m in re.finditer(
        r'(?<![A-Za-z0-9])UID\s*[:：]?\s*([0-9](?:[0-9 ]*[0-9])?)(?![A-Za-z0-9])',text,re.I)
        if 4<=len(re.sub(r'\s+','',m[1]))<=20}

def uid_display(uids):
    if len(uids)==1:return next(iter(uids))
    if uids:return 'UID 不一致：'+'、'.join(sorted(uids))
    return ''

def classify_slot(patch):
    """Ignore exterior corners when checking a blue, undecorated card slot.

    patch is HSV. Owned cards retain their pale illustrated frame; empty slots
    have a nearly all-blue inner panel even on gray backgrounds.
    """
    white=float(((patch[:,:,1]<90)&(patch[:,:,2]>145)).mean())
    blue=float(((patch[:,:,0]>95)&(patch[:,:,0]<130)&(patch[:,:,1]>110)).mean())
    height,width=patch.shape[:2]
    center=patch[round(height*.20):round(height*.78),round(width*.22):round(width*.78)]
    if center.size:
        inner_blue=float(((center[:,:,0]>95)&(center[:,:,0]<135)&(center[:,:,1]>70)).mean())
        inner_white=float(((center[:,:,1]<90)&(center[:,:,2]>145)).mean())
    else:inner_blue=0.;inner_white=1.
    if white>.13:
        return 1,'彩色卡面：已拥有；未显示张数，按拥有记 1'
    if ((blue>.82 and white<.055) or
        (blue>.55 and white<.10 and inner_blue>.90 and inner_white<.04)):
        return 0,'蓝色空槽：未拥有'
    return None,'卡面状态不确定，请人工核对'

class Recognizer:
    def __init__(self):
        self.engine=None

    def ocr(self,array,**kwargs):
        if self.engine is None:
            from rapidocr import RapidOCR
            self.engine=RapidOCR(params={'EngineConfig.onnxruntime.intra_op_num_threads':2,'EngineConfig.onnxruntime.inter_op_num_threads':2})
        return self.engine(array,**kwargs)

    def read_header(self,im,top,headers,result):
        """Use source resolution: the small UID line loses digits at width 428."""
        import cv2,numpy as np
        from PIL import Image
        if top<12:return
        crop=im.crop((0,0,im.width,min(im.height,round(top))))
        scale=min(4.,max(1.,1280/crop.width))
        crop=crop.resize((round(crop.width*scale),round(crop.height*scale)),Image.Resampling.LANCZOS)
        try:
            output=self.ocr(cv2.cvtColor(np.asarray(crop),cv2.COLOR_RGB2BGR),use_det=True,use_cls=True,use_rec=True)
            if output is None or not output.txts:return
            accepted=[]
            for text,score in zip(output.txts,output.scores):
                result.text.append(text)
                if float(score)<.80:continue
                accepted.append(text)
                result.uids.update(extract_uids(text))
                normalized=clean(text)
                for role in headers:
                    if normalized in (clean(role),'角色'+clean(role),'角色名'+clean(role),'昵称'+clean(role)):
                        result.roles.add(role)
            # OCR may put the label and digits in neighboring boxes. Join only
            # boxes on the same baseline, never a different header line.
            boxes=getattr(output,'boxes',None)
            if boxes is not None:
                for i,(label,score) in enumerate(zip(output.txts,output.scores)):
                    if float(score)<.80 or not re.search(r'\bUID\s*[:：]?\s*$',label,re.I):continue
                    a=np.asarray(boxes[i]);ay=float(a[:,1].mean());ah=float(np.ptp(a[:,1]));ax=float(a[:,0].max())
                    for j,(digits,ds) in enumerate(zip(output.txts,output.scores)):
                        if i==j or float(ds)<.85 or not re.fullmatch(r'\s*[0-9]{4,20}\s*',digits):continue
                        b=np.asarray(boxes[j]);gap=float(b[:,0].min())-ax
                        if 0<=gap<=max(12,ah*3) and abs(float(b[:,1].mean())-ay)<ah*.5:
                            result.uids.update(extract_uids(label+' '+digits))
        except Exception:
            result.warnings.append('图片顶部文字未能识别，请人工核对 UID 和列名。')

    def read_quantity(self,im,rect):
        """Read a numeric circular badge from the original-resolution corner.

        The card's apex/decoration is not a count. A candidate must be in the
        upper-right outside corner and have a nearly complete pale circular rim.
        """
        import cv2,numpy as np
        from PIL import Image
        x,y,w,h=rect
        default=(1,'彩色卡面：已拥有，未见数量角标，记 1 张')
        if w<24:return default
        left=max(0,round(x+w*.56));top=max(0,round(y-h*.055))
        right=min(im.width,round(x+w*1.10));bottom=min(im.height,round(y+h*.17))
        if right<=left or bottom<=top:return default
        scale=min(6.,max(1.,512/w))
        roi=im.crop((left,top,right,bottom))
        roi=roi.resize((round(roi.width*scale),round(roi.height*scale)),Image.Resampling.LANCZOS)
        rgb=np.asarray(roi)
        gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
        minimum=max(6,round(w*scale*.075));maximum=max(minimum+2,round(w*scale*.17))
        circles=cv2.HoughCircles(gray,cv2.HOUGH_GRADIENT,dp=1.,minDist=minimum,
            param1=100,param2=24,minRadius=minimum,maxRadius=maximum)
        if circles is None:return default
        candidates=[]
        angles=np.linspace(0,2*np.pi,72,endpoint=False)
        for cx,cy,r in circles[0]:
            relative_x=(left+float(cx)/scale-x)/w
            relative_y=(top+float(cy)/scale-y)/h
            if not (.74<relative_x<1.06 and -.035<relative_y<.115):continue
            # A genuine badge has a gray rim all around it. Card frame curves
            # and white artwork occupy only part of a candidate circle.
            ring=[]
            for radius in (.92,1.,1.08):
                xx=np.rint(cx+np.cos(angles)*r*radius).astype(int)
                yy=np.rint(cy+np.sin(angles)*r*radius).astype(int)
                inside=(xx>=0)&(xx<rgb.shape[1])&(yy>=0)&(yy<rgb.shape[0])
                if inside.mean()<.95:continue
                pixels=hsv[yy[inside],xx[inside]]
                ring.append(float(((pixels[:,1]<105)&(pixels[:,2]>115)).mean()))
            if not ring or max(ring)<.62:continue
            xx=np.rint(cx+np.cos(angles)*r*1.24).astype(int)
            yy=np.rint(cy+np.sin(angles)*r*1.24).astype(int)
            inside=(xx>=0)&(xx<rgb.shape[1])&(yy>=0)&(yy<rgb.shape[0])
            if inside.sum()<50 or np.median(hsv[yy[inside],xx[inside],2])>165:continue
            digit=roi.crop((round(cx-r*.70),round(cy-r*.76),round(cx+r*.70),round(cy+r*.76)))
            digit=digit.resize((112,112),Image.Resampling.LANCZOS)
            number=None
            try:
                output=self.ocr(cv2.cvtColor(np.asarray(digit),cv2.COLOR_RGB2BGR),
                    use_det=False,use_cls=False,use_rec=True)
                if output.txts:
                    text=unicodedata.normalize('NFKC',output.txts[0]).strip()
                    if re.fullmatch(r'[1-9]\d{0,2}',text) and float(output.scores[0])>=.85:
                        number=int(text)
            except Exception:pass
            candidates.append(number)
        if not candidates:return default
        values={n for n in candidates if n is not None}
        if len(values)==1:
            number=next(iter(values))
            return number,f'右上角数量角标：{number} 张'
        return None,'检测到数量角标，但数字无法确认，请核对数量'

    def recognize(self,path,start_card,headers):
        import cv2
        import numpy as np
        from PIL import Image,ImageOps
        with Image.open(path) as src:
            im=ImageOps.exif_transpose(src).convert('RGB')
        if im.width*im.height>50000000:
            raise ValueError('图片过大，请先裁剪到圣牌区域。')
        factor=428/im.width
        if im.height*factor>10000:
            raise ValueError('图片过长，请分成几张截图。')
        image=np.asarray(im.resize((428,max(1,round(im.height*factor))),Image.Resampling.LANCZOS))
        height,width=image.shape[:2]
        hsv=cv2.cvtColor(image,cv2.COLOR_RGB2HSV)
        mask=((hsv[:,:,2]>140)&((hsv[:,:,1]<100)|((hsv[:,:,0]>90)&(hsv[:,:,0]<125)))).astype('uint8')*255
        mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
        contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        rects=[]
        for contour in contours:
            x,y,w,h=cv2.boundingRect(contour)
            if 65<=w<=155 and 2.0<=h/w<=2.8 and h>=160:
                rects.append((x,y,w,h))
        result=Recognition()
        self.read_header(im,min(r[1] for r in rects)/factor if rects else min(im.height,im.width*.35),headers,result)
        if not rects:
            result.warnings.append('未检测到三列圣牌槽。请裁剪到与示例一致的界面，或手动填写结果。')
            return result
        rects.sort(key=lambda r:r[1]+r[3]/2)
        median_h=float(np.median([r[3] for r in rects]))
        groups=[]
        for rect in rects:
            cy=rect[1]+rect[3]/2
            if not groups or abs(cy-np.mean([r[1]+r[3]/2 for r in groups[-1]]))>median_h*.35:
                groups.append([rect])
            else: groups[-1].append(rect)
        if any(len(g)>3 for g in groups):
            result.warnings.append('检测到超过三列的卡槽，无法按固定顺序匹配。')
            return result
        # Three centers are inferred from complete rows; a single last-row card
        # uses the explicitly visible three-column screen geometry.
        complete=[sorted(g,key=lambda r:r[0]) for g in groups if len(g)==3]
        if complete:
            centers=[float(np.median([g[c][0]+g[c][2]/2 for g in complete])) for c in range(3)]
        else: centers=[width*.19,width*.50,width*.81]
        gaps=np.diff(centers)
        if np.min(gaps)<80 or np.max(gaps)/np.min(gaps)>1.2:
            result.warnings.append('卡槽没有形成均匀三列，已停止按位置识别。')
            return result
        group_y=[float(np.median([r[1]+r[3]/2 for r in g])) for g in groups]
        step=float(np.median(np.diff(group_y))) if len(group_y)>1 else median_h*1.2
        if len(group_y)>1 and not median_h*1.02<step<median_h*1.6:
            result.warnings.append('卡槽行距不符合示例，已停止按位置识别。')
            return result
        start=CARDS.index(start_card)
        for gi,group in enumerate(groups):
            row_index=round((group_y[gi]-group_y[0])/step)
            if abs(group_y[gi]-(group_y[0]+row_index*step))>median_h*.18:
                result.warnings.append('某一卡槽行没有对齐，已跳过。'); continue
            used=set()
            for x,y,w,h in sorted(group,key=lambda r:r[0]):
                cx=x+w/2
                ci=min(range(3),key=lambda c:abs(cx-centers[c]))
                if ci in used or abs(cx-centers[ci])>w*.3:
                    result.warnings.append('某一卡槽列没有对齐，已跳过。'); continue
                used.add(ci)
                index=start+row_index*3+ci
                if index>=len(CARDS): continue
                name=CARDS[index]
                patch=hsv[y:y+h,x:x+w]
                quantity,note=classify_slot(patch)
                rect=tuple(round(v/factor) for v in (x,y,w,h))
                if quantity==1:
                    quantity,note=self.read_quantity(im,rect)
                # Only readable, exact labels may correct or reject a slot map.
                label=image[y+h+3:min(height,y+h+46),x:x+w]
                if label.shape[0]>=18:
                    try:
                        lr=self.ocr(cv2.cvtColor(label,cv2.COLOR_RGB2BGR),use_det=False,use_cls=False,use_rec=True)
                        if lr.txts:
                            text=clean(lr.txts[0]); score=float(lr.scores[0])
                            if text in CARDS and score>=.85 and text!=name:
                                result.warnings.append(f'位置应为“{name}”，文字却是“{text}”。请检查起始圣牌或截图顺序。')
                                quantity=None
                                note=f'名称冲突：文字“{text}”，需要核对顺序'
                            elif text==name and score>=.85:
                                note+='；名称已核对'
                    except Exception:
                        pass
                result.evidence.append(Evidence(name,quantity,note,str(path),rect))
        if im.width<300:
            result.warnings.append('图片宽度不足 300 像素，名称使用固定顺序定位。请核对起始圣牌，尽量使用原始截图。')
        return result

def combine(results):
    combined={}
    for result in results:
        for e in result.evidence:
            combined.setdefault(e.name,[]).append(e)
    merged={}
    for name,items in combined.items():
        values={e.quantity for e in items if e.quantity is not None}
        if len(values)>1:
            merged[name]=(None,'多张图片结果冲突，请人工填写',items)
        elif not values:
            merged[name]=(None,'无法确定，请人工填写',items)
        else:
            value=next(iter(values))
            merged[name]=(value,items[0].note+('；重复图片已去重' if len(items)>1 else ''),items)
    return merged
