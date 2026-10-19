"""Fixed loopback gateway for short-lived HTTPS verification links.

The trusted local TLS reverse proxy forwards Host and X-Forwarded-Proto. This
gateway exposes only widget pages/results, never cached character data or auth.
"""
import json,re,threading,time
from http.server import BaseHTTPRequestHandler
from genshin_assistant.common.verification_http import BoundedHTTPServer
from urllib.parse import urlsplit
import requests
from genshin_assistant.features.panels.showcase import PanelError
from genshin_assistant.features.daily_note.service import NoteError
from genshin_assistant.features.panels.metadata import atomic_json

def public_origin(value):
    if not isinstance(value,str) or len(value)>512:raise PanelError('公网验证地址格式无效。')
    if not value.strip():return ''
    value=value.strip().rstrip('/')
    try:
        p=urlsplit(value)
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.path or p.query or p.fragment or p.port not in (None,443):raise ValueError()
        host=p.hostname.encode('idna').decode('ascii').lower()
        if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]{0,250}[a-z0-9])?',host) or '.' not in host or host in ('localhost','127.0.0.1') or re.fullmatch(r'[0-9.]+',host):raise ValueError()
        return 'https://'+host
    except (ValueError,UnicodeError):raise PanelError('请填写公网 HTTPS 域名根地址，例如 https://verify.example.com，不带路径或密钥。') from None

class PanelVerifier:
    def __init__(self,data):
        self.path=data/'公网面板验证.json';self.lock=threading.RLock();self.sessions={};self.completed={};self.creating={};self.server=None;self.thread=None
        self.config={'origin':'','port':18731,'enabled':False};self.slots=threading.BoundedSemaphore(8)
        try:
            if self.path.stat().st_size<4096:self.config=self.validated(json.loads(self.path.read_text('utf-8')))
        except (OSError,ValueError,TypeError):pass
    @staticmethod
    def validated(p):
        if not isinstance(p,dict):raise PanelError('公网验证配置格式无效。')
        origin=public_origin(p.get('origin',''));port=p.get('port',18731)
        if type(port) is not int or not 1024<=port<=65535:raise PanelError('本机验证端口请填写 1024–65535 之间的整数。')
        enabled=p.get('enabled') is True
        if enabled and not origin:raise PanelError('启用公网验证前，请先配置 HTTPS 域名和反向代理。')
        return {'origin':origin,'port':port,'enabled':enabled}
    def configure(self,p):
        if self.server:raise PanelError('请先停止机器人，再修改公网验证配置。')
        self.config=self.validated(p);atomic_json(self.path,self.config);return self.snapshot()
    def snapshot(self):
        with self.lock:
            self.prune()
            return {**self.config,'running':self.server is not None,'pending':len(self.sessions)}
    def start(self):
        if not self.config['enabled'] or self.server:return
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def setup(self):super().setup();self.connection.settimeout(5)
            def log_message(self,*_):pass
            def response(self,code,body=b'{}',kind='application/json; charset=utf-8'):
                self.send_response(code);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY');self.end_headers()
                try:self.wfile.write(body)
                except (BrokenPipeError,ConnectionResetError):pass
            def do_GET(self):self.forward(False)
            def do_POST(self):self.forward(True)
            def forward(self,post):
                if self.headers.get('Host')!=urlsplit(owner.config['origin']).netloc or self.headers.get('X-Forwarded-Proto')!='https':self.response(403);return
                path=self.path[:-7] if post and self.path.endswith('/result') else self.path
                if '?' in self.path or '#' in self.path or post and not self.path.endswith('/result'):self.response(404);return
                with owner.lock:
                    owner.prune();entry=owner.sessions.get(path);completed=owner.completed.get(path)
                if post and (self.headers.get('Origin')!=owner.config['origin'] or self.headers.get('Content-Type','').split(';')[0]!='application/json' or self.headers.get('Transfer-Encoding')):self.response(403);return
                if completed:
                    try:completed['guard']()
                    except Exception:self.response(410);return
                    self.response(409 if post else 200,json.dumps(completed['result'],ensure_ascii=False).encode());return
                if not entry:self.response(404);return
                browser=entry['browser']
                try:length=int(self.headers.get('Content-Length','0')) if post else 0
                except ValueError:length=0
                if post and not 0<length<=8192:self.response(413);return
                if not owner.slots.acquire(False):self.response(503);return
                try:
                    entry['guard']();content=self.rfile.read(length) if post else None
                    with requests.Session() as session:
                        session.trust_env=False
                        headers={'Origin':owner.config['origin'],'Content-Type':'application/json'} if post else {}
                        # Fixed localhost target generated by our own CAPTCHA service.
                        result=session.request('POST' if post else 'GET',browser.origin+self.path,headers=headers,data=content,timeout=(2,35),allow_redirects=False)
                    self.response(result.status_code,result.content,result.headers.get('Content-Type','application/json'))
                except Exception:self.response(410)
                finally:
                    owner.slots.release()
                    if post:
                        with owner.lock:owner.prune()
        try:self.server=BoundedHTTPServer(('127.0.0.1',self.config['port']),Handler)
        except OSError:raise PanelError('本机公网验证端口不可用，请检查端口占用后重新启动机器人。') from None
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True,name='QQ panel verification');self.thread.start()
    def prune(self):
        now=time.monotonic()
        for route,entry in list(self.completed.items()):
            if now-entry['created']>60:self.completed.pop(route,None)
        for route,entry in list(self.sessions.items()):
            browser=entry['browser']
            with browser.lock:
                status=browser.status;error=browser.error
            if status in ('accepted','failed'):
                self.completed[route]={'key':entry['key'],'guard':entry['guard'],'created':now,
                                       'result':{'ok':status=='accepted','status':status,'message':error}}
                while len(self.completed)>32:self.completed.pop(next(iter(self.completed)))
            if status in ('accepted','failed','expired') or browser.stop.is_set() or now-entry['created']>300:
                browser.close();self.sessions.pop(route,None)
    def register(self,key,client,uid,guard,*,purpose='panel'):
        with self.lock:
            if not self.server:raise PanelError('公网米游社验证尚未部署，请管理员配置 HTTPS 地址并启动机器人后再试。')
            self.prune()
            if key in self.creating or any(e['key']==key for e in self.sessions.values()):raise PanelError('你已有待完成的米游社验证码，请先完成或等待其过期。')
            if len(self.sessions)+len(self.creating)>=32:raise PanelError('当前验证人数较多，请稍后再试。')
            reservation=object();self.creating[key]=reservation
        browser=None
        try:
            guard()
            from genshin_assistant.common.captcha_browser import CaptchaBrowser
            from genshin_assistant.integrations.miyoushe import SignError
            # Network challenge creation must not serialize all other members.
            browser=CaptchaBrowser(client,uid,guard,self.config['origin'],purpose=purpose,error_types=(PanelError,SignError,NoteError));guard()
            with self.lock:
                if not self.server or self.creating.get(key) is not reservation:raise PanelError('本次成员验证已取消，请重新查询。')
                self.sessions[browser.route]={'browser':browser,'key':key,'guard':guard,'created':time.monotonic()}
                return browser.url
        except Exception:
            if browser:browser.close()
            raise
        finally:
            with self.lock:
                if self.creating.get(key) is reservation:self.creating.pop(key,None)
    def cancel(self,key):
        with self.lock:
            self.creating.pop(key,None)
            for route,entry in list(self.completed.items()):
                if entry['key']==key:self.completed.pop(route,None)
            for route,entry in list(self.sessions.items()):
                if entry['key']==key:entry['browser'].close();self.sessions.pop(route,None)
    def close(self):
        with self.lock:
            for entry in self.sessions.values():entry['browser'].close()
            self.sessions.clear();self.completed.clear();self.creating.clear();server=self.server;self.server=None
        if server:server.shutdown();server.server_close()
