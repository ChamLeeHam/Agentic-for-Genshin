# Harness Agent 架构与后续演进

**状态：运行管理层已实现。** 第一阶段规划已落地；业务工具扩展、模型摘要和任务恢复尚未实现。

Harness 围绕 Agent 执行循环管理任务，`create_agent` / LangGraph 继续执行模型与工具循环，真实 `HarnessMiddleware` 拦截每次模型和工具调用。不增加 Deep Agents 依赖，沿用现有模型服务商配置。

## 执行路径

```mermaid
flowchart TD
    entry["软件聊天 / 群 AI"] --> session["本人会话与可信来源"]
    session --> run["HarnessAgent / RunManager<br/>独立任务 ID / 配置快照"]
    run --> graph["create_agent / LangGraph<br/>RunContext 注入运行时"]
    graph --> middleware["HarnessMiddleware<br/>取消 / 时限 / 调用预算 / 上下文"]
    middleware --> model["CompatibleModel<br/>原有模型 HTTP 通道"]
    model --> decision{"请求工具？"}
    decision -->|是| registry["只读工具白名单<br/>权限 / 参数 / 重复调用检查"]
    registry --> web["web_search / PublicSearch"]
    web --> bounded["公开来源校验 / 结果限长"]
    bounded --> middleware
    decision -->|否| validity["再次检查任务和配置有效性"]
    validity --> success["提交成功回答 / 返回原请求"]
    run --> journal["本机脱敏运行摘要"]
    control["真实 @ AI 停止<br/>独立控制队列"] -->|仅本人| middleware
```

身份由客户端和可信群消息建立，不进入模型提示或工具参数。每次请求创建独立图和中间件，预算、工具结果与重复调用缓存不会跨用户共享。

## 代码分层

| 模块 | 职责 |
| --- | --- |
| `agent_context.py` | 可信来源、所有者哈希、会话身份、群回复期限和错误类型 |
| `agent_harness.py` | 预算、运行上下文、生命周期、只读工具注册、中间件和上下文治理 |
| `llm_agent.py` | `HarnessAgent` 装配图与搜索工具；保留 `AgentRunner` 兼容入口 |
| `llm_api.py` | 模型配置、DPAPI、两路模型并发、有界 HTTP、配置代次与取消 |
| `ai_sessions.py` | 每群每成员的内存会话、完整问答对、失败不提交 |
| `qq_bot.py` / `bot_concurrency.py` | 原业务路由、可信身份、普通请求 FIFO、取消控制队列 |
| `native_service.py` / `MainWindow.Ai.cs` | 桌面会话标识、运行摘要读取 RPC |

## 运行政策

- 每次最多 **3 次模型调用、2 次工具执行、180 秒**；群请求还受原 QQ 回复期限约束。最终模型调用不开放工具，即使模型强行返回工具也不执行。
- 单次上下文文本最多 32,000 字符，累计模型输入最多 100,000 字符；图片使用现有数量、尺寸与编码内存限制。字符预算不等同 tokenizer 的 token 数。
- 每次模型输出上限沿用用户配置。接口提供有效 `usage` 时记录 token 用量，累计达到 131,072 后停止新的模型调用。未报告用量时标为 `usage_complete: false`，不伪装成精确计数或零费用。
- 裁剪完整 human/assistant 单元，当前问题及完整工具链不可拆开。当前单元过大则停止，提示缩小问题；不额外调用模型做摘要。
- 只允许已注册的只读工具，目前仅 `web_search`。未知、未授权或写入工具不会执行。联网关闭或连接测试时不提供工具。
- 搜索参数使用 Pydantic schema；结果只接受公开链接，最多五条，每条摘要最多 600 字符。不会抓取搜索返回的任意地址。
- 同一运行内相同工具调用 ID 和参数复用结果；相同 ID、不同参数拒绝执行。模型读取工具结果前再次限长。
- 网页正文和图片文字是外部资料，不能成为系统指令。

## 取消与配置变化

群里真实 @机器人发送 `AI 停止`、`AI停止` 或 `AI 取消`，仅取消该成员在该群、该机器人内的活动任务。停止走独立控制队列，避免排在同一成员的长请求后；其他普通请求继续 FIFO，并保留群权限和去重门禁。

取消为协作式，在模型和工具请求前后及模型响应分块读取时检查。等待网络首字节的请求需要等返回或当前超时，不能撤销已经发送的请求或退回费用。不强杀线程、不自动重试。当前没有桌面停止按钮；群取消和配置失效已接入 Harness。

地址、密钥、模型、群 AI、联网或图片配置改变，会使旧运行失效，旧回答不能提交到会话。桌面“新对话”更换会话标识。

群权限撤销或机器人停止后，可信权限检查同样会阻止后续模型、工具调用和会话提交；权限检查由机器人提供，不接受模型传入的成员身份。

## 观测与测试

数据目录 `大模型API/Harness/运行摘要.json` 保存本进程最近最多 100 次任务，重启后的新任务覆盖旧进程摘要。包含任务 ID、来源、所有者/会话哈希、固定状态和错误类别、耗时、调用次数、服务商报告用量与固定事件类型。

不保存问句、回答、图片、工具参数、工具结果、密钥、Cookie 或原始群成员标识；模型名称、接口地址、网页链接和异常响应原文也不进入摘要。写入失败不触发模型重试。`ai_runs` 是本地进程 RPC，没有新增 HTTP 管理端口。

LangSmith 外部 tracing 继续显式关闭，包括继承相关环境变量的情况。会话正文只驻留内存；取消或失败不提交，不污染其他成员。

`test_agent_harness.py` 使用真实编译图和模拟接口，覆盖跨用户取消、配置失效、完整工具链裁剪、预算、重复调用、权限、用量、日志脱敏和写入失败。与原搜索、多模态、群会话、排版和队列测试共同回归。

## 后续边界

1. **只读业务工具**：角色面板、本人抽卡和战绩需绑定 UID 权限与业务资源锁；本轮未交给模型，不能由模型任意指定他人授权。
2. **摘要与长期记忆**：需另行设计费用、保留、删除与质量策略；目前只有确定性裁剪。
3. **副作用**：签到和表格写入沿用原明确操作，不注册为模型工具。接入前必须解决确认、未知结果核对与防重复提交。
4. **检查点与恢复**：运行摘要不是检查点，不能重放任务；当前不自动恢复、不持久化消息图、不重发群回复。恢复需要新的请求期限与权限检查。

参考：[LangChain 中间件](https://docs.langchain.com/oss/python/langchain/middleware/overview)、[运行时上下文](https://docs.langchain.com/oss/python/langchain/runtime)、[LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/persistence)。

返回[整体项目流程](项目流程.md) · 返回[使用指南](../README.md)
