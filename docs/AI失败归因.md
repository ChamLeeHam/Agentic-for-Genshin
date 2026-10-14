# AI 失败归因（A02-04）

请求记录升级为 `trace_version: "1.3"`，新增 `failures`。原有 1.0～1.2 记录继续兼容，旧数据没有失败明细时不补造分类。运行摘要也包含相同的失败明细。

## 记录内容

每条明细只有固定类别 `category`、发生阶段 `stage`、实际重试次数 `retry_count`、HTTP 状态码和当时剩余预算。剩余预算包含毫秒、模型次数、工具次数、输入字符额度和服务商已报告 token 的额度。未进入 Harness 的排队或发送错误只有可观测的时间预算，其余字段为 `null`。最多保留最近 16 条明细。

没有保存问题、回答、异常文本、响应正文、模型名称、接口 URL 或密钥。`error_code` 保留旧版粗分类，避免破坏原有调用方；定位具体原因应查看 `failures`。例如 `error_code: "http_error"` 的 429 对应 `category: "rate_limit"`。

| 分类 | 触发条件 | 群内提示要点 |
| --- | --- | --- |
| `queue_timeout` | 指令取出时已经超过处理期限 | 排队过久，本次未执行 |
| `queue_rejected` | 队列拒绝接收 | 等待问题较多，稍后再试 |
| `connect_timeout` | 建立 AI 服务连接超时 | 连接超时，检查网络或地址 |
| `connection_failed` | 网络、证书或连接故障 | 暂时无法连接 AI 服务 |
| `read_timeout` | 等待回复数据超时，包括流读取超时 | 服务回复等待超时 |
| `model_timeout` | 模型接口整次接收时限到期，或传输只报告笼统 Timeout | 等待模型回复超时 |
| `total_budget` | 整次任务截止时间已过 | 总等待时间已用完 |
| `stage_timeout` | 意图、回答、检索、整理或排版的阶段截止时间已过 | 当前处理阶段超时 |
| `call_budget` | 模型或工具调用次数上限 | 达到调用上限，缩小问题 |
| `context_budget` / `token_budget` | 上下文或已报告用量预算不足 | 缩短问题或缩小任务 |
| `output_limit` | 输出额度用完，尚未生成正文 | 管理员提高输出上限 |
| `rate_limit` | AI 接口 HTTP 429 | 限流或额度不足 |
| `model_not_found` | AI 接口 HTTP 404 | 核对接口地址和模型名称 |
| `authentication` | AI 接口 HTTP 401 / 403 | 管理员核对鉴权配置 |
| `invalid_response` | 无效 JSON/SSE、聊天结构或阶段结构 | 返回格式不正确 |
| `http_error` | 其他非成功 HTTP 响应 | 服务未接受请求 |
| `tool_timeout` / `tool_connection` | 搜索超时或无法连接 | 未拿到资料，稍后再试 |
| `tool_rate_limit` / `tool_authentication` / `tool_configuration` | 搜索额度、鉴权或配置问题 | 核对搜索服务配置或额度 |
| `tool_insufficient` | 搜索没有可用资料、公开账号资料不可用 | 补充具体名字或链接 |
| `cancelled` / `config_changed` / `permission_changed` | 任务取消、配置或权限变动 | 取消或重新提问 |
| `send_failed` | 回复发送失败 | 回复未发送完成 |
| `service_error` | 无法归入上述固定类别 | 任务暂时未能完成 |

404 无法单凭状态码判断是模型名称还是接口路径不存在，因此提示同时要求核对两项。429 也不擅自区分速率限制与额度不足。没有明确的连接/读取类型时保留笼统超时。

## 最终状态与恢复

`failures` 记录发生过的问题，并不代表整次请求必然失败。意图结构或排版结构无效时，原有程序回退仍可能完成回答，最终状态为 `completed`；不能把这种恢复误报成整次失败。搜索或回答未完成、改用解释性提示时记录 `fallback`，不把失败回复写入正常对话历史。异常终止为 `failed`。

失败记录在实际发生的阶段立即生成，后面的路由结束或发送阶段不会覆盖归因。模型失败后如果发送提示也失败，保留模型失败和发送失败两条明细。

本版保持不自动重试，`retry_count` 为 0；后续引入重试时需同时更新统计口径和 schema。预算耗尽发生在连接或读取期间时，优先归为整次任务预算耗尽。缺失用量仍为未知，失败不会触发补发模型请求。

## 本地验证与查看

在项目已配置好的 Python 环境中执行：

```powershell
python -m unittest tests.ai.test_failure_attribution -v
python scripts/smoke-ai-failures.py --output-dir D:\Apps\GenshinAssistantTests\failure-smoke
python scripts/validate-ai-request-traces.py D:\Apps\GenshinAssistantTests\failure-smoke\失败归因模拟记录.json --require-timings --require-usage --require-failures
python scripts/render-ai-request-timings.py D:\Apps\GenshinAssistantTests\failure-smoke\失败归因模拟记录.json D:\Downloads\失败归因模拟查看.html
```

模拟覆盖 404、429、连接超时、连接失败、读取超时、包装后的流读取超时、错误 JSON/SSE、总预算耗尽、慢搜索、空搜索、整理失败和正常回答；使用真实的群消息路由与 Harness，但不访问在线模型或发送 QQ 消息。

实际软件记录位于数据目录下 `大模型API\Harness\请求链路.json`。用同一查看脚本并加 `--live` 可生成实际请求阅读页。混合旧记录时不要加 `--require-failures`，它要求输入全部为 1.3。

流读取超时的兼容处理依据 [Requests 的流读取实现](https://requests.readthedocs.io/en/latest/_modules/requests/models/)，只检查异常类型和嵌套关系，不读取异常文本。
