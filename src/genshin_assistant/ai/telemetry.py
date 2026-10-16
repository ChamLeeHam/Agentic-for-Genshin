"""Trusted request/stage IDs and bounded, content-free request journals."""
from collections import OrderedDict, Counter, deque
from contextlib import contextmanager
from contextvars import ContextVar
import json
import copy
from pathlib import Path
import re
import threading
import time
import uuid
from genshin_assistant.ai.context import owner_key
from genshin_assistant.ai.usage import UsageLedger
from genshin_assistant.ai.failures import failure_record, LEGACY, CATEGORIES
from genshin_assistant.ai.journal import validate as validate_journal

CURRENT_REQUEST = ContextVar('telemetry_request', default=None)
STAGES = frozenset(('receive','queue','route','intent','answer','research','organize','format','presentation','send'))
KINDS = frozenset(('received','enqueued','handling_started','routing_started','routing_finished',
    'started','stage_started','stage_finished','model_started','model_finished','tool_started','tool_finished',
    'tool_denied','tool_reused','search_handoff','response_started','first_content','sse_response','json_response',
    'intent_rule','intent_account_rule','intent_offline_rule','jev_intent','jev_intent_fallback','intent_schema_fallback','intent_image_fallback','intent_clarify_fallback',
    'article_text_ready','format_schema_fallback','vision_answer_preserved','presentation_started','presentation_finished',
    'send_started','send_finished','send_failed','answer_ready','request_failed','request_finished','queue_rejected',
    'model_timeout','http_error','network_error','invalid_response','download_started','download_finished',
    'dequeued','queue_deferred','stage_failed','model_failed','tool_failed','reply_part_accepted','search_failed','route_decided',
    'qq_private_upload_failed','qq_private_send_failed','qq_group_upload_failed','qq_group_send_failed','qq_token_failed','qq_other_failed'))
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
        self.usage=UsageLedger(self.request_id)
        self.owner=owner;self.group_hash=group;self.user_hash=user or owner;self.session_hash=None
        self.started=time.monotonic();self.lock=threading.RLock();self.events=deque(maxlen=192)
        self.recorded_at=int(time.time())
        self.sequence=0;self.dropped_events=0;self.stages=Counter();self.calls=Counter()
        self.stage_ids={};self.call_ids={};self.status='active';self.error_code=None
        self.last_stage='receive'
        self.closed=False
        self.finished_at=None;self.durations={name:_Duration() for name in TIMING_METRICS}
        self.first_model_content_ms=None;self.first_reply_ms=None;self.complete_reply_ms=None
        self.last_reply_ms=None;self.send_failed=False
        self.failures=[]
        self.route=None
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
    def record_failure(self,row):
        # Rebuild whitelisted fields even when called by a future integration.
        safe=failure_record(row.get('category'),row.get('stage'),http_status=row.get('http_status'))
        for key in safe['remaining_budget']:
            value=row.get('remaining_budget',{}).get(key)
            safe['remaining_budget'][key]=value if type(value) is int and 0<=value<=32000000000 else None
        with self.lock:
            if self.closed:return
            self.failures.append(safe);self.failures[:]=self.failures[-16:]

    def fail(self, code, *, cause=None, stage=None, deadline=None):
        with self.lock:
            if self.closed:return
            if self.status=='failed':
                if code=='send_failed':self.record_failure(failure_record('send_failed',stage or 'send'))
                return
            self.status='failed';self.error_code=code if code in CODES else 'backend_error'
            if not self.failures or cause is not None or code in ('send_failed','queue_rejected'):
                value=cause if cause in CATEGORIES else LEGACY.get(code,'service_error')
                self.record_failure(failure_record(value,stage or self.last_stage,deadline=deadline))
            failed_stage=stage or self.failures[-1]['stage']
        self.event('request_failed',stage=failed_stage)
    def snapshot(self):
        with self.lock:
            now=self.finished_at if self.finished_at is not None else time.monotonic()
            return {'trace_version':'1.3','request_id':self.request_id,'origin':self.origin,
                    'owner':self.owner,'user_hash':self.user_hash,'group_hash':self.group_hash,
                    'session_hash':self.session_hash,'status':self.status,'error_code':self.error_code,
                    'elapsed_ms':max(0,round((now-self.started)*1000)),
                    'recorded_at':self.recorded_at,'recorded_at_source':'observed',
                    'route':copy.deepcopy(self.route),
                    'timings':{'metrics':{name:value.snapshot(now) for name,value in self.durations.items()},
                               'first_model_content_ms':self.first_model_content_ms,'first_reply_ms':self.first_reply_ms,
                               'complete_reply_ms':self.complete_reply_ms},
                    'usage':self.usage.snapshot(),'failures':[dict(r,remaining_budget=dict(r['remaining_budget'])) for r in self.failures],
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
        self.retention_days=7;self.restore_warning=False;self.storage_error=False
        self._restore()
        self._prune_summaries()

    def _restore(self):
        if not self.directory:return
        try:
            policy=self.directory/'记录保留设置.json'
            if policy.exists():
                if policy.stat().st_size>128:raise ValueError()
                value=json.loads(policy.read_text('utf-8'))
                if set(value)!= {'retention_days'} or type(value['retention_days']) is not int or not 1<=value['retention_days']<=90:raise ValueError()
                self.retention_days=value['retention_days']
        except (OSError,ValueError,TypeError):self.restore_warning=True
        path=self.directory/'请求链路.json'
        try:
            if not path.exists():return
            if path.stat().st_size>16*1024*1024:raise ValueError()
            values=json.loads(path.read_text('utf-8-sig'))
            if not isinstance(values,list) or len(values)>100:raise ValueError()
            fallback=int(path.stat().st_mtime)
            for row in values:
                try:
                    validate_journal([row])
                    if row['status']=='active' or row['request_id'] in self.records:raise ValueError()
                    row=dict(row)
                    if 'recorded_at' not in row:row.update(recorded_at=fallback,recorded_at_source='file_time')
                    if row['recorded_at']>time.time()+300:raise ValueError()
                    self.records[row['request_id']]=row
                except (ValueError,TypeError,KeyError):self.restore_warning=True
            if self._prune():self._persist()
        except (OSError,ValueError,TypeError):self.restore_warning=True

    def _prune(self):
        self._prune_summaries()
        removed=False;cutoff=time.time()-self.retention_days*86400
        for key,row in list(self.records.items()):
            if row['recorded_at']<cutoff:self.records.pop(key,None);removed=True
        while len(self.records)>self.retain:self.records.popitem(last=False);removed=True
        return removed

    def _prune_summaries(self):
        if not self.directory:return
        path=self.directory/'运行摘要.json'
        try:
            if not path.exists():return
            if path.stat().st_size>16*1024*1024:raise ValueError()
            values=json.loads(path.read_text('utf-8'))
            if not isinstance(values,list) or len(values)>100 or any(not isinstance(r,dict) for r in values):raise ValueError()
            fallback=int(path.stat().st_mtime);cutoff=time.time()-self.retention_days*86400
            kept=[r for r in values if type(r.get('recorded_at',fallback)) is int and cutoff<=r.get('recorded_at',fallback)<=time.time()+300]
            if len(kept)!=len(values):self._atomic('运行摘要.json',kept)
        except (OSError,ValueError,TypeError):self.restore_warning=True

    def _atomic(self,name,value):
        self.directory.mkdir(parents=True,exist_ok=True)
        path=self.directory/name;temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');temp.replace(path)
        finally:temp.unlink(missing_ok=True)

    def _persist(self):
        if not self.directory:return
        try:self._atomic('请求链路.json',list(self.records.values()));self.storage_error=False
        except OSError:self.storage_error=True

    def configure_retention(self,days):
        if type(days) is not int or not 1<=days<=90:raise ValueError('记录保留天数请填写 1 到 90 的整数。')
        with self.lock:
            if self.directory:
                try:self._atomic('记录保留设置.json',{'retention_days':days})
                except OSError:raise ValueError('记录保留设置未能保存，请检查数据目录。') from None
            self.retention_days=days;self._prune();self._persist()
            return {'retention_days':days,'max_records':self.retain}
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
            self._prune();self._persist()
    def snapshot(self):
        with self.lock:
            if self._prune():self._persist()
            return {'active':[t.snapshot() for t in self.active.values()],'recent':copy.deepcopy(list(self.records.values()))}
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
