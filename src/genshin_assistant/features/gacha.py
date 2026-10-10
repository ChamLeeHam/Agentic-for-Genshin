"""Genshin wish histories: official endpoints, local archives, no token persistence.

Protocol/schema references: DGP-Studio/SnapHutaoArchive BindingClient2;
biuuu/genshin-wish-export; UIGF-org UIGF v4.2. Implemented independently.
"""
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse,parse_qs,unquote
import hashlib,json,re,time,shutil,os,tempfile,requests
from genshin_assistant.integrations.miyoushe import MiyousheClient,request,ds,TAKUMI
from genshin_assistant.common.concurrency import RESOURCE_LOCKS

POOLS={'301':'角色活动祈愿','302':'武器活动祈愿','500':'集录祈愿','200':'常驻祈愿','100':'新手祈愿'}
ENDPOINT='https://public-operation-hk4e.mihoyo.com/gacha_info/api/getGachaLog'
LINK_HOSTS={'public-operation-hk4e.mihoyo.com','hk4e-api.mihoyo.com','webstatic.mihoyo.com','operation-webstatic.mihoyo.com','act.mihoyo.com'}
MAX_RECORDS=100_000
class GachaError(ValueError):pass

def uid_value(value):
    if isinstance(value,bool) or not re.fullmatch(r'[0-9]{6,15}',str(value)):raise GachaError('祈愿 UID 格式无效。')
    return str(value)
def group(pool):return '301' if pool=='400' else pool
def record(value,uid):
    if not isinstance(value,dict):raise GachaError('祈愿记录格式无效。')
    if 'uid' in value and uid_value(value['uid'])!=uid:raise GachaError('记录中存在不同的 UID，未保存。')
    identity=value.get('id')
    if not isinstance(identity,str) or not re.fullmatch(r'[0-9]{1,30}',identity):raise GachaError('记录编号必须是完整的数字字符串，未保存。')
    pool=str(value.get('gacha_type',''))
    if group(pool) not in POOLS:raise GachaError('记录包含不支持的祈愿类型。')
    if value.get('uigf_gacha_type') and str(value['uigf_gacha_type'])!=group(pool):raise GachaError('祈愿类型与统计分组不一致。')
    stamp=value.get('time','')
    if not isinstance(stamp,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}',stamp):raise GachaError('祈愿时间格式无效。')
    try:datetime.strptime(stamp,'%Y-%m-%d %H:%M:%S')
    except ValueError:raise GachaError('祈愿时间格式无效。') from None
    rank=str(value.get('rank_type',''))
    if rank not in ('','3','4','5'):raise GachaError('祈愿星级格式无效。')
    count=str(value.get('count','1'))
    if count!='1':raise GachaError('每条祈愿记录应对应一次抽卡，未保存。')
    item_id=str(value.get('item_id',''))
    if item_id and not re.fullmatch(r'[0-9]{1,20}',item_id):raise GachaError('祈愿物品编号格式无效。')
    name=value.get('name','')
    kind=value.get('item_type','')
    if not isinstance(name,str) or not isinstance(kind,str) or len(name)>160 or len(kind)>40:raise GachaError('祈愿物品资料格式无效。')
    if not name and not item_id:raise GachaError('记录缺少物品名称和编号。')
    return {'uid':uid,'id':identity,'gacha_type':pool,'uigf_gacha_type':group(pool),'item_id':item_id,'count':'1',
        'time':stamp,'name':''.join(c for c in name if c.isprintable()),'item_type':kind,'rank_type':rank}

def merge(old,new,uid):
    result={}
    for values in (old,new):
        for raw in values:
            row=record(raw,uid);key=row['id'];previous=result.get(key)
            if previous:
                if any(previous[k]!=row[k] for k in ('uigf_gacha_type','time')) or any(previous[k] and row[k] and previous[k]!=row[k] for k in ('rank_type','item_id')):
                    raise GachaError('同一记录编号的资料冲突，未覆盖本地记录。')
                # Names may differ by language; filled official fields take priority.
                row={k:(v if v!='' else previous.get(k,'')) for k,v in row.items()}
            result[key]=row
            if len(result)>MAX_RECORDS:raise GachaError('记录数量超出支持范围。')
    return sorted(result.values(),key=lambda r:int(r['id']))

def statistics(records):
    summaries=[];five=[]
    for pool,label in POOLS.items():
        values=[r for r in records if r['uigf_gacha_type']==pool]
        since=0;seen_five=False;intervals=[];missing=any(not r['rank_type'] for r in values)
        count5=count4=count3=0
        for row in values:
            since+=1
            if row['rank_type']=='5':
                count5+=1;exact=seen_five and not missing
                five.append({**row,'pool_name':label,'interval':str(since) if exact else f'至少 {since}','interval_exact':exact})
                if exact:intervals.append(since)
                seen_five=True;since=0
            elif row['rank_type']=='4':count4+=1
            elif row['rank_type']=='3':count3+=1
        summaries.append({'pool':pool,'name':label,'total':len(values),'five':count5,'four':count4,'three':count3,
            'unknown':len(values)-count5-count4-count3,'since_five':('—' if not values else '信息不完整' if missing else str(since) if seen_five else f'至少 {since}'),
            'average':f'{sum(intervals)/len(intervals):.1f}' if intervals else '—','average_samples':len(intervals),
            'five_rate':f'{100*count5/len(values):.2f}%' if values and not missing else '—'})
    return summaries,sorted(five,key=lambda r:int(r['id']),reverse=True)

class ArchiveStore:
    def __init__(self,directory):self.directory=Path(directory)
    def accounts(self):
        found=[]
        if not self.directory.exists():return found
        for path in sorted(self.directory.glob('*.json')):
            if not re.fullmatch(r'[0-9]{6,15}',path.stem):continue
            try:
                archive=self.load(path.stem)
                found.append({'uid':archive['uid'],'region':archive['region'],'label':'UID '+archive['uid']+' · 本地记录','count':len(archive['list'])})
            except (GachaError,OSError,json.JSONDecodeError):continue
        return found
    def load(self,uid):
        with RESOURCE_LOCKS.hold(('gacha-archive',str(self.directory.resolve()),uid_value(uid))):return self._load(uid)
    def _load(self,uid):
        uid=uid_value(uid);path=self.directory/(uid+'.json')
        if not path.exists():return {'uid':uid,'region':'','timezone':8,'updated_at':'','list':[]}
        if path.stat().st_size>60*1024**2:raise GachaError('本地祈愿存档过大。')
        data=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data,dict) or data.get('schema')!=1 or data.get('uid')!=uid or not isinstance(data.get('list'),list):raise GachaError('本地祈愿存档格式无效。')
        data['list']=merge([],data['list'],uid);return data
    def save_many(self,entries):
        entries=list(entries)
        with RESOURCE_LOCKS.hold_many(('gacha-archive',str(self.directory.resolve()),uid_value(uid)) for uid,_,_ in entries):return self._save_many(entries)
    def _save_many(self,entries):
        # Validate every account before touching any archive.
        prepared=[]
        for uid,region,values in entries:
            uid=uid_value(uid);old=self.load(uid);rows=merge(old['list'],values,uid)
            data={'schema':1,'uid':uid,'region':region or old.get('region',''),'timezone':8,
                'updated_at':datetime.now().astimezone().isoformat(timespec='seconds'),'list':rows}
            prepared.append((uid,data,len(rows)-len(old['list'])))
        self.directory.mkdir(parents=True,exist_ok=True);written=[]
        for uid,data,added in prepared:
            target=self.directory/(uid+'.json');backup=None
            if target.exists():
                backups=self.directory/'备份';backups.mkdir(exist_ok=True)
                backup=backups/(uid+'_'+str(time.time_ns())+'.json');shutil.copy2(target,backup)
            temporary=target.with_suffix('.tmp');temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(target)
            written.append({'uid':uid,'added':added,'total':len(data['list'])})
        return written
    def import_file(self,path):
        path=Path(path)
        if path.suffix.lower()!='.json' or path.stat().st_size>60*1024**2:raise GachaError('请选择不超过60MB的祈愿 JSON 文件。')
        try:body=json.loads(path.read_text(encoding='utf-8-sig'))
        except (UnicodeError,json.JSONDecodeError):raise GachaError('无法读取祈愿 JSON 文件。') from None
        if not isinstance(body,dict):raise GachaError('祈愿文件格式无效。')
        if isinstance(body.get('hk4e'),list):entries=body['hk4e']
        elif isinstance(body.get('list'),list):entries=[{'uid':body.get('uid') or body.get('info',{}).get('uid'),'list':body['list'],'timezone':body.get('timezone',8)}]
        else:raise GachaError('文件中没有原神祈愿记录（支持 UIGF 与本软件存档）。')
        if not entries or len(entries)>30:raise GachaError('文件中的祈愿账号数量无效。')
        pending=[];seen=set()
        for entry in entries:
            if not isinstance(entry,dict) or not isinstance(entry.get('list'),list) or len(entry['list'])>MAX_RECORDS:raise GachaError('祈愿记录列表无效。')
            uid=uid_value(entry.get('uid'))
            if uid in seen:raise GachaError('文件中的 UID 重复。')
            if entry.get('timezone',8)!=8:raise GachaError('当前仅支持国服（UTC+8）记录。')
            seen.add(uid);pending.append((uid,str(entry.get('region','')),entry['list']))
        return self.save_many(pending)
    def export(self,uid,path):
        archive=self.load(uid)
        if not archive['list']:raise GachaError('当前账号还没有可导出的记录。')
        path=Path(path)
        if path.suffix.lower()!='.json':raise GachaError('导出文件应使用 .json 后缀。')
        if path.resolve().is_relative_to(self.directory.resolve()):raise GachaError('请选择存档目录以外的导出位置，不能覆盖账号存档或备份。')
        rows=[{k:v for k,v in row.items() if k!='uid'} for row in archive['list']]
        body={'info':{'export_timestamp':str(int(time.time())),'export_app':'原神小助手','export_app_version':'1.0','version':'v4.2'},
              'hk4e':[{'uid':uid,'timezone':8,'lang':'zh-cn','list':rows}]}
        path.parent.mkdir(parents=True,exist_ok=True)
        descriptor,name=tempfile.mkstemp(prefix='wish-export-',suffix='.tmp',dir=path.parent);temporary=Path(name)
        try:
            with os.fdopen(descriptor,'w',encoding='utf-8') as output:output.write(json.dumps(body,ensure_ascii=False,indent=2))
            temporary.replace(path)
        finally:temporary.unlink(missing_ok=True)
        return {'path':str(path),'count':len(rows)}

class WishClient:
    def __init__(self,session=None,delay=.35):self.session=session or requests.Session();self.delay=delay
    @staticmethod
    def link_parameters(link):
        if not isinstance(link,str) or len(link)>32768:raise GachaError('祈愿历史链接格式无效。')
        try:
            url=urlparse(link.strip());allowed=url.scheme=='https' and url.hostname in LINK_HOSTS and not url.username and not url.password and url.port in (None,443)
        except ValueError:raise GachaError('请使用格式完整的国服官方祈愿历史链接。') from None
        if not allowed:raise GachaError('请使用国服游戏内的官方祈愿历史链接。')
        query=parse_qs(url.query,keep_blank_values=True)
        if not query.get('authkey') and '?' in url.fragment:query=parse_qs(url.fragment.split('?',1)[1],keep_blank_values=True)
        if any(len(v)!=1 for k,v in query.items() if k in ('authkey','region','game_biz')):raise GachaError('链接中的授权字段重复。')
        key=query.get('authkey',[''])[0]
        # Raw base64 plus signs in a pasted URL must not turn into spaces.
        if not key or len(key)>16384:raise GachaError('链接缺少祈愿临时授权，请在游戏中重新打开历史记录。')
        if query.get('game_biz',['hk4e_cn'])[0]!='hk4e_cn':raise GachaError('当前仅支持国服原神祈愿记录。')
        region=query.get('region',[''])[0]
        if region and region not in ('cn_gf01','cn_qd01'):raise GachaError('链接服务器与国服不一致。')
        return {'authkey':key.replace(' ','+'),'authkey_ver':'1','sign_type':'2','auth_appid':'webview_gacha','game_biz':'hk4e_cn','lang':'zh-cn',**({'region':region} if region else {})}
    @staticmethod
    def from_authorization(auth,role,session=None):
        client=MiyousheClient(auth,session=session)
        if (role.uid,role.region) not in {(r.uid,r.region) for r in client.roles()}:raise GachaError('所选角色不属于当前登录，请重新读取角色。')
        cookie=f'stuid={auth.account_id};stoken={auth.stoken}'+(f';mid={auth.mid}' if auth.mid else '')
        headers={'Cookie':cookie,'Content-Type':'application/json','Accept':'application/json','Referer':'https://app.mihoyo.com',
            'User-Agent':'okhttp/4.9.3','x-rpc-app_version':'2.28.1','x-rpc-client_type':'2','x-rpc-device_id':auth.device_id,
            'x-rpc-device_name':'Windows','x-rpc-device_model':'Windows','DS':ds(salt='dWCcD2FsOUXEstC5f9xubswZxEeoBOTc')}
        body={'auth_appid':'webview_gacha','game_biz':'hk4e_cn','game_uid':int(role.uid),'region':role.region}
        data=request(client.session,'POST',TAKUMI+'/binding/api/genAuthKey',headers=headers,json=body,_stage='获取祈愿临时授权')
        key=data.get('authkey')
        if not isinstance(key,str) or not key or len(key)>16384:raise GachaError('未能取得祈愿授权，可改用游戏内历史记录链接。')
        return {'authkey':unquote(key),'authkey_ver':str(data.get('authkey_ver',1)),'sign_type':str(data.get('sign_type',2)),
            'auth_appid':'webview_gacha','game_biz':'hk4e_cn','region':role.region,'lang':'zh-cn'}
    def page(self,parameters,pool,page,cursor):
        params={**parameters,'gacha_type':pool,'page':page,'size':20,'end_id':cursor}
        try:
            response=self.session.get(ENDPOINT,params=params,headers={'Accept':'application/json','User-Agent':'Mozilla/5.0'},timeout=(8,20),allow_redirects=False)
        except requests.RequestException:raise GachaError('网络暂时无法读取祈愿记录，本地记录已保留。') from None
        if response.status_code==429:raise GachaError('祈愿查询过于频繁，请稍后再试。')
        if response.status_code!=200:raise GachaError(f'祈愿服务暂时不可用（HTTP {response.status_code}）。')
        try:body=response.json()
        except Exception:raise GachaError('祈愿服务返回格式无法解析。') from None
        if not isinstance(body,dict) or type(body.get('retcode'))!=int:raise GachaError('祈愿服务返回格式无效。')
        if body['retcode'] in (-101,-102,-103,-100,-111,10001):raise GachaError('祈愿临时授权已失效，请重新获取授权或历史记录链接。')
        if body['retcode']!=0:raise GachaError(f'祈愿服务未完成请求（代码 {body["retcode"]}），可重新取得历史记录链接后再试。')
        data=body.get('data')
        if not isinstance(data,dict) or not isinstance(data.get('list'),list) or len(data['list'])>20:raise GachaError('祈愿记录分页格式无效。')
        return data
    def fetch(self,parameters,store,expected_uid='',progress=None,full=False):
        expected_uid=uid_value(expected_uid) if expected_uid else '';uid=expected_uid;values=[];known=set();previous_loaded=False
        for pool,label in POOLS.items():
            cursor='0';seen_cursors=set()
            for number in range(1,501):
                if progress:progress(f'正在读取{label}，第 {number} 页……')
                data=self.page(parameters,pool,number,cursor);entries=data['list']
                if data.get('region') and parameters.get('region') and data['region']!=parameters['region']:raise GachaError('祈愿返回服务器不一致，未保存。')
                if not entries:break
                page_rows=[]
                for entry in entries:
                    if not isinstance(entry,dict):raise GachaError('祈愿记录格式无效。')
                    row_uid=uid_value(entry.get('uid'))
                    if uid and row_uid!=uid:raise GachaError('祈愿链接与所选 UID 不一致，未保存。')
                    uid=row_uid;row=record(entry,uid)
                    if row['uigf_gacha_type']!=pool:raise GachaError('返回记录的卡池不一致，未保存。')
                    page_rows.append(row)
                if not previous_loaded:
                    known=set() if full else {r['id'] for r in store.load(uid)['list']};previous_loaded=True
                values.extend(page_rows)
                next_cursor=page_rows[-1]['id']
                if next_cursor==cursor or next_cursor in seen_cursors or int(next_cursor)>=int(cursor) and cursor!='0':raise GachaError('祈愿分页未前进，已停止，本地记录保持原样。')
                seen_cursors.add(next_cursor);cursor=next_cursor
                if any(r['id'] in known for r in page_rows) or len(entries)<20:break
                if self.delay:time.sleep(self.delay)
            else:raise GachaError('祈愿查询超过页数限制，本地记录未改动。')
        if not uid or not values:raise GachaError('没有查询到可确认的记录，本地存档未改动；最新祈愿可能需要稍后再读取。')
        outcome=store.save_many([(uid,parameters.get('region',''),values)])[0]
        return outcome

def _read_cache_bytes(file,limit):
    """Read only, sharing existing browser mappings and delete handles on Windows."""
    if os.name!='nt':
        with file.open('rb') as handle:return handle.read(limit)
    import ctypes,msvcrt
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    create=kernel.CreateFileW
    create.argtypes=(wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE)
    create.restype=wintypes.HANDLE
    close=kernel.CloseHandle;close.argtypes=(wintypes.HANDLE,);close.restype=wintypes.BOOL
    # GENERIC_READ, FILE_SHARE_READ | WRITE | DELETE, OPEN_EXISTING.
    handle=create(str(file),0x80000000,7,None,3,0x80,None)
    if handle==ctypes.c_void_p(-1).value:raise ctypes.WinError(ctypes.get_last_error())
    try:descriptor=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
    except Exception:
        close(handle);raise
    try:stream=os.fdopen(descriptor,'rb')
    except Exception:
        os.close(descriptor);raise
    with stream:return stream.read(limit)

def cached_link(game_executable):
    executable=Path(game_executable).resolve()
    if executable.name.casefold() not in ('yuanshen.exe','genshinimpact.exe') or not executable.is_file():raise GachaError('请选择原神游戏目录中的 YuanShen.exe 或 GenshinImpact.exe。')
    roots=[executable.parent/'YuanShen_Data/webCaches',executable.parent/'GenshinImpact_Data/webCaches']
    files=[];unreadable=[]
    for root in roots:
        try:
            if not root.is_dir():continue
        except OSError:
            unreadable.append(True);continue
        for directory,_,names in os.walk(root,onerror=lambda error:unreadable.append(True)):
            parent=Path(directory)
            if parent.name!='Cache_Data':continue
            for name in names:
                if not re.fullmatch(r'data_[0-9]+',name):continue
                file=parent/name
                try:
                    metadata=file.stat()
                    if file.is_file():files.append((file,metadata.st_mtime,metadata.st_size))
                except OSError:unreadable.append(True)
    # Prefer the response-body cache, then the newest candidates. Index files
    # are fallbacks; failure to open one must not abort other readable files.
    files.sort(key=lambda item:(item[0].name=='data_2',item[1]),reverse=True)
    if not files:
        if unreadable:raise GachaError('游戏网页缓存暂时无法读取，可使用“从登录账号获取”，或关闭游戏后重试。')
        raise GachaError('没有找到游戏网页缓存，请先在游戏里打开祈愿历史记录。')
    links=[];budget=96*1024**2;read_files=0
    for file,_,size in files[:32]:
        if budget<=0 or read_files>=8:break
        take=min(size,32*1024**2,budget)
        if take<=0:continue
        try:raw=_read_cache_bytes(file,take)
        except OSError:
            unreadable.append(True);continue
        read_files+=1
        budget-=len(raw);text=raw.decode('latin1',errors='ignore').replace('\\u0026','&').replace('&amp;','&')
        for match in re.finditer(r'https://[^\s\x00-\x20<>"\x7f-\xff]{20,20000}',text):
            candidate=match.group(0)
            try:
                WishClient.link_parameters(candidate);query=parse_qs(urlparse(candidate).query)
                stamp=int(query.get('timestamp',['0'])[0]);links.append((stamp,len(links),candidate))
            except (GachaError,ValueError):continue
    if not links:
        if unreadable:raise GachaError('未能从可读取的缓存中找到祈愿链接，部分文件正在被占用或无法访问。可使用“从登录账号获取”，或打开游戏祈愿历史记录后关闭游戏再重试。')
        raise GachaError('缓存中未找到有效祈愿链接，请在游戏中重新打开历史记录，或使用“从登录账号获取”。')
    return max(links,key=lambda row:(row[0],row[1]))[2]
