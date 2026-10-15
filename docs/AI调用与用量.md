# AI 调用与用量（A02-03）

请求记录升级为 `trace_version: "1.2"`，在阶段耗时之外新增 `usage`。原有 1.0、1.1 记录仍能校验，但不能补出逐次用量。`ai_runs.requests` 返回这些记录，运行摘要与聊天结果也包含用量汇总。

## 统计口径

- 模型次数在即将发出 HTTP 请求时记录。连接失败和 HTTP 错误也计为一次已尝试请求；预算或权限在发请求前拒绝时不计。合成的检索交接消息、程序排版和工具缓存不会增加模型次数。
- 每次记录本机生成的调用编号、固定阶段、实际响应方式、响应处理状态、服务商返回的结束原因、输入、输出、合计和可获取的思考 token。没有保存模型名、问题、回答、思考正文、响应原文或密钥。
- 工具次数对应实际进入调用的工具。包含工具失败；在调用前拒绝或复用已完成结果不计。预算内部保留的次数只是额度占用，不是对外显示的实际调用数。
- 所有 token 必须是服务商提供的非负整数。布尔、负数、超大值和输入输出与合计不一致的数字不能作为已知用量。缺失字段是 `null`，不会依据字符数、配置的输出上限或其他字段推算。
- 思考 token 读取 `usage.completion_tokens_details.reasoning_tokens`。没有返回或字段无效时为未知；明确返回零时为零。它属于输出 token，不再次加入合计。
- 流式请求设置 `stream_options.include_usage: true`，读取最终统计。重复、累计的 usage 块只取最后一次，不相加。服务商忽略流式设置并返回 JSON 时依旧统计 JSON 的 usage。接口拒绝该参数时不自动重试，可以关闭流式响应后手动重试。
- 流中断前收到的非最终数字记录为部分用量，不能当成完整总量；已收到完整响应后被取消，已知用量仍保留。HTTP 处理成功不表示整个问题或后续整理成功，需同时查看请求状态。

## 汇总与缺失

`usage.calls` 保存逐次明细，`usage.stages` 按意图、回答、检索、整理、排版汇总，外层是整次请求。`input_tokens`、`output_tokens`、`total_tokens`、`reasoning_tokens` 各自只在所有调用都有该字段的最终数字时合计。某字段缺失不影响其他确实已知的字段。

`usage_complete` 表示所有调用都有有效的最终输入、输出、合计；不要求服务商提供可选思考字段。`reported_usage_calls` 是满足该条件的次数。`known_tokens` 单独保留已知小计，不能代替缺失的完整总量。没有发出模型请求时确定为零。`estimated_tokens` 始终为 `null`：当前不产生估算，没有模型单价配置，也不计算费用。

日志字段固定，返回的结束原因只保留 `stop`、`length`、`tool_calls`、`content_filter`；其他值记 `unknown`，未返回记 `null`。调用、用量与阶段关联校验可拒绝额外内容字段、错误汇总和跨请求编号。

## RAG 的调用与比较口径

明确角色命中通常只有一次回答调用；明确角色未命中也可复用一次前台回答，同时生成不展示的来源段落索引。普通问题提取关键词、描述角色核对身份可能增加前台调用，不能统一把所有 miss 都算作一次。索引的输入输出已包含在服务商返回的本次用量中。

回答后入库只执行分块、Embedding 和 Chroma 写入，不调用后台聊天模型。`ai_rag_status.writer.model_calls` 与 `known_tokens` 为零；本地 BGE 不消耗聊天 token。独立 Embedding API 的用量和费用不包含在当前聊天统计中。

比较 miss/hit 时，使用同一模型、问题、输出限制和相同会话条件，从独立空库开始；等首次后台写入完成后再问同一问题。分别报告输入、输出、总 token、完整答案时长、首段预览及后台处理时间。节省比例为 `(miss - hit) / miss`，也应检查答案覆盖、限制条件、来源与冲突是否保留，不能只比较 token。

输入节省单独按 `(miss.input_tokens - hit.input_tokens) / miss.input_tokens` 比较；输出变短不能证明检索上下文更省。检查去重和历史筛选时，可固定同一份模型回答比较实际请求输入字符，排除输出长度影响；字符差异只用于本地验证，实际 token 和计费差异仍以服务商返回为准。

未启用 RAG 时，明确攻略查询通常会重复搜索和整理，可作为理解 miss 成本的近似；旧流程的提示词、模型次数及上下文不同，不能将当前 miss 数字当作旧版实测。原始性能报告、测试库和问答只保留在 Git 忽略的本地目录。详细字段见 [AI 阶段耗时](AI阶段耗时.md#rag-检索与回答后入库)。

## 本地查看

```powershell
python scripts/validate-ai-request-traces.py D:\Apps\原神小助手数据\大模型API\Harness\请求链路.json --require-usage --output D:\Downloads\usage-validation.json
python scripts/render-ai-request-timings.py D:\Apps\原神小助手数据\大模型API\Harness\请求链路.json D:\Downloads\usage.html --live --usage
```

校验和页面生成只读取本地记录，不调用在线模型或发送群消息。尚有旧记录时，普通校验允许它们并标明 `usage_available: false`；`--require-usage` 用于要求输入全部为新版。

参考：[兼容聊天接口的流式统计与思考 token 字段](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)。兼容服务商未提供这些字段时仍显示未知。
