"""Member-only resin queries and human verification, separate from desktop data."""
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime,timezone,timedelta
import re,threading,time
from genshin_assistant.common.concurrency import RESOURCE_LOCKS
from genshin_assistant.features.daily_note.service import DailyNotes,NoteError,NoteVerificationRequired

NOTE_COMMANDS=('树脂','树脂查询','原神便笺','原神便签','便笺','便签')
NOTE_VERIFY_COMMANDS=('便笺验证','便签验证')
CHINA=timezone(timedelta(hours=8))

class GuardedSession:
    """Check current member/group permissions before each account HTTP request."""
    def __init__(self,session,guard):self.session=session;self.guard=guard
    def request(self,*args,**kwargs):self.guard();return self.session.request(*args,**kwargs)

class MemberNoteVerificationRequired(NoteError):
    def __init__(self,uid,code):
        super().__init__(f'本次便笺查询需要人工验证（代码 {code}）。')
        self.uid=uid;self.code=code

def select_role(argument,roles):
    uid=argument.strip()
    if uid and not re.fullmatch(r'[1-9]\d{5,14}',uid):raise NoteError('请发送“树脂 [本人UID]”，无需其他参数。')
    role=next((r for r in roles if r.uid==uid),None) if uid else roles[0] if len(roles)==1 else None
    if role is None:raise NoteError('请指定自己已绑定的 UID：\n'+'\n'.join(r.uid for r in roles))
    return role

def format_note(value):
    text='原神树脂 · '+value['nickname']+'\nUID '+value['uid']+'\n树脂：'+str(value['current'])+' / '+str(value['maximum'])
    if value['full']:text+='\n树脂已回满。'
    elif value['recovery_seconds'] is None:text+='\n米游社未返回回满时间。'
    else:
        seconds=value['recovery_seconds'];minutes=(seconds+59)//60
        text+='\n距离回满：'+str(minutes//60)+'小时 '+str(minutes%60)+'分钟'
        text+='\n预计回满：'+datetime.fromtimestamp(value['recovery_at'],CHINA).strftime('%m-%d %H:%M')+'（北京时间）'
    text+='\n数据时间：'+datetime.fromtimestamp(value['checked_at'],CHINA).strftime('%m-%d %H:%M:%S')+'（北京时间）'
    if value.get('cached'):text+='\n使用刚才的查询快照，请稍后重新查询以刷新。'
    return text

class MemberDailyNotes:
    def __init__(self,store,gateway):
        self.store=store;self.gateway=gateway;self.lock=threading.RLock();self.contexts=OrderedDict();self.busy=set()
    def guard(self,key,auth,permission):
        captured=asdict(auth)
        def check():
            permission();binding=self.store.get(key)
            if not binding or binding['auth']!=captured:raise NoteError('你的成员绑定已变更，本次便笺查询或验证已取消。')
        return check
    def context(self,key):
        self.store.path(key)
        with self.lock:
            if key not in self.contexts:
                if len(self.contexts)>=64:
                    old=next((k for k,s in self.contexts.items() if k not in self.busy and not any(c.pending and c.pending[3]>time.monotonic() or c.challenge_scope and c.challenge_scope[1]>time.monotonic() for c in s.clients.values())),None)
                    if old is None:raise NoteError('当前便笺查询或验证人数较多，请稍后重试。')
                    self.contexts.pop(old).clear()
                self.contexts[key]=DailyNotes()
            self.contexts.move_to_end(key);return self.contexts[key]
    @contextmanager
    def operation(self,key):
        with RESOURCE_LOCKS.hold(('qq-daily-notes',str(self.store.directory.resolve()),key)):
            with self.lock:scope=self.context(key);self.busy.add(key)
            try:yield scope
            finally:
                with self.lock:self.busy.discard(key)
    def query(self,key,auth,roles,argument,permission):
        role=select_role(argument,roles);guard=self.guard(key,auth,permission)
        with self.operation(key) as scope:
            guard();client=scope.client(auth,role,guard)
            if client.pending and client.pending[3]>time.monotonic():raise NoteError('请先完成私聊中的便笺验证码，再回本群重新发送“树脂”。')
            try:value=scope.fetch(auth,role,force=True,guard=guard)
            except NoteVerificationRequired as exc:raise MemberNoteVerificationRequired(role.uid,exc.code) from None
            guard();return format_note(value)
    def verification(self,key,auth,uid,roles,permission):
        role=select_role(uid,roles);guard=self.guard(key,auth,permission);guard();owner=self
        with self.operation(key) as scope:
            client=scope.client(auth,role,guard)
            if not client.challenge_path:raise NoteError('请先回原群查询“树脂”，收到验证提示后再验证。')
        class VerificationClient:
            @property
            def pending(self):return client.pending
            @pending.setter
            def pending(self,value):client.pending=value
            def call(self,name,value):
                with owner.operation(key) as current:
                    guard()
                    if current.client(auth,role,guard) is not client:raise NoteError('本次便笺验证会话已改变，请回群重新查询。')
                    return getattr(client,name)(value)
            def verification_start(self,uid):return self.call('verification_start',uid)
            def verification_finish(self,proof):return self.call('verification_finish',proof)
        return self.gateway.register(('notes',key),VerificationClient(),uid,guard,purpose='notes')
    def cancel(self,key):
        self.gateway.cancel(('notes',key))
        with self.lock:scope=self.contexts.pop(key,None)
        if scope:scope.clear()
    def close(self):
        with self.lock:keys=list(self.contexts)
        for key in keys:self.cancel(key)
