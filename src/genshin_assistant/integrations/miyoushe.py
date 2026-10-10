"""Chinese Genshin rewards and its community check-in; no unrelated tasks.

Protocol references: seriaati/genshin.py daily.py/routes.py;
Womsxd/MihoyoBBSTools signing/login; Womsxd/mihoyo_login QR flow.
"""
from dataclasses import dataclass,field
import hashlib
import json
import re
import secrets
import time
import uuid
from urllib.parse import urlparse,unquote
import requests

ACT_ID='e202311201442471'
GAME_PAGE='https://act.mihoyo.com/bbs/event/signin/hk4e/index.html?act_id='+ACT_ID
COMMUNITY_PAGE='https://www.miyoushe.com/ys/'
TAKUMI='https://api-takumi.mihoyo.com'
BBS='https://bbs-api.miyoushe.com'
PASSPORT='https://passport-api.mihoyo.com/account/ma-cn-passport/app/'
PASSPORT_VERSION='2.90.1'
PASSPORT_SALT='dDIQHbKOdaPaLuvQKVzUzqdeCaxjtaPV'
ALLOWED_HOSTS={'api-takumi.mihoyo.com','bbs-api.miyoushe.com','passport-api.mihoyo.com'}
APP_VERSION='2.109.0'

class SignError(RuntimeError):
    def __init__(self,message,status='失败',code=None,stage='',verification_reason=''):
        super().__init__(message);self.status=status;self.code=code;self.stage=stage
        self.verification_reason=verification_reason

def ds(body=None,salt='t0qEgfub6cvueAPgR5m9aQWWVciEer7v'):
    stamp=str(int(time.time()))
    if body is None:
        random=secrets.token_hex(3);payload=f'salt={salt}&t={stamp}&r={random}'
    else:
        random=str(100001+secrets.randbelow(99999));payload=f'salt={salt}&t={stamp}&r={random}&b={body}&q='
    return stamp+','+random+','+hashlib.md5(payload.encode()).hexdigest()

def checked(body,already_signed_codes=(-5003,)):
    if not isinstance(body,dict) or type(body.get('retcode')) is not int:
        raise SignError('服务返回内容无法确认，请稍后重新读取状态。','无法确认')
    data=body.get('data')
    if body['retcode']==-3503:
        raise SignError('米哈游暂时拒绝该设备或网络的登录请求（-3503）。请先在米游社 App 或官方账号页完成正常登录及验证，再重新扫码；仍受限时请稍后再试。','登录受限',-3503)
    if body['retcode'] in (-3501,-106):raise SignError('二维码已过期，请重新扫码。','已过期',body['retcode'])
    if body['retcode']==-3505:raise SignError('扫码登录已取消。','已取消',-3505)
    if body['retcode'] in (1034,-3101,-3102) or isinstance(data,dict) and (
        data.get('success')==1 or data.get('is_risk') is True or data.get('need_realperson') is True or
        (isinstance(data.get('realname_info'),dict) and data['realname_info'].get('required') is True) or
        data.get('challenge') or data.get('risk_code',0) not in (0,None)):
        reason='api_code' if body['retcode'] in (1034,-3101,-3102) else next(
            (key for key in ('challenge','is_risk','need_realperson','realname_info','risk_code','success') if data.get(key)), 'risk_flag')
        raise SignError('需要在米游社 App 完成验证后再操作。','需验证',body['retcode'],verification_reason=reason)
    if body['retcode'] in (-100,-111,-10001,10001):
        raise SignError('登录授权已过期，请重新扫码。','登录过期')
    if body['retcode'] in already_signed_codes:return {'already_signed':True}
    if body['retcode']!=0:raise SignError(f'服务未完成请求（代码 {body["retcode"]}），请在米游社查看。')
    if not isinstance(data,dict):raise SignError('服务返回数据无法确认。','无法确认')
    return data

def request(session,method,url,**kwargs):
    stage=kwargs.pop('_stage','')
    already_signed_codes=kwargs.pop('_already_signed_codes',(-5003,))
    parsed=urlparse(url)
    if parsed.scheme!='https' or parsed.hostname not in ALLOWED_HOSTS or parsed.username or parsed.port not in (None,443):
        raise SignError('接口地址不受支持，已停止请求。')
    try:response=session.request(method,url,timeout=(8,20),allow_redirects=False,**kwargs)
    except Exception:raise SignError('网络请求未确认。请先读取状态，避免重复提交。','无法确认',stage=stage) from None
    if response.status_code==429:raise SignError('请求过于频繁，请稍后在米游社查看。','稍后再试')
    if response.status_code in (401,403):raise SignError('需要重新登录或在米游社完成验证。','需验证',response.status_code,stage,'http_auth')
    if response.status_code!=200:raise SignError(f'服务暂时不可用（HTTP {response.status_code}）。')
    try:body=response.json()
    except Exception:raise SignError('服务返回内容无法解析。','无法确认') from None
    if getattr(response,'headers',{}).get('x-rpc-aigis'):
        raise SignError('账号登录需要人工验证，请在米游社 App 或官方账号页完成。','需验证',body.get('retcode') if isinstance(body,dict) else None,stage,'account_verification')
    try:return checked(body,already_signed_codes)
    except SignError as exc:
        exc.stage=stage or exc.stage
        if exc.code is None and isinstance(body,dict):exc.code=body.get('retcode')
        raise

@dataclass(repr=False)
class Authorization:
    account_id:str
    cookie:str=field(repr=False)
    stoken:str=field(repr=False)
    mid:str=field(default='',repr=False)
    device_id:str=field(default_factory=lambda:str(uuid.uuid4()),repr=False)

    def validate(self):
        if not re.fullmatch(r'[0-9]{1,20}',self.account_id):raise SignError('账号授权格式不完整，请重新扫码。')
        if any(not isinstance(value,str) or '\r' in value or '\n' in value for value in (self.cookie,self.stoken,self.mid,self.device_id)):
            raise SignError('账号授权格式无效，请重新扫码。')
        if not self.stoken or not self.cookie:raise SignError('账号授权不完整，请重新扫码。')
        if self.stoken.startswith('v2_') and not self.mid:raise SignError('社区授权缺少账号信息，请重新扫码。')
        return self

@dataclass(frozen=True)
class Role:
    uid:str
    region:str
    nickname:str

class QrLogin:
    def __init__(self,session=None,device_id=None):
        self.session=session or requests.Session();self.device=device_id or str(uuid.uuid4())
        self.ticket=None

    def headers(self,body):
        return {'User-Agent':f'Mozilla/5.0 miHoYoBBS/{PASSPORT_VERSION} Capture/2.2.0',
            'Accept':'application/json','Content-Type':'application/json; charset=UTF-8',
            'x-rpc-app_id':'bll8iq97cem8','x-rpc-game_biz':'bbs_cn','x-rpc-client_type':'3',
            'x-rpc-device_id':self.device,'x-rpc-device_name':'Windows','x-rpc-device_model':'Windows',
            'x-rpc-app_version':PASSPORT_VERSION,'x-rpc-sdk_version':PASSPORT_VERSION,
            'x-rpc-account_version':PASSPORT_VERSION,'DS':ds(body,salt=PASSPORT_SALT)}

    def fetch(self):
        body='{}'
        data=request(self.session,'POST',PASSPORT+'createQRLogin',headers=self.headers(body),data=body,_stage='生成米游社二维码')
        url=data.get('url','');parsed=urlparse(url)
        ticket=data.get('ticket')
        if parsed.scheme!='https' or parsed.hostname not in ('user.mihoyo.com','user.miyoushe.com','user.mihoyosdk.com') or not isinstance(ticket,str) or not ticket:
            raise SignError('官方二维码格式发生变化，请使用米游社 App。')
        self.ticket=ticket
        return url

    def query(self):
        if not self.ticket:raise SignError('请先生成二维码。')
        body=json.dumps({'ticket':self.ticket},separators=(',',':'))
        data=request(self.session,'POST',PASSPORT+'queryQRLoginStatus',headers=self.headers(body),data=body,_stage='查询米游社扫码状态')
        state=data.get('status')
        if state in ('Created','Scanned'):return 'Init' if state=='Created' else state,None
        if state in ('Expired','Canceled','Failed'):raise SignError('二维码已过期或取消，请重新扫码。','已过期')
        if state!='Confirmed':raise SignError('无法确认扫码状态，请重新生成二维码。','无法确认')
        try:
            user=data['user_info'];aid=str(user['aid']);mid=user.get('mid','')
            tokens=[entry['token'] for entry in data.get('tokens',[]) if entry.get('token_type')==1]
            if not re.fullmatch(r'[0-9]{1,20}',aid) or len(tokens)!=1 or not isinstance(tokens[0],str) or not tokens[0]:raise ValueError()
        except Exception:raise SignError('扫码已确认，但账号信息格式无法识别，请重新登录。') from None
        return state,self.exchange(aid,tokens[0],mid)

    def exchange(self,aid,stoken,mid):
        headers={'Content-Type':'application/json','Accept':'application/json','x-rpc-app_version':APP_VERSION,
            'x-rpc-client_type':'4','x-rpc-game_biz':'bbs_cn','x-rpc-app_id':'bll8iq97cem8',
            'x-rpc-device_id':self.device,'User-Agent':'okhttp/4.9.3'}
        community_cookie=f'stuid={aid};stoken={stoken}'+(f';mid={mid}' if mid else '')
        cookies=request(self.session,'GET',TAKUMI+'/auth/api/getCookieAccountInfoBySToken',
            headers={**headers,'Cookie':community_cookie,'DS':ds(salt='47f15f1b66bee46b816115d8e8e6ebb6')},_stage='换取原神游戏授权')
        if 'uid' in cookies and str(cookies['uid'])!=aid:raise SignError('账号信息不一致，已停止登录。')
        key='cookie_token_v2' if cookies.get('cookie_token_v2') else 'cookie_token'
        token=cookies.get(key)
        if not isinstance(token,str) or not token:raise SignError('游戏授权换取未确认，请重新扫码。')
        cookie=f'{key}={token};account_id'+('_v2' if key.endswith('_v2') else '')+'='+aid
        if key.endswith('_v2') and mid:cookie+=';account_mid_v2='+mid
        return Authorization(aid,cookie,stoken,mid,self.device).validate()

class MiyousheClient:
    def __init__(self,auth,session=None):self.auth=auth.validate();self.session=session or requests.Session()

    def profile(self):
        # Community profile information is public. Do not attach credentials
        # to this request or to the separate image CDN request.
        data=request(self.session,'GET',BBS+'/user/api/getUserFullInfo',
            headers={'Accept':'application/json','Referer':'https://www.miyoushe.com/ys/'},
            params={'uid':self.auth.account_id,'gids':'2'},_stage='读取米游社头像')
        user=data.get('user_info')
        if not isinstance(user,dict) or str(user.get('uid',''))!=self.auth.account_id:
            raise SignError('头像账号信息无法确认。','无法确认')
        name=user.get('nickname');url=user.get('avatar_url')
        if not isinstance(name,str) or not isinstance(url,str):raise SignError('头像资料格式无法确认。','无法确认')
        return {'account_id':self.auth.account_id,'nickname':''.join(ch for ch in name if ch.isprintable())[:80] or '米游社用户','avatar_url':url}

    def headers(self,community=False,body=None):
        auth=self.auth
        cookie=auth.cookie if not community else f'stuid={auth.account_id};stoken={auth.stoken}'+(f';mid={auth.mid}' if auth.mid else '')
        return {'Cookie':cookie,'Content-Type':'application/json; charset=UTF-8','Accept':'application/json',
            'x-rpc-app_version':APP_VERSION if community else '2.70.1','x-rpc-client_type':'2' if community else '5',
            'x-rpc-device_id':auth.device_id,'x-rpc-device_name':'Windows','x-rpc-device_model':'Windows',
            'x-rpc-sys_version':'12','x-rpc-channel':'miyousheluodi','x-rpc-platform':'android',
            'x-rpc-signgame':'hk4e','x-rpc-verify_key':'bll8iq97cem8',
            'Referer':'https://app.mihoyo.com' if community else 'https://act.mihoyo.com/',
            'User-Agent':'okhttp/4.9.3' if community else f'Mozilla/5.0 miHoYoBBS/{APP_VERSION}',
            'DS':ds(body) if community else ds(salt='LyD1rXqMv2GJhnwdvCBjFOKGiKuLY3aO')}

    def roles(self):
        data=request(self.session,'GET',TAKUMI+'/binding/api/getUserGameRolesByCookie',headers=self.headers(),params={'game_biz':'hk4e_cn'})
        entries=data.get('list')
        if not isinstance(entries,list) or len(entries)>20:raise SignError('绑定的原神角色列表无法确认。')
        roles=[];seen=set()
        for entry in entries:
            uid=str(entry.get('game_uid',''));region=entry.get('region');name=str(entry.get('nickname','旅行者'))
            if not re.fullmatch(r'[0-9]{6,15}',uid) or region not in ('cn_gf01','cn_qd01'):raise SignError('返回了不支持的原神角色，已停止操作。')
            if (uid,region) in seen:raise SignError('角色列表重复，请重新读取。')
            seen.add((uid,region));roles.append(Role(uid,region,name))
        return roles

    def game_info(self,role):
        data=request(self.session,'GET',TAKUMI+'/event/luna/hk4e/info',headers=self.headers(),
            params={'act_id':ACT_ID,'region':role.region,'uid':role.uid,'lang':'zh-cn'})
        if type(data.get('is_sign')) is not bool:raise SignError('签到状态无法确认。','无法确认')
        return data

    def game_sign(self,roles,progress=None):
        bound={(role.uid,role.region) for role in self.roles()}
        if not roles or any((role.uid,role.region) not in bound for role in roles):raise SignError('角色已变化，请重新读取账号。')
        results=[]
        for role in roles:
            if progress:progress(f'正在检查原神角色 {role.uid}……')
            status='';detail=''
            try:
                info=self.game_info(role)
                if info.get('first_bind'):status='需手动处理';detail='首次绑定请先在米游社完成一次游戏签到。'
                elif info['is_sign']:status='今日已签到';detail='已签过，未重复提交。'
                else:
                    data=request(self.session,'POST',TAKUMI+'/event/luna/hk4e/sign',headers=self.headers(),
                        json={'act_id':ACT_ID,'region':role.region,'uid':role.uid})
                    if data.get('already_signed'):status='今日已签到';detail='服务器确认已签到。'
                    else:
                        for attempt in range(5):
                            if self.game_info(role)['is_sign']:status='签到成功';detail='已读回确认游戏签到。';break
                            if attempt<4:time.sleep(.5)
                        if not status:status='已提交，待确认';detail='请在米游社查看；没有自动重复提交。'
            except SignError as exc:status=exc.status;detail=str(exc)
            result={'kind':'原神游戏','target':role.nickname+' · '+role.uid,'status':status,'detail':detail}
            results.append(result)
            if progress:progress(result)
            if status in ('需验证','登录过期','无法确认','已提交，待确认'):break
        return results

    def community_sign(self,verification_headers=None):
        body=json.dumps({'gids':'2'},separators=(',',':'))
        headers=self.headers(community=True,body=body)
        if verification_headers:
            if set(verification_headers)!={'x-rpc-challenge'} or not isinstance(verification_headers['x-rpc-challenge'],str) or not re.fullmatch(r'[A-Za-z0-9_|=.-]{1,4096}',verification_headers['x-rpc-challenge']):
                raise SignError('社区签到验证授权无效，请重新验证。','需验证')
            headers.update(verification_headers)
        try:
            data=request(self.session,'POST',BBS+'/apihub/app/api/signIn',headers=headers,data=body,_stage='原神社区签到',_already_signed_codes=(-5003,1008))
        except SignError as exc:
            if exc.status=='需验证' and exc.code==1034 and exc.verification_reason=='api_code':
                raise SignError('本次社区签到要求人工验证码，请完成社区签到验证后再试。','需验证',1034,'原神社区签到','api_code') from None
            raise
        status='今日已签到' if data.get('already_signed') or data.get('is_signed') is True or data.get('is_sign') is True else '签到成功'
        detail='原神社区接口已确认；米游币按平台规则发放。'
        if status=='今日已签到':detail='服务器确认今日已签到。'
        elif type(data.get('points')) is int:detail=f'接口返回本次米游币：{data["points"]}。'
        return {'kind':'原神社区','target':'米游社账号 '+self.auth.account_id,'status':status,'detail':detail}
