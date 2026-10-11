"""Render an existing offline trace report; no Agent or external requests."""
import argparse
import html
import json
from pathlib import Path


def render(report):
    h = lambda value: html.escape(str(value))
    sections = []
    for case in report['cases']:
        requests = []
        for row in case['requests']:
            models = [e for e in row['events'] if e['kind'] == 'model_call']
            tools = [e for e in row['events'] if e['kind'] == 'tool_call']
            timeline = ''.join(f'<tr><td>{h(e["at_ms"])}</td><td>{h(e["kind"])}</td><td>{h(e.get("stage", ""))}</td><td>{h(e.get("fixture_id", ""))}</td></tr>' for e in row['events'])
            requests.append(f'<h3>{h(row["request_id"])} · {h(row["outcome"])}</h3><p class="meta">会话：{h(row["identity"]["session_alias"])}<br>模型调用 {len(models)} 次，工具调用 {len(tools)} 次，完成时刻 {h(row["finished_at_ms"])}ms（虚拟时间）<br>错误分类：{h(row.get("error_code") or "无")}；夹具问题：{h(row.get("fixture_error") or "无")}；注入错误：{h(", ".join(row.get("injected_errors", [])) or "无")}</p><pre>{h(row["text"] or "本请求没有生成回复。")}</pre><details><summary>查看事件顺序与未使用的模拟输入</summary><table><thead><tr><th>虚拟时刻/ms</th><th>事件</th><th>阶段</th><th>模拟输入</th></tr></thead><tbody>{timeline}</tbody></table><pre>{h(json.dumps(row["unused_fixtures"], ensure_ascii=False, indent=2))}</pre></details>')
        sections.append(f'<details class="case"><summary><b>{h(case["case_id"])}</b> {h(case["title"])} <span>{h(case["replay_status"])}</span></summary>{"".join(requests)}</details>')
    return '''<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>AI 离线回放报告</title><style>body{margin:0;background:#f5f7fb;color:#243746;font:15px/1.7 "Microsoft YaHei",sans-serif}main{max-width:1080px;padding:24px;margin:16px auto}h1{font-size:28px}h3{font-size:17px}.meta{color:#667085;font-size:14px}details.case{border:1px solid #dbe3ef;background:#fff;border-radius:10px;padding:15px 20px;margin:12px 0}summary{cursor:pointer}summary b{color:#426c96;margin-right:12px;font-size:14px}summary span{float:right;color:#667085}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fa;padding:16px;border-radius:8px;font-size:14px}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:7px;border-bottom:1px solid #e1e7ef}th{background:#edf1f7}</style><main><h1>AI 离线回放报告</h1>'''+f'<p>已选择 {report["selected_cases"]} 条，执行完成 {report["completed_cases"]} 条，夹具问题 {report["fixture_errors"]} 条。</p><p class="meta">执行的是实际 Agent 调用链，模型和工具返回使用固定模拟数据。本页没有评判回答质量，也没有调用线上模型或发送群消息。超时、限流和404等分类可能来自主动注入的测试错误。“completed”表示执行记录完整，不表示回答达标。</p>'+''.join(sections)+'</main></html>'


def main():
    parser = argparse.ArgumentParser(description='将离线回放报告转为本地阅读页。')
    parser.add_argument('report', type=Path); parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding='utf-8-sig'))
    if report.get('report_version') != '1.0': raise ValueError('不支持的回放报告版本。')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render(report), encoding='utf-8')
    print('阅读页已生成：' + str(args.output))


if __name__ == '__main__': main()
