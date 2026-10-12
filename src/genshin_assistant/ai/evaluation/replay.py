"""Offline replay through the real client, Harness and LangGraph pipeline.

Run in a dedicated developer process: the network guard is process-wide.
Expectations are deliberately not consulted here; quality checks belong to A01-04.
"""
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
from datetime import datetime, timezone
import copy
import hashlib
import json
from pathlib import Path
import re
import tempfile
import threading
import time
from unittest.mock import patch

import requests

from genshin_assistant.ai.client import LLMClient, LLMError
from genshin_assistant.ai.context import ACTIVE_RUN, RunScope, BudgetExceeded, owner_key
from genshin_assistant.ai.harness import RunManager
from genshin_assistant.ai.vision import prepare_image
from genshin_assistant.tools.providers.search import SearchError, bilibili_target
from genshin_assistant.ai.evaluation.cases import load_case_document, case_fingerprint
from genshin_assistant.presentation.reply_layout import wants_image, plain_reply, render_reply

CURRENT = ContextVar('evaluation_request', default=None)
REPORT_VERSION = '1.0'


class FixtureFault(BaseException):
    """Escape business fallbacks rather than masquerade as a service failure."""
    def __init__(self, code):
        self.code = code


@contextmanager
def offline_network():
    def deny(*args, **kwargs):
        raise FixtureFault('network_prohibited')
    with ExitStack() as stack:
        for target in ('socket.create_connection', 'socket.socket.connect', 'socket.socket.connect_ex',
                       'socket.getaddrinfo', 'requests.sessions.Session.request', 'urllib.request.urlopen'):
            stack.enter_context(patch(target, side_effect=deny))
        class FixedDate(datetime):
            @classmethod
            def now(cls, tz=None):
                instant = cls(2026, 10, 11, 4, 0, tzinfo=timezone.utc)
                return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
        for target in ('genshin_assistant.ai.agent.datetime', 'genshin_assistant.tools.runtime.datetime'):
            stack.enter_context(patch(target, FixedDate))
        yield


class VirtualSchedule:
    """Advance virtual time only when every request yields or finishes."""
    def __init__(self, starts):
        self.condition = threading.Condition()
        self.states = {key: ['pending', start] for key, start in starts.items()}
        self.now = 0
        self.aborted = False

    def enter(self, key):
        with self.condition:
            self.condition.wait_for(lambda: self.states[key][0] == 'running' or self.aborted)
            if self.aborted: raise FixtureFault('scheduler_timeout')

    def delay(self, key, ms):
        if not ms: return
        with self.condition:
            self.states[key] = ['waiting', self.now + ms]
            self.condition.notify_all()
            self.condition.wait_for(lambda: self.states[key][0] == 'running' or self.aborted)
            if self.aborted: raise FixtureFault('scheduler_timeout')

    def done(self, key):
        with self.condition:
            self.states[key] = ['done', self.now]
            self.condition.notify_all()

    def drive(self):
        deadline = time.monotonic() + 20
        with self.condition:
            while any(state[0] != 'done' for state in self.states.values()):
                if time.monotonic() > deadline:
                    self.aborted = True; self.condition.notify_all()
                    raise FixtureFault('scheduler_timeout')
                if not any(state[0] == 'running' for state in self.states.values()):
                    self.now = min(state[1] for state in self.states.values() if state[0] in ('pending', 'waiting'))
                    for state in self.states.values():
                        if state[0] in ('pending', 'waiting') and state[1] <= self.now:
                            state[0] = 'running'
                    self.condition.notify_all()
                self.condition.wait(timeout=.05)


def digest(text, length=32):
    return hashlib.sha256(text.encode()).hexdigest()[:length]


def input_text(messages):
    rows = []
    for message in messages:
        content = message.get('content')
        if isinstance(content, list):
            content = '\n'.join(block.get('text', '') for block in content if block.get('type') == 'text')
        rows.append({'role': message['role'], 'text': content or ''})
    return rows


class RequestReplay:
    def __init__(self, key, request, identity, fixtures, schedule):
        self.key = key; self.request = request; self.identity = identity
        self.fixtures = fixtures; self.schedule = schedule
        self.used = {'models': set(), 'tools': set(), 'images': set()}
        self.events = []; self.sequence = 0; self.lock = threading.RLock()
        self.fault = None; self.injected_errors = []
        self.run = None

    def event(self, kind, **fields):
        with self.lock:
            self.sequence += 1
            self.events.append({'kind': kind, 'request_id': self.key, 'sequence': self.sequence,
                                'at_ms': self.schedule.now, **fields})

    def take(self, category, selector):
        with self.lock:
            ids = self.request[category[:-1] + '_fixture_ids']
            for fixture in self.fixtures[category]:
                if fixture['id'] in ids and fixture['id'] not in self.used[category] and selector(fixture):
                    self.used[category].add(fixture['id'])
                    return copy.deepcopy(fixture)
            self.fault = 'missing_' + category[:-1] + '_fixture'
            run = ACTIVE_RUN.get() or self.run
            self.event('fixture_missing', category=category, stage=run.stage if run else None)
            raise FixtureFault(self.fault)

    def finish_fixture(self, fixture):
        self.schedule.delay(self.key, fixture['delay_ms'])
        run = ACTIVE_RUN.get() or self.run
        if run: run.check()
        outcome = fixture['outcome']
        if outcome['type'] == 'error':
            self.injected_errors.append(outcome['code'])
        return outcome


class ReplayResponse:
    def __init__(self, value, status=200):
        self.value = value; self.status_code = status
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def iter_content(self, chunk_size):
        yield json.dumps(self.value, ensure_ascii=False).encode('utf-8')


class ReplayHTTP:
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def post(self, url, **kwargs):
        state = CURRENT.get(); run = ACTIVE_RUN.get()
        if state is None or run is None: raise FixtureFault('missing_request_context')
        fixture = state.take('models', lambda f: f['stage'] == run.stage)
        body = kwargs['json']
        state.event('model_call', stage=run.stage, fixture_id=fixture['id'],
                    model=body['model'],
                    messages=input_text(body['messages']),
                    image_count=sum(block.get('type') == 'image_url' for row in body['messages']
                                    if isinstance(row.get('content'), list) for block in row['content']))
        outcome = state.finish_fixture(fixture)
        if outcome['type'] == 'error':
            code = outcome['code']
            if code == 'timeout': raise requests.ReadTimeout('Synthetic timeout')
            if code == 'budget_exceeded': raise BudgetExceeded('Agent 执行超时，本次未自动重复调用。')
            statuses = {'rate_limit': 429, 'auth_failed': 401, 'model_not_found': 404}
            if code in statuses: return ReplayResponse({}, statuses[code])
            if code == 'malformed_response': return ReplayResponse({'invalid': True})
            raise LLMError('人工注入的服务失败。', code=code)
        value = outcome['value']
        # Explicit wire messages may include tool_calls for single-Agent cases.
        message = value.get('message') if isinstance(value.get('message'), dict) else {
            'content': value['text'] if isinstance(value.get('text'), str) else json.dumps(value, ensure_ascii=False)}
        usage = value.get('usage')
        state.event('model_usage', stage=run.stage, fixture_id=fixture['id'], usage=usage)
        response = {'choices': [{'message': message, 'finish_reason': value.get('finish_reason', 'stop')}]}
        if usage is not None: response['usage'] = usage
        return ReplayResponse(response)


class ReplaySearch:
    def search(self, query, max_results=5, **kwargs):
        state = CURRENT.get()
        if state is None: raise FixtureFault('missing_request_context')
        fixture = state.take('tools', lambda f: f['name'] == 'web_search')
        state.event('tool_call', stage=(ACTIVE_RUN.get() or state.run).stage, tool='web_search', fixture_id=fixture['id'],
                    arguments={'query': query, 'max_results': max_results}, fixture_arguments=fixture['arguments'])
        outcome = state.finish_fixture(fixture)
        if outcome['type'] == 'error':
            code = outcome['code']
            mapped = {'timeout': 'search_timeout', 'rate_limit': 'search_rate_limit', 'auth_failed': 'search_auth'}
            raise SearchError('Synthetic search failure', mapped.get(code, 'search_failed'), 429 if code == 'rate_limit' else None)
        return copy.deepcopy(outcome['value'])


class ReplayBilibili:
    def query(self, uid, **kwargs):
        state = CURRENT.get()
        if state is None: raise FixtureFault('missing_request_context')
        fixture = state.take('tools', lambda f: f['name'] == 'bilibili_account' and f['arguments'].get('uid') == uid)
        state.event('tool_call', stage=(ACTIVE_RUN.get() or state.run).stage, tool='bilibili_account', fixture_id=fixture['id'], arguments={'uid': uid})
        outcome = state.finish_fixture(fixture)
        if outcome['type'] == 'error':
            return {'status': 'failed', 'results': [], 'notice': '合成账号接口失败。'}
        value = copy.deepcopy(outcome['value'])
        # A01-02 uses the tool-facing view; adapt it to the provider-facing shape.
        if 'profile' not in value and value.get('name'):
            value['profile'] = {'uid': uid, 'name': value['name']}
        value.setdefault('recent_videos', {'status': value.get('recent_videos_status', 'unavailable'), 'items': []})
        value.setdefault('notice', '合成公开资料。')
        return value


class ReplayReader:
    def enrich(self, rows, **kwargs):
        # Reuse declared excerpts. Missing article text never falls back to HTTP.
        return copy.deepcopy(rows)


class ReplayManager(RunManager):
    def __init__(self, schedule):
        super().__init__(); self.schedule = schedule; self.request_runs = {}
    def begin(self, scope, tools, guard=None, limits=None):
        run = super().begin(scope, tools, guard, limits)
        state = CURRENT.get(); started = self.schedule.now
        state.run = run
        self.request_runs[state.key] = run
        def check():
            if self.schedule.now - started >= run.budget.limits.timeout * 1000:
                raise BudgetExceeded('Agent 执行超时，本次未自动重复调用。')
        run.budget.check = check
        return run


def standard_error(code, events):
    if code in ('model_timeout', 'search_timeout'): return 'timeout'
    if code in ('search_rate_limit', 'search_quota'): return 'rate_limit'
    if code == 'search_auth': return 'auth_failed'
    if code == 'invalid_response': return 'malformed_response'
    if code == 'http_error':
        status = next((event.get('http_status') for event in reversed(events) if event.get('http_status')), None)
        return {404: 'model_not_found', 429: 'rate_limit', 401: 'auth_failed', 403: 'auth_failed'}.get(status, 'tool_failed')
    return code or None


def replay_case(case, fixture_root, work_root, *, pipeline=True):
    bound_case = case_fingerprint(case, fixture_root)
    definitions = [('primary', case['identity'], case['request'], 0)]
    definitions += [(r['request_id'], r['identity'], r['request'], r['start_after_ms']) for r in case.get('concurrent_requests', [])]
    if len(definitions) > 8: raise ValueError('离线回放每例最多支持 8 个请求。')
    schedule = VirtualSchedule({key: start for key, _, _, start in definitions})
    manager = ReplayManager(schedule)
    group_client = LLMClient(work_root / 'group', session_factory=ReplayHTTP)
    agent = group_client.agent
    agent.manager = manager; agent.search = ReplaySearch(); agent.bilibili = ReplayBilibili(); agent.reader = ReplayReader()
    states = {key: RequestReplay(key, request, identity, case['fixtures'], schedule) for key, identity, request, _ in definitions}
    outputs = {}; clients = {}; seeded = set()
    config = {'base_url': 'https://example.test/v1', 'api_key': 'replay-model-placeholder',
              'model': 'replay-answer', 'intent_model': 'replay-intent', 'review_model': 'replay-organize',
              'remember': False, 'group_enabled': True, 'multi_agent_enabled': pipeline, 'web_enabled': True,
              'search_api_key': 'replay-search-placeholder', 'stream_enabled': False,
              'vision_mode': 'enabled', 'format_model': ''}
    for key, identity, request, _ in definitions:
        if identity['origin'] == 'qq_group': client = group_client
        else:
            client = LLMClient(work_root / key, session_factory=ReplayHTTP); client.agent = agent
            client.desktop_owner = owner_key(identity['user_alias'])
            client.desktop_session = digest(identity['session_alias'])
        clients[key] = client
    for client in set(clients.values()): client.configure(config)
    for key, identity, request, _ in definitions:
        client = clients[key]; state = states[key]
        scope_key = json.dumps([identity['group_alias'], identity['user_alias']], separators=(',', ':'))
        session_id = digest(identity['session_alias'])
        if identity['origin'] == 'qq_group':
            entry = client.sessions._entry(scope_key)
            if scope_key not in seeded:
                entry['id'] = session_id; entry['messages'] = copy.deepcopy(request['history']); seeded.add(scope_key)
            elif entry['id'] != session_id: raise ValueError('同一群用户的同时请求不能预置两个不同活动会话。')
            scope = RunScope('group', owner_key(scope_key), session_id)
        else: scope = RunScope('desktop', client.desktop_owner, client.desktop_session)
        # Rehydrate a previously confirmed public target from the declared history.
        for row in reversed(request['history']):
            found = re.search(r'(?:space\.bilibili\.com/|已确认[^\n]*?)([1-9]\d{0,15})(?!\d)', row['content'])
            if found:
                name = next((bilibili_target(r['content']) for r in request['history'] if r['role'] == 'user' and bilibili_target(r['content'])), '')
                agent.account_targets.put(scope, found[1], name); break

    def worker(key, identity, request, start):
        state = states[key]; token = CURRENT.set(state)
        result = None; fault = None; error_code = None; raised = False
        try:
            schedule.enter(key); state.event('request_started', **identity)
            client = clients[key]
            image_fixtures = [f for f in case['fixtures']['images'] if f['id'] in request['image_fixture_ids']]
            images = []
            for fixture in image_fixtures:
                images.append(prepare_image((fixture_root / fixture['path']).read_bytes()))
                state.used['images'].add(fixture['id'])
                state.event('image_input', fixture_id=fixture['id'])
            controls = [f for f in case['fixtures']['models'] if f['id'] in request['model_fixture_ids'] and f['outcome']['type'] == 'response' and 'supports_images' in f['outcome']['value']]
            if controls:
                supported = controls[0]['outcome']['value']['supports_images']
                if type(supported) is not bool: raise FixtureFault('invalid_capability_fixture')
                # Capability is a declared preflight setting, not a model call.
                state.used['models'].add(controls[0]['id'])
                state.event('capability', fixture_id=controls[0]['id'], supports_images=supported)
                if not supported:
                    client._require_vision({'vision_state': 'unsupported'})
            if identity['origin'] == 'qq_group':
                scope_key = json.dumps([identity['group_alias'], identity['user_alias']], separators=(',', ':'))
                result = client.group_chat_images(scope_key, request['prompt'], images) if images else client.group_chat(scope_key, request['prompt'])
            else:
                incoming = {'role': 'user', 'content': request['prompt']}
                if images: incoming['content'] = [{'type': 'text', 'text': request['prompt']}, *images]
                result = client.chat(copy.deepcopy(request['history']) + [incoming])
        except FixtureFault as exc: fault = exc.code
        except Exception as exc:
            raised = True
            run = manager.request_runs.get(key)
            record = next((r for r in manager.records if run and r['run_id'] == run.run_id), manager.summary(run) if run else {})
            code = record.get('failure_code') or record.get('error_code') or getattr(exc, 'code', 'execution_error')
            if isinstance(exc, BudgetExceeded) or state.injected_errors and state.injected_errors[-1] == 'budget_exceeded': code = 'budget_exceeded'
            error_code = standard_error(code, record.get('events', []))
            # The caller receives a normal local failure result; never send QQ.
            result = {'text': str(exc) if isinstance(exc, LLMError) else '离线执行未完成。', 'commit_allowed': False}
        finally:
            fault = fault or state.fault
            run = manager.request_runs.get(key)
            if run:
                record = manager.summary(run)
                code = record.get('failure_code')
                error_code = error_code or standard_error(code, record['events'])
                state.event('harness_summary', model_calls=record['model_calls'], tool_calls=record['tool_calls'],
                            stage_calls=record['stage_calls'], stage_tool_calls=record['stage_tool_calls'])
            if result:
                outcome = 'error' if raised else 'fallback' if result.get('commit_allowed') is False else 'answer'
                text = result.get('text', '')
                presentation = {'format': 'text', 'pages': 0}
                if identity['origin'] == 'qq_group' and wants_image(text):
                    try:
                        pages = render_reply(text)
                        if pages: presentation = {'format': 'image', 'pages': len(pages)}
                    except Exception: presentation['render_fallback'] = True
                state.event('presentation', **presentation)
                state.event('reply', text=result.get('text', ''), outcome=outcome, error_code=error_code)
            else: outcome = 'fixture_error'
            remaining = {category: [id for id in request[category[:-1] + '_fixture_ids'] if id not in state.used[category]] for category in state.used}
            outputs[key] = {'request_id': key, 'identity': identity, 'replay_status': 'fixture_error' if fault else 'completed',
                            'outcome': outcome, 'error_code': error_code, 'fixture_error': fault,
                            'text': result.get('text', '') if result else '', 'events': state.events,
                            'injected_errors': state.injected_errors,
                            'unused_fixtures': remaining, 'finished_at_ms': schedule.now}
            outputs[key]['observations'] = ['model_call', 'tool_call', 'reply', 'failure', 'session_inputs', 'presentation']
            CURRENT.reset(token); schedule.done(key)

    threads = [threading.Thread(target=worker, args=row, daemon=True) for row in definitions]
    for thread in threads: thread.start()
    try: schedule.drive()
    except FixtureFault:
        for thread in threads: thread.join(timeout=2)
        raise ValueError('回放调度未完成，请检查阶段或请求顺序。') from None
    for thread in threads: thread.join(timeout=2)
    rows = [outputs[key] for key, *_ in definitions]
    return {'case_id': case['case_id'], 'case_fingerprint': bound_case, 'title': case['title'], 'replay_status': 'completed' if all(r['replay_status'] == 'completed' for r in rows) else 'fixture_error',
            'retryable': any(r['replay_status'] != 'completed' or r['outcome'] != 'answer' for r in rows),
            'requests': rows, 'virtual_elapsed_ms': schedule.now}


def load_corpus(paths):
    entries = []; seen = set()
    for path in paths:
        document = load_case_document(path, check_files=True)
        if not document.valid: raise ValueError('案例格式或图片文件校验未通过。')
        for case in document.cases:
            if case['case_id'] in seen: raise ValueError('案例编号跨文件重复。')
            seen.add(case['case_id']); entries.append((case, Path(path).parent))
    return entries


def run_replay(paths, *, case_ids=None, previous=None, work_root, pipeline=True):
    entries = load_corpus(paths)
    selected = set(case_ids or [])
    if previous is not None:
        if Path(previous).stat().st_size > 8 * 1024 * 1024:
            raise ValueError('重跑报告超过 8 MiB 限制。')
        prior = json.loads(Path(previous).read_text(encoding='utf-8-sig'))
        if not isinstance(prior, dict) or prior.get('report_version') != REPORT_VERSION or not isinstance(prior.get('cases'), list):
            raise ValueError('失败重跑需要同版本的回放报告。')
        if any(not isinstance(row, dict) or not isinstance(row.get('case_id'), str) or type(row.get('retryable')) is not bool for row in prior['cases']):
            raise ValueError('重跑报告的案例列表无效。')
        selected = {row['case_id'] for row in prior['cases'] if row.get('retryable') is True}
    known = {case['case_id'] for case, _ in entries}
    if selected - known: raise ValueError('指定案例不在本次输入文件中。')
    if selected or previous is not None: entries = [(c, p) for c, p in entries if c['case_id'] in selected]
    results = []
    with offline_network():
        for case, root in entries:
            with tempfile.TemporaryDirectory(prefix='replay-', dir=work_root) as temporary:
                results.append(replay_case(case, root, Path(temporary), pipeline=pipeline))
    from genshin_assistant.ai.evaluation.baseline import replay_metadata
    return {'report_version': REPORT_VERSION, 'mode': 'offline', 'pipeline': pipeline, 'quality_checks_executed': False,
            'metadata': replay_metadata(entries, results, pipeline),
            'selected_cases': len(results), 'completed_cases': sum(r['replay_status'] == 'completed' for r in results),
            'fixture_errors': sum(r['replay_status'] != 'completed' for r in results),
            'retryable_cases': sum(r['retryable'] for r in results), 'cases': results}
