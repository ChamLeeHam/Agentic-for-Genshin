"""Opt-in official QQ WebSocket bridge. No public listener and no owner login reuse.

Protocol references: tencent-connect/qqbot-nodejs (gateway, token, media)
and tencent-connect/bot-docs api-v2. Independently implemented.
"""
from pathlib import Path
from dataclasses import asdict,replace
from collections import OrderedDict,deque
from datetime import datetime
from urllib.parse import urlparse,quote
import base64,hashlib,io,json,queue,re,secrets,threading,time,uuid,ssl,socket
import requests
from PIL import Image
from genshin_assistant.common.secure_store import protected_bytes
from genshin_assistant.common.http_deadline import request_timeout,iter_content_until
from genshin_assistant.integrations.miyoushe import Authorization,QrLogin,MiyousheClient,SignError
from genshin_assistant.features.gacha import ArchiveStore,WishClient,statistics,uid_value,GachaError
from genshin_assistant.features.cards.core import CARDS,Recognizer,combine
from genshin_assistant.features.battles.records import BattleService,BattleError,BattleVerificationRequired
from genshin_assistant.features.panels.showcase import PanelService,PanelError,PRESETS
from genshin_assistant.bot.miyoushe_panels import MemberPanels,MemberVerificationRequired,PANEL_COMMANDS,PANEL_AUTH_COMMANDS
from genshin_assistant.bot.community_sign import MemberCommunitySign
from genshin_assistant.bot.daily_notes import MemberDailyNotes,MemberNoteVerificationRequired,NOTE_COMMANDS,NOTE_VERIFY_COMMANDS
from genshin_assistant.features.daily_note.service import NoteError
from genshin_assistant.bot.daily_notes import GuardedSession
from genshin_assistant.features.signin.history import community_day
from genshin_assistant.common.concurrency import CommandQueue,RESOURCE_LOCKS
from genshin_assistant.features.cards.saint_image import saint_grid_slots
from genshin_assistant.ai.client import LLMClient,LLMError
from genshin_assistant.ai.business import BusinessRequest,business_request
from genshin_assistant.presentation.reply_layout import wants_image,plain_reply,render_reply
from genshin_assistant.ai.vision import prepare_image,MAX_IMAGES
from genshin_assistant.ai.agent import AGENT_DEADLINE
from genshin_assistant.ai.context import RUN_AUTH_GUARD,PermissionChanged,RunCancelled,owner_key
from genshin_assistant.ai.telemetry import CURRENT_REQUEST,request_context
from genshin_assistant.features.group_report.history import normalize_command
from genshin_assistant.features.group_report.report import GroupReports
from genshin_assistant.features.signin.verification import binding_key

archive_lock=threading.RLock()
BATTLE_COMMANDS={'危战':'onslaught','幽境危战':'onslaught','剧诗':'theater','幻想真境剧诗':'theater'}
DISABLED_BATTLE_COMMANDS=('深渊','深境螺旋')
AI_COMMANDS=('AI','ai','Ai','问AI')
AI_SESSION_COMMANDS=('AI新对话','AI清空','AI会话','AI停止')
HELP=('原神小助手\n帮助：查看指令\n绑定：在私聊扫码，再回群确认 UID\n'
      '我的账号 / 解除绑定\n抽卡统计 [UID] / 抽卡记录 [UID] / 更新抽卡 [UID]\n'
      '游戏签到 [UID] / 社区签到\n识图 [左上第一张圣牌] [列名] + 一张截图\n'
      '树脂 [UID] / 原神便笺 [UID]：本人树脂、回满时间；需要时私聊人工验证\n'
      '幽境危战图片：危战 [UID] [本期/上期] [单人/联机]\n'
      '幻想真境剧诗图片：剧诗 [UID] [本期/上期]\n'
      '也可使用完整名称“幽境危战”“幻想真境剧诗”。\n'
      '更新面板 [UID]：读取公开展柜、列出角色\n'
      '面板 角色名 [UID] [评分方案] / 圣遗物 角色名 [UID] [评分方案]：返回评分图片\n'
      '授权米游社面板：私聊扫码确认本人查询授权\n米游社角色 [UID] / 更新米游社面板 [UID]：全部已拥有角色\n'
      '米游社面板 角色名 [UID] [评分方案]：返回米游社评分图片\n'
      '开启群 AI 后，@机器人直接说话即可多轮聊天；原有功能指令优先。\n'
      '也可使用 AI 问题；每人每群独立会话。\n'
      '支持图片的模型：@机器人 + 图片 + 问题（最多3张）；只发图片时描述画面。\n'
      'AI 新对话 / AI 清空：重置自己的上下文\nAI 会话：查看自己的会话 ID\nAI 停止：取消自己正在执行的 AI 任务\n'
      '群聊报告 今天 / 群聊报告 昨天：本群聊天统计、主题总结与群友榜单图片\n'
      '默认本期、危战默认单人；仅绑定一个角色时可省略 UID。\n'
      '深境螺旋暂不可用。查询仅限自己的绑定角色；识图只返回结果。')

class BotError(ValueError):pass

class VerificationDeliveryPending(BotError):pass

class QQApiError(BotError):
    def __init__(self,status,code,operation,sequence=None):
        self.http_status=status;self.qq_code=code;self.operation=operation;self.msg_seq=sequence
        label={'private_upload':'私聊图片上传','private_send':'私聊消息发送',
               'group_upload':'群聊图片上传','group_send':'群聊消息发送','token':'授权','other':'请求'}[operation]
        detail=f'HTTP {status}'+(f'，代码 {code}' if code else '')+(f'，回复序号 {sequence}' if sequence is not None else '')
        hint='QQ 判定请求重复，本次未自动重发。' if code=='40054005' else '请检查对应接口配置或网络；本次未自动重发。'
        super().__init__('QQ '+label+'未确认（'+detail+'）。'+hint)

def group_caption(message,text):
    tag='<qqbot-at-user id="'+identifier(message['member'])+'" />'
    caption=str(text)
    if caption.startswith(tag+'\n'):caption=caption[len(tag)+1:]
    # Neutralize only QQ interaction markup. Ordinary code/comparison symbols remain intact.
    return re.sub(r'<(?:qqbot-[^>\r\n]*|@[^>\r\n]*)>',lambda m:'‹'+m[0][1:-1]+'›',caption,flags=re.IGNORECASE)

def ai_reply_chunks(message,text):
    """Split before Markdown escaping, so neither an escape nor a Unicode character is cut.

    Tencent permits five passive replies per incoming message. Use at most four
    for AI text and keep one slot for a failure notice. The budget includes escapes.
    """
    caption=group_caption(message,text);chunks=[];remaining=caption;limit=2768
    warning='\n（本次群回复过长，余下内容未发送；可发送“继续”）'
    special=set('\\`*_[]{}()#!|~<>')
    while remaining and len(chunks)<4:
        units=0;end=0;boundary=0
        budget=limit-(len(warning) if len(chunks)==3 else 0)
        for i,char in enumerate(remaining):
            size=(2 if ord(char)>0xffff else 1)+(1 if char in special else 0)
            if units+size>budget:break
            units+=size;end=i+1
            if char in '\n。！？ ' and units>=budget*.6:boundary=end
        if end<len(remaining) and boundary:end=boundary
        part=remaining[:end];remaining=remaining[end:]
        if len(chunks)==3 and remaining:part+=warning
        chunks.append(re.sub(r'([\\`*_\[\]{}()#!|~<>])',r'\\\1',part))
    if not chunks:chunks=['']
    return [('回复 '+str(i+1)+' / '+str(len(chunks))+'\n' if len(chunks)>1 else '')+part for i,part in enumerate(chunks)]
def bot_mentioned(name,value,app_id,bot_id=''):
    """Match Tencent SDK mention-gate: authoritative event, is_you, then exact own-ID tags."""
    if name=='GROUP_AT_MESSAGE_CREATE':return True
    if name!='GROUP_MESSAGE_CREATE':return False
    mentions=value.get('mentions')
    if isinstance(mentions,list) and any(isinstance(m,dict) and m.get('is_you') is True for m in mentions):return True
    text=value.get('content','')
    if not isinstance(text,str):return False
    for own in (app_id,bot_id):
        if isinstance(own,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}',own):
            if re.search(r'<@!?'+re.escape(own)+r'>|<qqbot-at-user\s+id="'+re.escape(own)+r'"\s*/>',text):return True
    return False
def identifier(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',value):raise BotError('机器人标识格式无效。')
    return value
def key_for(app,group,member):
    return hashlib.sha256(json.dumps([app,group,member],separators=(',',':')).encode()).hexdigest()
def private_error(exc):
    if isinstance(exc,LLMError) and getattr(exc,'failure_category',None):
        from genshin_assistant.ai.failures import public_hint
        return public_hint(exc.failure_category)
    if isinstance(exc,(BotError,SignError,GachaError,BattleError,PanelError,LLMError,NoteError)):
        # Known domain exceptions contain instructions, never request/response bodies.
        return str(exc)[:500]
    return '操作未完成，请稍后重试；没有自动重复提交。'
def gateway_tls_context():
    # Frozen libpq may supply OpenSSL with a build-machine CA path. Keep
    # certificate/hostname checks and explicitly add the bundled root store.
    import certifi
    context=ssl.create_default_context()
    context.load_verify_locations(cafile=certifi.where())
    return context


def gateway_error(exc):
    # Gateway exceptions can contain headers, tokens or full URLs. Emit only
    # classified hints; never concatenate a third-party exception message.
    if isinstance(exc,ssl.SSLCertVerificationError):return 'QQ 网关 TLS 证书校验失败，请检查本机时间、受信任证书及应用证书包。'
    if isinstance(exc,ssl.SSLError):return 'QQ 网关 TLS 握手失败，请检查网络与证书配置。'
    if isinstance(exc,socket.gaierror):return 'QQ 网关域名解析失败，请检查网络或 DNS。'
    if isinstance(exc,TimeoutError) or type(exc).__name__=='WebSocketTimeoutException':return 'QQ 网关连接超时，请检查网络。'
    if type(exc).__name__=='WebSocketBadStatusException':return 'QQ 网关 WebSocket 握手被拒绝，请检查代理、网络或平台状态。'
    if type(exc).__name__=='WebSocketProxyException':return 'QQ 网关代理连接失败，请检查代理配置。'
    if isinstance(exc,BotError):return private_error(exc)
    return 'QQ 网关连接未完成，请检查网络；稍后自动重连。'


def encrypt_write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        tmp.write_bytes(protected_bytes(json.dumps(value,ensure_ascii=False).encode('utf-8')));tmp.replace(path)
    finally:
        if tmp.exists():tmp.unlink()

class MemberStore:
    def __init__(self,directory):self.directory=Path(directory);self.lock=threading.RLock()
    def path(self,key):
        if not re.fullmatch(r'[0-9a-f]{64}',key):raise BotError('绑定编号无效。')
        return self.directory/(key+'.bin')
    def get(self,key):
        with self.lock:
            path=self.path(key)
            if not path.exists():return None
            try:
                value=json.loads(protected_bytes(path.read_bytes(),True));Authorization(**value['auth']).validate();return value
            except Exception:raise BotError('此成员的授权无法读取，请解除绑定后重新扫码。') from None
    def put(self,key,value):
        with self.lock:encrypt_write(self.path(key),value)
    def remove(self,key):
        with self.lock:self.path(key).unlink(missing_ok=True)

class QQApi:
    def __init__(self,app_id,secret,session=None):
        self.app_id=app_id;self.secret=secret;self.token='';self.expires=0
        self.session=session;self.local=threading.local();self.lock=threading.RLock()
    def http(self):
        if self.session is not None:return self.session
        if not hasattr(self.local,'session'):self.local.session=requests.Session()
        return self.local.session
    def _request(self,method,url,**kwargs):
        try:
            response=self.http().request(method,url,timeout=(8,20),allow_redirects=False,**kwargs)
            if response.status_code not in (200,201,202):
                try:code=response.json().get('code','')
                except Exception:code=''
                code=str(code) if re.fullmatch(r'-?\d{1,12}',str(code)) else ''
                path=urlparse(url).path
                scope='private' if re.fullmatch(r'/v2/users/[^/]+/(?:messages|files)',path) else 'group' if re.fullmatch(r'/v2/groups/[^/]+/(?:messages|files)',path) else ''
                operation=(scope+('_upload' if path.endswith('/files') else '_send')) if scope else 'token' if path=='/app/getAppAccessToken' else 'other'
                seq=(kwargs.get('json') or {}).get('msg_seq') if operation.endswith('_send') else None
                if type(seq) is not int or not 1<=seq<=5:seq=None
                trace=CURRENT_REQUEST.get()
                if trace:trace.event('qq_'+operation+'_failed',stage='send',http_status=response.status_code)
                raise QQApiError(response.status_code,code,operation,seq)
            if len(response.content)>2_000_000:raise BotError('QQ 返回内容过大。')
            value=response.json()
            if not isinstance(value,dict):raise BotError('QQ 返回格式无法确认。')
            if value.get('code') not in (None,0):raise BotError('QQ 服务拒绝了请求，请检查接口权限。')
            return value
        except BotError:raise
        except Exception:raise BotError('QQ 网络请求未确认，请检查网络；消息没有自动重复发送。') from None
    def access_token(self):
        with self.lock:
            if time.monotonic()<self.expires:return self.token
            data=self._request('POST','https://bots.qq.com/app/getAppAccessToken',json={'appId':self.app_id,'clientSecret':self.secret})
            token=data.get('access_token');expires=data.get('expires_in')
            if not isinstance(token,str) or not token or not str(expires).isdigit():raise BotError('QQ 授权返回格式无法确认。')
            self.token=token;self.expires=time.monotonic()+max(1,int(expires)-60);return token
    def call(self,method,path,payload=None,before_request=None):
        if before_request is not None:before_request()
        token=self.access_token()
        if before_request is not None:before_request()
        result=self._request(method,'https://api.sgroup.qq.com'+path,headers={'Authorization':'QQBot '+token,'X-Union-Appid':self.app_id},**({'json':payload} if payload is not None else {}))
        trace=CURRENT_REQUEST.get()
        if trace and method=='POST' and path.endswith('/messages'):trace.event('reply_part_accepted',stage='send')
        return result
    def invalidate_token(self):
        with self.lock:self.token='';self.expires=0
    @staticmethod
    def target(message):
        scope='groups' if message['scope']=='group' else 'users'
        return '/v2/'+scope+'/'+quote(identifier(message['target']),safe='')
    def reply(self,message,text,sequence=1,image=None):
        deadline=message.get('deadline',message['received']+(285 if message['scope']=='group' else 3585))
        def valid():
            if not message.get('id') or time.monotonic()>=deadline:raise BotError('回复时间已过，请重新发送指令。')
        valid()
        group=message['scope']=='group'
        if group and message.get('_ai_split') and image is None:
            tag='<qqbot-at-user id="'+identifier(message['member'])+'" />'
            chunks=ai_reply_chunks(message,text)
            if sequence+len(chunks)-1>5:raise BotError('本条消息的回复次数已用完，请重新 @机器人提问。')
            result=None
            for i,part in enumerate(chunks):
                valid()
                try:result=self.call('POST',self.target(message)+'/messages',{'msg_id':message['id'],'msg_seq':sequence+i,'msg_type':2,'markdown':{'content':tag+'\n'+part}},before_request=valid)
                except BotError:
                    raise BotError('QQ 未确认'+('全部' if i else '本次')+' AI 回复；'+('已确认发送 '+str(i)+' 段。' if i else '')+'请稍后重新提问，没有自动重复发送。') from None
            return result
        if group:
            # Media captions may show interaction tags literally on QQ clients.
            # Send the real mention in a separate Markdown message, before media.
            tag='<qqbot-at-user id="'+identifier(message['member'])+'" />'
            caption=str(text)
            if caption.startswith(tag+'\n'):caption=caption[len(tag)+1:]
            caption=caption.replace('<','‹').replace('>','›')
            caption=re.sub(r'([\\`*_\[\]{}()#!|~])',r'\\\1',caption)
            body={'msg_id':message['id'],'msg_seq':sequence,'msg_type':2,'markdown':{'content':tag+'\n'+caption[:3300]}}
        else:body={'msg_id':message['id'],'msg_seq':sequence,'msg_type':0,'content':text[:3500]}
        if image is not None:
            if len(image)>6_000_000:raise BotError('图片过大，请在软件里查看。')
            uploaded=self.call('POST',self.target(message)+'/files',{'file_type':1,'file_data':base64.b64encode(image).decode(),'srv_send_msg':False},before_request=valid)
            if not isinstance(uploaded.get('file_info'),str):raise BotError('QQ 图片上传未确认，请检查媒体接口权限。')
            valid()
            if group:
                self.call('POST',self.target(message)+'/messages',body,before_request=valid)
                body={'msg_id':message['id'],'msg_seq':sequence+1,'msg_type':7,'media':{'file_info':uploaded['file_info']}}
            else:body.update(msg_type=7,media={'file_info':uploaded['file_info']},content=text[:3500] or ' ')
        valid()
        return self.call('POST',self.target(message)+'/messages',body,before_request=valid)
    def reply_images(self,message,text,images,sequence=1):
        # One trusted mention + up to three images. Reserve the fifth passive reply for errors.
        if message['scope']!='group' or not isinstance(images,list) or not 1<=len(images)<=3:
            raise BotError('AI 排版图片数量无效。')
        if any(not isinstance(p,bytes) or not p or len(p)>=6_000_000 for p in images):raise BotError('AI 排版图片大小无效。')
        if sequence<1 or sequence+len(images)>4:raise BotError('本条消息剩余回复次数不足，请重新 @机器人提问。')
        deadline=message.get('deadline',message['received']+285)
        def valid():
            if not message.get('id') or time.monotonic()>=deadline:raise BotError('回复时间已过，请重新发送指令。')
        uploaded=[]
        for page in images:
            valid()
            info=self.call('POST',self.target(message)+'/files',{'file_type':1,'file_data':base64.b64encode(page).decode(),'srv_send_msg':False},before_request=valid)
            if not isinstance(info.get('file_info'),str) or not info['file_info']:raise BotError('QQ 图片上传未确认，请检查媒体接口权限。')
            uploaded.append(info['file_info'])
        tag='<qqbot-at-user id="'+identifier(message['member'])+'" />'
        caption=re.sub(r'([\\`*_\[\]{}()#!|~<>])',r'\\\1',group_caption(message,text))[:1500]
        bodies=[{'msg_id':message['id'],'msg_seq':sequence,'msg_type':2,'markdown':{'content':tag+'\n'+caption}}]
        bodies += [{'msg_id':message['id'],'msg_seq':sequence+i+1,'msg_type':7,'media':{'file_info':media}} for i,media in enumerate(uploaded)]
        confirmed=0;result=None
        for body in bodies:
            valid()
            try:result=self.call('POST',self.target(message)+'/messages',body,before_request=valid)
            except BotError:
                raise BotError('QQ 未确认 AI 排版回复，已确认发送 '+str(confirmed)+' 条消息。请稍后再试，没有自动重复发送。') from None
            confirmed+=1
        return result

def download_image(attachment,session=None):
    # The URL comes exclusively from an authenticated QQ gateway event.
    raw=attachment.get('url','');url='https:'+raw if raw.startswith('//') else raw
    p=urlparse(url);host=p.hostname or ''
    allowed=host in ('multimedia.nt.qq.com.cn','gchat.qpic.cn','c2cpicdw.qpic.cn','gchat.qpic.cn') or host.endswith('.qpic.cn')
    if p.scheme!='https' or not allowed or p.username or p.password or p.port not in (None,443):raise BotError('图片地址不受支持，请直接上传 QQ 图片。')
    if attachment.get('content_type') not in ('image/png','image/jpeg','image/webp'):raise BotError('请上传 PNG、JPG 或 WebP 截图。')
    ai_deadline=AGENT_DEADLINE.get()
    def check_budget():
        if ai_deadline is not None and time.monotonic()>=ai_deadline:
            from genshin_assistant.ai.failures import public_hint
            raise LLMError(public_hint('total_budget'),code='budget_exceeded',failure_category='total_budget')
    check_budget()
    http=session or requests.Session()
    try:
        deadline=min(time.monotonic()+30,ai_deadline or float('inf'))
        with http.get(url,stream=True,timeout=request_timeout(deadline,8,20) if ai_deadline is not None else (8,20),allow_redirects=False,headers={'Accept':'image/*'}) as response:
            if response.status_code!=200:raise BotError('QQ 图片已失效，请重新上传。')
            if int(response.headers.get('Content-Length','0'))>12_000_000:raise BotError('图片超过 12 MB，请裁剪后重试。')
            content=bytearray();start=time.monotonic()
            for chunk in iter_content_until(response,65536,deadline,check_budget) if ai_deadline is not None else response.iter_content(65536):
                check_budget()
                content.extend(chunk)
                if len(content)>12_000_000 or time.monotonic()-start>30:raise BotError('图片过大或下载过慢，请裁剪后重试。')
        with Image.open(io.BytesIO(content)) as image:
            if image.format not in ('PNG','JPEG','WEBP') or image.width*image.height>50_000_000:raise BotError('图片格式或尺寸不受支持。')
            image.verify()
        return bytes(content)
    except (BotError,LLMError):raise
    except Exception:
        check_budget()
        raise BotError('图片下载或解码失败，请重新发送截图。') from None
    finally:
        if session is None:http.close()

class BotFeatures:
    def __init__(self,data):
        self.data=Path(data);self.store=MemberStore(self.data/'QQ群机器人'/'成员授权');self.archives=ArchiveStore(self.data/'祈愿记录')
        self.recognizer=None;self.ocr_pool=queue.LifoQueue(maxsize=2)
        self.ocr_pool.put(None);self.ocr_pool.put(None)
        self.battles=BattleService(data)
        self.panels=PanelService(data)
        self.member_panels=MemberPanels(data,self.panels,self.store)
        self.community_signs=MemberCommunitySign(self.store,self.member_panels.verifier)
        self.member_notes=MemberDailyNotes(self.store,self.member_panels.verifier)
        self.llm=LLMClient(data)
    def ai(self,key,argument):
        if not argument.strip():raise BotError('请发送“AI 你的问题”。本次问题会发送到配置的 AI 接口。')
        if argument.strip() in ('停止','取消'):return self.llm.cancel_group(key)['message']
        if argument.strip() in ('新对话','清空','清空对话','重置','会话','会话ID'):
            reset=argument.strip() not in ('会话','会话ID');value=self.llm.group_session(key,reset)
            return ('已清空上下文，开始新对话。' if reset else '已保留 '+str(value['turns'])+' 轮上下文。')+'\n你的会话 ID：'+value['session_id']
        epoch=self.llm.epoch
        result=self.llm.group_chat(key,argument)
        action=result.get('business_action')
        request=business_request(argument,action,model=True) if action else None
        return replace(request,epoch=epoch) if request else result['text']
    def ai_vision(self,key,argument,attachments):
        epoch=self.llm.image_epoch()
        if not isinstance(attachments,list) or not 1<=len(attachments)<=MAX_IMAGES:raise BotError('看图每次支持 1 到 3 张图片。')
        if any(not isinstance(a,dict) or a.get('content_type') not in ('image/png','image/jpeg','image/webp') for a in attachments):raise BotError('看图支持 PNG、JPG 和 WebP，请直接上传图片。')
        images=[]
        for a in attachments:
            try:images.append(prepare_image(download_image(a)))
            except LLMError:raise
            except ValueError as exc:raise BotError(str(exc)) from None
        return self.llm.group_chat_images(key,argument.strip() or '请描述这些图片里的内容；如果有文字，请一并说明。',images,expected_epoch=epoch)['text']
    def panel(self,key,command,argument):
        tokens=argument.split();uid='';strategy='自动';character=''
        for token in tokens:
            if re.fullmatch(r'[1-9]\d{8,9}',token) and not uid:uid=token
            elif token in PRESETS and strategy=='自动':strategy=token
            elif command!='更新面板' and not character:character=token
            else:raise BotError('请发送“面板 角色名 [UID] [评分方案]”或“更新面板 [UID]”。')
        if command=='更新面板' and strategy!='自动':raise BotError('更新面板不需要评分方案，请发送“更新面板 [UID]”。')
        if command!='更新面板' and not character:raise BotError('请填写展柜角色的完整名称，例如“面板 胡桃”。\n可选评分方案：'+' / '.join(PRESETS))
        _,client,roles=self.client(key)
        role=next((r for r in roles if r.uid==uid),None) if uid else (roles[0] if len(roles)==1 else None)
        if role is None:raise BotError('请指定自己已绑定的 UID：\n'+'\n'.join(r.uid for r in roles))
        summary=self.panels.fetch(role.uid)
        if command=='更新面板':
            return 'UID '+role.uid+' · '+('服务缓存' if summary.get('cached') else '已读取公开展柜')+'\n可查询角色：'+'、'.join(c['name'] for c in summary['characters'])+'\n发送“面板 角色名”或“圣遗物 角色名”获取评分图片。\n评分方案：'+' / '.join(PRESETS),None
        view=self.panels.report(role.uid,character,strategy)
        report=view['report'];caption=report['name']+' · UID '+role.uid+' · '+report['version']+'\n'+report['rule']
        if '养成参考（推定）' in report['rule']:caption+='\n养成参考为推定方案，并非提瓦特小助手的精确百分比。'
        if report['score'] is None:caption+='\n未给出总分：缺少圣遗物或默认权重，请核对配装/选择评分方案。'
        return caption,self.panels.qq_image(view['image'])
    def miyoushe_panel(self,key,command,argument,permission):
        _,client,roles=self.client(key)
        return self.member_panels.query(key,client.auth,roles,command,argument,permission)
    def daily_note(self,key,argument,permission):
        _,client,roles=self.client(key,guard=permission)
        return self.member_notes.query(key,client.auth,roles,argument,permission)
    def battle(self,key,kind,argument):
        if kind=='abyss':raise BotError('深境螺旋暂不可用，请发送“危战”或“剧诗”查询各自的战绩图片。')
        if kind not in BATTLE_COMMANDS.values():raise BotError('战绩类型不受支持，请发送“帮助”。')
        tokens=argument.split();uid='';phase='current';mode='single'
        selected_options=set()
        for token in tokens:
            if token in ('上期','本期'):
                if 'phase' in selected_options:raise BotError('请只选择“本期”或“上期”中的一个。')
                selected_options.add('phase');phase='previous' if token=='上期' else 'current'
            elif token in ('联机','单人'):
                if kind!='onslaught':raise BotError('剧诗不支持单人/联机选项，请发送“剧诗 [UID] [上期]”。')
                if 'mode' in selected_options:raise BotError('请只选择“单人”或“联机”中的一个。')
                selected_options.add('mode');mode='mp' if token=='联机' else 'single'
            elif not uid and re.fullmatch(r'\d{6,15}',token):uid=uid_value(token)
            else:raise BotError('战绩指令格式无效，请发送“帮助”。')
        _,client,roles=self.client(key)
        selected=next((r for r in roles if r.uid==uid),None) if uid else (roles[0] if len(roles)==1 else None)
        if selected is None:raise BotError('请指定自己已绑定的 UID：\n'+'\n'.join(r.uid for r in roles))
        try:result=self.battles.fetch(client.auth,selected,kind,phase,mode,verify=False)
        except BattleVerificationRequired as exc:
            raise BotError(f'本次群战绩查询触发人工验证（代码 {exc.code}）。手机 App 正常查看不会代替此次群查询验证；群成员授权与电脑主账号相互独立。') from None
        image=self.battles.qq_image(result['image']);report=result['report']
        return report['title']+' · UID '+selected.uid+' · '+report['period'],image
    def client(self,key,*,guard=None):
        with RESOURCE_LOCKS.hold(('member-auth',str(self.data.resolve()),key)):
            return self._client(key,guard=guard)
    def _client(self,key,*,guard=None):
        if guard:guard()
        binding=self.store.get(key)
        if not binding:raise BotError('请先发送“绑定”，使用自己的米游社账号扫码。')
        auth=Authorization(**binding['auth']);client=MiyousheClient(auth)
        if guard:client.session=GuardedSession(client.session,guard)
        try:roles=client.roles()
        except SignError as exc:
            if exc.status!='登录过期':raise
            try:
                login=QrLogin(device_id=auth.device_id)
                if guard:login.session=GuardedSession(login.session,guard)
                auth=login.exchange(auth.account_id,auth.stoken,auth.mid)
                if auth.account_id!=binding['auth']['account_id']:raise BotError('账号续用无法确认，请重新绑定。')
                client=MiyousheClient(auth)
                if guard:
                    client.session=GuardedSession(client.session,guard)
                    guard()
                roles=client.roles()
                binding['auth']=asdict(auth);self.store.put(key,binding)
            except SignError:raise BotError('登录已过期，请解除绑定后重新扫码。') from None
        return binding,client,roles
    def run(self,key,command,argument):
        with RESOURCE_LOCKS.hold(('member-auth',str(self.data.resolve()),key)):
            return self._run(key,command,argument)
    def _run(self,key,command,argument):
        binding,client,roles=self.client(key)
        if command=='我的账号':return '已绑定原神角色：\n'+'\n'.join(r.nickname+' · '+r.uid for r in roles)
        selected=next((r for r in roles if r.uid==argument),None) if argument else (roles[0] if len(roles)==1 else None)
        if command!='社区签到' and selected is None:raise BotError('请指定自己已绑定的 UID：\n'+'\n'.join(r.uid for r in roles))
        if command=='更新抽卡':
            parameters=WishClient.from_authorization(client.auth,selected)
            with RESOURCE_LOCKS.hold(('gacha-fetch',str(self.archives.directory.resolve()),selected.uid)):
                outcome=WishClient().fetch(parameters,self.archives,selected.uid,full=False)
            return f'UID {selected.uid}：新增 {outcome["added"]} 抽，保存 {outcome["total"]} 抽。'
        if command in ('抽卡统计','抽卡记录'):
            archive=self.archives.load(selected.uid)
            if not archive['list']:return '尚无抽卡记录，请发送“更新抽卡 '+selected.uid+'”。'
            if command=='抽卡记录':
                return 'UID '+selected.uid+' · 最近 15 抽\n'+'\n'.join(r['time']+' '+(r['name'] or r['item_id'])+' '+r['rank_type']+'星' for r in reversed(archive['list'][-15:]))
            summaries,_=statistics(archive['list'])
            return 'UID '+selected.uid+' · 已保存记录\n'+'\n'.join(f'{r["name"]}：{r["total"]}抽，五星{r["five"]}，四星{r["four"]}，五星后{r["since_five"]}抽' for r in summaries)+'\n“至少”表示历史不全。'
        if command=='游戏签到':
            results=client.game_sign([selected]);return '\n'.join(r['target']+'：'+r['status']+'\n'+r['detail'] for r in results)
        if command=='社区签到':
            day=community_day()
            if binding.get('community_day')==day:return '原神社区今日已签到，未重复提交。'
            headers=self.community_signs.headers(key,client.auth)
            result=client.community_sign(headers) if headers else client.community_sign()
            if result['status'] in ('签到成功','今日已签到'):
                binding['community_day']=day;self.store.put(key,binding)
            return '原神社区：'+result['status']+'\n'+result['detail']
        raise BotError('指令不受支持，请发送“帮助”。')
    def recognize(self,attachments,argument,*,automatic=False):
        if len(attachments)!=1:raise BotError('每次请发送一张圣牌截图，可在文字中写“识图 魔法师 列名”。')
        tokens=argument.split(maxsplit=1);start=tokens[0] if tokens and tokens[0] in CARDS else CARDS[0]
        header=tokens[1] if len(tokens)>1 and tokens[0] in CARDS else argument if argument and argument not in CARDS else ''
        raw=download_image(attachments[0]);folder=self.data/'QQ群机器人'/'临时图片'
        # Windows can return ACCESS_DENIED when workers create the same directory simultaneously.
        # Serialize only directory creation; downloads, unique files and the two OCR engines stay parallel.
        with RESOURCE_LOCKS.hold('ocr-image-dir:'+str(folder.resolve())):folder.mkdir(parents=True,exist_ok=True)
        path=folder/(uuid.uuid4().hex+'.png')
        try:
            path.write_bytes(raw)
            if automatic:
                slots=saint_grid_slots(path)
                if not slots:return None
            engine=self.ocr_pool.get()
            try:
                engine=engine or Recognizer()
                reader=self.recognizer or engine
                result=reader.recognize(path,start,[header] if header else [])
                if automatic:
                    labels=[]
                    for e in result.evidence:
                        match=re.search('名称冲突：文字“([^”]+)”',e.note)
                        if match and match[1] in CARDS:labels.append((e.name,match[1]))
                        elif '名称已核对' in e.note:labels.append((e.name,e.name))
                    offsets={CARDS.index(actual)-CARDS.index(predicted) for predicted,actual in labels if predicted in CARDS}
                    if len(labels)>=2 and len(offsets)==1:
                        offset=next(iter(offsets))
                        if 0<offset<len(CARDS) and all(CARDS.index(e.name)+offset<len(CARDS) for e in result.evidence):
                            result=reader.recognize(path,CARDS[offset],[])
            finally:self.ocr_pool.put(engine)
            if automatic:
                # Small/cropped grids require readable card names. Long original
                # screenshots remain eligible when compressed labels are unreadable.
                names=[e for e in result.evidence if '名称已核对' in e.note or '名称冲突：文字' in e.note]
                if len(result.evidence)<3 or (slots<9 and len(names)<2):return None
            owned=[];absent=[];unknown=[]
            merged=combine([result])
            for name in CARDS:
                if name not in merged:continue
                quantity=merged[name][0]
                if quantity is None:unknown.append(name)
                elif quantity>0:owned.append(name+' ×'+str(quantity))
                else:absent.append(name)
            lines=['圣牌识别 · 已拥有 '+str(len(owned))+' 种']
            if result.uids:lines.append('UID：'+' / '.join(sorted(result.uids)))
            if header:lines.append('核对列名：'+header+'；'+('匹配' if header in result.roles else '图片角色未确认'))
            lines.extend(owned)
            if absent:lines.append('未拥有：'+'、'.join(absent))
            if unknown:lines.append('待核对：'+'、'.join(unknown))
            lines.extend(result.warnings);lines.append('仅识别结果，表格未修改。');return '\n'.join(lines)
        finally:path.unlink(missing_ok=True)

class QQBot:
    def __init__(self,data,features=None,api_factory=QQApi,qr_factory=QrLogin):
        self.directory=Path(data)/'QQ群机器人';self.path=self.directory/'机器人授权.bin'
        self.features=features or BotFeatures(data);self.api_factory=api_factory;self.qr_factory=qr_factory
        self.group_reports=GroupReports(data,self.features.llm)
        self.lock=threading.RLock();self.stop_event=threading.Event();self.thread=None;self.worker=None;self.workers=[];self.login_worker=None;self.notice_worker=None;self.ws=None;self.api=None
        self.config={'app_id':'','secret':'','groups':[],'remember':True};self.groups=OrderedDict();self.logs=deque(maxlen=100);self.pending={};self.seen=OrderedDict()
        self.jobs=CommandQueue();self.notices=queue.Queue(maxsize=256);self.status='未启动';self.online=False
        self.heartbeat_sent=0;self.heartbeat_acks=0;self.message_events=0;self.mention_events=0;self.bot_user_id=''
        if self.path.exists():
            try:
                value=json.loads(protected_bytes(self.path.read_bytes(),True))
                if re.fullmatch(r'\d{5,20}',value.get('app_id','')) and isinstance(value.get('secret'),str):
                    self.config.update(value)
                    self.config['groups']=[identifier(g) for g in value.get('groups',[])][:50]
            except Exception:self.status='保存的机器人授权无法读取，请重新填写。'
        for group in self.config['groups']:self.groups[group]=True
        self._queue_policy=None;self._sync_queue_limits()
    def _sync_queue_limits(self,force=False):
        policy=self.features.llm.concurrency_limits()
        if force or policy!=self._queue_policy:
            self.jobs.configure(policy['queue'],policy['member'],policy['provider']);self._queue_policy=policy
    def log(self,text):
        with self.lock:self.logs.appendleft(datetime.now().strftime('%H:%M:%S')+'  '+text[:600])
    def active(self):return any(t and t.is_alive() for t in [self.thread,self.login_worker,self.notice_worker,*self.workers])
    def snapshot(self):
        self._sync_queue_limits()
        with self.lock:
            return {'app_id':self.config['app_id'],'saved':bool(self.config['secret']),'remember':self.config['remember'],
                    'running':self.active(),'online':self.online,'status':self.status,
                    'groups':[{'id':g,'allowed':g in self.config['groups'],'label':g+(' · 已允许' if g in self.config['groups'] else ' · 待允许')} for g in self.groups],
                    'logs':list(self.logs),'queued':self.jobs.qsize(),'processing':self.jobs.running(),'parallel_workers':8,'queue_capacity':self.jobs.maxsize,'ai_parallel_limit':self.jobs.ai_limit,'queue_per_member':self.jobs.per_member,
                    'heartbeat_sent':self.heartbeat_sent,'heartbeat_acks':self.heartbeat_acks,'message_events':self.message_events,'mention_events':self.mention_events,'panel_verification':self.panel_settings()}
    def panel_settings(self):return self.features.member_panels.verifier.snapshot()
    def panel_configure(self,p):
        if self.active():raise BotError('请先停止机器人，再修改公网面板验证配置。')
        return self.features.member_panels.verifier.configure(p)
    def persist(self):
        if self.config['remember']:encrypt_write(self.path,self.config)
        else:self.path.unlink(missing_ok=True)
    def configure(self,p):
        with self.lock:
            if self.active():raise BotError('请先停止机器人，再修改凭据。')
            app=str(p.get('app_id','')).strip();secret=str(p.get('secret','')).strip()
            if not re.fullmatch(r'\d{5,20}',app):raise BotError('请填写 QQ 机器人后台的 AppID。')
            if not secret and app==self.config['app_id']:secret=self.config['secret']
            if not re.fullmatch(r'[A-Za-z0-9_.=-]{8,256}',secret):raise BotError('请填写 QQ 机器人 AppSecret，保留已保存密钥时留空。')
            groups=self.config['groups'] if app==self.config['app_id'] else []
            self.config={'app_id':app,'secret':secret,'groups':groups,'remember':bool(p.get('remember',True))}
            self.groups=OrderedDict((g,True) for g in groups);self.pending.clear();self.persist();self.status='已配置，点击启动连接。';return self.snapshot()
    def allow_group(self,p):
        with self.lock:
            group=identifier(p.get('group',''))
            if group not in self.groups:raise BotError('请先在群里 @机器人发送帮助，收到事件后再选择群。')
            allowed=bool(p.get('allowed'))
            if allowed and group not in self.config['groups']:
                if len(self.config['groups'])>=50:raise BotError('最多接入 50 个群。')
                self.config['groups'].append(group)
            elif not allowed and group in self.config['groups']:
                self.config['groups'].remove(group);self.group_reports.history.purge(self.config['app_id'],group)
            self.persist();self.log('已允许群回复。' if allowed else '已停用群回复。');return self.snapshot()
    def forget(self):
        with self.lock:
            if self.active():raise BotError('请先停止机器人。')
            self.path.unlink(missing_ok=True);self.config={'app_id':'','secret':'','groups':[],'remember':True};self.groups.clear();self.pending.clear();self.status='已清除机器人凭据。';return self.snapshot()
    def start(self):
        with self.lock:
            if self.active():return self.snapshot()
            if not self.config['secret']:raise BotError('请先保存机器人凭据。')
            self.api=self.api_factory(self.config['app_id'],self.config['secret']);self.stop_event.clear();self.online=False;self.status='正在连接 QQ……'
            self.features.member_panels.verifier.start()
            self.pending.clear();self.jobs=CommandQueue();self.notices=queue.Queue(maxsize=256)
            self._sync_queue_limits(force=True)
            self.heartbeat_sent=0;self.heartbeat_acks=0;self.message_events=0;self.mention_events=0;self.bot_user_id=''
            self.workers=[threading.Thread(target=self._process,args=(i<2,),daemon=True,name='QQ command '+str(i+1)) for i in range(8)]
            self.worker=self.workers[0]
            self.login_worker=threading.Thread(target=self._poll_loop,daemon=True,name='QQ login')
            self.notice_worker=threading.Thread(target=self._notify_loop,daemon=True,name='QQ queue notices')
            self.thread=threading.Thread(target=self._connect,daemon=True,name='QQ gateway')
            for thread in [*self.workers,self.login_worker,self.notice_worker,self.thread]:thread.start()
            return self.snapshot()
    def stop(self):
        self.stop_event.set()
        self.group_reports.history.close()
        self.features.community_signs.close()
        self.features.member_notes.close()
        self.features.member_panels.close()
        with self.jobs.condition:
            queued_ids={m.get('_request_id') for lane in self.jobs.lanes.values() for m in lane}
            cancelled=self.jobs.clear()
        self.features.llm.agent.manager.traces.cancel_queued(queued_ids)
        if cancelled:self.log('机器人已停止，取消 '+str(cancelled)+' 条尚未执行的排队指令。')
        if self.ws:
            try:self.ws.close()
            except Exception:pass
        with self.lock:self.online=False;self.status='正在停止，已提交的操作会完成。' if self.active() else '已停止'
        return self.snapshot()
    def _connect(self):
        import websocket
        session_id=None;seq=None;attempt=0
        while not self.stop_event.is_set():
            connection=None;self.online=False;phase='获取网关'
            try:
                gateway=self.api.call('GET','/gateway');url=gateway.get('url','');parsed=urlparse(url)
                if parsed.scheme!='wss' or parsed.username or parsed.port not in (None,443) or not (parsed.hostname=='api.sgroup.qq.com' or (parsed.hostname or '').endswith('.sbroker.qq.com')):raise BotError('QQ 网关地址无法确认。')
                phase='TLS 与 WebSocket 握手'
                connection=websocket.create_connection(url,timeout=20,enable_multithread=True,sslopt={'context':gateway_tls_context()});self.ws=connection
                hello=json.loads(connection.recv())
                if hello.get('op')!=10:raise BotError('QQ 网关握手失败。')
                interval=float(hello['d']['heartbeat_interval'])/1000
                if not 1<=interval<=180:raise BotError('QQ 心跳参数无法确认。')
                phase='登录确认'
                token='QQBot '+self.api.access_token()
                payload={'op':6,'d':{'token':token,'session_id':session_id,'seq':seq}} if session_id else {'op':2,'d':{'token':token,'intents':1<<25,'shard':[0,1],'properties':{'os':'Windows','browser':'GenshinAssistant','device':'GenshinAssistant'}}}
                connection.send(json.dumps(payload));connection.settimeout(1)
                ready=False;due=time.monotonic()+interval;auth_deadline=time.monotonic()+20;ack=True
                while not self.stop_event.is_set():
                    now=time.monotonic()
                    if not ready and now>=auth_deadline:raise BotError('QQ 登录确认超时，正在重新连接。')
                    if ready and now>=due:
                        if not ack:raise BotError('QQ 心跳未确认，正在重连。')
                        connection.send(json.dumps({'op':1,'d':seq}));ack=False;due=now+interval
                        with self.lock:self.heartbeat_sent+=1
                    try:raw=connection.recv()
                    except websocket.WebSocketTimeoutException:continue
                    if not raw:break
                    if len(raw)>2_000_000:raise BotError('QQ 事件过大。')
                    event=json.loads(raw)
                    if event.get('s') is not None:seq=event['s']
                    op=event.get('op');name=event.get('t');value=event.get('d') or {}
                    if op==11:
                        if ready:
                            ack=True
                            with self.lock:self.heartbeat_acks+=1
                            if not self.online:
                                self.online=True;self.status='在线 · 等待群指令';self.log('QQ 心跳已确认，连接在线。')
                    elif op==1 and ready:
                        connection.send(json.dumps({'op':1,'d':seq}));ack=False;due=time.monotonic()+interval
                        with self.lock:self.heartbeat_sent+=1
                    elif op==7:break
                    elif op==9:
                        session_id=None;seq=None
                        if hasattr(self.api,'invalidate_token'):self.api.invalidate_token()
                        break
                    elif op==0 and name in ('READY','RESUMED'):
                        if name=='READY':
                            session_id=value['session_id'];own=(value.get('user') or {}).get('id','')
                            self.bot_user_id=str(own) if isinstance(own,(str,int)) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}',str(own)) else ''
                        attempt=0;ready=True;due=time.monotonic();ack=True;phase='接收事件与心跳'
                        self.status='QQ 登录已确认 · 正在确认心跳';self.log('QQ 登录已确认，等待首次心跳确认。')
                    elif op==0 and name in ('GROUP_AT_MESSAGE_CREATE','GROUP_MESSAGE_CREATE','C2C_MESSAGE_CREATE'):self.receive(name,value)
                    elif op==0 and name=='GROUP_DEL_ROBOT':
                        group=value.get('group_openid','')
                        if group in self.config['groups']:self.allow_group({'group':group,'allowed':False})
            except Exception as exc:
                if not self.stop_event.is_set():self.log(phase+'：'+gateway_error(exc))
                # Preserve the session and latest sequence after transport/heartbeat failure so QQ can replay missed events.
                # Invalid resume is rejected with op 9, which clears the session above.
                if re.search(r'HTTP\s+(?:401|403)',str(exc)):
                    session_id=None;seq=None
                    if hasattr(self.api,'invalidate_token'):self.api.invalidate_token()
                    else:self.api.token='';self.api.expires=0
            finally:
                if connection:
                    try:connection.close()
                    except Exception:pass
                self.ws=None;self.online=False
            if not self.stop_event.is_set():
                attempt+=1;self.status='连接中断，正在重试；请检查凭据和网络。';self.stop_event.wait(min(60,2**min(attempt,6)))
        self.status='已停止'
    def receive(self,name,value):
        try:
            self._sync_queue_limits()
            with self.lock:self.message_events+=1
            group=identifier(value.get('group_openid','')) if name in ('GROUP_AT_MESSAGE_CREATE','GROUP_MESSAGE_CREATE') else ''
            author=value.get('author') or {};member=identifier(author.get('member_openid') if group else author.get('user_openid'))
            if author.get('bot') is True:return
            identity=value.get('id','')
            if not isinstance(identity,str) or not identity or len(identity)>512:return
            stamp=datetime.fromisoformat(value.get('timestamp','').replace('Z','+00:00'))
            age=time.time()-stamp.timestamp();lifetime=300 if group else 3600
            if stamp.tzinfo is None or age>lifetime-15 or age < -30:return
            text=value.get('content','')
            if not isinstance(text,str) or len(text)>5000:return
            mentioned=bool(group and bot_mentioned(name,value,self.config['app_id'],self.bot_user_id))
            with self.lock:
                if group and group in self.config['groups'] and not self.stop_event.is_set():
                    self.group_reports.capture(self.config['app_id'],group,{**value,'_event_name':name},mentioned)
            if mentioned:
                with self.lock:self.mention_events+=1
            text=re.sub(r'<@!?[A-Za-z0-9_-]+>|<qqbot-at-user\s+id="[A-Za-z0-9_-]+"\s*/>','',text).strip().lstrip('/#').strip()
            report_command=normalize_command(text)
            if report_command:
                if group and not mentioned:return
                text=' '.join(report_command)
            commands=('群聊报告','帮助','菜单','help','绑定','确认绑定','解除绑定','我的账号','抽卡统计','抽卡记录','更新抽卡','游戏签到','社区签到','社区验证','识图','圣牌识图','面板','圣遗物','更新面板',*NOTE_COMMANDS,*NOTE_VERIFY_COMMANDS,*PANEL_COMMANDS,*PANEL_AUTH_COMMANDS,*BATTLE_COMMANDS,*DISABLED_BATTLE_COMMANDS,*AI_COMMANDS,*AI_SESSION_COMMANDS)
            attachments=value.get('attachments') or []
            if not isinstance(attachments,list) or len(attachments)>5:return
            # Only a real mention can turn natural language into an account
            # command. Ordinary group chatter retains the existing behavior.
            if mentioned:
                candidate=text
                first=candidate.split(maxsplit=1)
                if len(first)==2 and first[0] in AI_COMMANDS:candidate=first[1]
                request=business_request(candidate,has_images=bool(attachments))
                if request:text=request.command+(' '+request.argument if request.argument else '')
            elements=value.get('msg_elements') or []
            nested_media=isinstance(elements,list) and any(isinstance(el,dict) and el.get('attachments') for el in elements)
            command=text.split(maxsplit=1)[0] if text else ''
            if group and command in (*NOTE_COMMANDS,*NOTE_VERIFY_COMMANDS) and not mentioned:return
            ai_enabled=self.features.llm.snapshot()['group_enabled']
            if len(text)>500 and command not in AI_COMMANDS and not (mentioned and (not attachments or ai_enabled)):return
            # AI group calls require an explicit mention; ordinary group conversation stays local.
            if command in (*AI_COMMANDS,*AI_SESSION_COMMANDS) and name=='GROUP_MESSAGE_CREATE' and not mentioned:return
            image_ai=bool(mentioned and attachments and (command in AI_COMMANDS or (ai_enabled and command not in commands)) and not value.get('ark_data'))
            automatic=bool(group and attachments and command not in commands and not image_ai)
            direct_ai=False
            if image_ai and command not in AI_COMMANDS:
                direct_ai=True;command='AI'
            elif automatic:
                attachments=[a for a in attachments if isinstance(a,dict) and a.get('content_type') in ('image/png','image/jpeg','image/webp')]
                if len(attachments)!=1:return
                command='识图'
            elif not command:
                if attachments or name=='GROUP_MESSAGE_CREATE' and not mentioned or value.get('ark_data') or value.get('msg_elements'):return
                command='帮助'
            elif mentioned and command not in commands and not value.get('ark_data') and not nested_media and self.features.llm.snapshot()['group_enabled']:
                direct_ai=True;command='AI'
            if name=='GROUP_MESSAGE_CREATE' and command not in commands:return
            now=time.monotonic()
            ai_control=command in AI_SESSION_COMMANDS or command in AI_COMMANDS and (text.split(maxsplit=1)[-1] if text else '') in ('新对话','清空','清空对话','重置','会话','会话ID','停止','取消')
            image_ai=image_ai and not ai_control
            message={'scope':'group' if group else 'c2c','group':group,'member':member,'target':group or member,'id':identity,'content':text,'attachments':attachments,'received':now,'deadline':now+lifetime-15-max(age,0),
                     'kind':'ocr' if command in ('识图','圣牌识图') else 'ai' if command=='群聊报告' or command in AI_COMMANDS and not ai_control else 'query','auto_image':automatic,'direct_ai':direct_ai,'bot_mentioned':mentioned,'image_ai':image_ai,
                     'quick':ai_control or command in ('帮助','菜单','help','确认绑定','解除绑定',*DISABLED_BATTLE_COMMANDS) or command=='绑定' and bool(group) or command not in commands}
            full=False
            # The stop command can run while this sender's normal lane is busy.
            message['interrupt']=command=='AI停止' or command in AI_COMMANDS and bool(text) and text.split(maxsplit=1)[-1] in ('停止','取消')
            with self.lock:
                if group:
                    if len(self.groups)<100 or group in self.groups:self.groups[group]=True
                    if group not in self.config['groups']:
                        self.status='已收到群消息，请在软件里允许该群。';return
                event_key=(message['scope'],message['target'],identity)
                if event_key in self.seen:return
                self.seen[event_key]=True
                while len(self.seen)>8192:self.seen.popitem(last=False)
                trace=self.features.llm.agent.manager.traces.begin('group' if group else 'private',owner_key(key_for(self.config['app_id'],group,member)),
                    group=owner_key(json.dumps([self.config['app_id'],group])) if group else None,
                    user=owner_key(json.dumps([self.config['app_id'],member])))
                message['_request_id']=trace.request_id
                try:
                    with self.jobs.condition:
                        self.jobs.put_nowait(message);trace.event('enqueued',stage='queue')
                except queue.Full:
                    full=True;trace.event('queue_rejected',stage='queue');trace.fail('queue_rejected')
            if not full and mentioned:self.log('收到群 @消息（'+name+'），已排队：'+('AI 看图' if image_ai else 'AI 对话' if direct_ai else '圣牌筛选' if automatic else command if command in commands else '未知指令'))
            if full:
                if automatic:
                    trace.fail('queue_rejected');trace.finish()
                    self.log('自动图片筛选队列已满，本次图片未处理。');return
                self.log('指令队列已满，未执行本次操作，正在回复忙碌提示。')
                try:self.notices.put_nowait((message,'当前排队指令较多，或你的排队指令已达上限。本次未执行，请稍后重试。'))
                except queue.Full:
                    trace.fail('queue_rejected');trace.finish()
                    self.log('忙碌提示队列已满，平台接收速度超过发送处理能力。')
        except (ValueError,TypeError):self.log('已忽略格式无效或过期的消息。')
    def permitted(self,message):
        with self.lock:return not self.stop_event.is_set() and (not message['group'] or message['group'] in self.config['groups'])
    def request_trace(self,message):
        return self.features.llm.agent.manager.traces.get(message.get('_request_id'))
    def finish_request(self,message):
        trace=self.request_trace(message)
        if trace:trace.finish()
    def send_traced(self,message,send):
        trace=self.request_trace(message)
        if trace:trace.event('send_started',stage='send')
        try:
            with request_context(trace):result=send()
        except Exception:
            if trace:trace.event('send_failed',stage='send');trace.fail('send_failed')
            raise
        if trace:trace.event('send_finished',stage='send')
        return result
    def reply(self,message,text,sequence=1,image=None):
        if self.permitted(message):
            if not self.online:raise BotError('QQ 连接已中断，回复未发送，请稍后重新发指令。')
            if message['group']:
                # Author member_openid, never an ID/mention supplied in command text.
                if message.get('_ai_split'):
                    text='<qqbot-at-user id="'+identifier(message['member'])+'" />\n'+str(text)
                else:
                    text=str(text).replace('<','‹').replace('>','›')
                    parts=message['content'].split(maxsplit=1);command=('AI 对话' if message.get('direct_ai') else '识图' if message.get('auto_image') else parts[0] if parts else '识图' if message['attachments'] else '帮助')[:30].replace('<','‹').replace('>','›')
                    text='<qqbot-at-user id="'+identifier(message['member'])+'" />\n指令：'+command+'\n'+text
            with self.lock:
                sequence=max(sequence,message.get('_sequence',0)+1)
                count=len(ai_reply_chunks(message,text)) if message['group'] and message.get('_ai_split') and image is None else 2 if message['group'] and image is not None else 1
                if sequence+count-1>5:raise BotError('本条消息的回复次数已用完，请重新发送指令。')
                message['_sequence']=sequence+count-1
            self.send_traced(message,lambda:self.api.reply(message,text,sequence,image))
    def reply_ai(self,message,answer):
        if not self.permitted(message):return
        if not self.online:raise BotError('QQ 连接已中断，回复未发送，请稍后重新发指令。')
        trace=self.request_trace(message)
        if trace:trace.event('presentation_started',stage='presentation')
        pages=None
        if message['group'] and wants_image(answer):
            try:pages=render_reply(answer)
            except Exception:self.log('AI 图片排版未完成，本次改为文字展示。')
        if pages:
            if trace:trace.event('presentation_finished',stage='presentation')
            with self.lock:
                sequence=message.get('_sequence',0)+1
                if sequence+len(pages)>4:raise BotError('本条消息剩余回复次数不足，请重新 @机器人提问。')
                message['_sequence']=sequence+len(pages)
            if not self.permitted(message):return
            self.send_traced(message,lambda:self.api.reply_images(message,'AI 回复'+(' · '+str(len(pages))+' 页' if len(pages)>1 else '')+'\n点击图片放大查看。',pages,sequence))
        else:
            text=plain_reply(answer)
            if trace:trace.event('presentation_finished',stage='presentation')
            message['_ai_split']=True
            try:self.reply(message,text)
            finally:message.pop('_ai_split',None)
    def _process(self,quick_only=False):
        while not self.stop_event.is_set():
            self._sync_queue_limits()
            try:message=self.jobs.get(timeout=.3,quick_only=quick_only)
            except queue.Empty:continue
            trace=self.request_trace(message)
            if trace:trace.event('dequeued',stage='queue')
            if not self.online and not self.stop_event.is_set():
                if trace:trace.event('queue_deferred',stage='queue')
                self.jobs.defer(message);self.stop_event.wait(.3);continue
            try:
                message['_worker_managed']=True
                if not self.permitted(message):
                    trace=self.request_trace(message)
                    if trace:trace.fail('permission_changed')
                    continue
                try:self.handle(message)
                except Exception as exc:
                    self.log(private_error(exc))
                    if message.get('auto_image'):continue
                    try:self.reply(message,private_error(exc))
                    except Exception as send_exc:self.log(private_error(send_exc))
            finally:
                self.finish_request(message);message.pop('_worker_managed',None);self.jobs.task_done(message)
    def _notify_loop(self):
        while not self.stop_event.is_set():
            try:message,text=self.notices.get(timeout=.3)
            except queue.Empty:continue
            try:self.reply(message,text)
            except Exception as exc:self.log(private_error(exc))
            finally:self.finish_request(message);self.notices.task_done()
    def _poll_loop(self):
        while not self.stop_event.wait(.5):
            if self.online:self.poll_login()
        with self.lock:self.pending.clear()
    def handle(self,m):
        trace=self.request_trace(m)
        if not trace:return self._handle(m)
        try:
            trace.event('handling_started',stage='queue')
            with request_context(trace):
                trace.event('routing_started',stage='route')
                return self._handle(m)
        except Exception as exc:
            trace.fail(getattr(exc,'code','backend_error'));raise
        finally:
            trace.event('routing_finished',stage='route')
            if not m.get('_worker_managed'):trace.finish()
    def _handle(self,m):
        automatic=m.get('auto_image',bool(m['group'] and m['attachments'] and not m['content'].strip()))
        text=m['content'];parts=text.split(maxsplit=1);command=parts[0] if parts else ('识图' if m['attachments'] else '帮助');argument=parts[1].strip() if len(parts)>1 else ''
        is_ai=not automatic and (m.get('direct_ai') or m.get('image_ai') or command in ('群聊报告',*AI_COMMANDS,*AI_SESSION_COMMANDS))
        policy=self.features.llm.time_limits() if is_ai else None
        cutoff=min(m.get('deadline',m['received']+240)-25,m['received']+210)
        cause='queue_timeout'
        if policy:
            queue_deadline=min(m.get('deadline',m['received']+240)-25,m['received']+policy['queue'])
            total_deadline=m['received']+policy['total']
            cutoff=min(queue_deadline,total_deadline)
            if total_deadline<=queue_deadline:cause='total_budget'
        if time.monotonic()>=cutoff:
            trace=CURRENT_REQUEST.get()
            if trace:trace.fail('budget_exceeded',cause=cause,stage='queue',deadline=cutoff)
            if automatic:return
            from genshin_assistant.ai.failures import public_hint
            self.log('指令等待超时，本次未执行。')
            self.reply(m,public_hint(cause));return
        if automatic:
            trace=CURRENT_REQUEST.get()
            if trace:trace.event('routing_finished',stage='route')
            result=self.features.recognize(m['attachments'],'',automatic=True)
            if result is not None:
                self.reply(m,result);self.log('已回复自动识别的圣牌截图。')
            return
        if not parts and m['attachments'] and not m.get('image_ai'):return
        key=key_for(self.config['app_id'],m['group'],m['member'])
        if m.get('direct_ai'):command='AI';argument=text
        trace=CURRENT_REQUEST.get()
        if trace and command not in AI_COMMANDS:
            from genshin_assistant.ai.routing import RoutePlan
            trace.route=RoutePlan('business','business_command',0,0).snapshot()
            trace.event('route_decided',stage='route')
        if trace:trace.event('routing_finished',stage='route')
        if command in ('帮助','菜单','help'):
            self.reply(m,HELP if m['group'] else '先在群里 @机器人 绑定，再在此私聊发送“绑定 配对码”。完整角色查询按群回复发送“米游社授权 配对码”或“米游社验证 配对码”。');return
        if command=='绑定':
            if m['group']:
                with self.lock:
                    for code,p in list(self.pending.items()):
                        if p['key']==key:
                            del self.pending[code]
                            if p.get('kind')=='panel-auth':self.features.member_panels.cancel_authorization(key)
                    if len(self.pending)>=20:raise BotError('当前扫码人数较多，请稍后重试。')
                    code=secrets.token_hex(4).upper();self.pending[code]={'key':key,'group':m['group'],'member':m['member'],'until':time.monotonic()+300,'stage':'code'}
                self.reply(m,'请添加机器人为好友，在私聊发送：绑定 '+code+'\n配对码 5 分钟有效。用自己的米游社扫码，完成后回本群发送“确认绑定 你的UID”。授权会在运行小助手的电脑加密保存，可随时解除绑定。');return
            code=argument.upper()
            with self.lock:
                pending=self.pending.get(code)
                if not pending or pending.get('kind') or pending['stage']!='code' or pending['until']<time.monotonic() or pending['group'] not in self.config['groups']:raise BotError('配对码无效，请回群重新发送“绑定”。')
                pending.update(stage='fetch',private=m)
            try:
                qr=self.qr_factory();url=qr.fetch()
                import qrcode
                image=qrcode.make(url);buffer=io.BytesIO();image.save(buffer,format='PNG')
                with self.lock:
                    if self.pending.get(code) is not pending or pending['group'] not in self.config['groups'] or self.stop_event.is_set():raise BotError('本次绑定已取消，请回群重新发送“绑定”。')
                    pending.update(stage='sending',qr=qr,until=time.monotonic()+180,next_poll=0)
                self.reply(m,'仅扫描你自己发起的二维码。请用米游社 App 扫码，回群确认自己的 UID 后才保存授权。',image=buffer.getvalue())
                with self.lock:
                    if self.pending.get(code) is pending:pending.update(stage='scan',until=time.monotonic()+180,next_poll=0)
            except Exception:
                with self.lock:
                    if self.pending.get(code) is pending:self.pending.pop(code,None)
                raise
            return
        if command in ('社区验证',*NOTE_VERIFY_COMMANDS):
            if m['group']:raise BotError('请在机器人私聊发送群回复中的“'+('便笺验证' if command in NOTE_VERIFY_COMMANDS else '社区验证')+' 配对码”。')
            self._panel_private(m,command,argument);return
        if command in PANEL_AUTH_COMMANDS:
            if m['group']:
                if command!='授权米游社面板' or argument:raise BotError('请在群里发送“授权米游社面板”，再按提示去机器人私聊完成。')
                self.features.client(key)  # Existing member binding is required.
                self._panel_pair(m,key,'panel-auth');return
            self._panel_private(m,command,argument);return
        if not m['group']:
            self.reply(m,'群聊报告仅支持在已允许的群里 @机器人发送。' if command=='群聊报告' else '账号指令请回原来的群 @机器人发送。');return
        if command=='群聊报告':
            if not m.get('bot_mentioned'):return
            if m['attachments']:raise BotError('群聊报告直接使用本群已采集消息，无需附图片。')
            deadline=AGENT_DEADLINE.set(min(m.get('deadline',m['received']+285)-8,m['received']+policy['total']))
            report_deadline=AGENT_DEADLINE.get();report_epoch=self.features.llm.epoch
            def report_guard():
                if not self.permitted(m):raise LLMError('机器人已停止或本群权限已改变，本次报告取消。',code='permission_changed',failure_category='permission_changed')
                if self.features.llm.epoch!=report_epoch:raise LLMError('AI配置已改变，本次报告取消。',code='config_changed',failure_category='config_changed')
                if time.monotonic()>report_deadline:raise LLMError('本次群聊报告总预算已用完。',code='budget_exceeded',failure_category='total_budget')
            permission=RUN_AUTH_GUARD.set(report_guard)
            try:
                trace=CURRENT_REQUEST.get()
                report=self.group_reports.generate(self.config['app_id'],m['group'],m['member'],argument,guard=report_guard)
                if not report['pages']:self.reply(m,report['text']);return
                if trace:trace.event('presentation_finished',stage='presentation')
                with self.lock:
                    sequence=m.get('_sequence',0)+1
                    if sequence+len(report['pages'])>4:raise BotError('本条消息剩余回复次数不足，请重新 @机器人请求报告。')
                    m['_sequence']=sequence+len(report['pages'])
                report_guard()
                self.send_traced(m,lambda:self.api.reply_images(m,report['text'],report['pages'],sequence))
                self.log('已回复本群的聊天报告。')
            finally:RUN_AUTH_GUARD.reset(permission);AGENT_DEADLINE.reset(deadline)
            return
        if command in (*AI_COMMANDS,*AI_SESSION_COMMANDS):
            if command in AI_SESSION_COMMANDS:
                if argument:raise BotError('请直接发送“AI 新对话”“AI 清空”或“AI 会话”。')
                argument={'AI新对话':'新对话','AI清空':'清空','AI会话':'会话','AI停止':'停止'}[command]
            deadline=AGENT_DEADLINE.set(min(m.get('deadline',m['received']+285)-8,m['received']+policy['total']))
            def auth_guard():
                if self.stop_event.is_set():raise RunCancelled('机器人已停止，本次 AI 任务取消。')
                if not self.permitted(m):raise PermissionChanged('群权限已改变，本次未继续发送 AI 请求。')
            permission=RUN_AUTH_GUARD.set(auth_guard)
            try:
                if m.get('image_ai'):
                    if not m['group'] or not m.get('bot_mentioned'):raise BotError('看图请在已允许的群里真实 @机器人，并直接附上图片。')
                    answer=self.features.ai_vision(key,argument,m['attachments'])
                else:answer=self.features.ai(key,argument)
                if isinstance(answer,BusinessRequest):
                    auth_guard()
                    if not m['group'] or not m.get('bot_mentioned') or m['attachments']:
                        raise BotError('请在已允许的群里真实 @机器人发起业务请求。')
                    if answer.epoch!=self.features.llm.epoch:
                        raise RunCancelled('配置已改变，本次未执行业务操作。')
                    if time.monotonic()>=AGENT_DEADLINE.get():
                        raise RunCancelled('本次请求已超时，未执行业务操作。')
                    # Re-enter the existing command branch. It still checks
                    # this member's binding, UID, captcha and allowed group.
                    routed={**m,'content':answer.command+(' '+answer.argument if answer.argument else ''),
                            'direct_ai':False,'image_ai':False,'auto_image':False}
                    return self._handle(routed)
            finally:RUN_AUTH_GUARD.reset(permission);AGENT_DEADLINE.reset(deadline)
            self.reply_ai(m,answer)
            self.log('QQ 已接受 AI 回复。');return
        if command=='确认绑定':
            with self.lock:
                selected=next((p for p in self.pending.values() if p['key']==key and p['stage']=='confirm' and p['until']>time.monotonic()),None)
                if not selected:raise BotError('没有待确认的扫码，请先绑定。')
                uid=uid_value(argument)
                if uid not in [r.uid for r in selected['roles']]:raise BotError('UID 与本次扫码账号不符，未绑定；请核对或重新扫码。')
                previous=self.features.store.get(key)
                self.features.community_signs.cancel(key)
                self.features.member_notes.cancel(key)
                self.features.member_panels.cancel(key,Authorization(**previous['auth']) if previous else None,forget=True)
                self.features.store.put(key,{'auth':asdict(selected['auth']),'confirmed_uid':uid})
                for code,p in list(self.pending.items()):
                    if p['key']==key:del self.pending[code]
            self.reply(m,'已绑定自己的账号。可发送：危战 / 剧诗（分别返回战绩图片）/ 抽卡统计 / 更新抽卡 / 游戏签到 / 社区签到。');return
        if command=='解除绑定':
            binding=self.features.store.get(key)
            self.features.community_signs.cancel(key)
            self.features.member_notes.cancel(key)
            self.features.member_panels.cancel(key,Authorization(**binding['auth']) if binding else None,forget=True)
            self.features.store.remove(key)
            with self.lock:
                for code,p in list(self.pending.items()):
                    if p['key']==key:del self.pending[code]
            self.reply(m,'已删除本群中你的签到授权；抽卡历史保留在本地。');return
        if command in NOTE_COMMANDS:
            if not m.get('bot_mentioned'):return
            if m['attachments']:raise NoteError('查询树脂无需附图片，请发送“树脂 [本人UID]”。')
            permission=self._panel_permission(m['group'],self.config['app_id'],min(m.get('deadline',m['received']+285)-8,time.monotonic()+180))
            try:self.reply(m,self.features.daily_note(key,argument,permission))
            except MemberNoteVerificationRequired as exc:
                if not self.features.member_panels.verifier.server:
                    self.reply(m,'本次便笺需要人工验证（代码 '+str(exc.code)+'）。公网验证页尚未部署，请管理员配置 HTTPS 验证地址；也可先在米游社 App 查看实时便笺。');return
                self._panel_pair(m,key,'notes-verify',uid=exc.uid)
            return
        if command in PANEL_COMMANDS:
            try:
                caption,image=self.features.miyoushe_panel(key,command,argument,self._panel_permission(m['group'],self.config['app_id'],min(m.get('deadline',m['received']+285)-8,time.monotonic()+180)))
                if isinstance(image,list):
                    if self.permitted(m):self.api.reply_images(m,'指令：'+command+'\n'+caption,image)
                else:self.reply(m,caption,image=image)
                self.log('QQ 已接受米游社角色面板回复。')
            except MemberVerificationRequired as exc:
                if not self.features.member_panels.verifier.server:
                    self.reply(m,'本次米游社查询需要人工验证；公网验证页尚未部署，请管理员先配置 HTTPS 验证地址。已有完整缓存可继续查询。');return
                self._panel_pair(m,key,'panel-verify',uid=exc.uid)
            return
        if command in ('识图','圣牌识图'):
            self.reply(m,self.features.recognize(m['attachments'],argument));self.log('已回复圣牌识图结果。');return
        if command in ('面板','圣遗物','更新面板'):
            caption,image=self.features.panel(key,command,argument)
            self.reply(m,caption,image=image);self.log('QQ 已接受角色面板回复。');return
        if command in DISABLED_BATTLE_COMMANDS:
            self.reply(m,'深境螺旋暂不可用。可分别发送“危战”或“剧诗”获取战绩图片。');return
        if command in BATTLE_COMMANDS:
            caption,image=self.features.battle(key,BATTLE_COMMANDS[command],argument)
            self.reply(m,caption,image=image);self.log('QQ 已接受 '+command+' 战绩图片。');return
        if command in ('我的账号','抽卡统计','抽卡记录','更新抽卡','游戏签到','社区签到'):
            if argument and command not in ('我的账号','社区签到'):uid_value(argument)
            try:result=self.features.run(key,command,argument)
            except SignError as exc:
                if command!='社区签到' or exc.code!=1034 or exc.verification_reason!='api_code':raise
                if not self.features.member_panels.verifier.server:
                    self.reply(m,'本次原神社区签到要求人工验证码（1034）。公网验证页尚未部署，请先在米游社 App 的原神社区手动完成签到；下次仍可直接发送“社区签到”。');return
                self._panel_pair(m,key,'community-verify');return
            self.log(command+' 已处理，正在提交回复。')
            self.reply(m,result);self.log('QQ 已接受 '+command+' 回复。');return
        self.reply(m,'未知指令，请发送“帮助”。')
    def _panel_permission(self,group,app,deadline=None):
        def check():
            if self.stop_event.is_set() or group not in self.config['groups'] or app!=self.config['app_id']:raise PanelError('机器人已停止或群权限/应用已改变，本次成员查询已取消。')
            if deadline is not None and time.monotonic()>=deadline:raise PanelError('本次米游社面板查询已超时，请稍后重新发送指令。')
        return check
    def _panel_pair(self,m,key,kind,uid=''):
        with self.lock:
            for code,p in list(self.pending.items()):
                if p['key']==key and (p.get('kind')==kind or kind.startswith('panel-') and p.get('kind','').startswith('panel-')):
                    self.pending.pop(code,None)
                    if p['kind']=='panel-auth':self.features.member_panels.cancel_authorization(key)
                    if p['kind']=='community-verify':self.features.community_signs.cancel(key)
            if len(self.pending)>=20:raise BotError('当前扫码/验证人数较多，请稍后重试。')
            code=secrets.token_hex(4).upper();self.pending[code]={'key':key,'group':m['group'],'member':m['member'],'app':self.config['app_id'],'uid':uid,'kind':kind,'until':time.monotonic()+300,'stage':'code'}
        command='米游社授权' if kind=='panel-auth' else '社区验证' if kind=='community-verify' else '便笺验证' if kind=='notes-verify' else '米游社验证'
        follow='完成后回本群重新发送“社区签到”。' if kind=='community-verify' else '完成后回本群重新发送“树脂 [本人UID]”。' if kind=='notes-verify' else '完成后回本群重新发送米游社面板指令。'
        self.reply(m,'请在机器人私聊发送：'+command+' '+code+'\n配对码 5 分钟有效，授权/验证链接在私聊中发送。'+follow)
    def _panel_private(self,m,command,argument):
        code=argument.strip().upper();kind='panel-auth' if command=='米游社授权' else 'panel-verify' if command=='米游社验证' else 'community-verify' if command=='社区验证' else 'notes-verify' if command in NOTE_VERIFY_COMMANDS else ''
        with self.lock:
            p=self.pending.get(code)
            if not p or p.get('kind')!=kind or p['stage']!='code' or p['until']<time.monotonic() or p['group'] not in self.config['groups']:
                raise BotError('社区验证配对码已失效或已使用，请回原群重新发送“社区签到”领取新码。' if kind=='community-verify' else '配对码无效，请回原群重新发起米游社授权或查询。')
            if kind in ('community-verify','notes-verify'):
                if p.get('delivery_member',m['member'])!=m['member']:raise BotError('此验证入口已由另一私聊用户领取，请回原群重新发起对应查询或签到。')
                p['delivery_member']=m['member']
            p.update(stage='fetch',private=m)
        permission=self._panel_permission(p['group'],p['app'])
        try:
            if kind=='notes-verify':_,client,roles=self.features.client(p['key'],guard=permission)
            else:_,client,roles=self.features.client(p['key'])
            auth=client.auth
            if kind=='panel-auth':
                url,nonce=self.features.member_panels.auth_start(p['key'],auth,permission)
                import qrcode
                buffer=io.BytesIO();qrcode.make(url).save(buffer,format='PNG');permission()
                self.reply(m,'请用你在原群绑定的同一个米游社账号扫码，只确认自己发起的授权。查询凭据在运行小助手的电脑加密保存。',image=buffer.getvalue())
                with self.lock:
                    if self.pending.get(code) is not p:raise BotError('本次成员授权已取消。')
                    p.update(stage='scan',nonce=nonce,panel_auth=auth,until=time.monotonic()+180,next_poll=0)
            elif kind=='community-verify':
                self._community_private_delivery(m,p,code,auth,permission)
            elif kind=='notes-verify':
                self._notes_private_delivery(m,p,code,auth,roles,permission)
            else:
                url=self.features.member_panels.verification(p['key'],auth,p['uid'],roles,permission);permission()
                self.reply(m,'请扫描二维码或打开下面的 HTTPS 链接，亲自完成本次查询验证码。链接仅用于这次验证，5 分钟有效；不要转发。\n'+url+'\n成功后回原群重新发送“更新米游社面板”或“米游社面板 角色名”。',image=self._verification_qr(url))
                with self.lock:self.pending.pop(code,None)
        except VerificationDeliveryPending:raise
        except Exception:
            with self.lock:
                owns_pair=self.pending.get(code) is p
                if owns_pair:self.pending.pop(code,None)
            if kind=='panel-auth':self.features.member_panels.cancel_authorization(p['key'])
            if kind=='community-verify' and owns_pair:self.features.community_signs.cancel(p['key'])
            if kind=='notes-verify' and owns_pair:self.features.member_notes.cancel(p['key'])
            raise
    def _notes_private_delivery(self,m,p,code,auth,roles,permission):
        guard=self.features.member_notes.guard(p['key'],auth,permission);guard()
        fingerprint=binding_key(auth)
        with self.lock:
            if self.pending.get(code) is not p or p['until']<time.monotonic():raise NoteError('便笺验证配对码已失效，请回原群重新查询“树脂”。')
            url=p.get('delivery_url')
            if url and p.get('delivery_binding')!=fingerprint:raise NoteError('绑定账号已变更，请回原群重新查询“树脂”。')
        if not url:
            url=self.features.member_notes.verification(p['key'],auth,p['uid'],roles,permission);guard()
            with self.lock:
                if self.pending.get(code) is not p or p['until']<time.monotonic():raise NoteError('便笺验证配对码已失效，请回原群重新查询“树脂”。')
                p.update(delivery_url=url,delivery_binding=fingerprint)
        try:
            self.reply(m,'请打开下面的 HTTPS 链接，亲自完成本次原神便笺验证码。链接 5 分钟有效，请勿转发；验证成功后回原群重新发送“树脂 [本人UID]”。\n'+url)
        except BotError:
            with self.lock:
                if self.pending.get(code) is p:p.update(stage='code')
            raise VerificationDeliveryPending('验证链接发送未确认。请重新发送相同的“便笺验证 '+code+'”；本次没有自动重复发送。') from None
        with self.lock:
            if self.pending.get(code) is p:self.pending.pop(code,None)
    def _community_private_delivery(self,m,p,code,auth,permission):
        guard=self.features.community_signs.guard(p['key'],auth,permission);guard()
        fingerprint=binding_key(auth)
        with self.lock:
            if self.pending.get(code) is not p or p['until']<time.monotonic():raise BotError('社区验证配对码已失效，请回原群重新发送“社区签到”。')
            url=p.get('delivery_url')
            if url and p.get('delivery_binding')!=fingerprint:raise BotError('绑定账号已变更，请回原群重新发送“社区签到”。')
        if not url:
            url=self.features.community_signs.verification(p['key'],auth,permission);guard()
            with self.lock:
                if self.pending.get(code) is not p or p['until']<time.monotonic():raise BotError('社区验证配对码已失效，请回原群重新发送“社区签到”。')
                p.update(delivery_url=url,delivery_binding=fingerprint)
        try:
            # The usable link must not depend on a private-media upload.
            self.reply(m,'请打开下面的 HTTPS 链接，亲自完成本次社区签到验证码。链接 5 分钟有效，请勿转发。\n'+url+'\n通过后回原群重新发送“社区签到”。')
        except Exception as exc:
            guard()
            with self.lock:
                if self.pending.get(code) is not p or p['until']<time.monotonic():raise
                p['stage']='code'
            raise VerificationDeliveryPending(private_error(exc)+'\n验证链接尚未确认送达。有效期内可在本私聊重新发送刚才的“社区验证”指令，无需立即回群领新码。') from None
        guard()
        with self.lock:
            if self.pending.get(code) is p:self.pending.pop(code,None)
    @staticmethod
    def _verification_qr(url):
        import qrcode
        buffer=io.BytesIO();qrcode.make(url).save(buffer,format='PNG');return buffer.getvalue()
    def poll_login(self):
        now=time.monotonic()
        with self.lock:
            eligible=[]
            for code,p in list(self.pending.items()):
                if p['until']<now or p['group'] not in self.config['groups']:
                    self.pending.pop(code,None)
                    if p.get('kind')=='panel-auth':self.features.member_panels.cancel_authorization(p['key'])
                    if p.get('kind')=='notes-verify':self.features.member_notes.cancel(p['key'])
                    continue
                if p['stage']=='scan' and p['next_poll']<=now and not p.get('polling'):
                    eligible.append((code,p))
            if not eligible:return
            code,p=min(eligible,key=lambda row:row[1]['next_poll']);p['next_poll']=now+3;p['polling']=True
        try:
            if p.get('kind')=='panel-auth':
                status=self.features.member_panels.auth_poll(p['key'],p['panel_auth'],p['nonce'],self._panel_permission(p['group'],p['app']))
                if status=='Confirmed':
                    with self.lock:
                        if self.pending.get(code) is not p:return
                        self.pending.pop(code,None)
                    self.reply(p['private'],'米游社完整角色查询授权已保存。请回原群发送“米游社角色”或“米游社面板 角色名”。需要验证码时，会引导你在此私聊获取 HTTPS 验证链接。',sequence=2)
                return
            status,auth=p['qr'].query()
            if status=='Confirmed':
                roles=MiyousheClient(auth).roles()
                if not roles:raise BotError('扫码账号没有绑定国服原神角色。')
                with self.lock:
                    if self.pending.get(code) is not p or p['group'] not in self.config['groups'] or self.stop_event.is_set():return
                    p.update(stage='confirm',auth=auth,roles=roles,until=time.monotonic()+300);p.pop('qr',None)
                self.reply(p['private'],'扫码完成。请回原来的群，用发起绑定的 QQ 发送“确认绑定 你的UID”。\n'+'\n'.join(r.nickname+' · '+r.uid for r in roles),sequence=2)
        except Exception as exc:
            with self.lock:
                current=self.pending.get(code) is p
                if current:self.pending.pop(code,None)
            if p.get('kind')=='panel-auth':self.features.member_panels.cancel_authorization(p['key'])
            self.log('成员扫码未完成。')
            if current:
                try:self.reply(p['private'],private_error(exc),sequence=2)
                except Exception:pass
        finally:
            with self.lock:p['polling']=False
