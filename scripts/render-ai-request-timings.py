"""Local, content-free timing reader. No remote assets, accounts or requests."""
import argparse
import html
import importlib.util
from pathlib import Path
from genshin_assistant.ai.evaluation.checks import read_json
from genshin_assistant.ai.failures import public_hint

LABELS={'queue_wait':'排队等待','execution':'实际执行','route':'指令路由','intent':'意图判断','answer':'回答生成',
        'research':'联网检索','organize':'内容整理','format':'模板排版','presentation':'回复排版',
        'model':'模型调用（与阶段重叠）','tools':'工具调用（与阶段重叠）','send':'回复发送'}
STATUS={'not_executed':'未执行','running':'计时中','completed':'已结束','interrupted':'中断，已记录部分耗时'}
EVENTS={'received':'收到请求','enqueued':'进入队列','dequeued':'工作线程取出','handling_started':'开始处理',
        'queue_deferred':'放回队列等待','routing_started':'开始路由','routing_finished':'路由结束',
        'stage_started':'阶段开始','stage_finished':'阶段结束','stage_failed':'阶段中断','model_started':'调用模型',
        'model_finished':'模型调用结束','model_failed':'模型调用中断','first_content':'模型首次返回正文',
        'tool_started':'调用工具','tool_finished':'工具调用结束','tool_failed':'工具调用中断',
        'reply_part_accepted':'接口接受一条回复','send_started':'开始发送','send_finished':'全部发送结束',
        'send_failed':'发送中断','request_finished':'请求结束'}


def usage_table(usage):
    if not usage:return '<h3>调用与用量</h3><p>这是旧版记录，没有逐阶段用量。新版提问后才会记录；旧数据不会补成零。</p>'
    tokens=lambda v:'未知' if v is None else str(v)
    rows=''.join('<tr><td>'+LABELS[s]+'</td><td>'+str(v['model_calls'])+'</td><td>'+str(v['tool_calls'])+'</td>'+''.join('<td>'+tokens(v[k])+'</td>' for k in ('input_tokens','output_tokens','reasoning_tokens','total_tokens'))+'</tr>' for s,v in usage['stages'].items())
    totals='<tr><th>整次请求</th><th>'+str(usage['model_calls'])+'</th><th>'+str(usage['tool_calls'])+'</th>'+''.join('<th>'+tokens(usage[k])+'</th>' for k in ('input_tokens','output_tokens','reasoning_tokens','total_tokens'))+'</tr>'
    table='<h3>调用与用量</h3><table><thead><tr><th>阶段</th><th>模型次数</th><th>工具次数</th><th>输入 token</th><th>输出 token</th><th>思考 token</th><th>合计 token</th></tr></thead><tbody>'+rows+totals+'</tbody></table>'
    if not usage['usage_complete']:table+='<p>部分调用没有完整的最终用量。已知合计小计：'+tokens(usage['known_tokens']['total_tokens'])+' token，不能当作整次请求的总用量。</p>'
    states={'running':'处理中','completed':'已返回','failed':'未完成'}
    reports={'reported':'已报告','partial':'部分用量','missing':'未返回','invalid':'无效'}
    reasons={'stop':'正常结束','length':'输出上限','tool_calls':'工具调用','content_filter':'内容过滤','unknown':'未知',None:'未返回'}
    modes={'sse':'流式','json':'一次返回','unknown':'未记录'}
    calls=''.join('<tr><td>'+str(n)+'</td><td>'+LABELS[c['stage']]+'</td><td>'+modes[c['transport']]+'</td><td>'+states[c['status']]+'</td>'+''.join('<td>'+tokens(c[k])+'</td>' for k in ('input_tokens','output_tokens','reasoning_tokens','total_tokens'))+'<td>'+reasons[c['finish_reason']]+'</td><td>'+reports[c['usage_status']]+'</td></tr>' for n,c in enumerate(usage['calls'],1))
    if calls:table+='<details open><summary>逐次模型调用</summary><table><thead><tr><th>次数</th><th>阶段</th><th>返回方式</th><th>状态</th><th>输入</th><th>输出</th><th>思考</th><th>合计</th><th>结束原因</th><th>用量</th></tr></thead><tbody>'+calls+'</tbody></table></details>'
    return table+'<p class="note">用量来自服务商返回。没有模型调用的阶段为零，缺失字段显示未知。思考 token 已包含在输出中，不重复相加。本页没有估算用量或计算费用。</p>'


def render(source, target, live=False, usage_focus=False):
    spec=importlib.util.spec_from_file_location('trace_validator',Path(__file__).with_name('validate-ai-request-traces.py'))
    checker=importlib.util.module_from_spec(spec);spec.loader.exec_module(checker)
    records=read_json(source);checker.validate(records)
    esc=lambda value:html.escape(str(value))
    seconds=lambda value:'未记录' if value is None else f'{value/1000:.3f} 秒'
    sections=[]
    for n,record in enumerate(records):
        timing=record.get('timings');body=''
        if timing:
            rows=''.join(f'<tr><td>{esc(LABELS[name])}</td><td>{esc(STATUS[value["status"]])}</td><td>{seconds(value["duration_ms"])}</td><td>{value["occurrences"]}</td></tr>' for name,value in timing['metrics'].items())
            body=f'<div class="times"><p>首条回复被接口接受：<strong>{seconds(timing["first_reply_ms"])}</strong></p><p>完整回复被接口接受：<strong>{seconds(timing["complete_reply_ms"])}</strong></p><p>模型首次返回正文：{seconds(timing["first_model_content_ms"])}</p></div><table><thead><tr><th>计时项目</th><th>状态</th><th>耗时</th><th>执行次数</th></tr></thead><tbody>{rows}</tbody></table>'
        else:body='<p>这是旧版记录，没有阶段耗时。重新打开新版软件并提问后，才会生成新的耗时记录。</p>'
        failures=record.get('failures')
        failure_body=''
        if failures:
            rows=''.join('<tr><td>'+esc(LABELS.get(f['stage'],f['stage']))+'</td><td>'+esc(public_hint(f['category']))+'</td><td>'+esc(f['category'])+'</td><td>'+str(f['retry_count'])+'</td><td>'+seconds(f['remaining_budget']['time_ms'])+'</td></tr>' for f in failures)
            failure_body='<h3>失败归因</h3><table><thead><tr><th>发生阶段</th><th>提示</th><th>类别</th><th>重试次数</th><th>当时剩余时间</th></tr></thead><tbody>'+rows+'</tbody></table><p class="note">这里保留发生过的失败。任务可能使用备用回复或继续完成；以请求状态判断最终结果。重试次数为实际记录，本版未自动重试。404 只能确定接口地址或模型不存在。</p>'
        body=failure_body+usage_table(record.get('usage'))+body
        events=''.join(f'<tr><td>{e["sequence"]}</td><td>{esc(LABELS.get(e["stage"],e["stage"]))}</td><td>{esc(EVENTS.get(e["kind"],e["kind"]))}</td><td>{seconds(e["elapsed_ms"])}</td><td>{seconds(e.get("duration_ms"))}</td></tr>' for e in record['events'])
        state={'completed':'已完成','failed':'失败','fallback':'备用回复','active':'处理中'}[record['status']]
        body+=f'<details><summary>展开事件明细（{len(record["events"])} 条）</summary><table><thead><tr><th>顺序</th><th>阶段</th><th>事件</th><th>距接收时间</th><th>本次区间耗时</th></tr></thead><tbody>{events}</tbody></table></details>'
        sections.append(f'<section><h2>请求 {n+1} · {state}</h2><p class="id">{esc(record["request_id"])}</p><p>总用时：{seconds(record["elapsed_ms"])}。截断事件：{record["dropped_events"]}。</p>{body}</section>')
    title=('当前软件调用与用量' if live else '本地模拟调用与用量') if usage_focus else '当前软件请求耗时' if live else '本地模拟请求耗时'
    note='这是本机记录的真实请求。' if live else '这是固定传输模拟数据，没有调用在线模型或发送 QQ 消息；不能用于判断模型真实速度。'
    page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+'</title><style>body{margin:0;background:#f3f6fa;color:#25364b;font:15px/1.7 "Microsoft YaHei",sans-serif}main{max-width:1100px;margin:auto;padding:32px 22px}h1{margin:0;font-size:28px}h2{font-size:21px}section{margin:24px 0;background:#fff;border:1px solid #dce4ee;border-radius:12px;padding:24px}.id{font:13px Consolas,monospace;overflow-wrap:anywhere;color:#586a80}.note{color:#586a80}.times{background:#edf4ff;border-radius:8px;padding:8px 18px}table{border-collapse:collapse;width:100%;margin:16px 0}td,th{text-align:left;padding:9px;border-bottom:1px solid #e2e8f0}th{background:#f6f8fb}details{margin-top:20px}summary{cursor:pointer;font-weight:bold}@media(max-width:600px){main{padding:20px 10px}section{padding:14px}td,th{padding:5px;font-size:12px}}</style><main>'
    page+=f'<h1>{title}</h1><p>{note}</p><p class="note">未执行用“未记录”显示，实际执行允许耗时为零。模型、工具与阶段耗时有重叠，不可全部相加。首条与完整回复时间表示发送接口确认，不是手机显示回执。事件时间点不是阶段耗时。</p>'+''.join(sections)+'</main></html>'
    Path(target).write_text(page,encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='生成匿名阶段耗时阅读页。')
    parser.add_argument('source',type=Path);parser.add_argument('target',type=Path);parser.add_argument('--live',action='store_true')
    parser.add_argument('--usage',action='store_true',help='将查看页标题设为调用与用量。')
    args=parser.parse_args()
    if args.source.resolve()==args.target.resolve():parser.error('阅读页不能覆盖记录。')
    render(args.source,args.target,args.live,args.usage)
