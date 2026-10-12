"""Local diagnostic lookup/export; only validated anonymous traces leave the store."""
import copy,json,re,time,uuid
from pathlib import Path
from genshin_assistant.common.paths import ASSETS
from genshin_assistant.ai.journal import validate


class RunDiagnostics:
    def __init__(self,manager):
        self.manager=manager;self.store=manager.traces;self.links={};self.link_warning=False
        self.catalog=json.loads((ASSETS/'ai-evaluation-catalog.json').read_text('utf-8'))
        self.case_ids={r['case_id'] for r in self.catalog}
        if self.store.directory:
            try:
                path=self.store.directory/'记录案例关联.json'
                if path.exists():
                    if path.stat().st_size>32000:raise ValueError()
                    values=json.loads(path.read_text('utf-8'))
                    if not isinstance(values,dict) or len(values)>100:raise ValueError()
                    for key,value in values.items():
                        if re.fullmatch('[0-9a-f]{32}',key) and value in self.case_ids:self.links[key]=value
                        else:self.link_warning=True
            except (OSError,ValueError,TypeError):self.link_warning=True

    @staticmethod
    def _id(value):
        if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{32}',value):raise ValueError('请选择有效的请求编号。')
        return value

    def _records(self):
        snapshot=self.store.snapshot()
        rows=[*snapshot['active'],*reversed(snapshot['recent'])]
        known={r['request_id'] for r in rows}
        with self.store.lock:
            filtered={k:v for k,v in self.links.items() if k in known}
            if filtered!=self.links:
                if self.store.directory:
                    try:self.store._atomic('记录案例关联.json',filtered)
                    except OSError:self.link_warning=True
                self.links=filtered
        return rows

    def list(self,p=None):
        query=(p or {}).get('query','')
        if not isinstance(query,str) or query and not re.fullmatch('[0-9a-f]{4,32}',query):raise ValueError('请输入至少 4 位的请求编号，或清空后查看全部。')
        rows=[]
        for record in self._records():
            if query and not record['request_id'].startswith(query):continue
            try:validate([record])
            except ValueError:continue
            usage=record.get('usage',{})
            rows.append({k:record.get(k) for k in ('request_id','origin','status','recorded_at','recorded_at_source','elapsed_ms','error_code')}
                        | {'model_calls':usage.get('model_calls'),'tool_calls':usage.get('tool_calls'),
                           'total_tokens':usage.get('total_tokens'),'case_id':self.links.get(record['request_id'])})
            if len(rows)==100:break
        return {'records':rows,'retention_days':self.store.retention_days,'max_records':self.store.retain,
                'warning':self.store.restore_warning or self.store.storage_error or self.link_warning,'cases':self.catalog}

    def get(self,p):
        selected=self._id(p.get('request_id'))
        row=next((r for r in self._records() if r['request_id']==selected),None)
        if row is None:raise ValueError('这条记录已过期或不在本机，请刷新列表。')
        try:validate([row])
        except ValueError:raise ValueError('这条记录的脱敏结构校验未通过，无法查看或导出。') from None
        return {'request':copy.deepcopy(row),'case_id':self.links.get(selected)}

    def link(self,p):
        selected=self.get(p)['request']['request_id'];case=p.get('case_id')
        if case is not None and (not isinstance(case,str) or case not in self.case_ids):raise ValueError('请选择列表中的评测案例。')
        with self.store.lock:
            known={r['request_id'] for r in self._records()}
            updated={k:v for k,v in self.links.items() if k in known}
            if case is None:updated.pop(selected,None)
            else:updated[selected]=case
            while len(updated)>100:updated.pop(next(iter(updated)))
            if self.store.directory:
                try:self.store._atomic('记录案例关联.json',updated)
                except OSError:raise ValueError('案例关联未能保存，请检查数据目录。') from None
            self.links=updated
        return {'request_id':selected,'case_id':case}

    def export(self,p):
        result=self.get(p);value=p.get('path')
        if not isinstance(value,str) or not value or len(value)>2048:raise ValueError('请选择诊断文件保存位置。')
        target=Path(value).expanduser().resolve()
        if target.suffix.lower()!='.json' or not target.parent.is_dir():raise ValueError('请保存为现有目录中的 JSON 文件。')
        if target.is_relative_to(ASSETS.resolve()) or self.store.directory and target.is_relative_to(self.store.directory.parent.parent.resolve()):raise ValueError('请将诊断文件保存到数据目录以外，例如下载文件夹。')
        if target.exists():
            try:
                if target.stat().st_size>16*1024*1024 or json.loads(target.read_text('utf-8')).get('diagnostic_version')!='1.0':raise ValueError()
            except (OSError,ValueError,AttributeError):raise ValueError('该位置已有其他文件，请换一个诊断文件名。') from None
        document={'diagnostic_version':'1.0','exported_at':int(time.time()),'case_id':result['case_id'],'request':result['request']}
        temp=target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            temp.write_text(json.dumps(document,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(target)
        except OSError:raise ValueError('诊断文件未能保存，请检查所选目录。') from None
        finally:temp.unlink(missing_ok=True)
        return {'request_id':result['request']['request_id'],'path':str(target),'case_id':result['case_id']}

    def configure(self,p):
        result=self.store.configure_retention(p.get('retention_days'))
        self.manager.prune_records()
        self._records()
        return result
