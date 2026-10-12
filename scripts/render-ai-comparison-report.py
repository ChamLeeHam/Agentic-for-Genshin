"""Readable baseline comparison with escaped local data; no network or inference."""
import argparse
import html
import json
from pathlib import Path

def render(report):
    h = lambda value: html.escape(str(value))
    fmt = lambda value: '未知' if value is None else h(value)
    status = {'passed':'通过', 'failed':'未通过', 'review':'待复核', 'not_observed':'未记录'}
    reasons = {'added_case':'新增案例', 'removed_case':'缺少案例', 'case_changed':'案例或夹具变化',
               'requests_changed':'请求列表变化', 'checks_changed':'检查项变化', 'review_lost':'原复核结论丢失', 'fixture_error':'夹具错误'}
    sections = []
    for case in report['cases']:
        if not case['comparable']:
            content=f'<p class="warn">不可比：{h(reasons.get(case["reason"],case["reason"]))}。请用相同案例重新回放。</p>'
        else:
            content=f'<p>质量：{h(status[case["before_status"]])} → {h(status[case["after_status"]])}</p>'
            changes=''.join(f'<li>{h(c["check_id"])} · {h(c["request_id"])}：{h(status[c["before"]])} → {h(status[c["after"]])}。{h(c["reason"])}</li>' for c in case['changes'])
            content += '<ul>'+changes+'</ul>' if changes else '<p class="muted">检查状态未变化，待复核项仍未通过。</p>'
            for request in case['requests']:
                rows=''.join(f'<tr><td>{label}</td><td>{fmt(request["metrics"][key]["before"])}</td><td>{fmt(request["metrics"][key]["after"])}</td><td>{fmt(request["metrics"][key]["delta"])}</td></tr>' for key,label in [('elapsed_ms','虚拟耗时/ms'),('model_calls','模型调用次数'),('tool_calls','工具调用次数'),('reported_tokens','夹具返回 token')])
                content += f'<h3>{h(request["request_id"])}</h3><p class="muted">执行结果：{h(request["before_outcome"])} → {h(request["after_outcome"])}。错误：{h(request["before_error"] or "无")} → {h(request["after_error"] or "无")}</p><table><tr><th>指标</th><th>基线</th><th>本次</th><th>本次减基线</th></tr>{rows}</table>'
        sections.append(f'<details class="case"><summary>{h(case["case_id"])} · {h(case["title"])}</summary>{content}</details>')
    failures=''.join(f'<li>{h(r["case_id"])} / {h(r["request_id"])} / {h(r["check_id"])}：{h(r["classification"] or "未分类")}。{h(r["reason"])}</li>' for r in report['new_failures'])
    pending=''.join(f'<li>{h(r["case_id"])}：{h(reasons.get(r["reason"],r["reason"]))}</li>' for r in report['incomplete'])
    execution=''.join(f'<li>{h(r["case_id"])} / {h(r["request_id"])}：{h(r["before"])} → {h(r["after"])}，{h(r["error_code"] or "未分类")}</li>' for r in report['execution_regressions'])
    summary=report['summary']
    totals=''.join(f'<tr><td>{label}</td><td>{fmt(summary["metrics"][key]["before"])}</td><td>{fmt(summary["metrics"][key]["after"])}</td><td>{fmt(summary["metrics"][key]["delta"])}</td><td>{summary["metrics"][key]["before_unknown_requests"]} / {summary["metrics"][key]["after_unknown_requests"]}</td></tr>' for key,label in [('elapsed_ms','请求虚拟耗时合计/ms'),('model_calls','模型调用次数合计'),('tool_calls','工具调用次数合计'),('reported_tokens','夹具返回 token 合计')])
    meta=''.join(f'<div><h3>{h(label)}</h3><pre>{h(json.dumps(report[key],ensure_ascii=False,indent=2))}</pre></div>' for key,label in [('before_metadata','基线运行版本与配置'),('after_metadata','本次运行版本与配置')])
    overview=f'<div class="card"><h2>同案例指标对比</h2><p class="muted">共 {summary["matched_requests"]} 个可比请求。未知项不会按零计入合计。并发请求耗时合计不等于整批运行耗时。</p><table><tr><th>指标</th><th>基线</th><th>本次</th><th>本次减基线</th><th>未知请求数（前/后）</th></tr>{totals}</table></div>'
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI 基线对比报告</title><style>body{margin:0;background:#f4f7fb;color:#243746;font:15px/1.7 "Microsoft YaHei",sans-serif}main{max-width:1080px;margin:24px auto;padding:20px}h1{font-size:28px}h3{font-size:16px}.muted{color:#64748b}.warn{color:#92400e}.case,.card{padding:16px 20px;margin:12px 0;background:white;border:1px solid #dce4ee;border-radius:10px}summary{cursor:pointer;font-weight:600}table{width:100%;border-collapse:collapse}td,th{padding:7px;border-bottom:1px solid #e2e8f0;text-align:left}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}.meta{display:grid;grid-template-columns:1fr 1fr;gap:20px}@media(max-width:650px){.meta{grid-template-columns:1fr}}</style><main><h1>AI 基线对比报告</h1>'''+f'<p>{h(report["before_label"])} → {h(report["after_label"])}</p><div class="card">可比 {summary["comparable_cases"]} 条，不可比 {summary["incomparable_cases"]} 条。新增检查失败 {summary["new_failed_checks"]} 项，新增执行异常 {summary["new_execution_failures"]} 项，确认改善 {summary["improved_checks"]} 项，待核对 {summary["incomplete_items"]} 项。<p class="muted">'+h(' '.join(report['limitations']))+'</p></div>'+overview+'<div class="card"><h2>新增失败</h2>'+('<ul>'+failures+'</ul>' if failures else '<p>未发现新增检查失败。这不表示待复核项已通过。</p>')+'<h2>新增执行异常</h2>'+('<ul>'+execution+'</ul>' if execution else '<p>未发现回答变为兜底、错误或夹具异常。</p>')+'<h2>待核对</h2>'+('<ul>'+pending+'</ul>' if pending else '<p>未发现版本不一致或结论丢失。</p>')+'</div><details class="card"><summary>运行版本和模型配置</summary><div class="meta">'+meta+'</div></details>'+''.join(sections)+'</main></html>'

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('report',type=Path);parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    from genshin_assistant.ai.evaluation.checks import read_json
    report=read_json(args.report)
    if report.get('comparison_version')!='1.0': raise ValueError('不支持的对比报告版本。')
    if args.output.resolve()==args.report.resolve(): raise ValueError('阅读页不能覆盖报告。')
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(render(report),encoding='utf-8')
    print('对比阅读页：'+str(args.output))

if __name__=='__main__':main()
