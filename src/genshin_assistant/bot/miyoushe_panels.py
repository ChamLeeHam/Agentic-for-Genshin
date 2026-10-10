"""Per-group/per-member authenticated panels; no desktop authorization reuse."""
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
import json,re,threading,time
from genshin_assistant.integrations.miyoushe import Authorization
from genshin_assistant.features.panels.owned import OwnedPanels,PanelVerificationRequired
from genshin_assistant.features.panels.showcase import PanelError,PRESETS
from genshin_assistant.common.concurrency import RESOURCE_LOCKS
from genshin_assistant.bot.panel_verifier import PanelVerifier

PANEL_COMMANDS=('米游社角色','全部角色','更新米游社面板','米游社面板','米游社圣遗物')
PANEL_AUTH_COMMANDS=('授权米游社面板','米游社授权','米游社验证')

class MemberVerificationRequired(PanelError):
    def __init__(self,uid,code):
        super().__init__(f'本次米游社角色查询需要人工验证（代码 {code}）。');self.uid=uid;self.code=code

class MemberPanels:
    def __init__(self,data,panels,store):
        self.root=Path(data)/'QQ群机器人'/'米游社面板';self.panels=panels;self.store=store;self.lock=threading.RLock();self.contexts=OrderedDict();self.busy=set()
        self.verifier=PanelVerifier(Path(data)/'QQ群机器人')
    def context(self,key):
        self.store.path(key)  # Validate the same opaque member key as bindings.
        with self.lock:
            if key not in self.contexts:
                if len(self.contexts)>=64:
                    candidate=next((k for k,s in self.contexts.items() if k not in self.busy and not any(c.pending or c.web_ticket or c.challenge_scope and c.challenge_scope[1]>time.monotonic() for c in s.clients.values())),None)
                    if candidate is None:raise PanelError('当前授权/验证人数较多，请稍后再试。')
                    self.contexts.pop(candidate).clear_sessions()
                self.contexts[key]=OwnedPanels(self.root/key,self.panels)
            self.contexts.move_to_end(key);return self.contexts[key]
    @contextmanager
    def operation(self,key):
        # Group queries and private authorization share one member's session;
        # different members remain independent, including during slow requests.
        with RESOURCE_LOCKS.hold(('qq-owned-panels',str(self.root.resolve()),key)):
            with self.lock:self.busy.add(key)
            try:yield self.context(key)
            finally:
                with self.lock:self.busy.discard(key)
    def guard(self,key,auth,permission):
        captured=asdict(auth)
        def check():
            permission();binding=self.store.get(key)
            if not binding or binding['auth']!=captured:raise PanelError('你的成员绑定已变更，本次查询/验证已取消。')
        return check
    @staticmethod
    def parse(command,argument,roles):
        uid='';character='';strategy='自动'
        single=command in ('米游社面板','米游社圣遗物')
        for token in argument.split():
            if re.fullmatch(r'[1-9]\d{8,9}',token) and not uid:uid=token
            elif token in PRESETS and strategy=='自动' and single:strategy=token
            elif single and not character:character=token
            else:raise PanelError('请发送“米游社角色 [UID]”“更新米游社面板 [UID]”或“米游社面板 角色名 [UID] [评分方案]”。')
        if single and not character:raise PanelError('请填写完整角色名，例如“米游社面板 丝柯克”。')
        role=next((r for r in roles if r.uid==uid),None) if uid else roles[0] if len(roles)==1 else None
        if role is None:raise PanelError('请指定自己已绑定的 UID：\n'+'\n'.join(r.uid for r in roles))
        return role,character,strategy
    def query(self,key,auth,roles,command,argument,permission):
        role,character,strategy=self.parse(command,argument,roles);guard=self.guard(key,auth,permission)
        with self.operation(key) as scope:
            guard();scope.client(auth,guard)
            value=scope.cached(auth,role.uid)
            if command=='更新米游社面板' or not value:
                if not scope.client(auth,guard).record_cookie:raise PanelError('请先在群里发送“授权米游社面板”，通过机器人私聊扫码确认自己的完整角色查询授权。')
                try:summary=scope.fetch(auth,role,guard)
                except PanelVerificationRequired as exc:raise MemberVerificationRequired(role.uid,exc.code) from None
            else:summary=scope.summary(value)
            guard()
            if command in ('米游社面板','米游社圣遗物'):
                result=scope.report(auth,role,character,strategy,network=True);guard();r=result['report']
                text=r['name']+' · UID '+role.uid+' · 米游社面板\n'+r['rule']+'\n数据时间：'+r['fetched_at'].replace('T',' ')
                if not summary['complete']:text+='\n'+summary['message']
                if r['score'] is None:text+='\n未给出总分：圣遗物不齐或缺少角色权重。'
                return text,self.panels.qq_image(result['image'])
            text='UID '+role.uid+' · 米游社全部角色\n'+summary['message']+'\n数据时间：'+summary['fetched_at'].replace('T',' ')+'\n可查询角色：'+'、'.join(c['name'] for c in summary['characters'])+'\n发送“米游社面板 角色名”获取对应图片。'
            if len(text)>2200:
                from genshin_assistant.presentation.reply_layout import render_reply
                pages=render_reply(text)
                return '米游社角色列表 · UID '+role.uid+'\n'+summary['message'],pages
            return text,None
    def auth_start(self,key,auth,permission):
        guard=self.guard(key,auth,permission)
        with self.operation(key) as scope:
            guard();client=scope.client(auth,guard);return client.web_login_start()
    def auth_poll(self,key,auth,nonce,permission):
        guard=self.guard(key,auth,permission)
        with self.operation(key) as scope:
            guard();client=scope.client(auth,guard);result=client.web_login_query(nonce)
            if result['status']=='Confirmed':guard();scope.persist_authorization(auth,client)
            return result['status']
    def verification(self,key,auth,uid,roles,permission):
        if uid not in [r.uid for r in roles]:raise PanelError('验证 UID 不属于当前成员绑定。')
        guard=self.guard(key,auth,permission);guard();owner=self
        # Reset the guard under the member lock when the human submits later.
        # A completed group query's shorter deadline must not expire the widget.
        with self.operation(key) as scope:client=scope.client(auth,guard)
        class VerificationClient:
            @property
            def pending(self):return client.pending
            @pending.setter
            def pending(self,value):client.pending=value
            def call(self,method,value):
                with owner.operation(key) as scope:
                    guard()
                    if scope.client(auth,guard) is not client:raise PanelError('本次成员验证会话已变更，请重新查询。')
                    return getattr(client,method)(value)
            def verification_start(self,uid):return self.call('verification_start',uid)
            def verification_finish(self,proof):return self.call('verification_finish',proof)
        return self.verifier.register(key,VerificationClient(),uid,guard)
    def cancel_authorization(self,key):
        with self.lock:
            scope=self.contexts.get(key)
            if scope:
                for client in scope.clients.values():client.web_ticket=None
    def cancel(self,key,auth=None,forget=False):
        self.verifier.cancel(key)
        with self.lock:scope=self.contexts.pop(key,None)
        if scope:
            if forget:scope.forget_authorization(auth)
            else:scope.clear_sessions()
        elif forget and auth:OwnedPanels(self.root/key,self.panels).forget_authorization(auth)
    def close(self):
        self.verifier.close()
        with self.lock:
            for scope in self.contexts.values():scope.clear_sessions()
            self.contexts.clear()
