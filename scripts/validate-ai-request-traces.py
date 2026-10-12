"""Validate content-free request linkage; no account reads, requests or model calls."""
import argparse
import json
from pathlib import Path
from genshin_assistant.common.paths import ASSETS
from genshin_assistant.ai.telemetry import KINDS
from genshin_assistant.ai.evaluation.checks import read_json


def validate(records, require_timings=False):
    from jsonschema import Draft202012Validator
    schema=json.loads((ASSETS/'ai-request-trace.schema.json').read_text(encoding='utf-8'))
    errors=list(Draft202012Validator(schema).iter_errors(records))
    if errors:raise ValueError('请求记录结构、字段或脱敏标识无效。')
    seen=set();summaries=[]
    for record in records:
        request_id=record['request_id']
        if request_id in seen:raise ValueError('请求编号重复。')
        seen.add(request_id);previous=record['dropped_events'];elapsed=0
        for event in record['events']:
            if event['request_id']!=request_id or not event['stage_id'].startswith(request_id+':'+event['stage']+':') or event.get('call_id') and not event['call_id'].startswith(request_id+':'):
                raise ValueError('阶段或调用关联到了其他请求。')
            if event['sequence']!=previous+1 or event['elapsed_ms']<elapsed:raise ValueError('请求事件顺序不完整。')
            if event['kind'] not in KINDS:raise ValueError('记录含非固定事件类别。')
            previous=event['sequence'];elapsed=event['elapsed_ms']
        if record['status']!='active' and (not record['events'] or record['events'][-1]['kind']!='request_finished'):
            raise ValueError('请求缺少结束记录。')
        timings=record.get('timings')
        if require_timings and (record['trace_version']!='1.1' or timings is None):raise ValueError('旧记录没有新版阶段耗时。')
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
        summaries.append({'request_id':request_id,'origin':record['origin'],'status':record['status'],
                          'error_code':record['error_code'],'events':len(record['events']),
                          'stages':sorted({e['stage'] for e in record['events']}),'dropped_events':record['dropped_events'],
                          'timings_available':timings is not None})
    return {'valid':True,'requests':len(records),'incomplete_requests':sum(r['dropped_events']>0 for r in records),
            'records':summaries}


def main():
    parser=argparse.ArgumentParser(description='检查匿名请求编号和阶段关联。')
    parser.add_argument('journal',type=Path);parser.add_argument('--output',type=Path)
    parser.add_argument('--require-timings',action='store_true',help='要求每条记录包含新版阶段耗时。')
    args=parser.parse_args()
    if args.output and args.output.resolve()==args.journal.resolve():parser.error('校验报告不能覆盖请求记录。')
    try:report=validate(read_json(args.journal),args.require_timings)
    except (ValueError,OSError,ImportError):
        print('请求记录校验未通过，请检查文件结构、关联编号和开发环境依赖。');return 1
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f"请求关联校验通过：{report['requests']} 条；截断记录 {report['incomplete_requests']} 条。")
    return 0

if __name__=='__main__':raise SystemExit(main())
