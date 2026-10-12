"""Shared strict validation for restored journals and diagnostic exports."""
import json
from genshin_assistant.common.paths import ASSETS

def validate(records, require_timings=False, require_usage=False, require_failures=False):
    from jsonschema import Draft202012Validator
    from genshin_assistant.ai.telemetry import KINDS
    schema=json.loads((ASSETS/'ai-request-trace.schema.json').read_text(encoding='utf-8'))
    errors=list(Draft202012Validator(schema).iter_errors(records))
    if errors:raise ValueError('请求记录结构、字段或脱敏标识无效。')
    seen=set();summaries=[]
    for record in records:
        request_id=record['request_id']
        if request_id in seen:raise ValueError('请求编号重复。')
        seen.add(request_id);previous=record['dropped_events'];elapsed=0
        if require_failures and record['trace_version']!='1.3':raise ValueError('旧记录没有新版失败归因。')
        if record['trace_version']=='1.3' and record['status']=='failed' and not record['failures']:raise ValueError('失败请求缺少失败归因。')
        for event in record['events']:
            if event['request_id']!=request_id or not event['stage_id'].startswith(request_id+':'+event['stage']+':') or event.get('call_id') and not event['call_id'].startswith(request_id+':'):
                raise ValueError('阶段或调用关联到了其他请求。')
            if event['sequence']!=previous+1 or event['elapsed_ms']<elapsed:raise ValueError('请求事件顺序不完整。')
            if event['kind'] not in KINDS:raise ValueError('记录含非固定事件类别。')
            previous=event['sequence'];elapsed=event['elapsed_ms']
        if record['status']!='active' and (not record['events'] or record['events'][-1]['kind']!='request_finished'):
            raise ValueError('请求缺少结束记录。')
        timings=record.get('timings')
        if require_timings and (record['trace_version'] not in ('1.1','1.2','1.3') or timings is None):raise ValueError('旧记录没有新版阶段耗时。')
        if timings:
            for name,metric in timings['metrics'].items():
                if metric['status']=='not_executed':
                    if metric['duration_ms'] is not None or metric['occurrences']!=0:raise ValueError('未执行阶段不能记录为零耗时。')
                elif metric['duration_ms'] is None or metric['occurrences']==0 or metric['duration_ms']>record['elapsed_ms']+1:
                    raise ValueError('阶段耗时与执行状态不一致。')
                if record['status']!='active' and metric['status']=='running':raise ValueError('请求结束后仍有计时中的阶段。')
            for name in ('first_model_content_ms','first_reply_ms','complete_reply_ms'):
                value=timings[name]
                if value is not None and value>record['elapsed_ms']:raise ValueError('回复时间点超过请求结束时间。')
            first,last=timings['first_reply_ms'],timings['complete_reply_ms']
            if last is not None and (first is None or last<first):raise ValueError('首条与完整回复的时间顺序不一致。')
        usage=record.get('usage')
        if require_usage and (record['trace_version'] not in ('1.2','1.3') or usage is None):raise ValueError('旧记录没有逐阶段用量。')
        if usage:
            from genshin_assistant.ai.usage import summarize,STAGES,TOKENS
            ids=[c['call_id'] for c in usage['calls']]
            if len(set(ids))!=len(ids) or any(not identity.startswith(request_id+':model:') for identity in ids):raise ValueError('模型用量调用编号重复或关联到其他请求。')
            if not record['dropped_events']:
                starts={e['call_id'] for e in record['events'] if e['kind']=='model_started' and 'call_id' in e}
                if any(identity not in starts for identity in ids):raise ValueError('用量明细缺少关联的模型调用事件。')
                if usage['tool_calls']!=sum(e['kind']=='tool_started' for e in record['events']):raise ValueError('实际工具次数与事件记录不一致。')
            for call in usage['calls']:
                if record['status']!='active' and call['status']=='running':raise ValueError('请求结束后仍有未完成的模型调用。')
                known=[call[k] for k in TOKENS[:3]]
                if all(n is not None for n in known) and known[0]+known[1]!=known[2]:raise ValueError('服务商用量合计不一致。')
                if call['reasoning_tokens'] is not None and call['output_tokens'] is not None and call['reasoning_tokens']>call['output_tokens']:raise ValueError('思考用量不能大于输出用量。')
                if call['usage_status']=='reported' and (not call['usage_final'] or any(n is None for n in known)):raise ValueError('完整用量缺少最终统计。')
                if call['usage_status']=='invalid' and any(n is not None for n in known):raise ValueError('无效用量不能作为已知数字。')
                if call['usage_status']=='missing' and any(n is not None for n in known):raise ValueError('未返回用量不能作为已知数字。')
            total_tools=sum(usage['stages'][s]['tool_calls'] for s in STAGES)
            expected=summarize(usage['calls'],total_tools)
            if any(usage[k]!=v for k,v in expected.items()):raise ValueError('请求用量汇总与逐次调用不一致。')
            for stage in STAGES:
                if usage['stages'][stage]!=summarize([c for c in usage['calls'] if c['stage']==stage],usage['stages'][stage]['tool_calls']):raise ValueError('阶段用量汇总与逐次调用不一致。')
        summaries.append({'request_id':request_id,'origin':record['origin'],'status':record['status'],
                          'error_code':record['error_code'],'events':len(record['events']),
                          'stages':sorted({e['stage'] for e in record['events']}),'dropped_events':record['dropped_events'],
                          'timings_available':timings is not None,'usage_available':usage is not None})
    return {'valid':True,'requests':len(records),'incomplete_requests':sum(r['dropped_events']>0 for r in records),
            'records':summaries}
