"""Immutable offline baselines and comparisons; never infer quality or missing usage."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import re
from genshin_assistant.ai.evaluation.checks import read_json, validate_trace, fingerprint, STATUSES
from genshin_assistant.ai.evaluation.cases import _privacy_and_depth
from genshin_assistant.common.paths import PROJECT_ROOT, ASSETS

VERSION = '1.0'


def private_check(value):
    if any(i.code in ('sensitive_value', 'max_depth') for i in _privacy_and_depth(value)):
        raise ValueError('基线或对比输入包含敏感内容或过深结构，请先脱敏。')


def replay_metadata(entries, results, pipeline):
    package = Path(__file__).resolve().parents[1]
    paths = sorted(set(package.glob('*.py')) | set((package.parent/'tools').rglob('*.py')) |
                   set((package.parent/'presentation').glob('*.py')) | set(Path(__file__).parent.glob('*.py')))
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.relative_to(package.parent).as_posix().encode())
        digest.update(path.read_bytes())
    digest.update((ASSETS/'ai-evaluation-case.schema.json').read_bytes())
    revision = None; dirty = None
    try:
        revision = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=PROJECT_ROOT, capture_output=True,
                                  text=True, timeout=5, check=True).stdout.strip()
        dirty = bool(subprocess.run(['git', 'status', '--porcelain', '--untracked-files=normal', '--',
                                    'src', 'assets/ai-evaluation-case.schema.json', 'pyproject.toml'],
                                   cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=5, check=True).stdout.strip())
    except (OSError, subprocess.SubprocessError): pass
    manifests = []
    for root in {root for _, root in entries}:
        if (root/'manifest.json').exists():
            manifest = read_json(root/'manifest.json')
            version = manifest.get('corpus_version') if isinstance(manifest, dict) else None
            if isinstance(version, str): manifests.append(version)
    return {'source_revision': revision, 'source_dirty': dirty, 'implementation_sha256': digest.hexdigest(),
            'case_schema_versions': sorted({case['schema_version'] for case, _ in entries}),
            'corpus_versions': sorted(set(manifests)),
            'corpus_sha256': fingerprint({c['case_id']: c['case_fingerprint'] for c in results}),
            'model_configuration': {'answer': 'replay-answer', 'intent': 'replay-intent',
                                    'organize': 'replay-organize', 'format': None, 'pipeline': pipeline},
            'timing_kind': 'virtual', 'token_kind': 'fixture', 'transports': 'fixed_offline_fixtures'}


def integer(value):
    return type(value) is int and 0 <= value <= 10**12


def usage_valid(value):
    return isinstance(value, dict) and all(integer(value.get(k)) for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')) and value['total_tokens'] == value['prompt_tokens'] + value['completion_tokens']


def request_metrics(row):
    events = row['events']; observations = row.get('observations', [])
    calls = [e for e in events if e['kind'] == 'model_call']
    tools = [e for e in events if e['kind'] == 'tool_call']
    summaries = [e for e in events if e['kind'] == 'harness_summary']
    count_known = 'model_call' in observations and 'tool_call' in observations
    if summaries and (summaries[-1].get('model_calls') != len(calls) or summaries[-1].get('tool_calls') != len(tools)):
        count_known = False
    starts = [e['at_ms'] for e in events if e['kind'] == 'request_started' and integer(e.get('at_ms'))]
    finish = row.get('finished_at_ms')
    elapsed = finish - starts[0] if starts and integer(finish) and finish >= starts[0] else None
    usage_events = [e for e in events if e['kind'] == 'model_usage']
    # Match usage to the actual call, rather than counting unrelated or duplicate usage.
    known = []
    for call in calls:
        matches = [e for e in usage_events if e.get('fixture_id') == call.get('fixture_id') and e.get('stage') == call.get('stage')]
        if len(matches) == 1 and usage_valid(matches[0].get('usage')): known.append(matches[0]['usage'])
    complete = count_known and len(known) == len(calls) and len(usage_events) <= len(calls)
    return {'elapsed_ms': elapsed, 'timing_kind': 'virtual',
            'model_calls': len(calls) if count_known else None, 'tool_calls': len(tools) if count_known else None,
            'token_kind': 'fixture', 'usage_complete': complete,
            'reported_tokens': sum(u['total_tokens'] for u in known) if complete else None,
            'partial_reported_tokens': sum(u['total_tokens'] for u in known) if known else None,
            'usage_calls': len(known), 'stage_calls': dict(Counter(e.get('stage', 'unknown') for e in calls))}


def snapshot(replay_path, quality_path, *, label):
    if not isinstance(label, str) or not label.strip() or len(label) > 80: raise ValueError('基线名称需为1～80字。')
    replay = read_json(replay_path); quality = read_json(quality_path)
    private_check([label, replay, quality]); validate_trace(replay)
    if not isinstance(quality, dict) or quality.get('evaluation_version') != VERSION or quality.get('mode') != 'offline' or not isinstance(quality.get('cases'), list):
        raise ValueError('需要 A01-04 同版本离线质量检查报告。')
    quality_rows = {}
    for row in quality['cases']:
        if not isinstance(row, dict) or not isinstance(row.get('case_id'), str) or row['case_id'] in quality_rows:
            raise ValueError('质量报告的案例编号无效或重复。')
        quality_rows[row['case_id']] = row
    if set(quality_rows) != {c['case_id'] for c in replay['cases']}: raise ValueError('回放和质量报告必须包含相同案例。')
    cases = []
    for trace in replay['cases']:
        row = quality_rows[trace['case_id']]
        if row.get('trace_fingerprint') != fingerprint(trace): raise ValueError('质量结论与回放版本不一致，请重新检查。')
        if row.get('status') not in ('passed', 'failed', 'review') or not isinstance(row.get('checks'), list) or not row['checks']:
            raise ValueError('质量状态或检查项无效。')
        seen = set(); checks = []
        for check in row['checks']:
            if not isinstance(check, dict) or not isinstance(check.get('id'), str) or not isinstance(check.get('request_id'), str) or type(check.get('required')) is not bool or check.get('status') not in STATUSES:
                raise ValueError('质量检查项格式无效。')
            key = (check['id'], check['request_id'])
            if key in seen: raise ValueError('质量检查项重复。')
            seen.add(key)
            if check['id'] == '__binding': raise ValueError('案例已变化或回放缺少绑定，请重新回放。')
            checks.append({k: check.get(k) for k in ('id', 'request_id', 'kind', 'required', 'status', 'classification', 'reason')})
        required = [c['status'] for c in checks if c['required']]
        expected = 'failed' if 'failed' in required else 'review' if any(s != 'passed' for s in required) else 'passed'
        if row['status'] != expected: raise ValueError('案例质量状态与必填检查项不一致。')
        bound = trace.get('case_fingerprint')
        if not isinstance(bound, str) or len(bound) != 64: raise ValueError('回放缺少案例版本指纹。')
        cases.append({'case_id': trace['case_id'], 'title': row.get('title', trace['case_id']),
                      'case_fingerprint': bound, 'trace_fingerprint': row['trace_fingerprint'],
                      'status': row['status'], 'checks': checks,
                      'requests': [{'request_id': r['request_id'], 'outcome': r.get('outcome'),
                                    'error_code': r.get('error_code'), 'fixture_error': r.get('fixture_error'),
                                    'metrics': request_metrics(r)} for r in trace['requests']]})
    body = {'baseline_version': VERSION, 'mode': 'offline', 'label': label.strip(),
            'created_at': datetime.now(timezone.utc).isoformat(), 'metadata': replay.get('metadata', {}),
            'cases': cases, 'limitations': ['离线固定返回不代表真实模型回答质量。',
                       '耗时是虚拟调度时间，不能作为线上速度指标；token来自夹具，无返回则未知。',
                       '人工复核待填写项不算通过；指纹防止误用，不认证人为伪造的结论。']}
    return {**body, 'snapshot_sha256': fingerprint(body)}


def write_snapshot(path, value):
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents accidental replacement of a frozen baseline.
    with path.open('x', encoding='utf-8') as stream:
        stream.write(text)


def load_snapshot(path):
    value = read_json(path); private_check(value)
    if not isinstance(value, dict) or value.get('baseline_version') != VERSION or value.get('mode') != 'offline' or not isinstance(value.get('cases'), list):
        raise ValueError('不支持的基线格式或运行模式。')
    body = {k: v for k, v in value.items() if k != 'snapshot_sha256'}
    if value.get('snapshot_sha256') != fingerprint(body): raise ValueError('基线文件已改变，指纹不一致。')
    if not isinstance(value.get('label'), str) or not isinstance(value.get('metadata'), dict) or not isinstance(value.get('limitations'), list): raise ValueError('基线元数据无效。')
    ids = set()
    for row in value['cases']:
        if not isinstance(row, dict) or row.get('case_id') in ids or not isinstance(row.get('case_id'), str): raise ValueError('基线案例编号无效或重复。')
        ids.add(row['case_id'])
        if row.get('status') not in ('passed', 'failed', 'review') or not isinstance(row.get('requests'), list) or not isinstance(row.get('checks'), list): raise ValueError('基线案例格式无效。')
        if not isinstance(row.get('title'), str) or not isinstance(row.get('case_fingerprint'), str) or not re.fullmatch('[0-9a-f]{64}', row['case_fingerprint']): raise ValueError('基线案例版本无效。')
        check_ids = set()
        for check in row['checks']:
            if not isinstance(check, dict) or not all(isinstance(check.get(k), str) for k in ('id','request_id','kind','reason')) or type(check.get('required')) is not bool or check.get('status') not in STATUSES: raise ValueError('基线检查项无效。')
            key = (check['id'], check['request_id'])
            if key in check_ids: raise ValueError('基线检查项重复。')
            check_ids.add(key)
        required = [c['status'] for c in row['checks'] if c['required']]
        expected = 'failed' if 'failed' in required else 'review' if any(s != 'passed' for s in required) else 'passed'
        if not row['checks'] or row['status'] != expected: raise ValueError('基线质量状态与检查项不一致。')
        for request in row['requests']:
            if not isinstance(request, dict) or request.get('outcome') not in ('answer','fallback','error','fixture_error') or not isinstance(request.get('metrics'), dict): raise ValueError('基线请求或指标无效。')
            if any(k not in request or request[k] is not None and not isinstance(request[k], str) for k in ('error_code', 'fixture_error')): raise ValueError('基线异常分类无效。')
            metrics = request['metrics']
            if metrics.get('timing_kind') != 'virtual' or metrics.get('token_kind') != 'fixture': raise ValueError('指标不能混用真实测量和虚拟夹具。')
            for key in ('elapsed_ms','model_calls','tool_calls','reported_tokens'):
                if key not in metrics or metrics[key] is not None and not integer(metrics[key]): raise ValueError('基线指标须为非负整数或未知。')
        request_ids = [r.get('request_id') for r in row['requests'] if isinstance(r, dict)]
        if len(request_ids) != len(row['requests']) or not all(isinstance(r, str) for r in request_ids) or len(set(request_ids)) != len(request_ids): raise ValueError('基线请求编号无效或重复。')
    return value


def delta(before, after):
    return after - before if integer(before) and integer(after) else None


def compare(baseline_path, candidate_path):
    before = load_snapshot(baseline_path); after = load_snapshot(candidate_path)
    old = {c['case_id']: c for c in before['cases']}; new = {c['case_id']: c for c in after['cases']}
    rows = []; new_failures = []; improvements = []; incomplete = []; execution = []
    for case_id in sorted(old.keys() | new.keys()):
        a = old.get(case_id); b = new.get(case_id)
        reason = 'added_case' if a is None else 'removed_case' if b is None else 'case_changed' if a['case_fingerprint'] != b['case_fingerprint'] else None
        if not reason and {r['request_id'] for r in a['requests']} != {r['request_id'] for r in b['requests']}: reason = 'requests_changed'
        if reason:
            rows.append({'case_id': case_id, 'title': (b or a)['title'], 'comparable': False, 'reason': reason})
            incomplete.append({'case_id': case_id, 'reason': reason}); continue
        checks_a = {(c['id'], c['request_id']): c for c in a['checks']}
        checks_b = {(c['id'], c['request_id']): c for c in b['checks']}
        if checks_a.keys() != checks_b.keys() or any(checks_a[k]['kind'] != checks_b[k]['kind'] for k in checks_a):
            rows.append({'case_id': case_id, 'title': b['title'], 'comparable': False, 'reason': 'checks_changed'})
            incomplete.append({'case_id': case_id, 'reason': 'checks_changed'}); continue
        changes = []
        for key, check in checks_b.items():
            previous = checks_a[key]
            if previous['status'] != check['status']:
                change = {'case_id': case_id, 'check_id': key[0], 'request_id': key[1],
                          'before': previous['status'], 'after': check['status'],
                          'required': check['required'], 'classification': check['classification'], 'reason': check['reason']}
                changes.append(change)
                if check['status'] == 'failed': new_failures.append(change)
                elif previous['status'] == 'failed' and check['status'] == 'passed': improvements.append(change)
                elif previous['status'] in ('passed', 'failed') and check['status'] in ('review', 'not_observed'):
                    incomplete.append({**change, 'reason': 'review_lost'})
        requests = []
        old_requests = {r['request_id']: r for r in a['requests']}
        for current in b['requests']:
            previous = old_requests[current['request_id']]
            metrics_a = previous['metrics']; metrics_b = current['metrics']
            metrics = {key: {'before': metrics_a.get(key), 'after': metrics_b.get(key),
                            'delta': delta(metrics_a.get(key), metrics_b.get(key))}
                       for key in ('elapsed_ms', 'model_calls', 'tool_calls', 'reported_tokens')}
            requests.append({'request_id': current['request_id'], 'before_outcome': previous['outcome'],
                             'after_outcome': current['outcome'], 'before_error': previous['error_code'],
                             'after_error': current['error_code'], 'metrics': metrics})
            if previous['outcome'] == 'answer' and current['outcome'] != 'answer':
                execution.append({'case_id': case_id, 'request_id': current['request_id'],
                                  'before': previous['outcome'], 'after': current['outcome'], 'error_code': current['error_code']})
            if not previous['fixture_error'] and current['fixture_error']:
                incomplete.append({'case_id': case_id, 'request_id': current['request_id'], 'reason': 'fixture_error'})
        rows.append({'case_id': case_id, 'title': b['title'], 'comparable': True,
                     'before_status': a['status'], 'after_status': b['status'], 'changes': changes, 'requests': requests})
    summary = {'comparable_cases': sum(r['comparable'] for r in rows), 'incomparable_cases': sum(not r['comparable'] for r in rows),
               'new_failed_checks': len(new_failures), 'new_execution_failures': len(execution),
               'improved_checks': len(improvements), 'incomplete_items': len(incomplete),
               'before_quality': dict(Counter(c['status'] for c in before['cases'])),
               'after_quality': dict(Counter(c['status'] for c in after['cases']))}
    matched_requests = [request for row in rows if row['comparable'] for request in row['requests']]
    summary['metrics'] = {}
    for key in ('elapsed_ms', 'model_calls', 'tool_calls', 'reported_tokens'):
        totals = {}
        for side in ('before', 'after'):
            values = [r['metrics'][key][side] for r in matched_requests]
            totals[side] = sum(values) if values and all(integer(v) for v in values) else None
            totals[side + '_unknown_requests'] = sum(v is None for v in values)
        totals['delta'] = delta(totals['before'], totals['after'])
        summary['metrics'][key] = totals
    summary['matched_requests'] = len(matched_requests)
    return {'comparison_version': VERSION, 'mode': 'offline', 'before_label': before['label'], 'after_label': after['label'],
            'before_snapshot_sha256': before['snapshot_sha256'], 'after_snapshot_sha256': after['snapshot_sha256'],
            'before_metadata': before['metadata'], 'after_metadata': after['metadata'], 'summary': summary,
            'new_failures': new_failures, 'execution_regressions': execution, 'improvements': improvements, 'incomplete': incomplete, 'cases': rows,
            'limitations': before['limitations']}
