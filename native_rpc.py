"""Serial business RPC with bounded queues and independent status/control workers.

Running writes are never killed or replayed on a client timeout. Their original
request ID remains queryable until the bounded outcome cache expires.
"""
from collections import OrderedDict
import copy,json,queue,threading,time

CONTROL_METHODS=frozenset(('state','request_status','bot_status','bot_stop','ai_runs','ai_cancel'))


class RpcServer:
    def __init__(self,service,send,*,queue_size=32,outcome_limit=64,outcome_bytes=8*1024**2,clock=time.monotonic):
        self.service=service;self.send_callback=send;self.clock=clock
        self.lock=threading.RLock();self.output_lock=threading.Lock();self.local=threading.local()
        self.jobs=queue.Queue(maxsize=queue_size);self.controls=queue.Queue(maxsize=16)
        self.entries=OrderedDict();self.outcome_limit=outcome_limit;self.outcome_bytes=outcome_bytes
        self.highwater=0
        self.cached_state=copy.deepcopy(service.state());self.stopped=threading.Event()
        self.workers=[threading.Thread(target=self._work,args=(q,),daemon=True,name=name)
                      for q,name in ((self.jobs,'desktop business'),(self.controls,'desktop control 1'),(self.controls,'desktop control 2'))]
        for worker in self.workers:worker.start()
    def send(self,body):
        with self.output_lock:self.send_callback(body)
    def progress(self,value):
        message=value if isinstance(value,str) else value.get('target','')+'：'+value.get('status','')
        self.send({'event':'progress','id':getattr(self.local,'request_id',None),'message':message})
    def _prune(self):
        terminal=[(key,e) for key,e in self.entries.items() if e['status'] not in ('queued','running')]
        total=sum(e.get('size',0) for _,e in terminal)
        count=len(terminal);now=self.clock()
        for key,e in terminal:
            if count>self.outcome_limit or total>self.outcome_bytes or now-e['finished']>600:
                self.entries.pop(key,None);total-=e.get('size',0);count-=1
    def submit(self,request):
        identity=request.get('id') if isinstance(request,dict) else None
        method=request.get('method') if isinstance(request,dict) else None
        params=request.get('params',{}) if isinstance(request,dict) else None
        timeout=request.get('queue_timeout',30) if isinstance(request,dict) else None
        if (type(identity) is not int or not 0<identity<2**31 or not isinstance(method,str)
                or not isinstance(params,dict) or type(timeout) not in (int,float) or not .01<=timeout<=60):
            self.send({'id':identity,'ok':False,'error':'请求格式无效。','code':'invalid_request'});return
        if method in CONTROL_METHODS:
            try:self.controls.put_nowait((request,None))
            except queue.Full:self.send({'id':identity,'ok':False,'error':'控制请求过多，请稍后重试。','code':'control_busy'})
            return
        with self.lock:
            self._prune()
            existing=self.entries.get(identity)
            if existing:
                body=existing.get('response') or {'id':identity,'ok':False,'error':'该请求已接收，请核对原请求结果。','code':'already_received'}
                self.send(body);return
            if identity<=self.highwater:
                self.send({'id':identity,'ok':False,'error':'原请求结果已过期，请人工核对；没有重复执行。','code':'expired_request_id'});return
            self.highwater=identity
            entry={'method':method,'status':'queued','deadline':self.clock()+timeout,'response':None}
            self.entries[identity]=entry
            try:self.jobs.put_nowait((request,entry))
            except queue.Full:
                self.entries.pop(identity,None)
                self.send({'id':identity,'ok':False,'error':'本地请求队列已满，本次未执行。','code':'queue_full'})
    def status(self,identity):
        if type(identity) is not int:raise ValueError('请求编号无效。')
        with self.lock:
            self._prune();entry=self.entries.get(identity)
            if not entry:return {'request_id':identity,'status':'unknown'}
            result={'request_id':identity,'status':entry['status'],'method':entry['method']}
            if entry['response'] is not None:result['response']=copy.deepcopy(entry['response'])
            return result
    def _finish(self,request,entry,body,status):
        if entry is not None:
            with self.lock:
                entry.update(status=status,response=body,finished=self.clock(),size=len(json.dumps(body,ensure_ascii=False,default=str).encode()))
                self._prune()
        self.send(body)
    def _execute(self,request,entry):
        identity=request['id'];method=request['method'];params=request.get('params',{})
        self.local.request_id=identity
        try:
            if entry is not None:
                with self.lock:
                    expired=self.clock()>entry['deadline']
                    if not expired:entry['status']='running'
                if expired:
                    self._finish(request,entry,{'id':identity,'ok':False,'error':'排队超时，本次未执行。','code':'queue_timeout'},'cancelled');return
            if method=='request_status':result=self.status(params.get('request_id'))
            elif method=='state':
                with self.lock:result=copy.deepcopy(self.cached_state)
            else:result=self.service.dispatch(method,params)
            if entry is not None:
                try:
                    state=copy.deepcopy(self.service.state())
                    with self.lock:self.cached_state=state
                except Exception:pass
            self._finish(request,entry,{'id':identity,'ok':True,'result':result},'completed')
        except Exception as exc:
            try:error=self.service.safe_error(exc,[str(params.get(k,'')) for k in ('access_token','link','api_key','search_api_key')])
            except Exception:error='操作未完成，请核对结果。'
            with self.lock:state=copy.deepcopy(self.cached_state)
            self._finish(request,entry,{'id':identity,'ok':False,'error':error,'status':getattr(exc,'status','未完成'),
                                      'code':getattr(exc,'code',None),'state':state},'failed')
        finally:self.local.request_id=None
    def _work(self,jobs):
        while not self.stopped.is_set():
            try:request,entry=jobs.get(timeout=.1)
            except queue.Empty:continue
            try:self._execute(request,entry)
            finally:jobs.task_done()
    def close(self):
        # Do not interrupt a submitted write. Stop accepting work after draining.
        self.jobs.join();self.controls.join();self.stopped.set()
        for worker in self.workers:worker.join(timeout=.2)
