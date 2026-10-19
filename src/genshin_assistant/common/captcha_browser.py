"""Transient loopback page for a human to solve an issuer's CAPTCHA.

Only public widget configuration enters the browser; cookies and the issuer's
verification request stay in Python. Stop/expiry closes the listener.
"""
import json,secrets,threading,time
from http.server import BaseHTTPRequestHandler
from genshin_assistant.common.verification_http import BoundedHTTPServer
from genshin_assistant.integrations.miyoushe import SignError

class CaptchaBrowser:
    def __init__(self,client,uid,guard=None,public_origin=None,*,purpose='panel',error_types=(SignError,)):
        if purpose not in ('panel','community','notes'):raise ValueError('Unsupported verification purpose')
        self.client=client;self.uid=uid;self.guard=guard or (lambda:None)
        self.lock=threading.RLock();self.status='waiting';self.error='';self.code=None
        self.created=time.monotonic();self.stop=threading.Event();self.submitted=False
        start=client.verification_start(uid);self.pending=client.pending;self.nonce=start['nonce'];self.route=(('/mys-community/' if purpose=='community' else '/mys-panel/') if public_origin else '/')+secrets.token_urlsafe(32)
        config={**start['config'],'product':'bind','https':True,'lang':'zh-cn'}
        config.pop('version',None)
        config_json=json.dumps(config).replace('<','\\u003c')
        self.html=('''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>原神小助手 · 米游社角色查询验证</title>
<style>body{font:18px 'Microsoft YaHei',sans-serif;background:#f3f5f8;color:#233653;padding:7vh 24px}main{max-width:640px;margin:auto;background:white;border-radius:16px;padding:32px}p{line-height:1.8}button{font:inherit;background:#2168c7;color:white;border:0;border-radius:8px;padding:12px 22px}#status{color:#2168c7}</style>
<main><h1>验证米游社角色查询</h1><p>请亲自完成官方验证码。验证通过后，返回原神小助手查看角色获取结果。登录 Cookie 不会交给此页面。</p><button id="verify">开始验证</button><p id="status">正在加载验证码……</p></main>
<script src="https://static.geetest.com/static/tools/gt.js"></script><script>
const cfg=CONFIG;const status=document.getElementById('status');let submitted=false;
if(typeof initGeetest!=='function'){status.textContent='验证码未能加载，请检查网络后重新打开。'}else{
initGeetest(cfg,widget=>{
widget.onReady(()=>{status.textContent='请亲自完成验证码';widget.verify()});
document.getElementById('verify').onclick=()=>{if(!submitted)widget.verify()};
widget.onError(()=>{status.textContent='验证码发生网络错误，请返回软件取消后重新打开。'});
widget.onSuccess(async()=>{
if(submitted)return;const proof=widget.getValidate();if(!proof)return;
submitted=true;status.textContent='正在等待米游社接受验证……';
try{const r=await fetch(location.pathname+'/result',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(proof)});const d=await r.json();status.textContent=d.ok?'米游社已接受验证，请返回原神小助手。':d.message;}
catch(_){status.textContent='验证结果提交未确认，请返回软件查看提示。'}
});});}</script></html>''').replace('CONFIG',config_json).encode()
        if public_origin:
            self.html=self.html.replace('返回原神小助手查看角色获取结果'.encode(),'返回原来的 QQ 群，重新发送米游社面板查询指令'.encode()).replace('请返回原神小助手。'.encode(),'请回原群重新发送“更新米游社面板”或“米游社面板 角色名”。'.encode())
        if purpose=='community':
            self.html=self.html.replace('米游社角色查询'.encode(),'米游社社区签到'.encode())
            self.html=self.html.replace('返回原神小助手查看角色获取结果'.encode(),'返回原神小助手，再点击“一键社区签到”'.encode())
            self.html=self.html.replace('返回原来的 QQ 群，重新发送米游社面板查询指令'.encode(),'返回原来的 QQ 群，重新发送“社区签到”'.encode())
            self.html=self.html.replace('请回原群重新发送“更新米游社面板”或“米游社面板 角色名”。'.encode(),'请回原群重新发送“社区签到”。'.encode())
        if purpose=='notes':
            self.html=self.html.replace('米游社角色查询'.encode(),'米游社原神便笺'.encode()).replace('查看角色获取结果'.encode(),'查看树脂读取结果'.encode())
            self.html=self.html.replace('返回原来的 QQ 群，重新发送米游社面板查询指令'.encode(),'返回原来的 QQ 群，重新发送“树脂 [本人UID]”'.encode())
            self.html=self.html.replace('请回原群重新发送“更新米游社面板”或“米游社面板 角色名”。'.encode(),'请回原群重新发送“树脂 [本人UID]”。'.encode())
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup();self.connection.settimeout(5)
            def log_message(self,*args):pass
            def respond(self,code,body,kind='application/json; charset=utf-8'):
                self.send_response(code);self.send_header('Content-Type',kind);self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Content-Length',str(len(body)));self.end_headers()
                try:self.wfile.write(body)
                except (BrokenPipeError,ConnectionResetError):pass
            def do_GET(self):
                if self.path!=owner.route or self.headers.get('Host')!=owner.host or owner.stop.is_set():self.respond(404,b'{}');return
                self.respond(200,owner.html,'text/html; charset=utf-8')
            def do_POST(self):
                if self.path!=owner.route+'/result' or self.headers.get('Host')!=owner.host or self.headers.get('Origin')!=owner.expected_origin or self.headers.get('Content-Type','').split(';')[0]!='application/json':self.respond(403,b'{}');return
                if self.headers.get('Transfer-Encoding'):self.respond(400,b'{}');return
                try:length=int(self.headers.get('Content-Length','0'))
                except ValueError:length=0
                if not 0<length<=8192:self.respond(413,b'{}');return
                with owner.lock:
                    if owner.submitted or owner.stop.is_set() or time.monotonic()-owner.created>300:self.respond(409,b'{}');return
                    owner.submitted=True;owner.status='submitting'
                try:
                    owner.guard();proof=json.loads(self.rfile.read(length));owner.client.verification_finish({'uid':owner.uid,'nonce':owner.nonce,'proof':proof});owner.guard()
                    with owner.lock:owner.status='accepted'
                    result={'ok':True}
                except error_types as exc:
                    with owner.lock:owner.status='failed';owner.error=str(exc);owner.code=getattr(exc,'code',None)
                    result={'ok':False,'message':owner.error}
                except Exception:
                    with owner.lock:owner.status='failed';owner.error='验证码结果提交未确认，没有自动重复提交。'
                    result={'ok':False,'message':owner.error}
                self.respond(200,json.dumps(result,ensure_ascii=False).encode())
        self.server=BoundedHTTPServer(('127.0.0.1',0),Handler,max_connections=4)
        self.host='127.0.0.1:'+str(self.server.server_port);self.origin='http://'+self.host;self.expected_origin=public_origin or self.origin;self.url=self.expected_origin+self.route
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.watcher=threading.Thread(target=self.watch,daemon=True);self.watcher.start()
    def watch(self):
        if not self.stop.wait(300):
            with self.lock:
                if self.status in ('waiting','submitting'):self.status='expired'
            self.close()
    def view(self):
        self.guard()
        with self.lock:return {'status':self.status,'message':self.error,'code':self.code,'uid':self.uid}
    def close(self):
        with self.lock:
            if self.stop.is_set():return
            self.stop.set()
            # A retired page must never clear a newer challenge on the same client.
            if self.client.pending is self.pending:self.client.pending=None
        self.server.shutdown();self.server.server_close();self.html=b''
