# AI 阶段耗时（A02-02）

请求记录继续保存在本机 `大模型API/Harness/请求链路.json`。阶段耗时自 `trace_version: "1.1"` 加入 `timings`；当前 1.2 同时记录 [调用与用量](AI调用与用量.md)。旧版 1.0 仍能校验，但没有耗时字段，不能把缺失值补成零或倒推成完整在线测量。

## 计时口径

所有时间来自 `time.monotonic()`，不受系统日期校准影响。单位为毫秒。请求结束后耗时冻结，不会随查看时间增长。

| 字段 | 计时范围 |
| --- | --- |
| `elapsed_ms` | 本程序创建请求记录到请求结束。没有包含 QQ 网关传输到本程序之前的时间。 |
| `timings.metrics.queue_wait` | 实际入队到工作线程取出。断线后重新放回队列的等待继续累计。取消前的等待标为中断。 |
| `timings.metrics.execution` | 出队后到请求结束，包含路由、模型、排版、发送和其他实际处理。重新放回队列期间暂停。桌面请求没有等待队列，从收到请求开始计执行时间。 |
| `route` | 机器人解析指令并选择处理方式。 |
| `intent / answer / research / organize / format` | 对应流程阶段的完整执行区间。规则判断、网页正文读取和程序排版也计时，不要求每个阶段都调用模型。 |
| `presentation` | 群聊回复转换为文字或图片阅读版。 |
| `model` | 所有实际模型调用区间，含网络等待及本地响应处理。 |
| `tools` | 所有实际工具调用区间。重复使用已取得结果不会计为新调用。 |
| `send` | 提交回复到发送结束，包含图片上传及分段发送。 |

每个指标包含 `status`、`duration_ms`、`occurrences`。从未执行使用 `not_executed`、`null`、`0`；瞬间完成的实际执行允许 `completed`、`0`、`1`。失败或取消只记录已观察到的部分耗时，状态为 `interrupted`；运行中的区间为 `running`。

同一阶段多次运行会累计，嵌套调用不会重复计同一个阶段。模型、工具计时与所在阶段重叠，不能把所有阶段、模型、工具相加当成总耗时。同一指标发生重叠时按时间区间的并集统计。

## 首段与完整回复

- `first_model_content_ms`：请求开始到任何模型首次返回正文，包括意图模型内容。不是用户看到答案的时间。
- `first_reply_ms`：请求开始到发送接口首次确认一条回复。分段文字或多页图片逐条确认；只上传文件不计为首条回复。发送失败前已确认部分仍保留此值。
- `complete_reply_ms`：全部发送完成的确认时间点。部分发送失败时为 `null`，不能将首段确认当作完整发送。未走发送流程的直接 Python 调用两项回复时间为 `null`。

本程序没有 QQ 客户端阅读回执。这两项回复时间表示接口接受发送，不证明用户手机已经显示。模型流式接收也不会额外向群里发送内容，本次不改变回复方式、调用次数和重试规则。

阶段结束和调用结束事件附带 `duration_ms`。详细事件被保留上限截断时，累计耗时仍保留，校验报告会明确指出事件链不完整。

## RAG 检索与回答后入库

聊天结果的 `rag.timings_ms` 记录 RAG 的细分耗时，与通用请求计时并存：

| 字段 | 计时范围 |
| --- | --- |
| `resolve_ms` | 本地角色或主题解析；额外模型身份核对计入 `intent_model_ms`；该字段也可包含关键词或证据充分性检查，不能据此判断调用了 Jev |
| `storage_check_ms` / `query_embedding_ms` / `storage_query_ms` | 存储检查、查询向量化、数据库查询 |
| `retrieval_ms` | 解析、存储检查、向量化及数据库查询细项之和，与这些细项重叠 |
| `search_ms` / `read_ms` | 搜索服务及必要的公开正文读取 |
| `intent_model_ms` / `organize_model_ms` / `answer_model_ms` | 对应前台模型调用，未执行时可能没有该键 |
| `evidence_extract_ms` | 校验引用索引、提取可入库的公开原文 |
| `first_preview_ms` | 预览器创建到首次发出临时正文预览，未发出时可能缺失 |
| `foreground_total_ms` | RAG 服务处理到准备返回答案，不含回答后的分块与写库 |

`query_vector_cached`、`query_fallback_used` 是状态标记，不是毫秒数。查询向量缓存不会跳过数据库检索或重新生成答案。以上区间包含重叠，不能逐项相加；RAG 前台时长也不等于群消息端到端发送时间。

`ai_rag_status.writer.last_job` 单独记录最近完成任务的 `split_ms`、`embedding_ms`、`storage_ms`、`total_ms`、`chunks` 与本地 `device`。分块时间可能含首次加载、编译；后台任务与后续请求也可能重叠，不能计入前一个已返回答案的耗时。首次回答后立即再问时，后台尚未完成仍可能 miss。

macOS 的临时正文预览按请求编号隔离并过滤内部索引、推理与密钥；成功完成才写入会话，失败或超时清除草稿。预览时间表示桌面可开始展示草稿，不是 QQ 回复确认，也不表示完整答案已生成。比较用量与质量的口径见 [AI 调用与用量](AI调用与用量.md#rag-的调用与比较口径)。

## 校验

开发测试：`python -m unittest tests.ai.test_request_timing tests.ai.test_request_tracing -v`。

匿名记录校验继续使用 `scripts/validate-ai-request-traces.py`。旧记录提示 `timings_available: false`，新记录会检查时间字段与执行状态、请求总时长和回复先后顺序。校验不读取密钥、不调用模型、不发送 QQ 消息。

装备数据补充耗时记录为 `equipment_reference_ms`，包含公开装备目录/字段的本地缓存读取和允许联网时的有界 HTTP 请求。它不产生聊天模型 token；禁止联网只读取已有本地字段。
