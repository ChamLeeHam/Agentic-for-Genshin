"""Real resin values, isolated by account/role; no visibility-setting writes.

Protocol reference: genshin.py get_genshin_notes (dailyNote).
Authentication reuses the project's existing MYS record-token/device client.
"""
from collections import OrderedDict
import copy,json,re,time
from genshin_assistant.features.panels.owned import OwnedClient,RECORD,trace_header,UA
from genshin_assistant.features.panels.showcase import PanelError
from genshin_assistant.features.battles.records import signed_query
from genshin_assistant.integrations.miyoushe import SignError,MiyousheClient,ds
from genshin_assistant.features.signin.verification import binding_key

class NoteError(ValueError):pass
class NoteVerificationRequired(NoteError):
    def __init__(self,message,code=None):super().__init__(message);self.code=code

def integer(value,maximum=10000):
    if type(value)is int and 0<=value<=maximum:return value
    if isinstance(value,str) and re.fullmatch(r'\d{1,9}',value) and int(value)<=maximum:return int(value)
    return None

def normalize(data,role,now):
    if not isinstance(data,dict):raise NoteError('米游社便笺数据格式无法确认。')
    current=integer(data.get('current_resin'));maximum=integer(data.get('max_resin'))
    if current is None or not maximum:raise NoteError('米游社未返回有效树脂数值，请稍后刷新。')
    seconds=integer(data.get('resin_recovery_time'),604800)
    full=current>=maximum
    if full:seconds=0
    elif seconds==0:seconds=None
    return {'available':True,'uid':role.uid,'region':role.region,'nickname':role.nickname,'current':current,'maximum':maximum,
            'full':full,'recovery_seconds':seconds,'recovery_at':int(now+seconds) if seconds is not None else None,
            'checked_at':int(now),'cached':False}

class NoteClient(OwnedClient):
    def read_response(self,url,headers):
        self.guard()
        with self.session.get(url,headers=headers,stream=True,timeout=(5,15),allow_redirects=False)as response:
            if response.status_code!=200:raise NoteError(f'便笺服务暂时不可用（HTTP {response.status_code}），请稍后刷新。')
            raw=bytearray();began=time.monotonic()
            for block in response.iter_content(16384):
                self.guard();raw.extend(block)
                if len(raw)>500000 or time.monotonic()-began>20:raise NoteError('便笺响应过大或过慢，请稍后刷新。')
            obj=json.loads(raw);trace=response.headers.get('x-trace-id','')
        self.guard()
        if not isinstance(obj,dict) or type(obj.get('retcode'))is not int:raise NoteError('便笺响应格式无法确认。')
        return obj,trace
    def account_note(self,role):
        # The native widget is an authenticated, read-only account endpoint.
        # It returns no role ID. Never assume which role a multi-role account
        # has selected in another client, and never change its selection here.
        self.guard();roles=MiyousheClient(self.auth,session=self.session).roles();self.guard()
        if {(r.uid,r.region)for r in roles}!={(role.uid,role.region)}:
            raise NoteError('客户端便笺不返回角色编号，当前账号无法唯一确认所选角色。请在米游社查看；未显示其他角色的数据。')
        headers={'Cookie':f'stuid={self.auth.account_id};stoken={self.auth.stoken}'+(f';mid={self.auth.mid}'if self.auth.mid else''),
            'DS':ds(salt='t0qEgfub6cvueAPgR5m9aQWWVciEer7v'),'x-rpc-device_id':self.device_id,'x-rpc-device_fp':self.device_fp,
            'x-rpc-app_version':'2.112.0','x-rpc-client_type':'1','x-rpc-device_name':'Windows','x-rpc-sys_version':'10.0',
            'x-rpc-page':'v6.6.1-gr-cn_#/ys','Referer':'https://app.mihoyo.com','Origin':'https://webstatic.mihoyo.com',
            'User-Agent':'Mozilla/5.0 miHoYoBBS/2.112.0','X-Requested-With':'com.mihoyo.hyperion','Accept':'application/json'}
        obj,_=self.read_response('https://api-takumi-record.mihoyo.com/game_record/genshin/aapi/widget/v2',headers)
        code=obj['retcode'];self.diagnostic({'endpoint':'widget/v2','method':'GET','code':code,'credential_kind':'app','device_registered':bool(self.device_fp)})
        if code in (-100,-111,10001,-101):raise SignError('客户端便笺登录已过期，请重新扫码登录。','登录过期',code)
        if code in (1034,5003,10035,10041,-3101,-3102):raise NoteError(f'米游社客户端便笺也要求验证（代码 {code}），请先在官方 App 查看实时便笺。软件未自动重复提交验证码。')
        if code!=0:raise NoteError(f'客户端便笺暂时无法读取（代码 {code}），请稍后刷新。')
        data=obj.get('data')
        if not isinstance(data,dict):raise NoteError('客户端便笺数据格式无法确认。')
        identity=data.get('role',data.get('game_role',data))
        if not isinstance(identity,dict):raise NoteError('客户端便笺角色信息无法确认。')
        for key in ('game_uid','game_role_id','uid'):
            if key in identity and str(identity[key])!=role.uid:raise NoteError('客户端便笺返回了其他角色，未显示数据。')
        for key in ('region','server'):
            if key in identity and identity[key]!=role.region:raise NoteError('客户端便笺返回了其他区服，未显示数据。')
        return data
    def fetch(self,role):
        if not re.fullmatch(r'\d{6,15}',role.uid) or role.region not in ('cn_gf01','cn_qd01'):raise NoteError('请选择本人绑定的国服原神角色。')
        self.prepare_authorization();self.register_device();self.guard()
        query,signature=signed_query({'role_id':role.uid,'server':role.region})
        headers={'Cookie':self.record_cookie,'DS':signature,'x-rpc-app_version':'2.11.1','x-rpc-client_type':'5',
                 'x-rpc-device_id':self.device_id,'x-rpc-device_fp':self.device_fp,'Referer':'https://webstatic.mihoyo.com/',
                 'Origin':'https://webstatic.mihoyo.com','Accept':'application/json','X-Requested-With':'XMLHttpRequest','User-Agent':UA}
        if self.challenge and self.challenge_scope and self.challenge_scope[0]==role.uid and time.monotonic()<self.challenge_scope[1]:headers['x-rpc-challenge']=self.challenge
        try:
            obj,trace=self.read_response(RECORD+'dailyNote?'+query,headers)
            code=obj['retcode']
            if code!=0:
                from genshin_assistant.features.battles.verification import server_hint
                self.diagnostic({'endpoint':'dailyNote','method':'GET','code':code,'server_hint':server_hint(obj.get('message') or obj.get('msg')),'credential_kind':'app','device_registered':bool(self.device_fp)})
            if code in (10102,10103):raise NoteError('请先在米游社原神页面开启“实时便笺”，再回这里刷新。')
            if code in (1034,5003,10035,10041,-3101,-3102):
                # Official record page passes its relative Axios config.url,
                # excluding the /game_record[/app] base and query parameters.
                self.challenge_path='/genshin/api/dailyNote';self.trace=trace_header(trace)
                if code==5003:return self.account_note(role)
                raise NoteVerificationRequired(f'米游社便笺要求人工验证（{code}），请点击“验证便笺查询”。',code=code)
            if code in (-100,-111,10001,-10001,-101):raise SignError('便笺登录已过期，请重新扫码登录。','登录过期',code)
            if code!=0:raise NoteError(f'米游社便笺暂时无法读取（代码 {code}）。')
            return obj.get('data')
        except (NoteError,SignError):raise
        except Exception:raise NoteError('便笺读取未完成，请检查网络后刷新。')from None

class DailyNotes:
    def __init__(self,clock=time.time,diagnostic=None):self.clock=clock;self.cache=OrderedDict();self.clients={};self.browser=None;self.account='';self.diagnostic=diagnostic or (lambda value:None)
    def clear(self):
        self.close_browser()
        for client in self.clients.values():client.close()
        self.clients.clear();self.cache.clear();self.account=''
    def client(self,auth,role,guard):
        account=binding_key(auth)
        if self.account!=account:self.clear();self.account=account
        key=(role.uid,role.region)
        if key not in self.clients:self.clients[key]=NoteClient(auth,guard=guard,diagnostic=self.diagnostic)
        self.clients[key].guard=guard;return self.clients[key]
    def close_browser(self,keep_accepted=False):
        if not self.browser:return
        browser=self.browser
        keep=keep_accepted and browser.view()['status']=='accepted'
        browser.close();self.browser=None
        if not keep:browser.client.challenge='';browser.client.challenge_scope=None
    def verify_start(self,auth,role,guard):
        from genshin_assistant.common.captcha_browser import CaptchaBrowser
        self.close_browser();client=self.client(auth,role,guard)
        if not client.challenge_path:raise NoteError('请先刷新便笺，收到验证提示后再验证。')
        self.browser=CaptchaBrowser(client,role.uid,guard,purpose='notes',error_types=(NoteError,PanelError,SignError))
        return {'uid':role.uid,'nonce':self.browser.nonce,'url':self.browser.url}
    def verify_status(self,uid,nonce):
        if not self.browser or self.browser.uid!=uid or self.browser.nonce!=nonce:raise NoteError('本次便笺验证码已关闭或不匹配。')
        return self.browser.view()
    def fetch(self,auth,role,*,force=False,guard=lambda:None):
        guard();client=self.client(auth,role,guard);key=(binding_key(auth),role.uid,role.region);cached=self.cache.get(key);now=self.clock()
        if cached and 0<=now-cached['checked_at']<(10 if force else 120):return {**copy.deepcopy(cached),'cached':True}
        try:data=client.fetch(role);guard();result=normalize(data,role,self.clock())
        except PanelError as exc:raise NoteError(str(exc).replace('米游社角色','米游社便笺'))from None
        self.cache[key]=copy.deepcopy(result)
        while len(self.cache)>20:self.cache.popitem(last=False)
        return result
