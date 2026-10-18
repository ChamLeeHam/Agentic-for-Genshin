"""Local stdin/stdout service shared by WinUI and macOS SwiftUI frontends.

A transient loopback listener serves human CAPTCHA pages without credentials.

Credentials stay in this process and in the platform-protected local store.
Only public account display fields are included in replies.
"""
from pathlib import Path
from dataclasses import asdict
from datetime import datetime
from PIL import Image,ImageOps,ImageDraw
import argparse,base64,contextlib,json,sys,uuid,hashlib,traceback,time
from genshin_assistant.features.cards.core import CARDS,WorkbookFile,Recognizer,combine,uid_display
from genshin_assistant.integrations.miyoushe import Authorization,QrLogin,MiyousheClient,SignError
from genshin_assistant.features.signin.verification import CommunityVerification,binding_key
from genshin_assistant.features.signin.history import CommunitySignHistory
from genshin_assistant.features.daily_note.service import DailyNotes,NoteError,NoteVerificationRequired
from genshin_assistant.common.captcha_browser import CaptchaBrowser
from genshin_assistant.integrations.tencent_docs import Credentials,TencentClient,OnlineWorkbook,VerificationPending,parse_link
from genshin_assistant.common.secure_store import protected_bytes
from genshin_assistant.presentation.avatars import AvatarCache,avatar_image
from genshin_assistant.integrations.launcher_theme import ThemeClient
from genshin_assistant.presentation.faq import QUESTIONS
from genshin_assistant.features.gacha import ArchiveStore,WishClient,GachaError,POOLS,statistics,cached_link,uid_value
from genshin_assistant.bot.qq_bot import QQBot,archive_lock
from genshin_assistant.features.battles.records import BattleService,BattleError
from genshin_assistant.features.battles.verification import RecordVerification,invalidate
from genshin_assistant.features.panels.showcase import PanelService,PanelError
from genshin_assistant.features.panels.owned import OwnedPanels,PanelVerificationRequired
from genshin_assistant.ai.client import LLMClient
from genshin_assistant.presentation.reply_layout import render_reply
from genshin_assistant.features.launcher.configuration import PluginLauncher

from genshin_assistant.common.paths import PROJECT_ROOT,ASSETS

BASE=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else PROJECT_ROOT

class AssistantService:
    def __init__(self,data,workbook=None,emit=None):
        self.data=Path(data).resolve();self.data.mkdir(parents=True,exist_ok=True)
        self.emit=emit or (lambda *_:None);self.recognizer=Recognizer()
        self.auth=None;self.roles=[];self.profile=None;self.avatar_cache=AvatarCache(self.data)
        self.book=None;self.sheet='';self.role='';self.valid_sheets=[];self.rows={};self.images=[]
        self.uids=set();self.result_roles=set();self.warnings=[];self.last_results=[];self.test_result=None
        self.qr=None;self.pending_auth=None;self.login_id=0;self.last_commit_id=None;self.previous_auth=None
        self.community_verifier=None;self.community_browser=None;self.community_needs_verification=False
        self.community_history=CommunitySignHistory(self.data)
        self.daily_notes=DailyNotes(diagnostic=self._daily_note_diagnostic)
        self.qq_values={};self.qq_client=None;self.qq_file=None;self.qq_entries=[];self.qq_link=''
        self.preview=None;self.revision=0;self.status='准备就绪';self.theme=ThemeClient(self.data/'启动器主题')
        self.gacha=ArchiveStore(self.data/'祈愿记录');self.gacha_uid=''
        self.llm=LLMClient(self.data)
        self._launcher=None
        self.bot=QQBot(self.data)
        self.bot.features.llm=self.llm
        self.battles=BattleService(self.data)
        self.panels=PanelService(self.data)
        self.owned_panels=OwnedPanels(self.data,self.panels)
        self.owned_panels.diagnostic=self._owned_panel_diagnostic
        self.battle_verifier=RecordVerification(diagnostic=self._battle_verification_diagnostic)
        self._restore()
        path=Path(workbook) if workbook else self.data.parent/'塔罗牌.xlsx'
        if not path.exists():
            import shutil
            path.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ASSETS/'塔罗牌.xlsx',path)
        try:self.open_book({'path':str(path)})
        except Exception:self.status='请选择包含圣牌和角色列的表格。'
        self.status='已恢复本机登录。' if self.auth else '准备就绪'
    def _restore(self):
        if not (self.data/'米游社退出标记.json').exists():
            try:self.auth=Authorization(**json.loads(protected_bytes((self.data/'米游社授权.bin').read_bytes(),True))).validate()
            except Exception:pass
        try:self.qq_values=json.loads(protected_bytes((self.data/'腾讯文档授权.bin').read_bytes(),True))
        except Exception:pass
        if self.auth:
            cached=self.avatar_cache.load(self.auth.account_id)
            if cached:self.profile=cached[0]
    def _persist_auth(self):
        if not self.auth:return
        target=self.data/'米游社授权.bin';temporary=target.with_suffix('.tmp')
        temporary.write_bytes(protected_bytes(json.dumps(asdict(self.auth),ensure_ascii=False).encode()))
        temporary.replace(target)
        marker=self.data/'米游社退出标记.json'
        if marker.exists():marker.unlink()
    def logout(self,p=None):
        self.daily_notes.clear()
        self.community_verify_cancel();self.community_verifier=None;self.community_needs_verification=False
        self.owned_panels.forget_authorization(self.auth)
        invalidate(self.auth);self.battle_verifier.cancel_all()
        self.auth=None;self.roles=[];self.profile=None;self.qr=None;self.pending_auth=None;self.login_id+=1
        (self.data/'米游社退出标记.json').write_text('{"logged_out":true}',encoding='utf-8')
        for name in ('米游社授权.bin','米游社授权.tmp','米游社二维码.png'):
            path=self.data/name
            if path.exists():
                try:path.unlink()
                except OSError:pass
        self.avatar_cache.clear();self.status='已退出登录。'
        return self.state()
    def state(self,p=None):
        account={'logged_in':bool(self.auth),'account_id':self.auth.account_id if self.auth else '', 'nickname':(self.profile or {}).get('nickname','米游社用户' if self.auth else '未登录'),
            'avatar':str(self.avatar_cache.image) if self.auth and self.avatar_cache.load(self.auth.account_id) else ''}
        return {'account':account,'roles':[{'uid':r.uid,'region':r.region,'nickname':r.nickname,'label':r.nickname+' · '+r.uid} for r in self.roles],
            'cards':CARDS,'book':str(self.book.path) if self.book else '', 'online':bool(self.book and getattr(self.book,'online',False)),
            'sheets':self.valid_sheets,'sheet':self.sheet,'headers':list(self.book.layout(self.sheet)['headers']) if self.book else [],
            'role':self.role,'rows':[{'name':name,**{k:v for k,v in row.items() if k!='evidence'}} for name,row in self.rows.items()],
            'images':self.images,'uid':uid_display(self.uids) if len(self.uids)==1 else '', 'uid_conflict':len(self.uids)>1,
            'image_roles':sorted(self.result_roles),'warnings':self.warnings,'status':self.status,'results':self.last_results,
            'qq':{'client_id':self.qq_values.get('client_id',''),'open_id':self.qq_values.get('open_id',''),
                'link':self.qq_values.get('link',''),'saved':bool(self.qq_values.get('access_token')),'sheets':[e['title'] for e in self.qq_entries]},
            'revision':self.revision}
    def _community_diagnostic(self,value):
        # Only a fixed stage and numeric status/code are recorded by the verifier.
        (self.data/'社区签到验证诊断.json').write_text(json.dumps({'time':datetime.now().astimezone().isoformat(),**value},ensure_ascii=False),encoding='utf-8')
    def community_verify_start(self,p=None):
        if not self.auth:raise SignError('请先登录自己的米游社账号。','登录过期')
        if not self.community_needs_verification:raise SignError('请先点击社区签到，收到验证码提示后再验证。','需验证')
        self.community_verify_cancel();auth=self.auth;captured=binding_key(auth)
        def guard():
            if not self.auth or binding_key(self.auth)!=captured:raise SignError('登录账号已变更，本次社区验证已取消。','需验证')
        self.community_verifier=CommunityVerification(MiyousheClient(auth),guard,self._community_diagnostic)
        self.community_browser=CaptchaBrowser(self.community_verifier,auth.account_id,guard,purpose='community')
        return {'nonce':self.community_browser.nonce,'url':self.community_browser.url}
    def community_verify_status(self,p):
        browser=self.community_browser
        if not browser or p.get('nonce')!=browser.nonce:raise SignError('本次社区验证码页面已关闭，请重新打开。','需验证')
        return browser.view()
    def community_verify_cancel(self,p=None):
        p=p or {};browser=self.community_browser
        if browser and p.get('nonce') and p['nonce']!=browser.nonce:raise SignError('社区验证码会话不匹配。','需验证')
        keep=bool(browser and p.get('keep_accepted') is True and browser.view()['status']=='accepted')
        if browser:browser.close();self.community_browser=None
        if self.community_verifier and not keep:self.community_verifier.cancel()
        if keep:self.status='社区验证码已通过，请点击“一键社区签到”。'
        return self.state()
    def profile_refresh(self,p=None):
        if not self.auth:return self.state()
        auth=self.auth
        try:
            record=MiyousheClient(auth).profile();self.profile=record
            try:self.avatar_cache.save(record,avatar_image(record['avatar_url']))
            except Exception:pass
        except Exception:pass
        return self.state()
    def _renew(self):
        if not self.auth:raise SignError('请先扫码登录。','登录过期')
        auth=self.auth
        renewed=QrLogin(device_id=auth.device_id).exchange(auth.account_id,auth.stoken,auth.mid)
        if renewed.account_id!=auth.account_id:raise SignError('续用登录账号无法确认。')
        self.auth=renewed;self._persist_auth();return MiyousheClient(renewed)
    def roles_refresh(self,p=None):
        if not self.auth:return self.state()
        try:
            try:self.roles=MiyousheClient(self.auth).roles()
            except SignError as exc:
                if exc.status!='登录过期':raise
                self.roles=self._renew().roles()
            self.status=f'已读取 {len(self.roles)} 个国服原神角色。'
        except SignError as exc:
            if exc.status=='登录过期':self.logout()
            raise
        return self.state()
    def _daily_note_diagnostic(self,value):
        # Fixed fields only: no UID, cookies, device IDs, nonce or CAPTCHA proof.
        target=self.data/'便笺查询诊断.json';temporary=target.with_suffix('.tmp')
        safe={key:value[key] for key in ('endpoint','method','code','server_hint','credential_kind','device_registered') if key in value}
        safe['time']=datetime.now().isoformat(timespec='seconds')
        try:
            previous=json.loads(target.read_text(encoding='utf-8')) if target.exists() and target.stat().st_size<16000 else []
            if not isinstance(previous,list):previous=[]
            temporary.write_text(json.dumps([*previous[-11:],safe],ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(target)
        except (OSError,ValueError):pass
        finally:
            try:temporary.unlink(missing_ok=True)
            except OSError:pass
    def daily_note(self,p=None):
        p=p or {}
        if not self.auth:return {'available':False,'message':'请先点击右上角头像登录米游社。'}
        uid=str(p.get('uid',''));region=p.get('region','')
        selected=next((r for r in self.roles if r.uid==uid and (not region or r.region==region)),None)
        if selected is None:raise NoteError('请选择当前登录账号已读取的原神角色。')
        auth=self.auth;deadline=time.monotonic()+45
        def guard():
            if self.auth is not auth or selected not in self.roles:raise NoteError('登录或角色已改变，请重新读取便笺。')
            if time.monotonic()>=deadline:raise NoteError('便笺读取超时，请稍后刷新。')
        try:
            try:return self.daily_notes.fetch(auth,selected,force=p.get('force')is True,guard=guard)
            except SignError as exc:
                if exc.status!='登录过期':raise
                self._renew();auth=self.auth
                return self.daily_notes.fetch(auth,selected,force=True,guard=guard)
        except (NoteError,SignError)as exc:return {'available':False,'uid':uid,'message':str(exc),'verification_required':isinstance(exc,NoteVerificationRequired)}
    def daily_note_verify_start(self,p):
        if not self.auth:raise NoteError('请先登录米游社。')
        role=next((r for r in self.roles if r.uid==str(p.get('uid',''))),None)
        if role is None:raise NoteError('请选择本人绑定的角色。')
        auth=self.auth
        def guard():
            if self.auth is not auth or role not in self.roles:raise NoteError('账号或角色已切换，本次便笺验证取消。')
        return self.daily_notes.verify_start(auth,role,guard)
    def daily_note_verify_status(self,p):return self.daily_notes.verify_status(str(p.get('uid','')),p.get('nonce'))
    def daily_note_verify_cancel(self,p=None):
        p=p or {}
        if self.daily_notes.browser and p.get('nonce')!=self.daily_notes.browser.nonce:raise NoteError('便笺验证码不匹配。')
        self.daily_notes.close_browser(p.get('keep_accepted')is True);return {'canceled':True}
    def qr_start(self,p=None):
        path=self.data/'米游社设备.json'
        if path.exists():device=str(uuid.UUID(json.loads(path.read_text(encoding='utf-8'))['device_id']))
        else:
            device=str(uuid.uuid4());path.write_text(json.dumps({'device_id':device}),encoding='utf-8')
        self.login_id+=1;self.pending_auth=None;self.previous_auth=self.auth;self.last_commit_id=None
        self.qr=QrLogin(device_id=device);url=self.qr.fetch()
        import qrcode
        from qrcode.image.pil import PilImage
        image=qrcode.make(url,image_factory=PilImage).get_image().convert('RGB')
        destination=self.data/'米游社二维码.png';image.save(destination)
        return {'login_id':self.login_id,'image':str(destination),'status':'请使用米游社 App 扫码确认。'}
    def qr_query(self,p):
        if p.get('login_id')!=self.login_id or not self.qr:return {'status':'Canceled'}
        status,auth=self.qr.query()
        if status=='Confirmed':self.pending_auth=auth
        return {'status':status}
    def qr_commit(self,p):
        self.daily_notes.clear()
        if p.get('login_id')!=self.login_id or not self.pending_auth:raise ValueError('扫码已取消或失效。')
        self.owned_panels.forget_authorization(self.auth)
        invalidate(self.auth);self.battle_verifier.cancel_all()
        self.auth=self.pending_auth;self.pending_auth=None;self.qr=None;self.roles=[];self.profile=None
        self.last_commit_id=self.login_id;self._persist_auth();self.status='登录成功。'
        return self.state()
    def qr_cancel(self,p):
        if p.get('login_id')==self.login_id:
            self.qr=None;self.pending_auth=None
            if p.get('rollback') and self.last_commit_id==self.login_id:
                self.auth=self.previous_auth;self.roles=[];self.profile=None
                if self.auth:self._persist_auth()
                else:self.logout()
            path=self.data/'米游社二维码.png'
            if path.exists():
                try:path.unlink()
                except OSError:pass
        return self.state()
    def sign(self,p):
        if not self.auth:raise ValueError('请点击右上角头像扫码登录。')
        client=MiyousheClient(self.auth)
        if p.get('kind')=='game':
            index=int(p.get('role_index',-1));roles=self.roles if index<0 else [self.roles[index]]
            if not roles:raise ValueError('请先读取绑定角色。')
            try:results=client.game_sign(roles,self.emit)
            except SignError as exc:
                if exc.status!='登录过期':raise
                refreshed=self._renew();refreshed.roles();results=refreshed.game_sign(roles,self.emit)
        elif p.get('kind')=='community':
            try:
                day=self.community_history.clock()
                if self.community_history.confirmed(self.auth.account_id,day):
                    results=[{'kind':'原神社区','target':'米游社账号 '+self.auth.account_id,'status':'今日已签到','detail':'今日签到已确认，未重复提交。'}]
                else:
                    headers=self.community_verifier.take_headers(self.auth) if self.community_verifier else {}
                    results=[client.community_sign(headers) if headers else client.community_sign()]
                    if results[0]['status'] in ('签到成功','今日已签到'):self.community_history.remember(self.auth.account_id,day)
                self.community_needs_verification=False
            except SignError as exc:
                self.community_needs_verification=exc.code==1034 and exc.verification_reason=='api_code'
                code=exc.code if type(exc.code) is int else None
                detail=str(exc)
                if code is not None:
                    label='HTTP' if exc.verification_reason=='http_auth' else '接口返回码'
                    detail+=f'（{label} {code}）'
                # Keep only classification metadata, never response bodies,
                # cookies, CAPTCHA challenges or submitted proofs.
                results=[{'kind':'原神社区','target':'米游社账号','status':exc.status,'detail':detail,
                    'code':code,'stage':'原神社区签到','verification_reason':exc.verification_reason}]
        else:raise ValueError('签到类型无效。')
        self.last_results.extend(results)
        (self.data/'米游社签到结果.json').write_text(json.dumps({'time':datetime.now().astimezone().isoformat(),'results':results},ensure_ascii=False,indent=2),encoding='utf-8')
        if any(r['status']=='登录过期' for r in results):self.logout()
        self.status='社区签到未完成，请查看记录中的原因和错误码。' if p.get('kind')=='community' and any(r['status'] not in ('签到成功','今日已签到') for r in results) else '操作完成，请查看签到结果。'
        return self.state()
    def theme_refresh(self,p=None):
        try:theme=self.theme.refresh() if (p or {}).get('allow_network',True) else self.theme.cached()
        except Exception:theme=self.theme.cached()
        if theme:
            path=self.data/'启动器主题'/'native-background.png'
            # Keep the full official image. Decode only when its version changes.
            key=hashlib.sha256(('full-background-v1:'+theme.url).encode()).hexdigest();stamp=path.with_suffix('.key')
            if not path.exists() or not stamp.exists() or stamp.read_text()!=key:
                temporary=path.with_suffix('.tmp')
                theme.image.save(temporary,format='PNG');temporary.replace(path);stamp.write_text(key)
            return {'image':str(path),'available':True,'version':key}
        return {'image':str(ASSETS/'glass-background.jpg'),'available':False}
    def _changed(self):self.revision+=1;self.preview=None
    def _reset_results(self):
        self.uids=set();self.result_roles=set();self.warnings=[]
        self._rows({});self._changed()
    def _rows(self,merged):
        inventory=self.book.inventory(self.sheet,self.role) if self.book and self.role in self.book.layout(self.sheet)['headers'] else {}
        self.rows={}
        for name in CARDS:
            value,note,evidence=merged.get(name,(None,'图片未展示，保留原值',[]))
            self.rows[name]={'old':inventory.get(name),'new':value,'apply':value is not None,'note':note,'evidence':evidence}
    def open_book(self,p):
        book=WorkbookFile(p['path']);valid=[]
        for name in book.sheets:
            try:book.layout(name);valid.append(name)
            except ValueError:pass
        if not valid:raise ValueError('表格中未找到完整的22种圣牌、角色列和种类行。')
        self.book=book;self.valid_sheets=valid;self.sheet=valid[0];self.role=next(iter(book.layout(self.sheet)['headers']))
        self._reset_results();self.status='表格已读取。';return self.state()
    def context(self,p):
        sheet=p.get('sheet',self.sheet);role=p.get('role',self.role).strip()
        if not self.book or sheet not in self.valid_sheets:raise ValueError('请先选择表格。')
        headers=self.book.layout(sheet)['headers']
        if role not in headers:raise ValueError('列名与表格不一致。')
        if (sheet,role)!=(self.sheet,self.role):self.sheet,self.role=sheet,role;self._reset_results()
        return self.state()
    def image_add(self,p):
        added=[];seen={str(Path(i['path']).resolve()).casefold() for i in self.images}
        for value in p.get('paths',[]):
            path=Path(value).resolve()
            if path.suffix.lower() not in ('.jpg','.jpeg','.png','.bmp','.webp') or not path.is_file():continue
            with Image.open(path) as image:
                if image.width*image.height>50_000_000:raise ValueError('图片过大，请裁剪后导入。')
            if str(path).casefold() not in seen:
                self.images.append({'path':str(path),'start':CARDS[0]});seen.add(str(path).casefold());added.append(str(path))
        self._reset_results();self.status=f'已添加 {len(added)} 张图片。';return self.state()
    def image_remove(self,p):
        index=int(p['index'])
        if 0<=index<len(self.images):self.images.pop(index)
        self._reset_results();return self.state()
    def image_start(self,p):
        name=p['start'];index=int(p['index'])
        if name not in CARDS or not 0<=index<len(self.images):raise ValueError('图片起始位置无效。')
        self.images[index]['start']=name;self._reset_results();return self.state()
    def recognize(self,p=None):
        if not self.images:raise ValueError('请先添加或拖入图片。')
        headers=list(self.book.layout(self.sheet)['headers']) if self.book else []
        results=[]
        for index,image in enumerate(self.images):
            self.emit(f'正在识别 {index+1}/{len(self.images)} 张图片……')
            results.append(self.recognizer.recognize(image['path'],image['start'],headers))
        self._rows(combine(results));self.uids=set().union(*(r.uids for r in results));self.result_roles=set().union(*(r.roles for r in results))
        self.warnings=list(dict.fromkeys(w for r in results for w in r.warnings));self._changed()
        self.status='识别完成，请核对角色与数量。';return self.state()
    def row_edit(self,p):
        name=p['name']
        if name not in self.rows:raise ValueError('圣牌名称无效。')
        text=str(p.get('quantity','')).strip();qty=0 if text=='' else int(text)
        if not 0<=qty<=9999:raise ValueError('数量应为1至9999，留空表示未拥有。')
        self.rows[name].update(new=qty,apply=True,note='人工核对数量');self._changed();return self.state()
    def row_toggle(self,p):
        row=self.rows[p['name']]
        if row['new'] is not None:row['apply']=bool(p.get('apply'))
        self._changed();return self.state()
    def _save_values(self,p):
        if not self.book:raise ValueError('请先打开表格。')
        if not p.get('verified'):raise ValueError('请先勾选已核对角色、顺序和数量。')
        if len(self.uids)>1:raise ValueError('多张图片的UID不一致，已阻止保存。')
        if self.result_roles and self.result_roles!={self.role}:raise ValueError('图片角色与当前列名不一致，请核对。')
        if p.get('full') and not all(r['apply'] and r['new'] is not None for r in self.rows.values()):raise ValueError('完整库存需要22种圣牌全部核对。')
        updates={n:r['new'] for n,r in self.rows.items() if r['apply'] and r['new'] is not None}
        uid=''
        if p.get('write_uid'):
            if len(self.uids)!=1:raise ValueError('请先识别唯一UID。')
            if not self.book.layout(self.sheet).get('uid_row'):raise ValueError('表格A列没有UID行。')
            uid=next(iter(self.uids))
        if not updates and not uid:raise ValueError('没有需要保存的数量或UID。')
        return updates,uid
    def save_local(self,p):
        if getattr(self.book,'online',False):raise ValueError('在线表格请先预览覆盖结果。')
        updates,uid=self._save_values(p);destination=p.get('destination') or str(self.book.path)
        outcome=self.book.replace(self.sheet,self.role,updates,destination,self.data/'备份',uid)
        self.book=WorkbookFile(outcome['path']);self._rows({});self._changed();self.status='保存完成，数量已覆盖，未累加。'
        return {'state':self.state(),'outcome':outcome}
    def header_targets(self,p=None):
        if not self.book:raise ValueError('请先读取表格。')
        return self.book.header_targets(self.sheet)
    def header_add(self,p):
        if not self.book:raise ValueError('请先读取表格。')
        name=p['name'];column=p['column']
        if getattr(self.book,'online',False):outcome=self.book.add_header_online(self.sheet,name,column,self.data/'腾讯文档备份')
        else:
            destination=p.get('destination') or str(self.book.path)
            outcome=self.book.add_header(self.sheet,name,column,destination,self.data/'备份')
            self.book=WorkbookFile(outcome['path'])
        self.role=name;self._reset_results();self.status='列名已添加，种类公式保留。';return self.state()
    def test_recognize(self,p):
        path=p['path'];start=p.get('start',CARDS[0]);role=p.get('role','').strip()
        if start not in CARDS:raise ValueError('起始圣牌无效。')
        headers=list(self.book.layout(self.sheet)['headers']) if self.book else ([role] if role else [])
        result=self.recognizer.recognize(path,start,headers);self.test_result=(result,path)
        by_name={e.name:e for e in result.evidence};rows=[]
        for name in CARDS:
            e=by_name.get(name)
            status='未展示' if e is None else '待核对' if e.quantity is None else '未拥有' if e.quantity==0 else '已拥有'
            rows.append({'name':name,'status':status,'quantity':'' if not e or e.quantity in (None,0) else str(e.quantity),'note':e.note if e else '图片未展示','rect':list(e.rect) if e else []})
        matched='角色与输入一致' if role and result.roles=={role} else '角色不一致' if role and result.roles and result.roles!={role} else '图片角色尚未能确认'
        return {'rows':rows,'uid':uid_display(result.uids),'role_check':matched,'warnings':result.warnings,'image':path}
    def highlight(self,p):
        source=p.get('path');rect=None
        if p.get('test') and self.test_result:
            result,source=self.test_result;rect=next((e.rect for e in result.evidence if e.name==p['name']),None)
        elif p['name'] in self.rows:
            evidence=self.rows[p['name']]['evidence']
            if evidence:source=evidence[0].image;rect=evidence[0].rect
        if not source:return {'image':''}
        if not rect:return {'image':source}
        with Image.open(source) as original:image=ImageOps.exif_transpose(original).convert('RGB')
        x,y,w,h=rect;ImageDraw.Draw(image).rectangle((x,y,x+w,y+h),outline='#F4BD42',width=max(2,image.width//120))
        destination=self.data/('test-highlight.png' if p.get('test') else 'card-highlight.png');image.save(destination)
        return {'image':str(destination),'scroll':max(0,y/image.height)}
    def qq_connect(self,p):
        values={**self.qq_values,**{k:v for k,v in p.items() if k in ('client_id','open_id','link') and isinstance(v,str)}}
        if p.get('access_token'):values['access_token']=p['access_token']
        client=TencentClient(Credentials(values.get('client_id',''),values.get('open_id',''),values.get('access_token','')))
        file_id,tab=client.resolve(values.get('link',''));entries=[e for e in client.sheets(file_id) if e.get('isVisible',True)]
        if not entries or len({e['title'] for e in entries})!=len(entries):raise ValueError('工作表列表为空或名称重复。')
        if p.get('remember',True):
            target=self.data/'腾讯文档授权.bin';tmp=target.with_suffix('.tmp')
            try:tmp.write_bytes(protected_bytes(json.dumps(values,ensure_ascii=False).encode()));tmp.replace(target)
            finally:tmp.unlink(missing_ok=True)
        else:
            target=self.data/'腾讯文档授权.bin'
            if target.exists():target.unlink()
        # Publish only a fully validated/persisted connection. A new client must
        # never leave an old online workbook or preview available for writes,
        # even when reconnecting to the same document with the same credentials.
        if self.book and getattr(self.book,'online',False):
            self.book.revoked=True;self.book.client.headers.clear()
            self.book=None;self.valid_sheets=[];self.sheet='';self.role=''
            self._reset_results()
        else:self._changed()
        self.qq_client=client;self.qq_file=file_id;self.qq_entries=entries;self.qq_link=values['link'];self.qq_values=values
        self.status='已连接腾讯文档，请读取工作表。';return self.state()
    def qq_load(self,p):
        entry=next((e for e in self.qq_entries if e['title']==p['sheet']),None)
        if not entry or not self.qq_client:raise ValueError('请先连接并选择工作表。')
        snapshot=self.qq_client.read(self.qq_file,entry['sheetID'])
        self.book=OnlineWorkbook(self.qq_client,self.qq_file,self.qq_link,{entry['title']:snapshot})
        self.valid_sheets=[entry['title']];self.sheet=entry['title'];self.role=next(iter(snapshot.layout['headers']))
        self._reset_results();self.status='在线表格已读取，可回到圣牌管理识图。';return self.state()
    def qq_forget(self,p=None):
        if self.book and getattr(self.book,'online',False):self.book.revoked=True;self.book.client.headers.clear()
        self.qq_client=None;self.qq_entries=[];self.qq_values={};self.preview=None
        file=self.data/'腾讯文档授权.bin'
        if file.exists():file.unlink()
        return self.state()
    def online_preview(self,p):
        if not self.book or not getattr(self.book,'online',False):raise ValueError('请先读取腾讯在线表格。')
        updates,uid=self._save_values(p);plan=self.book.plan(self.sheet,self.role,updates,uid)
        token=uuid.uuid4().hex;self.preview=(token,self.revision,self.book,self.sheet,self.role,updates,uid,plan)
        return {'token':token,'plan':plan,'sheet':self.sheet,'role':self.role}
    def online_save(self,p):
        if not self.preview or p.get('token')!=self.preview[0] or self.revision!=self.preview[1]:raise ValueError('结果已变化，请重新预览。')
        _,_,book,sheet,role,updates,uid,plan=self.preview;self.preview=None
        if book is not self.book or (sheet,role)!=(self.sheet,self.role) or book.plan(sheet,role,updates,uid)!=plan:raise ValueError('目标已变化，请重新预览。')
        try:
            outcome=book.replace_online(sheet,role,updates,self.data/'腾讯文档备份',uid,progress=self.emit)
            self._rows({});self._changed();self.status='数量与UID已写入并读回核对，种类公式保留。'
            return {'state':self.state(),'pending':False,'outcome':outcome}
        except VerificationPending as exc:
            self.status='已提交，读回暂未确认，请核对上次保存。'
            return {'state':self.state(),'pending':True,'message':str(exc),'record':exc.backup}
    def recheck(self,p=None):
        if not self.book or not getattr(self.book,'online',False):raise ValueError('请先读取对应在线表格。')
        document=parse_link(self.book.link)[0]
        files=sorted((self.data/'腾讯文档备份').glob('腾讯文档_*.json'),key=lambda f:f.stat().st_mtime,reverse=True)
        for path in files:
            try:
                record=json.loads(path.read_text(encoding='utf-8'))
                if not isinstance(record,dict) or not isinstance(record.get('url'),str):continue
                if (parse_link(record['url'])[0],record.get('sheet'),record.get('role'))!=(document,self.sheet,self.role) or not isinstance(record.get('plan'),list):continue
            except (OSError,ValueError):continue
            # A mismatch/read failure in the latest matching record must surface;
            # falling back to an older successful save would hide the problem.
            outcome=self.book.recheck_record(path);self._rows({});self.status='上次保存已完成只读复核。';return {'state':self.state(),'outcome':outcome}
        raise ValueError('没有找到当前表格的保存记录。')
    def total_formula(self,p=None):
        if not self.book or not getattr(self.book,'online',False):raise ValueError('请先读取在线表格。')
        return {'formula':self.book.total_formula(self.sheet,self.role)}
    def gacha_view(self,p=None):
        p=p or {};accounts={row['uid']:row for row in self.gacha.accounts()}
        for role in self.roles:
            previous=accounts.get(role.uid,{})
            accounts[role.uid]={**previous,'uid':role.uid,'region':role.region,'label':role.nickname+' · '+role.uid,'can_fetch':bool(self.auth)}
        accounts=list(accounts.values())
        chosen=p.get('uid') or self.gacha_uid
        if not chosen and accounts:chosen=accounts[0]['uid']
        if chosen:
            chosen=uid_value(chosen);archive=self.gacha.load(chosen);self.gacha_uid=chosen
        else:archive={'list':[],'updated_at':''}
        summaries,five=statistics(archive['list']);pool=p.get('pool','all');star=p.get('star','all');text=p.get('search','').strip()[:160]
        intervals={row['id']:row['interval'] for row in five}
        rows=[r for r in reversed(archive['list']) if (pool=='all' or r['uigf_gacha_type']==pool) and (star=='all' or r['rank_type']==star) and (not text or text.casefold() in r['name'].casefold())]
        page=max(1,int(p.get('page',1)));pages=max(1,(len(rows)+199)//200);page=min(page,pages)
        return {'accounts':accounts,'uid':chosen or '', 'summary':summaries,'five':five[:1000],
            'rows':[{**r,'pool_name':POOLS[r['uigf_gacha_type']],'display_name':r['name'] or '物品 '+r['item_id'],'star_label':r['rank_type']+'星' if r['rank_type'] else '未知','interval':intervals.get(r['id'],'')} for r in rows[(page-1)*200:page*200]],
            'total':len(archive['list']),'filtered_total':len(rows),'five_total':len(five),'page':page,'pages':pages,'updated_at':archive.get('updated_at','')}
    def gacha_fetch(self,p):
        source=p.get('source','account');chosen=p.get('uid','')
        if source=='account':
            if not self.auth:raise GachaError('请先通过右上角头像扫码登录。')
            if not self.roles:self.roles_refresh()
            role=next((r for r in self.roles if r.uid==chosen),None)
            if role is None:raise GachaError('请选择当前登录绑定的原神角色，或先读取角色。')
            try:parameters=WishClient.from_authorization(self.auth,role)
            except SignError as exc:
                raise GachaError(str(exc)+' 可使用游戏缓存或祈愿历史链接读取。') from None
        elif source in ('link','cache'):
            link=cached_link(p.get('game_path','')) if source=='cache' else p.get('link','')
            parameters=WishClient.link_parameters(link)
        else:raise GachaError('不支持的祈愿获取方式。')
        outcome=WishClient().fetch(parameters,self.gacha,chosen,self.emit,bool(p.get('full')))
        self.gacha_uid=outcome['uid'];self.status=f'祈愿获取完成，新增 {outcome["added"]} 抽，保存 {outcome["total"]} 抽。'
        return {'view':self.gacha_view({'uid':outcome['uid']}),'outcome':outcome}
    def gacha_import(self,p):
        result=self.gacha.import_file(p['path']);self.gacha_uid=result[0]['uid']
        self.status='祈愿记录已导入，重复记录未增加次数。'
        return {'view':self.gacha_view(),'outcome':result}
    def gacha_export(self,p):return self.gacha.export(uid_value(p.get('uid')),p['path'])
    def faq(self,p=None):return [{'section':title,'items':[{'question':q,'answer':a} for q,a in items]} for title,items in QUESTIONS]
    def bot_status(self,p=None):return self.bot.snapshot()
    def bot_configure(self,p):return self.bot.configure(p)
    def bot_panel_configure(self,p):return self.bot.panel_configure(p)
    def bot_start(self,p=None):return self.bot.start()
    def bot_stop(self,p=None):return self.bot.stop()
    def bot_group(self,p):return self.bot.allow_group(p)
    def bot_forget(self,p=None):return self.bot.forget()
    def _battle_role(self,p):
        if not self.auth:raise BattleError('请先通过右上角头像扫码登录。')
        if not self.roles:self.roles_refresh()
        uid=str(p.get('uid',''))
        role=next((r for r in self.roles if r.uid==uid),None)
        if not role:raise BattleError('请选择当前登录账号绑定的原神角色。')
        return role
    def battle_view(self,p):
        if not self.auth or not self.roles:return {'image':'','report':{},'cached':False}
        role=self._battle_role(p)
        return self.battles.cached(self.auth,role,p.get('kind','abyss'),p.get('phase','current'),p.get('mode','single'))
    def battle_fetch(self,p):
        if p.get("kind","abyss")=="abyss":raise BattleError("深境螺旋暂不可用，请选择幽境危战或幻想真境剧诗。")
        role=self._battle_role(p)
        try:return self.battles.fetch(self.auth,role,p.get('kind','abyss'),p.get('phase','current'),p.get('mode','single'))
        except SignError as exc:
            if exc.status!='登录过期':raise
            self._renew()
            return self.battles.fetch(self.auth,role,p.get('kind','abyss'),p.get('phase','current'),p.get('mode','single'))
    def battle_export(self,p):
        role=self._battle_role(p);view=self.battle_view(p)
        if not view['image']:raise BattleError('请先获取这项战绩。')
        target=Path(p.get('path','')).resolve()
        if target.suffix.lower() not in ('.png','.jpg','.jpeg'):raise BattleError('请选择 PNG 或 JPG 图片文件。')
        protected=self.data.resolve()
        if target.is_relative_to(protected) or isinstance(self.book,WorkbookFile) and target==self.book.path.resolve():raise BattleError('请另选导出位置，不能覆盖内部数据。')
        if not target.parent.is_dir():raise BattleError('导出目录不存在。')
        temp=target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            with Image.open(view['image']) as image:image.convert('RGB').save(temp,format='PNG' if target.suffix.lower()=='.png' else 'JPEG',quality=92)
            temp.replace(target)
        finally:temp.unlink(missing_ok=True)
        return {'path':str(target)}
    def _battle_verification_diagnostic(self,value):
        # Diagnostic schema is fixed in the verifier; never include cookies, proof or raw data.
        value={**value,'time':datetime.now().isoformat(timespec='seconds')}
        target=self.data/'战绩验证诊断.json';temporary=target.with_suffix('.tmp')
        try:
            temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(target)
        finally:temporary.unlink(missing_ok=True)
    def battle_verify_start(self,p):
        if p.get("kind","abyss")=="abyss":raise BattleError("深境螺旋暂不可用，无需进行验证码验证。")
        role=self._battle_role(p)
        from genshin_assistant.features.battles.records import selection
        kind,phase,mode=selection(p.get('kind','abyss'),p.get('phase','current'),p.get('mode','single'))
        return self.battle_verifier.start(self.auth,role.uid,kind,phase,mode)
    def battle_verify_finish(self,p):
        if not self.auth:raise BattleError('请先登录当前账号。')
        return self.battle_verifier.finish(self.auth,p)
    def battle_verify_cancel(self,p=None):self.battle_verifier.cancel_all();invalidate(self.auth);return {'canceled':True}
    def _panel_source(self,p):
        source=p.get('source','enka')
        if source not in ('enka','miyoushe'):raise PanelError('请选择有效的角色面板来源。')
        return source
    def _owned_panel_role(self,p):
        if not self.auth:raise SignError('请先通过右上角头像扫码登录米游社。','登录过期')
        if not self.roles:self.roles_refresh()
        role=next((r for r in self.roles if r.uid==str(p.get('uid',''))),None)
        if not role:raise PanelError('请选择当前登录账号绑定的 UID，不能读取其他账号的全部角色。')
        return role
    def panel_view(self,p):
        if self._panel_source(p)=='miyoushe':
            role=self._owned_panel_role(p);return self.owned_panels.view(self.auth,role)
        return self.panels.view(str(p.get('uid','')))
    def panel_fetch(self,p):return self.panels.fetch(str(p.get('uid','')))
    def panel_owned_fetch(self,p):
        role=self._owned_panel_role(p);auth=self.auth;deadline=time.monotonic()+180
        def guard():
            if self.auth is not auth:raise PanelError('登录账号已切换，本次角色获取已停止。')
            if time.monotonic()>deadline:raise PanelError('本次米游社角色获取已超时，未覆盖已有缓存。')
        return self.owned_panels.fetch(auth,role,guard,self.emit)
    def _owned_panel_diagnostic(self,value):
        from genshin_assistant.features.panels.metadata import atomic_json
        atomic_json(self.data/'米游社面板诊断.json',{**value,'time':datetime.now().isoformat(timespec='seconds')})
    def panel_owned_login_start(self,p):
        role=self._owned_panel_role(p);client=self.owned_panels.client(self.auth)
        url,nonce=client.web_login_start()
        import qrcode
        image=self.owned_panels.folder/self.auth.account_id/'面板登录二维码.png';image.parent.mkdir(parents=True,exist_ok=True)
        qrcode.make(url).save(image)
        return {'nonce':nonce,'image':str(image),'uid':role.uid}
    def panel_owned_login_query(self,p):
        self._owned_panel_role(p);client=self.owned_panels.client(self.auth);result=client.web_login_query(p.get('nonce'))
        if result['status']=='Confirmed':self.owned_panels.persist_authorization(self.auth,client)
        return result
    def panel_owned_login_cancel(self,p=None):
        if self.auth:
            client=self.owned_panels.client(self.auth);client.web_ticket=None;client.web_nonce=''
            (self.owned_panels.folder/self.auth.account_id/'面板登录二维码.png').unlink(missing_ok=True)
            client.session.cookies.clear()
        return {'canceled':True}
    def panel_owned_verify_start(self,p):
        role=self._owned_panel_role(p)
        auth=self.auth
        def guard():
            if self.auth is not auth:raise PanelError('登录账号已切换，本次验证已停止。')
        return self.owned_panels.start_browser(auth,role,guard)
    def panel_owned_verify_status(self,p):
        role=self._owned_panel_role(p)
        return self.owned_panels.browser_view(role.uid,p.get('nonce'))
    def panel_owned_verify_finish(self,p):
        self._owned_panel_role(p)
        return self.owned_panels.client(self.auth).verification_finish(p)
    def panel_owned_verify_cancel(self,p=None):
        self.owned_panels.close_browser()
        if self.auth:
            client=self.owned_panels.client(self.auth);client.pending=None
        return {'canceled':True}
    def panel_render(self,p):
        if self._panel_source(p)=='miyoushe':
            role=self._owned_panel_role(p);return self.owned_panels.report(self.auth,role,str(p.get('character','')),str(p.get('strategy','自动')),network=p.get('network') is True)
        return self.panels.report(str(p.get('uid','')),str(p.get('character','')),str(p.get('strategy','自动')),network=p.get('network') is True)
    def panel_metadata_refresh(self,p=None):return self.panels.refresh_metadata()
    def panel_weights_view(self,p):
        if self._panel_source(p)=='miyoushe':
            role=self._owned_panel_role(p);return self.owned_panels.weight_view(self.auth,role,str(p.get('character','')))
        return self.panels.weight_view(str(p.get('uid','')),str(p.get('character','')))
    def panel_weights_save(self,p):
        if self._panel_source({'source':p.get('panel_source','enka')})=='miyoushe':
            role=self._owned_panel_role(p);return self.owned_panels.configure_weights(self.auth,role,str(p.get('character','')),p.get('weights'),str(p.get('source','自定义')),reset=p.get('reset') is True)
        return self.panels.configure_weights(str(p.get('uid','')),str(p.get('character','')),p.get('weights'),str(p.get('source','自定义')),reset=p.get('reset') is True)
    def panel_export(self,p):
        target=Path(p.get('path','')).resolve()
        if target.suffix.lower() not in ('.png','.jpg','.jpeg'):raise PanelError('请选择 PNG 或 JPG 图片文件。')
        if target.is_relative_to(self.data) or isinstance(self.book,WorkbookFile) and target==self.book.path.resolve():raise PanelError('请另选导出位置，不能覆盖内部数据。')
        if not target.parent.is_dir():raise PanelError('导出目录不存在。')
        view=self.panel_render({**p,'network':False})
        temp=target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            with Image.open(view['image']) as image:image.convert('RGB').save(temp,format='PNG' if target.suffix.lower()=='.png' else 'JPEG',quality=92)
            temp.replace(target)
        finally:temp.unlink(missing_ok=True)
        return {'path':str(target)}
    def ai_config(self,p=None):return self.llm.snapshot()
    @property
    def launcher(self):
        if self._launcher is None:self._launcher=PluginLauncher(self.data)
        return self._launcher
    def launcher_view(self,p=None):return self.launcher.view(p)
    def launcher_save(self,p):return self.launcher.save(p)
    def launcher_delete(self,p):return self.launcher.delete(p)
    def launcher_apply(self,p):return self.launcher.apply(p)
    def launcher_plan(self,p):return self.launcher.plan(p)
    def ai_configure(self,p):return self.llm.configure(p)
    def ai_models(self,p=None):return self.llm.models(p)
    def ai_capabilities(self,p=None):return self.llm.capabilities(p)
    def ai_capabilities_configure(self,p):return self.llm.capabilities_configure(p)
    def ai_forget(self,p=None):return self.llm.forget()
    def ai_test(self,p=None):return self.llm.test()
    def ai_search_test(self,p=None):return self.llm.search_test(p)
    def ai_chat(self,p):return self.llm.chat(p.get('messages'),session_id=p.get('session_id'),emit=self.emit,web=False if p.get('offline') is True else None)
    def ai_rag_install(self,p=None):return self.llm.rag_install(self.emit)
    def ai_rag_status(self,p=None):return self.llm.rag_status()
    def ai_rag_clear(self,p=None):return self.llm.rag_clear()
    def ai_runs(self,p=None):return self.llm.runs()
    def ai_records(self,p=None):return self.llm.diagnostics.list(p)
    def ai_record(self,p):return self.llm.diagnostics.get(p)
    def ai_record_link(self,p):return self.llm.diagnostics.link(p)
    def ai_record_export(self,p):return self.llm.diagnostics.export(p)
    def ai_record_settings(self,p):return self.llm.diagnostics.configure(p)
    def ai_reply_preview(self,p):
        text=p.get('text')
        if not isinstance(text,str) or not text.strip() or len(text)>64000:raise ValueError('请先获取一条有效 AI 回复，再查看阅读版。')
        return {'pages':[base64.b64encode(image).decode('ascii') for image in render_reply(text)]}
    def dispatch(self,method,params):
        allowed=('state','logout','profile_refresh','roles_refresh','qr_start','qr_query','qr_commit','qr_cancel','sign','theme_refresh','open_book','context','image_add','image_remove','image_start','recognize','row_edit','row_toggle','save_local','header_targets','header_add','test_recognize','highlight','qq_connect','qq_load','qq_forget','online_preview','online_save','recheck','total_formula','gacha_view','gacha_fetch','gacha_import','gacha_export','faq')
        allowed+=('bot_status','bot_configure','bot_start','bot_stop','bot_group','bot_forget')
        allowed+=('bot_panel_configure',)
        allowed+=('daily_note',)
        allowed+=('daily_note_verify_start','daily_note_verify_status','daily_note_verify_cancel')
        allowed+=('battle_view','battle_fetch','battle_export')
        allowed+=('battle_verify_start','battle_verify_finish','battle_verify_cancel')
        allowed+=('panel_view','panel_fetch','panel_render','panel_export','panel_metadata_refresh','panel_weights_view','panel_weights_save')
        allowed+=('panel_owned_fetch','panel_owned_verify_start','panel_owned_verify_finish','panel_owned_verify_cancel')
        allowed+=('panel_owned_verify_status',)
        allowed+=('community_verify_start','community_verify_status','community_verify_cancel')
        allowed+=('panel_owned_login_start','panel_owned_login_query','panel_owned_login_cancel')
        allowed+=('ai_config','ai_configure','ai_models','ai_capabilities','ai_capabilities_configure','ai_forget','ai_test','ai_search_test','ai_chat','ai_rag_install','ai_rag_status','ai_rag_clear','ai_runs','ai_reply_preview')
        allowed+=('ai_records','ai_record','ai_record_link','ai_record_export','ai_record_settings')
        allowed+=('launcher_view','launcher_save','launcher_delete','launcher_apply','launcher_plan')
        if method not in allowed:raise ValueError('不支持的操作。')
        if method.startswith('gacha_'):
            with archive_lock:return getattr(self,method)(params)
        return getattr(self,method)(params)
    def safe_error(self,exc,extra=()):
        message=self.llm.redact(str(exc))
        sensitive=[self.qq_values.get('access_token',''),self.bot.config.get('secret',''),*extra]
        if self.auth:
            sensitive.extend((self.auth.stoken,self.auth.cookie,self.auth.mid))
            sensitive.extend(part.split('=',1)[-1] for part in self.auth.cookie.split(';'))
        for value in sensitive:
            if len(value)>5:message=message.replace(value,'[授权已隐藏]')
        return message[:1800] or '操作未完成，请重新读取状态。'

def main():
    from genshin_assistant.ai.telemetry import CURRENT_REQUEST
    parser=argparse.ArgumentParser();parser.add_argument('--data-dir',required=True);parser.add_argument('--workbook')
    args=parser.parse_args();output=sys.stdout
    if sys.platform == "darwin":
        import os
        os.environ["GENSHIN_DATA_DIR"] = str(Path(args.data_dir).resolve())
    if hasattr(output,'reconfigure'):output.reconfigure(encoding='utf-8')
    if hasattr(sys.stdin,'reconfigure'):sys.stdin.reconfigure(encoding='utf-8')
    def send(body):output.write(json.dumps(body,ensure_ascii=False,default=str)+'\n');output.flush()
    request_id=None
    def progress(value):
        if isinstance(value,dict) and value.get('type')=='answer_preview':
            send({'event':'ai_answer_preview','id':request_id,'text':value['text']})
        else:send({'event':'progress','id':request_id,'message':value if isinstance(value,str) else value.get('target','')+'：'+value.get('status','')})
    service=AssistantService(args.data_dir,args.workbook,progress)
    for line in sys.stdin:
        if len(line)>4_000_000:send({'id':None,'ok':False,'error':'请求过大。'});continue
        trace=None;context_token=None
        try:
            request=json.loads(line);request_id=request['id'];params=request.get('params') or {}
            if request['method'] in ('ai_chat','ai_test'):
                trace=service.llm.agent.manager.traces.begin('desktop',service.llm.desktop_owner)
                context_token=CURRENT_REQUEST.set(trace)
            with contextlib.redirect_stdout(sys.stderr):result=service.dispatch(request['method'],params)
            if trace:trace.event('send_started',stage='send')
            send({'id':request_id,'ok':True,'result':result})
            if trace:trace.event('send_finished',stage='send')
        except Exception as exc:
            if trace:trace.fail(getattr(exc,'code','backend_error'));trace.event('send_started',stage='send')
            send({'id':request_id,'ok':False,'error':service.safe_error(exc,[str(params.get(k,'')) for k in ('access_token','link','api_key')] if 'params' in locals() else []),'status':getattr(exc,'status','未完成'),'code':getattr(exc,'code',None),'state':service.state(),**({'request_id':trace.request_id} if trace else {})})
            if trace:trace.event('send_finished',stage='send')
        finally:
            if context_token is not None:CURRENT_REQUEST.reset(context_token)
            if trace:trace.finish()
            request_id=None
    service.daily_notes.clear();service.community_verify_cancel();service.bot.stop();service.llm.close()

if __name__=='__main__':main()
