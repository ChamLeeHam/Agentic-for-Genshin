"""Member-scoped BBS verification using the existing HTTPS widget gateway."""
from dataclasses import asdict
import threading
from genshin_assistant.integrations.miyoushe import MiyousheClient,SignError
from genshin_assistant.features.signin.verification import CommunityVerification,binding_key

class MemberCommunitySign:
    def __init__(self,store,gateway):
        self.store=store;self.gateway=gateway;self.lock=threading.RLock();self.contexts={};self.creating={}
    def guard(self,key,auth,permission):
        captured=asdict(auth)
        def check():
            permission();binding=self.store.get(key)
            if not binding or binding['auth']!=captured:raise SignError('你的绑定账号已变更，本次社区验证已取消。','需验证')
        return check
    def verification(self,key,auth,permission):
        self.store.path(key);guard=self.guard(key,auth,permission);guard()
        with self.lock:
            for old,context in list(self.contexts.items()):
                if old not in self.creating and not context.active():self.contexts.pop(old,None)
            if key in self.contexts:raise SignError('你已有社区验证码待完成，请完成后回原群重新发送“社区签到”。','需验证')
            if len(self.contexts)>=32:raise SignError('当前社区验证人数较多，请稍后再试。','需验证')
            context=CommunityVerification(MiyousheClient(auth),guard);self.contexts[key]=context;self.creating[key]=context
        try:
            url=self.gateway.register(('community',key),context,auth.account_id,guard,purpose='community')
            guard()
            with self.lock:
                if self.contexts.get(key) is not context:raise SignError('本次社区验证已取消。','需验证')
            return url
        except Exception:
            with self.lock:
                if self.contexts.get(key) is context:self.contexts.pop(key,None)
            context.cancel();raise
        finally:
            with self.lock:
                if self.creating.get(key) is context:self.creating.pop(key,None)
    def headers(self,key,auth):
        with self.lock:
            context=self.contexts.get(key)
            if key in self.creating:raise SignError('正在生成你的社区验证码，请稍候完成私聊验证。','需验证')
        if context is None:return {}
        if binding_key(auth)!=context.binding:
            self.cancel(key);return {}
        if context.waiting():raise SignError('请先完成私聊链接中的社区验证码，再回原群发送“社区签到”。','需验证')
        headers=context.take_headers(auth)
        with self.lock:
            if self.contexts.get(key) is context:self.contexts.pop(key,None)
        return headers
    def cancel(self,key):
        self.gateway.cancel(('community',key))
        with self.lock:context=self.contexts.pop(key,None);self.creating.pop(key,None)
        if context:context.cancel()
    def close(self):
        with self.lock:keys=list(self.contexts)
        for key in keys:self.cancel(key)
