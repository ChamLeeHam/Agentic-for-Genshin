"""Offline process fixture exercising the actual RPC server over stdin/stdout."""
from pathlib import Path
import json,os,sys,threading,time
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from native_rpc import RpcServer
class Service:
    def __init__(self,*args):
        from types import SimpleNamespace
        self.count=0;self.release=threading.Event();self.bot=SimpleNamespace(stop=lambda:None)
    def state(self):return {'count':self.count}
    def safe_error(self,exc,*args):return str(exc)
    def dispatch(self,method,params):
        if method=='slow':self.release.wait(5);return self.state()
        if method=='bot_stop':self.release.set();return self.state()
        if method=='exit':os._exit(0)
        if method=='hang_control':time.sleep(1);return {}
        if method in ('mutate','gacha_fetch'):
            time.sleep(params.get('delay',.3));self.count+=1
            if params.get('fail'):raise ValueError('fixture failed after write')
            return self.state()
        return self.state()
if os.environ.get('BASELINE_SERVICE_SOURCE'):
    import argparse,ast,contextlib
    source=Path(os.environ['BASELINE_SERVICE_SOURCE']).read_text()
    node=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='main')
    namespace={**globals(),'AssistantService':Service}
    exec(compile(ast.Module(body=[node],type_ignores=[]),'<baseline main>','exec'),namespace)
    namespace['main']();sys.exit(0)
service=Service()
def send(body):
    if body.get('id') and body.get('result',{}).get('count')==1 and body.get('ok') and mode=='drop' and body.get('id')==2:return
    if mode=='forget' and body.get('id')==2 and body.get('ok'):
        with server.lock:server.entries.pop(2,None)
        return
    sys.stdout.write(json.dumps(body)+'\n');sys.stdout.flush()
mode=sys.argv[1] if len(sys.argv)>1 else 'normal'
server=RpcServer(service,send)
for line in sys.stdin:
    request=json.loads(line)
    if mode=='silent' and request['method']!='state':continue
    if mode=='silent-state' and request['id']>1:continue
    server.submit(request)
server.close()
