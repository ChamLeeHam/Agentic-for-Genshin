"""Local, editable human-review page. No network and no auto semantic grading."""
import argparse
import html
import json
from pathlib import Path

STATUS = {'passed':'通过','failed':'未通过','review':'待人工复核','not_observed':'未记录，待复核'}
FAILURES = {'other':'其他','wrong_target':'对象错误','lost_context':'丢失前文','no_direct_answer':'没有直接回答','unsupported_evidence':'依据不支持结论','wrong_clarification':'追问不准确','session_leak':'串用他人信息','credential_leak':'凭据泄露'}
GUARDS = {'__identity':'用户与会话归属','__credentials':'凭据检查','__trace_integrity':'执行记录完整性','__isolation':'会话隔离','__binding':'案例与回答版本一致'}
REQUESTS = {'primary':'主请求','secondary':'附加请求','*':'整条案例'}


def render(report, template):
    h=lambda v:html.escape(str(v))
    editable = list(template['items'])
    # Retain reviewed items in a later export so partial reviews are cumulative.
    for case in report['cases']:
        for check in case['checks']:
            if check.get('method') == 'human':
                editable.append({'case_id':case['case_id'],'check_id':check['id'],'request_id':check['request_id'],
                                 'trace_fingerprint':case['trace_fingerprint'],'criterion':check.get('criterion',check.get('description','')),
                                 'verdict':check['status'],'reason':check['reason'],'reviewer':check['reviewer'],
                                 'failure_category':check.get('classification') or 'other'})
    positions={(i['case_id'],i['check_id']):n for n,i in enumerate(editable)}
    blocks=[]
    for case in report['cases']:
        answers=''.join(f'<h3>{h(REQUESTS.get(r["request_id"],r["request_id"]))}</h3><p><b>问题：</b>{h(r["prompt"])}</p><pre>{h(r["text"] or "没有回复")}</pre><details><summary>查看前文和实际模型输入</summary><pre>{h(json.dumps({"history":r["history"],"model_inputs":r["model_inputs"]},ensure_ascii=False,indent=2))}</pre></details>' for r in case['requests'])
        dimensions='<ul>'+''.join(f'<li><b>{h(d["label"])}</b>：{h(d["criterion"])}</li>' for d in case['review_dimensions'])+'</ul>'
        checks=[]
        for check in case['checks']:
            key=(case['case_id'],check['id']);form=''
            if key in positions:
                index=positions[key];item=editable[index]
                options=''.join(f'<option value="{value}"'+(' selected' if item.get('verdict')==value or value=='' and item.get('verdict') is None else '')+f'>{label}</option>' for value,label in [('', '尚未复核'),('passed','通过'),('failed','未通过')])
                categories=''.join(f'<option value="{value}"'+(' selected' if item.get('failure_category','other')==value else '')+f'>{label}</option>' for value,label in FAILURES.items())
                form=f'<div class="editor" data-index="{index}"><label>人工结论 <select class="verdict">{options}</select></label><label>未通过的分类 <select class="category">{categories}</select></label><label class="reason-label">复核理由<textarea class="reason" rows="2" placeholder="说明为什么符合或不符合预期">{h(item["reason"])}</textarea></label></div>'
            label=GUARDS.get(check['id'],check.get('description',check['id']))
            checks.append(f'<div class="check"><b>{h(label)}</b> <span class="badge {h(check["status"])}">{STATUS[check["status"]]}</span><p class="small">归属：{h(REQUESTS.get(check["request_id"],check["request_id"]))}；{h(check["reason"])}</p>'+ (f'<p>{h(check["criterion"])}</p>' if check.get('criterion') else '')+form+'</div>')
        blocks.append(f'<details class="case" data-status="{h(case["status"])}"><summary><b>{h(case["case_id"])}</b> {h(case["title"])} <span class="badge {h(case["status"])}">{STATUS[case["status"]]}</span></summary>{answers}<details><summary>本例复核清单</summary>{dimensions}</details>{"".join(checks)}</details>')
    counts=report['case_summary'];checks=report['check_summary']
    payload=json.dumps({'review_version':'1.0','items':editable},ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    head='''<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI 行为检查与人工复核</title><style>body{margin:0;background:#f5f7fb;color:#243746;font:15px/1.7 "Microsoft YaHei",sans-serif}main{max-width:1080px;padding:24px;margin:12px auto}h1{font-size:27px}h3{font-size:17px}.toolbar{position:sticky;top:0;background:#f5f7fb;padding:12px 0;z-index:2;display:flex;gap:12px;flex-wrap:wrap;align-items:center}button,select,input{font:inherit;padding:7px 12px;border:1px solid #bfcbdc;border-radius:7px;background:white}button{cursor:pointer;color:#235fa4}.case{border:1px solid #dbe3ef;background:#fff;border-radius:10px;padding:16px 20px;margin:12px 0}summary{cursor:pointer}summary>b{color:#426c96;font-size:14px;margin-right:10px}.badge{display:inline-block;font-size:13px;border-radius:4px;padding:1px 7px}.passed{background:#e7f2eb;color:#24613d}.failed{background:#fce9e8;color:#973631}.review,.not_observed{background:#fff1cf;color:#75551d}summary>.badge{float:right}.small{font-size:13px;color:#667085}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fa;padding:15px;border-radius:8px}.check{border-top:1px solid #e5ebf3;padding:16px 0}.editor{background:#fafbfd;border:1px solid #e2e8f1;padding:12px;display:flex;gap:12px;flex-wrap:wrap}.reason-label{width:100%}textarea{box-sizing:border-box;width:100%;font:inherit;padding:9px;border:1px solid #bfcbdc;border-radius:6px}.notice{padding:12px;background:#eef3fa;border-radius:8px}#message{color:#9a4b18}li{margin:6px 0}</style><main><h1>AI 行为检查与人工复核</h1>'''
    stats=f'<p>案例 {report["selected_cases"]} 条：通过 {counts["passed"]}，未通过 {counts["failed"]}，待复核 {counts["review"]}。</p><p class="small">检查项：自动或人工通过 {checks["passed"]}，未通过 {checks["failed"]}，待判断 {checks["review"]+checks["not_observed"]}。</p>'
    instructions='''<p class="notice">含义判断由你逐项复核。选择结论并填写理由后，点“导出人工复核文件”，再运行“导入人工复核.cmd”选择该文件，报告才会更新。串用户、对象错误或凭据泄露会强制判为未通过。固定模拟回答不能代表线上模型质量。</p><div class="toolbar"><label>复核者 <input id="reviewer" placeholder="填写称呼或匿名标识"></label><button id="export">导出人工复核文件</button><label>显示 <select id="filter"><option value="all">全部案例</option><option value="review">待复核</option><option value="failed">未通过</option><option value="passed">通过</option></select></label></div><p id="message" role="status"></p>'''
    script='''<script>
const original=JSON.parse(document.getElementById('review-data').textContent);
document.getElementById('filter').addEventListener('change',e=>{document.querySelectorAll('.case').forEach(c=>{c.hidden=e.target.value!=='all'&&c.dataset.status!==e.target.value;});});
document.getElementById('export').addEventListener('click',()=>{
 const data=JSON.parse(JSON.stringify(original));const reviewer=document.getElementById('reviewer').value.trim();const message=document.getElementById('message');let count=0;
 for(const editor of document.querySelectorAll('.editor')){
  const index=Number(editor.dataset.index);const item=data.items[index];const previous=original.items[index];
  const verdict=editor.querySelector('.verdict').value||null;const reason=editor.querySelector('.reason').value.trim();const category=editor.querySelector('.category').value;
  const changed=verdict!==previous.verdict||reason!==previous.reason||category!==(previous.failure_category||'other');
  if(verdict&&(!reason||(changed&&!reviewer))){message.textContent='已选结论的项目需要复核理由；新增或修改结论还需填写复核者。';editor.closest('.case').open=true;editor.querySelector('.reason').focus();return;}
  item.verdict=verdict;item.reason=reason;item.failure_category=category;if(changed)item.reviewer=reviewer;
  if(verdict)count++;
 }
 if(!count){message.textContent='尚未填写任何复核结论。';return;}
 const blob=new Blob([JSON.stringify(data,null,2)+'\\n'],{type:'application/json;charset=utf-8'});const link=document.createElement('a');const url=URL.createObjectURL(blob);link.href=url;link.download='人工复核.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),10000);message.textContent='已导出。请运行“导入人工复核.cmd”选择刚保存的 JSON 文件。当前页面的检查状态尚未更新。';
});
</script>'''
    return head+stats+instructions+''.join(blocks)+f'<script id="review-data" type="application/json">{payload}</script>'+script+'</main></html>'


def main():
    parser=argparse.ArgumentParser(description='生成本地行为检查与人工复核页。')
    parser.add_argument('report',type=Path);parser.add_argument('--review-template',required=True,type=Path);parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args();report=json.loads(args.report.read_text('utf-8-sig'));template=json.loads(args.review_template.read_text('utf-8-sig'))
    if report.get('evaluation_version')!='1.0' or template.get('review_version')!='1.0':raise ValueError('不支持的报告版本。')
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(render(report,template),encoding='utf-8')
    print('人工复核页已生成：'+str(args.output))


if __name__=='__main__':main()
