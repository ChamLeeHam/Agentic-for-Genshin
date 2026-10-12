"""Trusted request/stage IDs and bounded, content-free request journals."""
from collections import OrderedDict, Counter, deque
from contextlib import contextmanager
from contextvars import ContextVar
import json
from pathlib import Path
import re
import threading
import time
import uuid
from genshin_assistant.ai.context import owner_key

CURRENT_REQUEST = ContextVar('telemetry_request', default=None)
STAGES = frozenset(('receive','queue','route','intent','answer','research','organize','format','presentation','send'))
KINDS = frozenset(('received','enqueued','handling_started','routing_started','routing_finished',
    'started','stage_started','stage_finished','model_started','model_finished','tool_started','tool_finished',
    'tool_denied','tool_reused','search_handoff','response_started','first_content','sse_response','json_response',
    'intent_rule','intent_account_rule','intent_offline_rule','intent_schema_fallback','intent_image_fallback','intent_clarify_fallback',
    'article_text_ready','format_schema_fallback','vision_answer_preserved','presentation_started','presentation_finished',
    'send_started','send_finished','send_failed','answer_ready','request_failed','request_finished','queue_rejected',
    'model_timeout','http_error','network_error','invalid_response','download_started','download_finished',
    'dequeued','queue_deferred','stage_failed','model_failed','tool_failed','reply_part_accepted'))
CODES = frozenset(('agent_error','llm_error','backend_error','budget_exceeded','cancelled','config_changed',
    'permission_changed','model_timeout','http_error','network_error','invalid_response','queue_rejected','send_failed'))
TIMING_METRICS = ('queue_wait','execution','route','intent','answer','research','organize','format','presentation','model','tools','send')


class _Duration:
    """Union of observed monotonic intervals; unfinished intervals remain partial."""
    def __init__(self):
        self.active={};self.total=0.;self.since=None;self.occurrences=0;self.interrupted=False
    def start(self, identity, now):
        if identity in self.active:return
        if not self.active:self.since=now
        self.active[identity]=now;self.occurrences+=1
    def end(self, identity, now, failed=False):
        start=self.active.pop(identity,None)
        if start is None:return None
        self.interrupted |= failed
        if not self.active:self.total+=max(0.,now-self.since);self.since=None
        return max(0,round((now-start)*1000))
    def close(self, now, failed=False):
        for identity in list(self.active):self.end(identity,now,failed)
    def snapshot(self, now):
        status='running' if self.active else 'interrupted' if self.interrupted else 'completed' if self.occurrences else 'not_executed'
        seconds=self.total+(max(0.,now-self.since) if self.active else 0.)
        return {'status':status,'duration_ms':round(seconds*1000) if self.occurrences else None,'occurrences':self.occurrences}


class RequestTrace:
    def __init__(self, store, origin, owner, group=None, user=None):
        self.store=store;self.request_id=uuid.uuid4().hex;self.origin=origin
        self.owner=owner;self.group_hash=group;self.user_hash=user or owner;self.session_hash=None
        self.started=time.monotonic();self.lock=threading.RLock();self.events=deque(maxlen=192)
        self.sequence=0;self.dropped_events=0;self.stages=Counter();self.calls=Counter()
        self.stage_ids={};self.call_ids={};self.status='active';self.error_code=None
        self.last_stage='receive'
        self.closed=False
        self.finished_at=None;self.durations={name:_Duration() for name in TIMING_METRICS}
        self.first_model_content_ms=None;self.first_reply_ms=None;self.complete_reply_ms=None
        self.last_reply_ms=None;self.send_failed=False
    def bind(self, scope):
        if scope.origin != self.origin or scope.owner != self.owner: raise ValueError('请求身份与会话不一致。')
        session=owner_key(scope.session_id)
        with self.lock:
            if self.session_hash is not None and self.session_hash != session: raise ValueError('同一请求不能切换会话。')
            self.session_hash=session
    def event(self, kind, *, stage='route', tool=None, http_status=None):
        # Fixed categories only. Prompt, output, URL, authorization and platform IDs
        # have no field through which they can enter this journal.
        if kind not in KINDS or stage not in STAGES: return {}
        with self.lock:
            if self.closed:return {}
            if kind=='routing_finished' and any(e['kind']==kind for e in self.events):return {}
            self.last_stage=stage
            if stage not in self.stage_ids or kind in ('stage_started','routing_started','presentation_started','send_started'):
                self.stages[stage]+=1
                self.stage_ids[stage]=f'{self.request_id}:{stage}:{self.stages[stage]}'
            now=time.monotonic()
            row={'request_id':self.request_id,'sequence':self.sequence+1,'kind':kind,'stage':stage,
                 'stage_id':self.stage_ids[stage],'elapsed_ms':max(0,round((now-self.started)*1000))}
            call_kind='tool' if kind.startswith('tool_') else 'model' if kind in ('model_started','model_finished','model_failed','response_started','first_content','sse_response','json_response','model_timeout','http_error','network_error','invalid_response') else None
            if call_kind:
                if kind in ('model_started','tool_started'):
                    self.calls[call_kind]+=1;self.call_ids[(stage,call_kind)]=f'{self.request_id}:{call_kind}:{self.calls[call_kind]}'
                call=self.call_ids.get((stage,call_kind))
                if call:row['call_id']=call
            if tool in ('web_search','bilibili_account'):row['tool']=tool
            if type(http_status) is int and 400<=http_status<=599:row['http_status']=http_status
            self._timing_event(row,now)
            if len(self.events)==self.events.maxlen:self.dropped_events+=1
            self.sequence+=1;self.events.append(row)
            return dict(row)
    def _timing_event(self, row, now):
        kind=row['kind'];stage=row['stage'];stage_id=row['stage_id'];call=row.get('call_id')
        if kind=='received' and self.origin=='desktop':self.durations['execution'].start('request',now)
        if kind in ('enqueued','queue_deferred'):self.durations['queue_wait'].start('queue',now)
        if kind=='queue_deferred':self.durations['execution'].close(now)
        if kind in ('dequeued','handling_started','started','routing_started'):
            duration=self.durations['queue_wait'].end('queue',now)
            if duration is not None:row['duration_ms']=duration
            self.durations['execution'].start('request',now)
        begin={'stage_started','routing_started','presentation_started','send_started'}
        end={'stage_finished','routing_finished','presentation_finished','send_finished','send_failed','stage_failed'}
        if kind in begin and stage in self.durations:
            duration=self.durations[stage]
            if duration.active and stage_id not in duration.active:duration.close(now,True)
            duration.start(stage_id,now)
        if kind in end and stage in self.durations:
            duration=self.durations[stage].end(stage_id,now,kind.endswith('_failed'))
            if duration is not None:row['duration_ms']=duration
        if call and kind in ('model_started','tool_started'):self.durations['model' if kind=='model_started' else 'tools'].start(call,now)
        if call and kind in ('model_finished','model_failed','tool_finished','tool_failed'):
            duration=self.durations['model' if kind.startswith('model_') else 'tools'].end(call,now,kind.endswith('_failed'))
            if duration is not None:row['duration_ms']=duration
            if kind.endswith('_failed') and stage in self.durations:self.durations[stage].interrupted=True
        if kind=='first_content' and self.first_model_content_ms is None:self.first_model_content_ms=row['elapsed_ms']
        if kind in ('reply_part_accepted','send_finished'):
            if self.first_reply_ms is None:self.first_reply_ms=row['elapsed_ms']
            self.last_reply_ms=row['elapsed_ms']
        if kind=='send_failed':self.send_failed=True
        if kind=='request_finished':
            self.durations['execution'].close(now,self.status=='failed')
            for name,duration in self.durations.items():
                if name!='execution':duration.close(now,True)
            if not self.send_failed and self.durations['send'].occurrences and not self.durations['send'].interrupted:
                self.complete_reply_ms=self.last_reply_ms
    def fail(self, code):
        with self.lock:
            if self.closed or self.status=='failed':return
            self.status='failed';self.error_code=code if code in CODES else 'backend_error'
        self.event('request_failed',stage=self.last_stage)
    def snapshot(self):
        with self.lock:
            now=self.finished_at if self.finished_at is not None else time.monotonic()
            return {'trace_version':'1.1','request_id':self.request_id,'origin':self.origin,
                    'owner':self.owner,'user_hash':self.user_hash,'group_hash':self.group_hash,
                    'session_hash':self.session_hash,'status':self.status,'error_code':self.error_code,
                    'elapsed_ms':max(0,round((now-self.started)*1000)),
                    'timings':{'metrics':{name:value.snapshot(now) for name,value in self.durations.items()},
                               'first_model_content_ms':self.first_model_content_ms,'first_reply_ms':self.first_reply_ms,
                               'complete_reply_ms':self.complete_reply_ms},
                    'dropped_events':self.dropped_events,'events':list(self.events)}
    def finish(self):
        with self.lock:
            if self.closed:return
            self.event('request_finished',stage=self.last_stage)
            self.finished_at=time.monotonic()
            if self.status=='active':self.status='completed'
            self.closed=True
        self.store.finish(self)


class TraceStore:
    def __init__(self, directory=None, retain=100):
        self.directory=Path(directory) if directory else None;self.retain=retain
        self.lock=threading.RLock();self.active={};self.records=OrderedDict()
    def begin(self, origin, owner, *, group=None, user=None):
        if origin not in ('desktop','group','private') or not re.fullmatch('[0-9a-f]{64}',owner):raise ValueError('请求身份无效。')
        if any(v is not None and not re.fullmatch('[0-9a-f]{64}',v) for v in (group,user)):raise ValueError('脱敏身份无效。')
        trace=RequestTrace(self,origin,owner,group,user)
        with self.lock:
            if len(self.active)<1024:self.active[trace.request_id]=trace
        trace.event('received',stage='receive');return trace
    def get(self, request_id):
        with self.lock:return self.active.get(request_id)
    def finish(self, trace):
        with self.lock:
            self.active.pop(trace.request_id,None);self.records[trace.request_id]=trace.snapshot()
            while len(self.records)>self.retain:self.records.popitem(last=False)
            if self.directory:
                temp=None
                try:
                    self.directory.mkdir(parents=True,exist_ok=True)
                    path=self.directory/'请求链路.json';temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
                    temp.write_text(json.dumps(list(self.records.values()),ensure_ascii=False),encoding='utf-8');temp.replace(path)
                except OSError:pass  # Observability cannot repeat a completed business request.
                finally:
                    if temp:
                        try:temp.unlink(missing_ok=True)
                        except OSError:pass
    def snapshot(self):
        with self.lock:
            return {'active':[t.snapshot() for t in self.active.values()],'recent':list(self.records.values())}
    def cancel_queued(self, request_ids=None):
        with self.lock:
            traces=[]
            for trace in self.active.values():
                kinds={e['kind'] for e in trace.snapshot()['events']}
                if request_ids is not None:
                    if trace.request_id in request_ids:traces.append(trace)
                elif trace.origin in ('group','private') and kinds & {'enqueued','queue_rejected'} and 'handling_started' not in kinds:traces.append(trace)
        for trace in traces:trace.fail('cancelled');trace.finish()


@contextmanager
def request_context(trace):
    token=CURRENT_REQUEST.set(trace)
    try:yield trace
    finally:CURRENT_REQUEST.reset(token)
