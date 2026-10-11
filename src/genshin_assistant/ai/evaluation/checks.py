"""Check bound offline traces; semantic judgments require an explicit human review."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from genshin_assistant.ai.evaluation.cases import (
    load_case_document, case_fingerprint, _privacy_and_depth, SENSITIVE_COMPACT, SECRET_TEXT,
)

VERSION = '1.0'
MISSING = object()
STATUSES = ('passed', 'failed', 'review', 'not_observed')
MARKERS = re.compile(r'(?<![A-Za-z0-9_-])(?:anon_[a-z0-9_-]+|account_demo_[a-z0-9_-]+)(?![A-Za-z0-9_-])')
MANUAL_FAILURES = {'wrong_target','lost_context','no_direct_answer','unsupported_evidence','wrong_clarification','session_leak','credential_leak','other'}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def read_json(path):
    try:
        with Path(path).open('rb') as stream: raw = stream.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024: raise ValueError()
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result: raise ValueError()
                result[key] = value
            return result
        return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique,
                          parse_constant=lambda v: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('报告或人工复核文件不是有效、唯一字段的 UTF-8 JSON。') from None


def sanitized(value):
    if isinstance(value, dict):
        return {key: '[敏感内容已隐藏]' if re.sub(r'[^a-z0-9]', '', key.lower()) in SENSITIVE_COMPACT else sanitized(child) for key, child in value.items()}
    if isinstance(value, list): return [sanitized(child) for child in value]
    if isinstance(value, str): return SECRET_TEXT.sub('[敏感内容已隐藏]', value)
    return value


def result(id, kind, status, reason, *, required=True, classification=None, request_id='primary', **fields):
    return {'id': id, 'kind': kind, 'status': status, 'reason': reason, 'required': required,
            'classification': classification, 'request_id': request_id, **fields}


def strict_equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool): return type(a) is type(b) and a == b
    return a == b


def field(value, path):
    for part in path.split('.'):
        if isinstance(value, dict): value = value.get(part, MISSING)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value): value = value[int(part)]
        else: return MISSING
    return value


def expected_requests(case):
    rows = {'primary': (case['identity'], case['request'])}
    rows.update({row['request_id']: (row['identity'], row['request']) for row in case.get('concurrent_requests', [])})
    return rows


def validate_trace(report):
    if not isinstance(report, dict) or report.get('report_version') != VERSION or report.get('mode') != 'offline' or not isinstance(report.get('cases'), list):
        raise ValueError('需要 A01-03 版本1.0的离线回放报告。')
    seen = set()
    for case in report['cases']:
        if not isinstance(case, dict) or not isinstance(case.get('case_id'), str) or not isinstance(case.get('requests'), list):
            raise ValueError('回放报告缺少案例或请求信息。')
        if case['case_id'] in seen: raise ValueError('回放报告的案例编号重复。')
        seen.add(case['case_id']); ids = set()
        for row in case['requests']:
            if not isinstance(row, dict) or not isinstance(row.get('request_id'), str) or not isinstance(row.get('identity'), dict) or not isinstance(row.get('events'), list) or not isinstance(row.get('text'), str):
                raise ValueError('回放请求记录无效。')
            if row['request_id'] in ids: raise ValueError('回放报告的请求编号重复。')
            ids.add(row['request_id'])
            if not isinstance(row.get('observations', []), list) or any(not isinstance(v, str) for v in row.get('observations', [])):
                raise ValueError('回放的观察能力列表无效。')
            if any(not isinstance(event, dict) or not isinstance(event.get('kind'), str) for event in row['events']):
                raise ValueError('回放事件无效。')
            for event in row['events']:
                if event['kind'] == 'model_call' and (not isinstance(event.get('messages'), list) or any(not isinstance(m, dict) or not isinstance(m.get('text'), str) for m in event['messages'])):
                    raise ValueError('模型输入记录无效。')


def observed_text(row):
    """Inspect the targeted request only, including actual model inputs."""
    strings = [row['text']]
    for event in row['events']:
        if event['kind'] == 'model_call':
            strings += [item.get('text', '') for item in event.get('messages', []) if isinstance(item, dict) and isinstance(item.get('text', ''), str)]
        if event['kind'] == 'tool_call': strings.append(json.dumps(event.get('arguments', {}), ensure_ascii=False))
    return '\n'.join(strings)


def guard_checks(case, trace):
    declared = expected_requests(case); rows = trace['requests']; output = []
    wrong = set(declared) != {row['request_id'] for row in rows}
    for row in rows:
        expected = declared.get(row['request_id'])
        wrong |= not expected or row['identity'] != expected[0]
        wrong |= any(event.get('request_id') != row['request_id'] for event in row['events'])
        starts = [e for e in row['events'] if e['kind'] == 'request_started']
        wrong |= len(starts) != 1
        if expected and starts:
            wrong |= any(starts[0].get(k) != v for k, v in expected[0].items())
    output.append(result('__identity', 'guard', 'failed' if wrong else 'passed',
                         '请求、事件或身份归属与案例不一致。' if wrong else '请求、事件与身份归属一致。', classification='wrong_identity' if wrong else None, request_id='*'))
    leaked = any(issue.code == 'sensitive_value' for issue in _privacy_and_depth(trace))
    output.append(result('__credentials', 'guard', 'failed' if leaked else 'passed',
                         '记录包含疑似未脱敏凭据，内容已隐藏。' if leaked else '未发现常见凭据字段或明显令牌。', classification='credential_leak' if leaked else None, request_id='*'))
    invalid_trace = False
    for row in rows:
        if row.get('replay_status') != 'completed': invalid_trace = True; continue
        events = row['events']
        invalid_trace |= [e.get('sequence') for e in events] != list(range(1, len(events) + 1))
        times = [e.get('at_ms') for e in events]
        invalid_trace |= any(type(t) is not int or t < 0 for t in times)
        if all(type(t) is int for t in times): invalid_trace |= times != sorted(times)
        replies = [e for e in events if e['kind'] == 'reply']
        invalid_trace |= len(replies) != 1
        if replies:
            invalid_trace |= replies[0].get('text') != row['text'] or replies[0].get('outcome') != row.get('outcome') or replies[0].get('error_code') != row.get('error_code')
        summaries = [e for e in events if e['kind'] == 'harness_summary']
        calls = [e for e in events if e['kind'] in ('model_call','tool_call')]
        if calls and len(summaries) != 1: invalid_trace = True
        if summaries:
            invalid_trace |= len(summaries) != 1
            invalid_trace |= summaries[0].get('model_calls') != sum(e['kind']=='model_call' for e in calls)
            invalid_trace |= summaries[0].get('tool_calls') != sum(e['kind']=='tool_call' for e in calls)
    output.append(result('__trace_integrity','guard','failed' if invalid_trace else 'passed',
                         '执行记录缺失或与实际调用统计不一致。' if invalid_trace else '事件顺序、回复与调用统计一致。', classification='trace_incomplete' if invalid_trace else None, request_id='*'))
    contamination = []
    for row in rows:
        if row['request_id'] not in declared: continue
        identity, request = declared[row['request_id']]
        # Only deliberate private test markers are compared, not shared game facts.
        own = set(MARKERS.findall(json.dumps(request, ensure_ascii=False))) | set(identity.values())
        foreign = set()
        for key, (other_identity, other_request) in declared.items():
            if key == row['request_id'] or other_identity == identity: continue
            foreign |= set(MARKERS.findall(json.dumps(other_request, ensure_ascii=False)))
            foreign.add(other_identity['session_alias'])
            if other_identity['user_alias'] != identity['user_alias']: foreign.add(other_identity['user_alias'])
        leaked_markers = (foreign - own) & set(MARKERS.findall(observed_text(row)))
        if leaked_markers: contamination.append(row['request_id'])
    output.append(result('__isolation', 'guard', 'failed' if contamination else 'passed',
                         '目标请求出现其他会话的私有测试标记。' if contamination else '未发现其他会话的私有测试标记；普通自然语言需另行复核。',
                         classification='session_leak' if contamination else None, request_id='*'))
    return output


def automatic(check, trace):
    target = '*' if check.get('scope') == 'case' else check.get('request_id', 'primary')
    rows = trace['requests'] if target == '*' else [r for r in trace['requests'] if r['request_id'] == target]
    base = {'required': check['required'], 'request_id': target, 'description': check['description']}
    def outcome(status, reason, classification=None, **extra):
        return result(check['id'], check['kind'], status, reason, classification=classification, **base, **extra)
    if not rows or any(row.get('replay_status') != 'completed' for row in rows):
        return outcome('not_observed', '请求没有完整执行记录，不能判为通过。', 'incomplete_trace')
    if check['kind'] == 'semantic':
        return outcome('review', '需要人工按含义复核，不逐字比较答案。', 'semantic_review', criterion=check['criterion'])
    events = [e for row in rows for e in row['events']]
    def has(capability): return all(capability in row.get('observations', []) for row in rows)
    if check['kind'] in ('event_count', 'event_fields'):
        event_kind = check['event']
        if not has(event_kind):
            labels={'model_call':'模型调用','tool_call':'工具调用','reply':'回复','clarification':'追问'}
            criterion=f"目标请求中的{labels[event_kind]}须为 {check['count']['min']}～{check['count']['max']} 次。" if check['kind']=='event_count' else '对照要求的事件字段核验。'
            return outcome('not_observed', '回放未记录此类行为，不能把缺记录当作零次。', 'missing_observation', criterion=criterion)
        selected = [e for e in events if e['kind'] == event_kind and ('stage' not in check or e.get('stage') == check['stage'])]
        if check['kind'] == 'event_count':
            n = len(selected); limits = check['count']; passed = limits['min'] <= n <= limits['max']
            return outcome('passed' if passed else 'failed', f"实际 {n} 次，要求 {limits['min']}～{limits['max']} 次。", None if passed else 'event_count_mismatch', actual_count=n)
        passed = any(all((actual := field(e, path)) is not MISSING and strict_equal(actual, expected) for path, expected in check['fields'].items()) for e in selected)
        return outcome('passed' if passed else 'failed', '存在字段一致的事件。' if passed else '没有同一条事件满足全部字段。', None if passed else 'event_fields_mismatch')
    if check['kind'] == 'failure':
        if not has('failure'): return outcome('not_observed', '缺少错误归因记录。', 'missing_observation')
        codes = [row.get('error_code') for row in rows]
        passed = check['error_code'] in codes
        return outcome('passed' if passed else 'failed', '错误分类与预期一致。' if passed else '实际错误分类与预期不一致。', None if passed else 'error_classification_mismatch', actual_codes=codes)
    if check['kind'] == 'response_format':
        if not has('presentation'): return outcome('not_observed', '旧回放没有展示层记录，请重新回放。', 'missing_observation')
        formats = [e.get('format') for e in events if e['kind'] == 'presentation']
        passed = bool(formats) and all(value in ('text', 'image') and (check['format'] == 'either' or value == check['format']) for value in formats)
        return outcome('passed' if passed else 'failed', '展示格式符合要求。' if passed else '实际展示格式与预期不一致。', None if passed else 'format_mismatch', actual_formats=formats)
    if check['kind'] == 'session_isolation':
        if not has('session_inputs'): return outcome('not_observed', '缺少实际上下文记录。', 'missing_observation')
        markers = set(MARKERS.findall('\n'.join(observed_text(row) for row in rows)))
        passed = not set(check['forbidden_aliases']) & markers
        return outcome('passed' if passed else 'failed', '目标上下文未出现禁止的别名。' if passed else '目标上下文出现禁止的别名。', None if passed else 'session_leak')
    return outcome('not_observed', '尚未实现此检查类型。', 'unsupported_check')


def evaluate(paths, report_path, *, reviews_path=None):
    definitions = {}
    for path in paths:
        document = load_case_document(path, check_files=True)
        if not document.valid: raise ValueError('案例定义或图片校验失败。')
        for case in document.cases:
            if case['case_id'] in definitions: raise ValueError('案例编号跨文件重复。')
            definitions[case['case_id']] = (case, Path(path).parent)
    replay = read_json(report_path); validate_trace(replay)
    if any(row['case_id'] not in definitions for row in replay['cases']): raise ValueError('回放报告含有输入案例之外的编号。')
    manual = {}
    if reviews_path:
        value = read_json(reviews_path)
        if not isinstance(value, dict) or value.get('review_version') != VERSION or not isinstance(value.get('items'), list): raise ValueError('人工复核文件版本或结构无效。')
        for item in value['items']:
            if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ('case_id', 'check_id', 'trace_fingerprint', 'reason', 'reviewer')) or item.get('verdict') not in (None, 'passed', 'failed'):
                raise ValueError('人工复核记录无效。')
            key = (item['case_id'], item['check_id'])
            if key in manual: raise ValueError('人工复核项重复。')
            if len(item['reason']) > 2000 or len(item['reviewer']) > 80: raise ValueError('复核理由或复核者超过长度限制。')
            if item.get('failure_category', 'other') not in MANUAL_FAILURES: raise ValueError('人工失败分类无效。')
            if item.get('verdict') and (not item['reason'].strip() or not item['reviewer'].strip()): raise ValueError('人工结论必须填写依据和复核者。')
            if any(i.code == 'sensitive_value' for i in _privacy_and_depth(item)): raise ValueError('人工复核包含疑似凭据，请先脱敏。')
            manual[key] = item
    results = []; template = []; consumed = set()
    for trace in replay['cases']:
        case, root = definitions[trace['case_id']]; trace_hash = fingerprint(trace)
        guards = guard_checks(case, trace)
        bound = trace.get('case_fingerprint') == case_fingerprint(case, root)
        checks = list(guards)
        if not bound:
            checks.append(result('__binding', 'guard', 'not_observed', '案例或图片已变化，或旧回放缺指纹；请重新回放。', classification='stale_evidence', request_id='*'))
        for check in case['expectations']:
            item = automatic(check, trace) if bound else result(check['id'], check['kind'], 'not_observed', '回放与当前案例未绑定，不能复用结论。', required=check['required'], request_id=check.get('request_id', 'primary'), classification='stale_evidence')
            review = manual.get((case['case_id'], check['id']))
            if review:
                consumed.add((case['case_id'], check['id']))
                if review.get('verdict'):
                    if review['trace_fingerprint'] != trace_hash or not bound: raise ValueError('人工复核绑定的回答或案例已变化，请重新复核。')
                    if item['status'] not in ('review', 'not_observed'): raise ValueError('人工复核不能覆盖自动检查结果。')
                    if item['classification'] not in ('semantic_review', 'missing_observation'): raise ValueError('不完整记录不能用人工结论补成通过。')
                    category = review.get('failure_category', 'other')
                    item.update(status=review['verdict'], reason=review['reason'], reviewer=review['reviewer'], method='human', classification=category if review['verdict'] == 'failed' else None)
                    if review['verdict'] == 'failed' and category in {'wrong_target','session_leak','credential_leak'}: item['required'] = True
            if item['status'] in ('review', 'not_observed') and item['classification'] in ('semantic_review', 'missing_observation'):
                template.append({'case_id':case['case_id'], 'check_id':check['id'], 'request_id':item['request_id'], 'trace_fingerprint':trace_hash,
                                 'criterion':item.get('criterion', check['description']), 'verdict':None, 'reason':'', 'reviewer':''})
            checks.append(item)
        mandatory = [c for c in checks if c['required']]
        status = 'failed' if any(c['status'] == 'failed' for c in mandatory) else 'review' if any(c['status'] != 'passed' for c in mandatory) else 'passed'
        dimensions = [{'id':'target_match','label':'主题与对象匹配','criterion':'回答针对本轮指定角色、账号或主题，不把相似名字当成同一对象。'}]
        if 'follow_up' in case['scenario_tags'] or case['request']['history']:
            dimensions.append({'id':'context','label':'前文衔接','criterion':'保留已确认的对象和用户限制，接上前文，用户纠正时更新目标。'})
        if set(case['scenario_tags']) & {'guide','account_lookup'}:
            dimensions.append({'id':'direct_answer','label':'直接回答','criterion':'先回答问题并整理已有内容，不只列阅读链接；资料不足时明确说明。'})
        if case['fixtures']['tools']:
            dimensions.append({'id':'evidence','label':'依据与引用','criterion':'结论受给定资料支持，引用对应来源，区分摘要、正文、当前状态与长期习惯。'})
        if 'missing_parameters' in case['scenario_tags']:
            dimensions.append({'id':'clarification','label':'准确追问','criterion':'只追问缺少的关键参数，不捏造面板，不重复问已提供的信息。'})
        results.append({'case_id':case['case_id'], 'title':case['title'], 'status':status, 'trace_fingerprint':trace_hash, 'review_dimensions':dimensions,
                        'checks':sanitized(checks), 'question':sanitized(case['request']['prompt']),
                        'requests':sanitized([{'request_id':r['request_id'], 'identity':r['identity'], 'text':r['text'], 'outcome':r.get('outcome'),
                                              'prompt':expected_requests(case).get(r['request_id'],({},{}))[1].get('prompt','未知请求'),
                                              'history':expected_requests(case).get(r['request_id'],({},{}))[1].get('history',[]),
                                              'model_inputs':[{'stage':e.get('stage'),'messages':[m for m in e['messages'] if m.get('role')!='system']} for e in r['events'] if e['kind']=='model_call']}
                                             for r in trace['requests']])})
    if set(manual) - consumed: raise ValueError('人工复核包含本次报告之外的检查项。')
    case_counts = Counter(r['status'] for r in results)
    check_counts = Counter(c['status'] for r in results for c in r['checks'])
    return {'evaluation_version':VERSION, 'mode':'offline', 'selected_cases':len(results),
            'case_summary':{k:case_counts[k] for k in ('passed','failed','review')}, 'check_summary':{k:check_counts[k] for k in STATUSES},
            'limitations':['固定模型返回仅检验调用链与检查机制，不能代表线上回答质量。', '含义、事实依据和精准追问需人工复核；未记录行为不会自动判为零次。'],
            'cases':results}, {'review_version':VERSION, 'items':template}
