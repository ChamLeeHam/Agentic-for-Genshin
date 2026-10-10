"""Human-operated MYS Geetest flow. No solver or automated captcha answer.

Protocol references: record card/wapi verification and GeeTest v3 Web SDK.
Protocol fields independently implemented; human proof is submitted once to its issuer.
Only public captcha configuration reaches the UI, never Cookie/SToken.
"""
import hashlib,json,re,secrets,threading,time
import requests
from genshin_assistant.integrations.miyoushe import SignError

BASE='https://api-takumi-record.mihoyo.com/game_record/app/card/wapi/'
SALT='xV8v4Qu54lUKrEYFZkJhB8cuOh9Asafs'
APP_VERSION='2.114.0'
RECORD_API='https://api-takumi-record.mihoyo.com/game_record/app/genshin/api/'
RECORD_PATHS={kind:RECORD_API+endpoint for kind,endpoint in (('abyss','spiralAbyss'),('onslaught','hard_challenge'),('theater','role_combat'))}
lock=threading.RLock();approved={}
def auth_key(auth):return hashlib.sha256((auth.account_id+'\0'+auth.device_id+'\0'+auth.cookie+'\0'+auth.stoken).encode()).hexdigest()
def take_headers(auth,uid,kind,phase,mode):
    with lock:
        key=auth_key(auth);value=approved.get(key)
        if not value:return {}
        if value[1]<=time.monotonic():approved.pop(key,None);return {}
        if value[2]!=(uid,kind,phase,mode):return {}
        approved.pop(key,None);return value[0]

def invalidate(auth):
    if auth:
        with lock:approved.pop(auth_key(auth),None)
def error(message,code=None):return SignError(message,'需验证',code,'战绩人工验证')
def scalar(value,pattern,maximum):
    if not isinstance(value,str) or not value or len(value)>maximum or not re.fullmatch(pattern,value):raise error('验证码内容无法确认，请重新打开验证窗口。')
    return value

def server_hint(value):
    # Keep Chinese text and only known generic English error words. Unknown
    # identifiers, URLs, token-like values and numbers never reach the diagnostic.
    if not isinstance(value,str):return ''
    value=re.sub(r'https?://\S+',' ',value[:1000],flags=re.I)
    words=set('invalid path challenge geetest captcha validate validation verification verify request parameter parameters param params failed failure error expired not found missing empty required wrong incorrect illegal unauthorized forbidden scope too many frequent frequency rate limited limit token payload body method type unsupported bad access denied please try again later success internal server code cache session no exist exists does can only signature cookie unavailable parse malformed game gid operation check expire key is and or risk permission reject rejected match mismatch identity'.split())
    value=re.sub(r'([a-z])([A-Z])',r'\1 \2',value)
    safe=[]
    for part in re.findall(r'[A-Za-z]+|[\u4e00-\u9fff]+|[，。；：！？（）]',value):
        if part.isascii():
            if part.lower() in words:safe.append(part.lower())
        else:safe.append(part)
    return ' '.join(safe)[:150]

class RecordVerification:
    def __init__(self,session=None,diagnostic=None):
        self.session=session or requests.Session();self.pending={};self.diagnostic=diagnostic or (lambda value:None)
    def report(self,method,path,challenge_path,http_status=None,code=None,hint='',message_present=False):
        value={'stage':'生成验证码' if method=='GET' else '提交人工验证结果','endpoint':path,
               'kind':next((kind for kind,url in RECORD_PATHS.items() if url==challenge_path),'unknown'),
               'http_status':http_status,'code':code,'server_hint':hint,'server_message_present':message_present,'app_version':APP_VERSION}
        try:self.diagnostic(value)
        except Exception:pass
    def request(self,auth,method,path,challenge_path,payload=None):
        if (method,path) not in (('GET','createVerification'),('POST','verifyVerification')) or challenge_path not in RECORD_PATHS.values():raise error('不支持此验证请求。')
        stamp=str(int(time.time()))
        if method=='GET':
            random=str(100001+secrets.randbelow(100000));raw='';signature=hashlib.md5(f'salt={SALT}&t={stamp}&r={random}&b=&q=is_high=true'.encode()).hexdigest()
        else:
            random=str(100001+secrets.randbelow(100000));raw=json.dumps(payload,separators=(',',':'),ensure_ascii=False)
            signature=hashlib.md5(f'salt={SALT}&t={stamp}&r={random}&b={raw}&q='.encode()).hexdigest()
        headers={'Cookie':auth.cookie,'DS':stamp+','+random+','+signature,'x-rpc-app_version':APP_VERSION,'x-rpc-client_type':'5',
                 'x-rpc-device_id':auth.device_id,'x-rpc-challenge_game':'2','x-rpc-challenge_path':challenge_path,'x-requested-with':'com.mihoyo.hyperion','Referer':'https://webstatic.mihoyo.com/',
                 'User-Agent':f'Mozilla/5.0 (Windows NT 10.0; Win64; x64) miHoYoBBS/{APP_VERSION}','Accept':'application/json'}
        try:
            kwargs={'params':{'is_high':'true'}} if method=='GET' else {'data':raw,'headers':{**headers,'Content-Type':'application/json'}}
            if method=='GET':kwargs['headers']=headers
            with self.session.request(method,BASE+path,timeout=(8,20),allow_redirects=False,stream=True,**kwargs) as response:
                if response.status_code!=200:
                    self.report(method,path,challenge_path,http_status=response.status_code)
                    raise error(f'验证服务暂时不可用（HTTP {response.status_code}）。')
                content=bytearray();started=time.monotonic()
                for chunk in response.iter_content(8192):
                    content.extend(chunk)
                    if len(content)>100_000 or time.monotonic()-started>30:raise error('验证响应过大或超时，请重开验证窗口。')
                value=json.loads(content)
            if not isinstance(value,dict) or type(value.get('retcode')) is not int:raise error('验证服务返回格式无法确认。')
            code=value['retcode'];description=value.get('message') or value.get('msg');hint=server_hint(description)
            self.report(method,path,challenge_path,http_status=200,code=code,hint=hint if code!=0 else '',message_present=bool(description) if code!=0 else False)
            if code!=0:
                stage='验证码生成' if method=='GET' else '验证码结果提交'
                description=f'；服务端说明：{hint}' if hint else ('；服务端说明未能安全显示' if description else '；服务端未提供文字说明')
                advice='原因尚未确认，请勿连续重试。' if code==10306 else '本次验证未被接受，请稍后再试。'
                raise SignError(f'{stage}被米游社拒绝（代码 {code}）{description}。{advice}','需验证',code,stage)
            if not isinstance(value.get('data'),dict):raise error('验证数据无法确认。')
            return value['data']
        except SignError:raise
        except Exception:raise error('验证请求未确认，请重开窗口；没有自动重复提交。') from None
    def start(self,auth,uid,kind,phase,mode):
        self.cancel_all();invalidate(auth)
        if kind not in RECORD_PATHS or phase not in ('current','previous') or mode not in ('single','mp') or not re.fullmatch(r'\d{6,15}',uid):raise error('请选择当前账号的有效战绩。')
        challenge_path=RECORD_PATHS[kind];config=self.request(auth,'GET','createVerification',challenge_path)
        gt=scalar(config.get('gt'),r'[A-Za-z0-9_-]+',128)
        challenge=config.get('challenge');v4=config.get('use_v4') is True or not challenge
        if v4:raise error('当前战绩验证方式暂不支持，请使用米游社查看战绩。')
        public={'gt':gt,'version':4 if v4 else 3}
        if v4:
            public['risk_type']=scalar(config.get('risk_type','slide'),r'[A-Za-z0-9_-]+',32)
        else:public['challenge']=scalar(challenge,r'[A-Za-z0-9_-]+',128)
        nonce=secrets.token_hex(24)
        self.pending[nonce]={'auth':auth_key(auth),'uid':uid,'kind':kind,'phase':phase,'mode':mode,'expires':time.monotonic()+300,'config':public,'challenge_path':challenge_path}
        return {'nonce':nonce,'config':public,'expires_seconds':300}
    def finish(self,auth,p):
        nonce=p.get('nonce','');pending=self.pending.pop(nonce,None)
        if not pending or pending['expires']<time.monotonic() or pending['auth']!=auth_key(auth):raise error('本次验证已过期或账号已切换，请重新验证。')
        proof=p.get('proof')
        if not isinstance(proof,dict):raise error('请亲自完成验证码后再提交。')
        if pending['config']['version']==3:
            expected={'geetest_challenge','geetest_validate','geetest_seccode'}
            if set(proof)!=expected:raise error('验证码格式不受支持，请重开验证窗口。')
            result={key:scalar(proof.get(key),r'[A-Za-z0-9_|=.-]+',512) for key in expected}
            if not result['geetest_challenge'].startswith(pending['config']['challenge']):raise error('验证码与本次查询不匹配，请重新验证。')
        else:
            expected={'captcha_id','lot_number','pass_token','gen_time','captcha_output'}
            if set(proof)!=expected:raise error('验证码格式不受支持，请重开验证窗口。')
            result={key:scalar(proof.get(key),r'[A-Za-z0-9_=.-]+',8192) for key in expected}
            if result['captcha_id']!=pending['config']['gt']:raise error('验证码与本次查询不匹配，请重新验证。')
        # Submit only the user's result to the same record issuer. Never replay
        # widget fields as if they were the server's authorization token.
        verified=self.request(auth,'POST','verifyVerification',pending['challenge_path'],result)
        challenge=scalar(verified.get('challenge'),r'[A-Za-z0-9_|=.-]+',4096)
        headers={'x-rpc-challenge':challenge}
        scope=(pending['uid'],pending['kind'],pending['phase'],pending['mode'])
        with lock:approved[auth_key(auth)]=(headers,time.monotonic()+300,scope)
        return {'ready':True,'server_accepted':True,'uid':pending['uid'],'kind':pending['kind'],'phase':pending['phase'],'mode':pending['mode']}

    def cancel_all(self):self.pending.clear()
