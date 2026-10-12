"""Authenticated CN roster/detail reader, separate from the public showcase.

Protocol reference: genshin.py chronicle/genshin.py; the local experiment
confirmed POST character/list and character/detail with batches of 20.
Only the current account's bound roles are accepted. No visibility changes.
"""
import copy,hashlib,json,re,secrets,string,time,uuid
from http.cookies import SimpleCookie
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode,urlparse
import requests
from genshin_assistant.integrations.miyoushe import MiyousheClient,SignError,ds
from genshin_assistant.common.secure_store import protected_bytes
from genshin_assistant.features.panels.showcase import (PanelError,PROPS,SLOTS,Metadata,normalize,integer,finite,
                             safe_text,percent,IconCache,render,SCORING_VERSION,uid_check,NoAmbientAuth)
from genshin_assistant.features.panels.metadata import WEIGHT_KEYS,atomic_json
from genshin_assistant.common.concurrency import RESOURCE_LOCKS

RECORD='https://api-takumi-record.mihoyo.com/game_record/app/genshin/api/'
CARD='https://api-takumi-record.mihoyo.com/game_record/card/wapi/'
FP='https://public-data-api.mihoyo.com/device-fp/api/getFp'
TOKEN='https://passport-api.mihoyo.com/account/auth/api/getLTokenBySToken'
WEB='https://passport-api.miyoushe.com/account/ma-cn-passport/web/'
COOKIE_NAMES={'ltoken_v2','ltuid_v2','ltmid_v2','cookie_token_v2','account_id_v2','account_mid_v2','ltoken','ltuid','cookie_token','account_id'}

def cookie_value(value):
    # V2 tokens may contain base64 padding, '+' and '/', or JWT dots. Validate
    # cookie octets, rather than assuming that login tokens are URL-safe IDs.
    return isinstance(value,str) and re.fullmatch(r'[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,8192}',value) is not None

def trace_header(value):
    # Issuer trace IDs use colon-separated fields; this is an opaque HTTP
    # header, not an URL identifier. Never remove a valid verification context.
    return value if isinstance(value,str) and re.fullmatch(r'[\x21-\x7e]{1,512}',value) else ''
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36'
SALT='xV8v4Qu54lUKrEYFZkJhB8cuOh9Asafs'
CN_ELEMENTS={'Pyro':'Fire','Hydro':'Water','Cryo':'Ice','Electro':'Electric','Anemo':'Wind','Geo':'Rock','Dendro':'Grass'}
NUMERIC_PROPS={1:'FIGHT_PROP_BASE_HP',4:'FIGHT_PROP_BASE_ATTACK',7:'FIGHT_PROP_BASE_DEFENSE',26:'FIGHT_PROP_HEAL_ADD',
               30:'FIGHT_PROP_PHYSICAL_ADD_HURT',40:'FIGHT_PROP_FIRE_ADD_HURT',41:'FIGHT_PROP_ELEC_ADD_HURT',
               42:'FIGHT_PROP_WATER_ADD_HURT',43:'FIGHT_PROP_GRASS_ADD_HURT',44:'FIGHT_PROP_WIND_ADD_HURT',
               45:'FIGHT_PROP_ROCK_ADD_HURT',46:'FIGHT_PROP_ICE_ADD_HURT',**PROPS}

class PanelVerificationRequired(SignError):
    def __init__(self,code):super().__init__(f'米游社角色查询需要人工验证（代码 {code}），请点击“验证米游社查询”。','需验证',code)

def official_image(value):
    if not isinstance(value,str) or len(value)>2048:return ''
    try:
        p=urlparse(value)
        return value if p.scheme=='https' and p.hostname in ('act-webstatic.mihoyo.com','upload-bbs.miyoushe.com') and p.port in (None,443) and not p.username and not p.password else ''
    except ValueError:return ''

def number_text(value):
    if not isinstance(value,str) or not re.fullmatch(r'-?\d+(?:\.\d+)?%?',value):raise PanelError('米游社属性数值格式无法确认。')
    return finite(float(value.rstrip('%')),-10**9),value.endswith('%')

def records(value,limit=400):
    if not isinstance(value,list) or len(value)>limit or any(not isinstance(v,dict) for v in value):raise PanelError('米游社角色数据结构发生变化。')
    return value

def character_id(value):return integer(value.get('id',value.get('base',{}).get('id')),10000000,19999999)

def traveler_depot(identity,element,meta):
    prefix=str(identity)+'-'
    return next((int(k[len(prefix):]) for k,v in meta.characters.items() if k.startswith(prefix) and v.get('Element')==element),0)

def normalize_owned(raw,uid,nickname,strategy,meta):
    """Adapt verified fields into the shared scoring engine; never infer rolls.

    MYS skill levels already include constellation bonuses. Percent fight props
    use fractions; artifact props use displayed percentage units, as Enka does.
    """
    base=raw.get('base')
    if not isinstance(base,dict):raise PanelError('米游社角色基础信息缺失。')
    identity=character_id(raw);name=safe_text(base.get('name'))
    if not name:raise PanelError('米游社未返回角色名称。')
    local=copy.copy(meta);local.characters=dict(meta.characters);local.loc=dict(meta.loc)
    info=dict(local.characters.get(str(identity),{}));label='mys-name-'+str(identity)
    info.update(NameTextMapHash=label,Element=CN_ELEMENTS.get(base.get('element'),base.get('element','')))
    info.pop('SkillCandidates',None);info.pop('TalentCons',None);info['ProudMap']={}
    local.characters[str(identity)]=info;local.loc[label]=name
    cons=integer(base.get('actived_constellation_num'),0,6)
    fight={}
    for key in ('base_properties','extra_properties','element_properties'):
        for prop in records(raw.get(key),45):
            p=integer(prop.get('property_type'));value,is_percent=number_text(prop.get('final'))
            fight[str(p)]=value/100 if is_percent else value
            if key=='base_properties' and p in (2000,2001,2002):
                base_value,_=number_text(prop.get('base'));fight[str({2000:1,2001:4,2002:7}[p])]=base_value
    if not all(k in fight for k in ('2000','2001','2002')):raise PanelError('米游社未返回完整基础属性。')
    skills=records(raw.get('skills'),30);combat=[s for s in skills if s.get('skill_type')==1]
    info['SkillOrder']=[integer(s.get('skill_id'),1) for s in combat[:3]]
    skill_map={str(integer(s.get('skill_id'),1)):integer(s.get('level'),1,15) for s in combat[:3]}
    adapted={'avatarId':identity,'propMap':{'4001':{'val':integer(base.get('level'),1,100)}},'fightPropMap':fight,
             'talentIdList':list(range(cons)),'skillLevelMap':skill_map,'equipList':[]}
    if identity in (10000005,10000007):
        # Preserve the existing element-specific traveler weight key.
        adapted['skillDepotId']=traveler_depot(identity,info['Element'],meta)
        local.characters[str(identity)+'-'+str(adapted['skillDepotId'])]=info
    relics=records(raw.get('relics'),5)
    for relic in relics:
        slot=list(SLOTS)[integer(relic.get('pos'),1,5)-1];main=relic.get('main_property')
        if not isinstance(main,dict):raise PanelError('米游社未返回圣遗物主词条。')
        p=integer(main.get('property_type'));prop=NUMERIC_PROPS.get(p)
        if not prop:raise PanelError('米游社返回了暂不支持的圣遗物主属性。')
        value,_=number_text(main.get('value'));subs=[]
        for sub in records(relic.get('sub_property_list'),4):
            sp=PROPS.get(integer(sub.get('property_type')))
            if not sp:raise PanelError('米游社返回了暂不支持的圣遗物副属性。')
            sv,_=number_text(sub.get('value'));subs.append({'appendPropId':sp,'statValue':sv})
        adapted['equipList'].append({'itemId':integer(relic.get('id')),'reliquary':{'level':integer(relic.get('level'),0,20)+1},
            'flat':{'rankLevel':integer(relic.get('rarity'),1,5),'equipType':slot,'reliquaryMainstat':{'mainPropId':prop,'statValue':value},'reliquarySubstats':subs}})
    weapon=raw.get('weapon')
    if not isinstance(weapon,dict):raise PanelError('米游社武器信息缺失。')
    if weapon.get('id'):
        adapted['equipList'].append({'itemId':integer(weapon['id']),'weapon':{'level':integer(weapon.get('level'),1,100),'affixMap':{'mys':integer(weapon.get('affix_level'),1,5)-1}},'flat':{}})
    report=normalize(adapted,uid,nickname,strategy,local)
    report['icon']=official_image(base.get('image')) or official_image(base.get('icon'))
    if report['weapon']:
        report['weapon'].update(name=safe_text(weapon.get('name')) or report['weapon']['name'],icon=official_image(weapon.get('icon')))
    by_slot={r['pos']:r for r in relics}
    for i,art in enumerate(report['artifacts'],1):
        if not art:continue
        original=by_slot[i];set_info=original.get('set',{})
        art.update(name=safe_text(original.get('name')) or art['name'],set=safe_text(set_info.get('name')) or art['set'],icon=official_image(original.get('icon')))
        for stat,sub in zip(art['substats'],original['sub_property_list']):
            stat['upgrades']=integer(sub['times'],0,5) if 'times' in sub else None
    report['source']='米游社 · 当前登录账号全部角色'
    # Preserve actual talent/constellation descriptions for the detail pane.
    report['constellations']=[{'name':safe_text(c.get('name')),'active':c.get('is_actived') is True,'pos':integer(c.get('pos'),1,6)} for c in records(raw.get('constellations'),6)]
    report['skills']=[{'name':safe_text(s.get('name')),'level':integer(s.get('level'),1,15)} for s in combat[:3]]
    return report

class OwnedClient:
    def __init__(self,auth,session=None,guard=None,diagnostic=None):
        self.auth=auth.validate();self.session=session or requests.Session();self.session.auth=NoAmbientAuth()
        self.guard=guard or (lambda:None);self.device_fp='';self.challenge='';self.challenge_path='';self.trace='';self.pending=None;self.challenge_scope=None;self.record_cookie=''
        self.device_id=auth.device_id;self.web_ticket=None;self.web_cookies={};self.web_nonce='';self.web_deadline=0
        self.diagnostic=diagnostic or (lambda value:None)
    def close(self):
        self.session.close();self.challenge='';self.pending=None;self.challenge_scope=None;self.record_cookie=''
        self.web_cookies.clear();self.web_ticket=None;self.web_nonce=''
    def call(self,base,endpoint,method='GET',params=None,payload=None):
        self.guard()
        if base not in (RECORD,CARD,FP,TOKEN,WEB) or base==RECORD and endpoint not in ('character/list','character/detail','index') or base==CARD and endpoint not in ('createVerification','verifyVerification') or base==WEB and endpoint not in ('createQRLogin','queryQRLoginStatus') or base in (FP,TOKEN) and endpoint!='':raise PanelError('不支持此米游社查询地址。')
        query=urlencode(sorted((params or {}).items()));body=json.dumps(payload,ensure_ascii=True) if payload is not None else ''
        t=str(int(time.time()));r=str(secrets.randbelow(99999)+100001)
        signature=hashlib.md5(f'salt={SALT}&t={t}&r={r}&b={body}&q={query}'.encode()).hexdigest()
        headers={'User-Agent':UA,'Accept':'application/json','Content-Type':'application/json','x-rpc-device_id':self.device_id,'Referer':'https://webstatic.mihoyo.com/','Origin':'https://webstatic.mihoyo.com'}
        if base not in (FP,WEB):
            headers.update(Cookie=self.record_cookie or self.auth.cookie,DS=t+','+r+','+signature)
            headers.update({'x-rpc-app_version':'2.11.1','x-rpc-client_type':'5','x-rpc-device_fp':self.device_fp,'X-Requested-With':'XMLHttpRequest'})
        if base==CARD:
            r=''.join(secrets.choice(string.ascii_lowercase+string.digits) for _ in range(6))
            signature=hashlib.md5(f'salt=h8w582wxwgqvahcdkpvdhbh2w9casgfl&t={t}&r={r}'.encode()).hexdigest()
            headers.pop('X-Requested-With',None)
            headers.update({'DS':t+','+r+','+signature,'x-rpc-app_version':'2.3.0','x-rpc-challenge_game':'2','x-rpc-challenge_path':self.challenge_path,'Referer':'https://www.miyoushe.com/','Origin':'https://www.miyoushe.com'})
            if self.trace:headers['x-rpc-challenge_trace']=self.trace
        if base==TOKEN:
            headers.update({'Cookie':f'stuid={self.auth.account_id};stoken={self.auth.stoken}'+(f';mid={self.auth.mid}' if self.auth.mid else ''),'x-rpc-app_id':'bll8iq97cem8','x-rpc-app_version':'2.109.0','DS':ds(salt='47f15f1b66bee46b816115d8e8e6ebb6')})
        if base==WEB:headers.update({'x-rpc-app_id':'bll8iq97cem8','x-rpc-client_type':'4','Referer':'https://www.miyoushe.com/','Origin':'https://www.miyoushe.com'})
        if base==RECORD and self.challenge and self.challenge_scope:
            role_id=str((payload or params or {}).get('role_id',''))
            if role_id==self.challenge_scope[0] and time.monotonic()<self.challenge_scope[1]:headers['x-rpc-challenge']=self.challenge
        url=base if base in (FP,TOKEN) else base+endpoint
        if query:url+='?'+query
        try:
            with self.session.request(method,url,headers=headers,data=body if method=='POST' else None,timeout=(8,20),allow_redirects=False,stream=True) as response:
                if response.status_code!=200:raise PanelError(f'米游社角色服务暂时不可用（HTTP {response.status_code}）。')
                content=bytearray();start=time.monotonic()
                for chunk in response.iter_content(65536):
                    self.guard();content.extend(chunk)
                    if len(content)>8_000_000 or time.monotonic()-start>35:raise PanelError('米游社角色响应过大或超时。')
                obj=json.loads(content)
                trace=response.headers.get('x-trace-id','')
                if base==WEB:
                    raw_headers=getattr(getattr(response,'raw',None),'headers',None)
                    set_cookies=raw_headers.getlist('Set-Cookie') if raw_headers is not None else []
                    for line in set_cookies:
                        parsed=SimpleCookie();parsed.load(line)
                        for name,morsel in parsed.items():
                            if name in COOKIE_NAMES and cookie_value(morsel.value):self.web_cookies[name]=morsel.value
            self.guard()
            if not isinstance(obj,dict) or type(obj.get('retcode')) is not int:raise PanelError('米游社角色返回格式无法确认。')
            code=obj['retcode']
            if code!=0:
                from genshin_assistant.features.battles.verification import server_hint
                self.diagnostic({'endpoint':endpoint or ('device' if base==FP else 'record_authorization'),'method':method,'code':code,'server_hint':server_hint(obj.get('message') or obj.get('msg')),'credential_kind':'web' if self.record_cookie and self.web_cookies else 'app','device_registered':bool(self.device_fp)})
            if base==RECORD and code in (1034,5003,10035,10041,-3101,-3102):
                self.challenge_path=base+endpoint;self.trace=trace_header(trace);raise PanelVerificationRequired(code)
            if code in (-100,-111,10001,-10001,-101):raise SignError('米游社角色授权已失效，请重新扫码登录。','登录过期',code)
            if code in (10102,10103):raise PanelError('当前登录授权不能读取全部角色，请检查米游社战绩权限或重新扫码登录。')
            if code!=0:
                stage='验证码结果提交' if endpoint=='verifyVerification' else '验证码生成' if endpoint=='createVerification' else '角色查询'
                raise SignError(f'米游社{stage}未完成（代码 {code}）。','需验证' if base==CARD else '失败',code,stage)
            if not isinstance(obj.get('data'),dict):raise PanelError('米游社角色数据缺失。')
            return obj['data']
        except (PanelError,SignError):raise
        except Exception:raise PanelError('米游社角色网络请求未完成，请检查网络后重试。') from None
    def register_device(self):
        if self.device_fp:return
        data=self.call(FP,'',method='POST',payload={'seed_id':secrets.token_hex(8),'device_id':self.device_id,'bbs_device_id':self.device_id,'platform':'4','seed_time':str(int(time.time()*1000)),'app_name':'bbs_cn','device_fp':secrets.token_hex(7)[:13],
            'ext_fields':json.dumps({'userAgent':UA,'platform':'Win32','language':'zh-CN','timezone':8})})
        fp=data.get('device_fp')
        if data.get('code')!=200 or not isinstance(fp,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',fp):raise PanelError('米游社设备登记未完成。')
        self.device_fp=fp
    def prepare_authorization(self):
        if self.record_cookie:return
        data=self.call(TOKEN,'');token=data.get('ltoken')
        if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_=-]{8,4096}',token):raise PanelError('米游社未返回有效的战绩查询授权，请重新扫码登录。')
        if 'uid' in data and str(data['uid'])!=self.auth.account_id:raise PanelError('米游社查询授权账号不一致。')
        if token.startswith('v2_'):
            self.record_cookie=self.auth.cookie+f';ltoken_v2={token};ltuid_v2={self.auth.account_id};ltmid_v2={self.auth.mid}'
        else:self.record_cookie=self.auth.cookie+f';ltoken={token};ltuid={self.auth.account_id}'
    def web_login_start(self):
        self.web_cookies.clear();self.session.cookies.clear();self.record_cookie='';self.challenge='';self.challenge_scope=None;self.pending=None
        self.device_id=str(uuid.uuid4());self.device_fp='';self.register_device()
        data=self.call(WEB,'createQRLogin',method='POST',payload={});url=data.get('url');ticket=data.get('ticket')
        if not isinstance(url,str) or len(url)>4096 or not isinstance(ticket,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,512}',ticket):raise PanelError('米游社面板登录二维码格式无法确认。')
        p=urlparse(url)
        if p.scheme!='https' or p.hostname not in ('user.mihoyo.com','user.miyoushe.com','account.mihoyo.com','passport.miyoushe.com') or p.username or p.port not in (None,443):raise PanelError('面板授权二维码不是受支持的官方地址。')
        self.web_ticket=ticket;self.web_nonce=secrets.token_hex(24);self.web_deadline=time.monotonic()+180
        return url,self.web_nonce
    def web_login_query(self,nonce):
        if not self.web_ticket or nonce!=self.web_nonce or time.monotonic()>self.web_deadline:raise PanelError('米游社面板授权二维码已过期或取消。')
        data=self.call(WEB,'queryQRLoginStatus',method='POST',payload={'ticket':self.web_ticket});status=data.get('status')
        if status in ('Created','Scanned'):return {'status':status}
        if status!='Confirmed':raise PanelError('米游社面板扫码已过期或取消。')
        aid=str((data.get('user_info') or {}).get('aid',''));token=self.web_cookies.get('ltoken_v2') or self.web_cookies.get('ltoken')
        if aid!=self.auth.account_id:
            self.web_cookies.clear();self.web_ticket=None;raise PanelError('扫码账号与软件当前登录账号不一致，未保存面板授权。')
        if not token:raise PanelError('扫码已确认，但米游社未签发角色查询授权。')
        for k in ('ltuid_v2','account_id_v2','ltuid','account_id'):
            if self.web_cookies.get(k) and self.web_cookies[k]!=aid:raise PanelError('米游社面板授权账号不一致。')
        suffix='_v2' if 'ltoken_v2' in self.web_cookies else ''
        self.web_cookies.setdefault('ltuid'+suffix,aid);self.web_cookies.setdefault('account_id'+suffix,aid)
        mid=(data.get('user_info') or {}).get('mid')
        if suffix and isinstance(mid,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}',mid):
            self.web_cookies.setdefault('ltmid_v2',mid);self.web_cookies.setdefault('account_mid_v2',mid)
        self.record_cookie='; '.join(k+'='+v for k,v in self.web_cookies.items());self.web_ticket=None
        return {'status':'Confirmed'}
    def verification_start(self,uid):
        if not self.challenge_path:raise PanelError('请先获取米游社角色，收到验证提示后再验证。')
        config=self.call(CARD,'createVerification',params={'is_high':'true'})
        gt=config.get('gt');challenge=config.get('challenge')
        if not isinstance(gt,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',gt) or not isinstance(challenge,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',challenge):raise PanelError('当前米游社验证方式暂不支持，请在米游社查看。')
        nonce=secrets.token_hex(24);self.pending=(nonce,uid,challenge,time.monotonic()+300)
        return {'nonce':nonce,'config':{'version':3,'gt':gt,'challenge':challenge,'new_captcha':config.get('new_captcha',True),'offline':not bool(config.get('success'))}}
    def verification_finish(self,p):
        pending=self.pending;self.pending=None
        if not pending or p.get('nonce')!=pending[0] or p.get('uid')!=pending[1] or time.monotonic()>pending[3]:raise PanelError('本次米游社验证已失效，请重新打开。')
        proof=p.get('proof');keys={'geetest_challenge','geetest_validate','geetest_seccode'}
        if not isinstance(proof,dict) or set(proof)!=keys or any(not isinstance(v,str) or not re.fullmatch(r'[A-Za-z0-9_|=.-]{1,512}',v) for v in proof.values()) or not proof['geetest_challenge'].startswith(pending[2]):raise PanelError('验证码与本次角色查询不匹配。')
        data=self.call(CARD,'verifyVerification',method='POST',payload=proof);challenge=data.get('challenge')
        if not isinstance(challenge,str) or not re.fullmatch(r'[A-Za-z0-9_|=.-]{1,4096}',challenge):raise PanelError('米游社未签发本次查询的验证授权。')
        self.challenge=challenge
        self.challenge_scope=(pending[1],time.monotonic()+300)
        return {'uid':pending[1],'server_accepted':True}

class OwnedPanels:
    def __init__(self,data,panels):
        self.folder=Path(data)/'米游社角色面板';self.panels=panels;self.clients={};self.diagnostic=lambda value:None;self.browser=None
    def clear_sessions(self):
        self.close_browser()
        for client in self.clients.values():client.close()
        self.clients.clear()
    def close_browser(self):
        if self.browser:self.browser.close();self.browser=None
    def start_browser(self,auth,role,guard):
        self.close_browser()
        from genshin_assistant.common.captcha_browser import CaptchaBrowser
        self.browser=CaptchaBrowser(self.client(auth),role.uid,guard,error_types=(PanelError,SignError))
        return {'nonce':self.browser.nonce,'url':self.browser.url,'uid':role.uid}
    def browser_view(self,uid,nonce):
        if not self.browser or self.browser.uid!=uid or self.browser.nonce!=nonce:raise PanelError('本次浏览器验证码已关闭或不匹配。')
        return self.browser.view()
    def forget_authorization(self,auth):
        self.clear_sessions()
        if auth:(self.folder/auth.account_id/'查询授权.bin').unlink(missing_ok=True)
    def persist_authorization(self,auth,client):
        value={'account_id':auth.account_id,'binding':hashlib.sha256(auth.stoken.encode()).hexdigest(),'cookie':client.record_cookie,'device_id':client.device_id,'device_fp':client.device_fp}
        path=self.folder/auth.account_id/'查询授权.bin';path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_suffix('.tmp')
        try:temp.write_bytes(protected_bytes(json.dumps(value).encode()));temp.replace(path)
        finally:temp.unlink(missing_ok=True)
    def client(self,auth,guard=None):
        key=hashlib.sha256((auth.account_id+'\0'+auth.cookie).encode()).hexdigest()
        if key not in self.clients:
            self.clear_sessions();self.clients[key]=OwnedClient(auth,guard=guard,diagnostic=self.diagnostic)
            try:
                path=self.folder/auth.account_id/'查询授权.bin'
                if path.stat().st_size>20000:raise ValueError()
                saved=json.loads(protected_bytes(path.read_bytes(),True))
                cookie=SimpleCookie();cookie.load(saved['cookie'])
                if saved['account_id']!=auth.account_id or saved['binding']!=hashlib.sha256(auth.stoken.encode()).hexdigest() or not cookie or set(cookie)-COOKIE_NAMES or not (cookie.get('ltoken_v2') or cookie.get('ltoken')):raise ValueError()
                for name,morsel in cookie.items():
                    if not cookie_value(morsel.value) or name in ('ltuid_v2','account_id_v2','ltuid','account_id') and morsel.value!=auth.account_id:raise ValueError()
                if not re.fullmatch(r'[A-Za-z0-9-]{1,100}',saved['device_id']) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',saved['device_fp']):raise ValueError()
                restored=self.clients[key];restored.record_cookie=saved['cookie'];restored.web_cookies={k:v.value for k,v in cookie.items()};restored.device_id=saved['device_id'];restored.device_fp=saved['device_fp']
            except (OSError,ValueError,KeyError,TypeError):pass
        self.clients[key].guard=guard or (lambda:None)
        return self.clients[key]
    def path(self,auth,uid):return self.folder/auth.account_id/(uid_check(uid)+'.bin')
    def cached(self,auth,uid):
        try:
            p=self.path(auth,uid)
            if p.stat().st_size>24_000_000:return None
            value=json.loads(protected_bytes(p.read_bytes(),True))
            if value['account_id']!=auth.account_id or value['uid']!=uid:return None
            records(value['characters']);return value
        except (OSError,ValueError,KeyError,TypeError):return None
    def summary(self,value):
        return {'uid':value['uid'],'nickname':value['nickname'],'characters':[{'id':str(character_id(c)),'name':safe_text(c['base']['name'])} for c in value['characters']],
            'source':'miyoushe','fetched_at':value['fetched_at'],'complete':value['complete'],'expected_count':value['expected_count'],'missing_ids':value['missing_ids'],'message':value['message']}
    def view(self,auth,role):
        value=self.cached(auth,role.uid)
        return self.summary(value) if value else {'uid':role.uid,'characters':[],'source':'miyoushe','fetched_at':'','complete':False,'message':'请点击“米游社全部角色”获取当前账号的角色详情。'}
    def fetch(self,auth,role,guard=None,emit=None):
        guard=guard or (lambda:None);emit=emit or (lambda *_:None);guard()
        if (role.uid,role.region) not in {(r.uid,r.region) for r in MiyousheClient(auth).roles()}:raise PanelError('只能读取当前登录账号绑定的角色。')
        if role.region not in ('cn_gf01','cn_qd01'):raise PanelError('请选择国服原神账号。')
        with RESOURCE_LOCKS.hold(('owned-panel',str(self.folder.resolve()),auth.account_id,role.uid)):
            client=self.client(auth,guard);client.register_device();client.prepare_authorization();params={'role_id':uid_check(role.uid),'server':role.region}
            listing=records(client.call(RECORD,'character/list',method='POST',payload=params).get('list'))
            ids=[character_id(c) for c in listing]
            if not ids or len(set(ids))!=len(ids):raise PanelError('米游社角色列表为空或存在重复编号。')
            guard();index=client.call(RECORD,'index',params=params);count=index.get('stats',{}).get('avatar_number')
            details=[];known=set();metadata=self.panels.metadata_snapshot()
            for offset in range(0,len(ids),20):
                guard();batch=ids[offset:offset+20];emit(f'米游社角色：正在读取 {offset+1}–{offset+len(batch)} / {len(ids)}')
                rows=records(client.call(RECORD,'character/detail',method='POST',payload={**params,'character_ids':batch}).get('list'),20)
                returned=[character_id(c) for c in rows]
                if len(set(returned))!=len(returned) or set(returned)-set(batch):raise PanelError('米游社详情包含重复或未请求的角色，未覆盖已有缓存。')
                for char in rows:normalize_owned(char,role.uid,role.nickname,'自动',metadata)
                details.extend(rows);known.update(returned)
                if offset+20<len(ids):time.sleep(0.6)
            guard();missing=sorted(set(ids)-known);complete=not missing and type(count) is int and count==len(ids)
            if not details:raise PanelError('米游社未返回可查看的角色详情。')
            message=f'已获取 {len(details)} / {len(ids)} 个角色。'
            if missing:message+='部分角色未返回，请稍后重新获取。'
            elif not complete:message+='详情已返回，但未通过首页角色总数核对。'
            else:message+='全部角色及首页数量核对通过。'
            value={'account_id':auth.account_id,'uid':role.uid,'nickname':safe_text(role.nickname),'characters':details,'expected_count':len(ids),'missing_ids':missing,'complete':complete,'message':message,'fetched_at':datetime.now().isoformat(timespec='seconds')}
            path=self.path(auth,role.uid);path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_suffix('.tmp')
            try:
                temp.write_bytes(protected_bytes(json.dumps(value,ensure_ascii=False).encode()));guard();temp.replace(path)
            finally:temp.unlink(missing_ok=True)
            return self.summary(value)
    def chosen(self,auth,role,character):
        value=self.cached(auth,role.uid)
        if not value:raise PanelError('请先获取当前账号的米游社全部角色。')
        for raw in value['characters']:
            if str(character) in (str(character_id(raw)),raw['base']['name']):return value,raw
        raise PanelError('这个角色不在已获取的米游社角色列表中。')
    def report(self,auth,role,character,strategy='自动',network=False):
        value,raw=self.chosen(auth,role,character);meta=self.panels.metadata_snapshot()
        report=normalize_owned(raw,role.uid,value['nickname'],strategy,meta);report['fetched_at']=value['fetched_at']
        key=hashlib.sha256((SCORING_VERSION+':'+strategy).encode()).hexdigest()[:12]
        path=self.folder/auth.account_id/role.uid/(report['character_id']+'_'+key+'.png')
        render(report,IconCache(self.folder/'图标',meta),path,network)
        return {'image':str(path),'report':report,'source':'miyoushe'}
    def weight_view(self,auth,role,character):
        value,raw=self.chosen(auth,role,character);meta=self.panels.metadata_snapshot()
        report=normalize_owned(raw,role.uid,value['nickname'],'自动',meta)
        identity=character_id(raw);key=str(identity)
        if identity in (10000005,10000007):
            key+='-'+str(traveler_depot(identity,report['element'],meta))
        return {'name':report['name'],'key':key,'weights':{k:report['weights'].get(k,0) for k in WEIGHT_KEYS},'rule':report['rule'],'note':report['notice']}
    def configure_weights(self,auth,role,character,weights=None,source='自定义',reset=False):
        with RESOURCE_LOCKS.hold(('panel-weights',str(self.panels.folder.resolve()))):
            view=self.weight_view(auth,role,character);values=self.panels.meta.overrides()
            if reset:values.pop(view['key'],None)
            else:
                if not isinstance(weights,dict) or set(weights)!=set(WEIGHT_KEYS):raise PanelError('请填写七项角色权重。')
                if source not in ('提瓦特小助手','养成参考','自定义'):raise PanelError('权重来源无法确认。')
                values[view['key']]={'weights':{k:finite(v,0,200) for k,v in weights.items()},'source':source}
            atomic_json(self.panels.meta.override_path(),values)
            return self.weight_view(auth,role,character)
