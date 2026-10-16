"""Per-run policy, lifecycle, bounded context and LangChain execution middleware."""
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from contextlib import contextmanager
import copy, json, re, threading, time, uuid
from pathlib import Path
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage, ToolMessage, AIMessage
from langchain.agents.middleware.types import ModelResponse
from genshin_assistant.ai.context import (AGENT_DEADLINE, AgentError, BudgetExceeded, RunCancelled,
                           RunInvalidated, RunScope, owner_key)
from genshin_assistant.ai.telemetry import CURRENT_REQUEST,TraceStore,CODES
from genshin_assistant.ai.usage import UsageLedger
from genshin_assistant.tools.results import bounded_search_result
from genshin_assistant.ai.failures import category, failure_record


@dataclass(frozen=True)
class RunLimits:
    model_calls: int = 3
    tool_calls: int = 2
    timeout: float = 180
    stage_timeouts: tuple = ()
    tool_timeout: float = 25
    context_chars: int = 32000
    total_input_chars: int = 100000
    total_reported_tokens: int = 131072
    tool_result_chars: int = 10000


class ExecutionBudget:
    def __init__(self, limits=None):
        self.limits = limits or RunLimits()
        self.deadline = min(time.monotonic()+self.limits.timeout, AGENT_DEADLINE.get() or float('inf'))
        self.calls = self.tools = self.searches = self.input_chars = self.reported_tokens = self.usage_calls = 0
        self.sources = []; self.failed_search = False
        self.lock = threading.RLock()

    def check(self):
        if time.monotonic() >= self.deadline:
            raise BudgetExceeded('Agent 执行超时，本次未自动重复调用。',failure_category='total_budget')

    def model_call(self, chars=0):
        with self.lock:
            self.check()
            if self.calls >= self.limits.model_calls:
                raise BudgetExceeded('Agent 已达到本次执行上限，请缩小问题后再试；没有自动重复调用。',failure_category='call_budget')
            if self.input_chars+chars > self.limits.total_input_chars or self.reported_tokens >= self.limits.total_reported_tokens:
                raise BudgetExceeded('Agent 已达到本次上下文或用量预算，请缩小问题后再试。',failure_category='token_budget' if self.reported_tokens >= self.limits.total_reported_tokens else 'context_budget')
            self.calls += 1; self.input_chars += chars

    def search_call(self):
        with self.lock:
            self.check()
            if self.tools >= self.limits.tool_calls or self.reported_tokens >= self.limits.total_reported_tokens:
                raise BudgetExceeded('已达到本次工具次数上限，请依据已有资料回答。',failure_category='token_budget' if self.reported_tokens >= self.limits.total_reported_tokens else 'call_budget')
            self.tools += 1

    def usage(self, value):
        if not value: return
        with self.lock:
            self.reported_tokens += value['total_tokens']; self.usage_calls += 1

    def add_sources(self, rows):
        with self.lock:
            seen = {r['url'] for r in self.sources}
            for row in rows:
                if row['url'] not in seen and len(self.sources) < 6:
                    self.sources.append({'title':row['title'], 'url':row['url']}); seen.add(row['url'])


@dataclass
class RunContext:
    scope: RunScope
    allowed_tools: frozenset
    budget: ExecutionBudget
    guard: object = field(repr=False)
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    cancelled: threading.Event = field(default_factory=threading.Event, repr=False)
    cancel_code: str = 'cancelled'
    events: deque = field(default_factory=lambda: deque(maxlen=32), repr=False)
    lock: object = field(default_factory=threading.RLock, repr=False)
    started: float = field(default_factory=time.monotonic)
    recorded_at: int = field(default_factory=lambda:int(time.time()))
    compacted_units: int = 0
    stage: str = 'answer'
    stage_counts: dict = field(default_factory=dict)
    stage_limits: dict = field(default_factory=lambda: {'answer':3})
    stage_tool_counts: dict = field(default_factory=dict)
    stage_tool_limits: dict = field(default_factory=lambda: {'answer':2})
    intent: str = 'single'
    review_status: str = 'skipped'
    format_status: str = 'program'
    evidence: list = field(default_factory=list, repr=False)
    failure_code: str = ''
    failure_stage: str = ''
    search_error_code: str = ''
    trace: object = field(default=None,repr=False)
    stage_depths: dict = field(default_factory=dict,repr=False)
    stage_deadlines: dict = field(default_factory=dict,repr=False)
    usage: object = field(default=None,repr=False)
    failures: list = field(default_factory=list)
    route: object = field(default=None)

    def __post_init__(self):self.usage=UsageLedger(self.run_id)

    @contextmanager
    def stage_span(self, stage):
        self.stage=stage
        outer=not self.stage_depths.get(stage,0)
        seconds=dict(self.budget.limits.stage_timeouts).get(stage)
        if seconds is not None:
            self.stage_deadlines.setdefault(stage,min(self.budget.deadline,time.monotonic()+seconds))
        self.stage_depths[stage]=self.stage_depths.get(stage,0)+1
        if outer:self.event('stage_started')
        try:
            self.check()
            yield
            self.check()
        except Exception as exc:
            self.record_error(exc)
            if outer:self.event('stage_failed')
            raise
        else:
            if outer:self.event('stage_finished')
        finally:self.stage_depths[stage]-=1

    def record_failure(self,value,*,http_status=None):
        row=failure_record(value,self.stage,budget=self.budget,http_status=http_status)
        with self.lock:
            self.failures.append(row);self.failures[:]=self.failures[-16:]
            self.failure_stage=row['stage']
        if self.trace:self.trace.record_failure(row)
        return row

    def record_error(self,exc):
        if getattr(exc,'failure_recorded_run',None)==self.run_id:return
        code=getattr(exc,'code','backend_error')
        self.failure_code=code if code in CODES else 'invalid_response' if code=='stage_output_invalid' else 'backend_error'
        self.record_failure(category(exc),http_status=getattr(exc,'http_status',None))
        exc.failure_recorded_run=self.run_id

    def check_cancelled(self):
        if self.cancelled.is_set():
            if self.cancel_code == 'config_changed':
                raise RunInvalidated('AI 配置已改变，本次未发送后续请求，请重新提问。')
            raise RunCancelled('本次 AI 任务已取消，没有自动重复调用。')
    def check(self):
        self.check_cancelled()
        self.check_time()
        if self.guard: self.guard()

    def effective_deadline(self):
        return min(self.budget.deadline,self.stage_deadlines.get(self.stage,float('inf')))

    def check_time(self):
        # The total deadline wins attribution when both limits have elapsed.
        self.budget.check()
        if time.monotonic()>=self.stage_deadlines.get(self.stage,float('inf')):
            raise BudgetExceeded('本次处理阶段已超时，请缩小问题后重新提问。',failure_category='stage_timeout')

    def tool_deadline(self,maximum=None):
        return min(self.effective_deadline(),time.monotonic()+min(self.budget.limits.tool_timeout,maximum or float('inf')))

    def event(self, kind, tool=None, *, http_status=None):
        # Only fixed event categories and registered tool names; no input or output.
        with self.lock:
            if kind=='tool_started' and tool in self.allowed_tools:self.usage.tool_started(self.stage)
            item = {'kind':kind, 'elapsed_ms':round((time.monotonic()-self.started)*1000)}
            if self.stage in ('intent','answer','research','organize','format'): item['stage']=self.stage
            if tool in self.allowed_tools: item['tool'] = tool
            if type(http_status) is int and 400<=http_status<=599:item['http_status']=http_status
            if self.trace:
                traced=self.trace.event(kind,stage=self.stage,tool=tool,http_status=http_status)
                item.update({k:traced[k] for k in ('request_id','stage_id','call_id') if k in traced})
            self.events.append(item)


class RunManager:
    def __init__(self, directory=None, retain=100):
        self.directory = Path(directory) if directory else None
        self.retain = retain; self.lock = threading.RLock(); self.active = {}; self.records = deque(maxlen=retain)
        self.traces=TraceStore(directory,retain)
        # Summaries are observational only. No replay, auto-resume or persistent chat state.

    def begin(self, scope, tools, guard=None, limits=None):
        if scope.origin not in ('desktop','group') or not re.fullmatch(r'[0-9a-f]{64}',scope.owner) or not re.fullmatch(r'[0-9a-f]{32}',scope.session_id):
            raise AgentError('运行身份无效。')
        run = RunContext(scope, frozenset(tools), ExecutionBudget(limits), guard)
        run.trace=CURRENT_REQUEST.get()
        if run.trace:run.trace.bind(scope);run.usage=run.trace.usage
        with self.lock: self.active[run.run_id] = run
        run.event('started')
        return run

    def finish(self, run, error=None):
        if error is not None:run.record_error(error)
        code = getattr(error, 'code', 'backend_error') if error else None
        if error is not None and code not in ('agent_error','budget_exceeded','cancelled','config_changed','permission_changed','backend_error','model_timeout','http_error','network_error','invalid_response'): code = 'backend_error'
        record = self.summary(run)
        record.update(status=('fallback' if run.review_status=='fallback' else 'succeeded') if error is None else code,
                      error_code=code or (run.failure_code or None if run.review_status=='fallback' else None))
        with self.lock:
            self.active.pop(run.run_id, None); self.records.append(record)
            self.prune_records(persist=False)
            if self.directory:
                temp = None
                try:
                    self.directory.mkdir(parents=True, exist_ok=True)
                    target = self.directory/'运行摘要.json'
                    temp = target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp')
                    temp.write_text(json.dumps(list(self.records), ensure_ascii=False), encoding='utf-8')
                    temp.replace(target)
                except OSError:
                    # A full disk must not trigger repetition of a successful model request.
                    pass
                finally:
                    if temp:
                        try: temp.unlink(missing_ok=True)
                        except OSError: pass

    @staticmethod
    def summary(run):
        with run.lock, run.budget.lock:
            usage=run.usage.snapshot()
            return {'run_id':run.run_id, 'request_id':run.trace.request_id if run.trace else run.run_id, 'session_hash':owner_key(run.scope.session_id),
                    'owner':run.scope.owner, 'origin':run.scope.origin,
                    'status':'cancelling' if run.cancelled.is_set() else 'running',
                    'elapsed_ms':round((time.monotonic()-run.started)*1000),
                    'recorded_at':run.recorded_at,
                    'model_calls':usage['model_calls'], 'tool_calls':usage['tool_calls'],
                    'reported_tokens':usage['total_tokens'],'usage':usage,
                    'usage_complete':usage['usage_complete'],
                    'compacted_units':run.compacted_units, 'events':list(run.events),
                    'stage_calls':{s:v['model_calls'] for s,v in usage['stages'].items() if v['model_calls']},
                    'stage_tool_calls':{s:v['tool_calls'] for s,v in usage['stages'].items() if v['tool_calls']},'intent':run.intent,
                    'review_status':run.review_status,'format_status':run.format_status,
                    'failure_code':run.failure_code or None,'failure_stage':run.failure_stage or None,
                    'failures':copy.deepcopy(run.failures),'route':copy.deepcopy(run.route)}

    def prune_records(self,persist=True):
        with self.lock:
            cutoff=time.time()-self.traces.retention_days*86400
            self.records=deque((r for r in self.records if r.get('recorded_at',0)>=cutoff),maxlen=self.retain)
            if persist and self.directory:
                try:self.traces._atomic('运行摘要.json',list(self.records))
                except OSError:pass

    def cancel(self, *, origin=None, owner=None, session_id=None, code='cancelled'):
        if code not in ('cancelled','config_changed'): raise ValueError('Invalid cancellation code')
        with self.lock:
            selected = [r for r in self.active.values() if (origin is None or r.scope.origin == origin)
                        and (owner is None or r.scope.owner == owner)
                        and (session_id is None or r.scope.session_id == session_id)]
            for run in selected:
                run.cancel_code = code; run.cancelled.set()
            return len(selected)

    def snapshot(self):
        with self.lock:
            return {'active':[self.summary(r) for r in self.active.values()], 'recent':copy.deepcopy(list(self.records))}


def text_cost(message):
    content = message.content
    size = len(content) if isinstance(content, str) else sum(len(p.get('text','')) for p in content if isinstance(p,dict) and p.get('type') == 'text')
    if getattr(message, 'tool_calls', None): size += len(json.dumps(message.tool_calls, ensure_ascii=False))
    return size


def bounded_context(messages, limit):
    # Drop entire old human/assistant units. The current human + tool chain is indivisible.
    units = []
    for message in messages:
        if isinstance(message, HumanMessage) or not units: units.append([])
        units[-1].append(message)
    costs = [sum(text_cost(m) for m in unit) for unit in units]
    removed = 0
    while len(units) > 1 and sum(costs) > limit:
        units.pop(0); costs.pop(0); removed += 1
    if sum(costs) > limit: raise BudgetExceeded('本次问题和工具结果超出上下文预算，请缩小问题。',failure_category='context_budget')
    return [message for unit in units for message in unit], removed


class HarnessMiddleware(AgentMiddleware):
    def __init__(self): self.completed = {}; self.cache_lock = threading.RLock()

    def wrap_model_call(self, request, handler):
        run = request.runtime.context
        run.check()
        if run.stage=='research' and request.messages and isinstance(request.messages[-1],ToolMessage):
            # Searching only plans/executes tools. The organizer receives real results;
            # do not pay for a second full answer before sending them to that model.
            run.event('search_handoff')
            return ModelResponse(result=[AIMessage(content='搜索阶段结束。',response_metadata={'finish_reason':'stop'})])
        messages, removed = bounded_context(request.messages, run.budget.limits.context_chars)
        run.compacted_units += removed
        size = sum(text_cost(m) for m in messages) + (text_cost(request.system_message) if request.system_message else 0)
        with run.lock:
            if run.stage_counts.get(run.stage,0) >= run.stage_limits.get(run.stage,1):
                raise BudgetExceeded('Agent 已达到本阶段执行上限，没有自动重复调用。',failure_category='call_budget')
            run.budget.model_call(size)
            run.stage_counts[run.stage]=run.stage_counts.get(run.stage,0)+1
        run.event('model_started')
        tools = [t for t in request.tools if getattr(t,'name',None) in run.allowed_tools]
        if run.budget.calls >= run.budget.limits.model_calls or run.stage_counts[run.stage] >= run.stage_limits.get(run.stage,1): tools = []
        try:
            result = handler(request.override(messages=messages, tools=tools))
            run.check()
        except BaseException:
            run.event('model_failed');raise
        run.event('model_finished')
        return result

    def wrap_tool_call(self, request, handler):
        run = request.runtime.context
        run.check()
        call = request.tool_call; name = call['name']; identity = call['id']
        def failure(notice):
            return ToolMessage(content=json.dumps({'status':'failed','results':[],'notice':notice}, ensure_ascii=False), tool_call_id=identity, name=name, status='error')
        if name not in run.allowed_tools or request.tool is None:
            run.event('tool_denied'); return failure('本次任务未授权此工具。')
        if run.budget.calls >= run.budget.limits.model_calls or run.stage_counts.get(run.stage,0) >= run.stage_limits.get(run.stage,1):
            run.event('tool_denied'); return failure('已进入最终回答阶段，本次不再执行工具。')
        fingerprint = json.dumps([name, call['args']], sort_keys=True, ensure_ascii=False)
        # Serialize duplicate IDs even if a model issues parallel calls in one response.
        with self.cache_lock:
            if identity in self.completed:
                previous, result = self.completed[identity]
                if previous != fingerprint: return failure('重复工具调用标识的参数不一致，本次未执行。')
                run.event('tool_reused', name); return copy.deepcopy(result)
            if run.stage_tool_counts.get(run.stage,0)>=run.stage_tool_limits.get(run.stage,0):
                run.budget.failed_search=True;return failure('本阶段工具预算已用完，请依据已有资料回答。')
            try: run.budget.search_call()
            except BudgetExceeded:
                run.budget.failed_search = True; return failure('已达到本次工具次数上限，请依据已有资料回答。')
            run.stage_tool_counts[run.stage]=run.stage_tool_counts.get(run.stage,0)+1
            run.event('tool_started', name)
            try:
                result = handler(request)
                run.check()
                if not isinstance(result, ToolMessage): raise AgentError('只读工具返回格式无效。')
            except BaseException:
                run.event('tool_failed',name);raise
            content = result.content
            if isinstance(content,str) and len(content)>run.budget.limits.tool_result_chars and name=='web_search':
                try:
                    payload=json.loads(content)
                    if isinstance(payload,dict) and isinstance(payload.get('results'),list):
                        content=json.dumps(bounded_search_result(payload,run.budget.limits.tool_result_chars),ensure_ascii=False)
                        result=result.model_copy(update={'content':content})
                except (ValueError,TypeError):pass
            if not isinstance(content,str) or len(content) > run.budget.limits.tool_result_chars:
                result = result.model_copy(update={'content':json.dumps({'status':'truncated','notice':'工具结果超出资料预算，未传入可用内容；不能据此声称已核实事实。'}, ensure_ascii=False)})
            self.completed[identity] = (fingerprint, copy.deepcopy(result))
            run.event('tool_finished', name)
            return result
