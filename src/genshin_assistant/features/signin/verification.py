"""BBS CAPTCHA proof exchange; no solver and no automatic sign-in request.

The BBS issuer is separate from the game-record issuer. Only its returned
authorization can accompany one explicit community sign-in, for five minutes.
Protocol reference: Womsxd/MihoyoBBSTools mihoyobbs.py and setting.py.
"""
import hashlib,json,re,secrets,threading,time
from genshin_assistant.integrations.miyoushe import BBS,SignError,ds

def binding_key(auth):
    return hashlib.sha256(json.dumps([auth.account_id,auth.cookie,auth.stoken,auth.mid,auth.device_id]).encode()).hexdigest()

def scalar(value,maximum=512):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_|=.-]{1,'+str(maximum)+'}',value):
        raise SignError('社区验证码格式无法确认，请重新打开验证页面。','需验证')
    return value

class CommunityVerification:
    def __init__(self,client,guard=None,diagnostic=None):
        self.client=client;self.auth=client.auth;self.binding=binding_key(self.auth)
        self.guard=guard or (lambda:None);self.diagnostic=diagnostic or (lambda value:None)
        self.lock=threading.RLock();self.pending=None;self.approved=None;self.generation=0;self.submitting=False
    def report(self,stage,http_status=None,code=None):
        try:self.diagnostic({'stage':stage,'http_status':http_status,'code':code})
        except Exception:pass
    def request(self,method,endpoint,payload=None):
        if (method,endpoint) not in (('GET','createVerification'),('POST','verifyVerification')):
            raise SignError('不支持此社区验证请求。')
        self.guard();headers=self.client.headers(community=True)
        # These two BBS verification endpoints use the legacy app signature;
        # signIn separately signs its exact JSON body using DS2.
        headers['DS']=ds(salt='47f15f1b66bee46b816115d8e8e6ebb6')
        kwargs={'params':{'is_high':'true'}} if method=='GET' else {'data':json.dumps(payload,separators=(',',':'))}
        stage='生成社区验证码' if method=='GET' else '提交社区验证码'
        try:
            with self.client.session.request(method,BBS+'/misc/api/'+endpoint,headers=headers,timeout=(8,20),allow_redirects=False,stream=True,**kwargs) as response:
                if response.status_code!=200:
                    self.report(stage,response.status_code)
                    raise SignError(f'{stage}未完成（HTTP {response.status_code}）。','需验证',response.status_code,stage,'http_auth')
                raw=bytearray();started=time.monotonic()
                for chunk in response.iter_content(8192):
                    raw.extend(chunk)
                    if len(raw)>100000 or time.monotonic()-started>30:raise SignError('社区验证响应过大或超时，请重新打开页面。','需验证')
                value=json.loads(raw)
                if not isinstance(value,dict) or type(value.get('retcode')) is not int:raise SignError('社区验证服务返回格式无法确认。','需验证')
                code=value['retcode'];self.report(stage,200,code)
                if code!=0:raise SignError(f'{stage}被米游社拒绝（代码 {code}），没有自动重复提交。','需验证',code,stage)
                if response.headers.get('x-rpc-aigis'):raise SignError('账号需要在米游社 App 完成登录验证。','需验证',code,stage,'account_verification')
                if not isinstance(value.get('data'),dict):raise SignError('社区验证数据无法确认。','需验证')
                self.guard();return value['data']
        except SignError:raise
        except Exception:raise SignError('社区验证请求未确认，请重新打开页面；没有自动重复提交。','无法确认',stage=stage) from None
    def verification_start(self,uid):
        self.cancel();self.guard()
        if uid!=self.auth.account_id:raise SignError('社区验证账号不匹配。','需验证')
        with self.lock:generation=self.generation
        config=self.request('GET','createVerification')
        if config.get('use_v4') is True:raise SignError('当前社区验证码类型暂不支持，请在米游社 App 完成社区签到。','需验证')
        gt=scalar(config.get('gt'),128);challenge=scalar(config.get('challenge'),128)
        nonce=secrets.token_hex(24)
        with self.lock:
            self.guard()
            if generation!=self.generation:raise SignError('本次社区验证已取消。','需验证')
            self.pending=(nonce,uid,challenge,time.monotonic()+300,generation)
        return {'nonce':nonce,'config':{'version':3,'gt':gt,'challenge':challenge,'new_captcha':config.get('new_captcha',True),'offline':not bool(config.get('success'))}}
    def verification_finish(self,p):
        with self.lock:
            self.guard();pending=self.pending;self.pending=None
            if not pending or p.get('nonce')!=pending[0] or p.get('uid')!=pending[1] or time.monotonic()>pending[3]:raise SignError('本次社区验证码已失效，请重新验证。','需验证')
            self.submitting=True
        try:
            proof=p.get('proof');keys={'geetest_challenge','geetest_validate','geetest_seccode'}
            if not isinstance(proof,dict) or set(proof)!=keys:raise SignError('请亲自完成本次社区验证码。','需验证')
            proof={k:scalar(proof[k]) for k in keys}
            if not proof['geetest_challenge'].startswith(pending[2]):raise SignError('验证码与本次社区签到不匹配。','需验证')
            verified=self.request('POST','verifyVerification',proof)
            token=scalar(verified.get('challenge'),4096)
            with self.lock:
                self.guard()
                if pending[4]!=self.generation:raise SignError('本次社区验证已取消。','需验证')
                self.approved=(token,time.monotonic()+300)
        finally:
            with self.lock:
                if pending[4]==self.generation:self.submitting=False
        return {'server_accepted':True}
    def take_headers(self,auth):
        with self.lock:
            self.guard();approved=self.approved;self.approved=None
            if binding_key(auth)!=self.binding or not approved or time.monotonic()>approved[1]:return {}
            return {'x-rpc-challenge':approved[0]}
    def cancel(self):
        with self.lock:self.generation+=1;self.pending=None;self.approved=None;self.submitting=False
    def active(self):
        with self.lock:return bool(self.submitting or self.pending and self.pending[3]>time.monotonic() or self.approved and self.approved[1]>time.monotonic())
    def waiting(self):
        with self.lock:return bool(self.submitting or self.pending and self.pending[3]>time.monotonic())
