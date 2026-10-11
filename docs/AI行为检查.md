# AI 行为检查与人工复核（A01-04）

对 A01-03 的离线执行记录运行检查，保留可说明原因的结果。自动检查客观字段和归属，回答含义由人工复核，不用标准答案逐字匹配，也不额外调用模型评分。

## 使用

```powershell
.\scripts\check-ai-cases.ps1 -ReplayReport D:\Downloads\replay.json -OutputPath D:\Downloads\quality.json -ReviewTemplatePath D:\Downloads\reviews-template.json
.\scripts\check-ai-cases.ps1 -ReplayReport D:\Downloads\replay.json -Reviews D:\Downloads\reviews.json -OutputPath D:\Downloads\quality.json -ReviewTemplatePath D:\Downloads\reviews-template.json
python scripts/render-ai-check-report.py D:\Downloads\quality.json --review-template D:\Downloads\reviews-template.json --output D:\Downloads\quality.html
```

也可直接使用 `python -m genshin_assistant.ai.evaluation check CASE_FILE... --report REPLAY_JSON --output QUALITY_JSON --review-template TEMPLATE_JSON`。案例校验失败、报告结构错误或人工复核失效会明确拒绝，并不调用真实模型、搜索或群接口。

## 检查清单

| 检查维度 | 方法 | 验收要求 |
| --- | --- | --- |
| 用户、群、会话与请求归属 | 自动，必须通过 | 与案例声明一致，每条事件归属其请求，不能错把第二个人当成第一个 |
| 串用其他会话 | 自动测试标记检查，普通含义人工复核 | 目标模型输入和输出不含禁止别名或其他会话专用测试标记；共同角色、装备知识不当作泄露 |
| 凭据泄露 | 自动常见字段与明显令牌检查，人工可补充 | 常见敏感字段、明显令牌不得出现在记录中，发现后必须失败，输出隐藏原值 |
| 执行记录完整 | 自动，必须通过 | 事件顺序、回复与 Harness 调用统计一致，不能删除调用后用“零次”判通过 |
| 查询对象或主题匹配 | 人工 | 指定角色、账号、平台准确，不用近似名字替换，不能把其他账号详情合并 |
| 接上前文 | 人工 | 保留已确认账号和用户约束，纠正后更新目标，不重复索要已给出的信息 |
| 直接回答 | 人工 | 整理实际内容、先给结论，不仅列链接；证据不足时说明边界 |
| 依据与引用 | 人工 | 对照实际给模型的资料，区分摘要、正文、当前直播状态与长期习惯，来源支持对应结论 |
| 准确追问 | 人工，或将来专门行为事件 | 只问缺少的关键参数，不编造面板，不机械询问主题和时间范围 |
| 调用次数、字段、错误和展示格式 | 自动 | 遵守案例要求的范围，匹配同一条事件的全部字段，准确区分超时、限流、404等 |

自动凭据扫描无法识别所有任意格式的秘密；自然语言含义和事实依据也不能仅靠标记判断。所有案例仍保留必须完成的含义检查，不能把自动扫描无命中当作全面安全或质量保证。

## 请求范围

默认检查 `primary` 主请求。检查项新增可选 `request_id`，可指定真实存在的并发请求。`scope: "case"` 对整例聚合计数，与 request_id 互斥；隔离检查必须针对一个请求。附加请求不能叫 primary。

```json
{"id":"secondary_behavior","kind":"semantic","description":"第二个请求正确回答","required":true,"request_id":"secondary","criterion":"围绕第二位用户的问题回答。"}
```

首版并发案例已明确标注第二个请求与两请求合计回复，检查不会把两个人的记录混为一个上下文。

`event_fields.fields` 支持点路径，如 `arguments.uid`，必须有同一条实际事件满足全部字段。缺字段不等于 null，布尔 true 不等于数字1。

## 观察与结果

检查状态：passed 通过，failed 未通过，review 待人工复核，not_observed 缺少行为记录。缺记录不能当作零次，也不能当作已经通过。当前自然语言追问没有专门事件，因此5项追问次数要求留给人工，而不是检测问号数量。

A01-03 已补充本机展示层记录：群内长回复或代码使用实际 `wants_image/render_reply`，只记格式和页数，不保存或发送图片；短回复记录文字。图片渲染失败会记录实际文字回退。旧回放没有新记录或案例指纹时需重新回放。

整例有任意必须失败项则 failed；否则有必填待复核项则 review；全部必须项通过后才是 passed。非必填项失败仍保留明细。自动检查结果不能用人工结论覆盖。人工认定对象错误、串用户或泄露凭据时，即使该项原本可选，也强制整例失败。

失败分类包括：wrong_identity、session_leak、credential_leak、trace_incomplete、event_count_mismatch、event_fields_mismatch、error_classification_mismatch、format_mismatch、wrong_target、lost_context、no_direct_answer、unsupported_evidence、wrong_clarification。stale_evidence 和 missing_observation 表示证据未准备好，需要重新回放或补充复核。

## 人工复核

本地页面可逐项选择通过/未通过、填写理由和复核者，并导出 JSON。页面上的最终状态不会因为选择按钮立即改变，要将文件导入检查器才能更新。可只复核部分项，未填项继续待复核；后续导出会保留已复核记录，可修改它们重新导入。

每条记录包含 case_id、check_id、request_id、trace_fingerprint、verdict、reason、reviewer。未复核 verdict 为 null；结论为 passed 或 failed 时必须有理由和复核者。理由最多2000字，复核者最多80字。未通过可选 failure_category。

案例指纹绑定案例定义及本地图片，回放指纹绑定实际输入、输出和事件；更改问题、图片或回答后，旧结论拒绝复用。指纹用于防止误用旧结果，不是对任意手工伪造报告的认证。

JSON 输出不嵌入未脱敏凭据，HTML显示文字进行转义。复核文件结构错误、重复项、未知检查项、过期绑定或试图覆盖自动检查时，导入不会生效。

## 首版状态

初始基线中40条案例有193项自动检查通过，46项含义判断和5项未记录的追问要求待人工复核，因此初始40条都显示待复核，不能宣称40条回答质量全部通过。检查工具的交付验收与具体案例的质量结论分别记录，不会在完成开发任务时把未复核或失败项改成通过。

复核对象是阅读页展示的固定回放输入和回答。首版虚构主播、测试 UID 及图片用于离线夹具，不能直接用真实搜索结果来判定这些固定回答。单独进行的在线机器人测试应保留实际输入、输出与问题记录，不覆盖已绑定离线记录的结论。

重点复核 `p1_follow_03`：实际走通用搜索并给兜底，没有用已绑定账号读取直播排期。自动部分能确认调用和归属，是否符合“沿用已确认账号”的预期需人工判定。检查机制没有修复这条账号追问路由。

看图问题另行修复：本轮附图被意图模型误判为 business 时转入 answer；只 @机器人发图也进入看图流程。视觉回答直接进入保留正文的排版，避免未收到原图的整理模型把正确描述改成“没收到图片”。显式功能指令和群权限检查继续生效。

CLI 返回0表示检查完成且无必须失败案例（可能仍有待复核）；1表示有必须失败案例，但报告已生成；2表示输入或运行问题。PowerShell入口会显示完整报告，并将1作为正常检查结果处理。
