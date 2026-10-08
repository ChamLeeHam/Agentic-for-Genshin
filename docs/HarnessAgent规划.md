# Harness Agent 演进规划

**状态：设计建议，尚未实现。** 本文讨论原神小助手 AI 模块的后续方向，不表示当前程序已经具有这些能力。

## 可行性与选型

现有 `create_agent` / LangGraph 可以继续作为执行核心。在它外面逐步补齐会话、上下文、工具权限、预算、评测和恢复等运行管理能力，比直接重写所有聊天与群机器人功能更适合当前项目。

Harness 是这些运行能力的组合，不是只把类名换成 `HarnessAgent`。LangChain 的中间件能够参与模型与工具调用的管理；Deep Agents 则是基于 LangChain / LangGraph 提供一套预置能力的 harness。是否采用它需要按实际需求评估，不要求本项目立刻替换 `create_agent`。

参考：[LangChain Middleware](https://docs.langchain.com/oss/python/langchain/middleware/overview)、[Deep Agents 概览](https://docs.langchain.com/oss/python/deepagents/overview)。

## 已有基础与需要补齐的能力

| 能力 | 当前实现 | 后续规划 |
| --- | --- | --- |
| 模型与工具循环 | `create_agent` / LangGraph、一个 `web_search` 工具 | 统一工具注册、输入输出格式和工具结果检查 |
| 成员隔离 | 按应用、群、成员隔离近期会话 | 为每次运行建立独立任务 ID，统一工具侧的身份上下文 |
| 上下文 | 有界近期历史，图片数量与内存限制 | 摘要压缩、重要约束保留、大结果按需取用 |
| 执行预算 | 模型调用、搜索次数、超时、群回复期限限制 | 统一模型与工具预算，记录用量，支持取消 |
| 业务权限 | 原功能指令分别校验绑定，AI 仅开放公开搜索 | 模型只看见明确允许的工具，UID 权限由程序校验 |
| 运行记录 | 路由、队列状态等受控状态信息 | 不含问句原文或授权的运行摘要、错误分类和失败回放 |
| 评测 | 现有模拟接口、会话与并发测试 | 场景集：不串用户、不重复操作、来源真实、合理使用工具 |
| 恢复 | 群网关恢复，Agent 单次请求有限时 | 评估任务检查点与人工继续，识别尚未确认的副作用 |

## 分阶段落地

### 第一阶段：统一运行管理

保留现有聊天入口、模型适配和 LangGraph。建立运行上下文，包含任务 ID、请求来源、可信账号范围、模型配置快照和剩余预算；统一超时、取消、配置变化及错误处理。

观测先留在本机，记录耗时、工具名、次数和错误类别；不默认保存聊天原文，不开启外部追踪。摘要压缩需要单独测试，并告知额外模型调用的费用。

### 第二阶段：接入只读业务工具

优先让 Agent 查询本人已经授权的角色面板、抽卡统计和可用战绩，复用现有业务服务与资源锁。工具用结构化数据返回结果和来源，图片由现有渲染器生成。

真实 QQ 成员身份与允许查询的 UID 由服务端执行上下文绑定，不能由模型自由填写并借此查询其他成员的数据。保留原有明确指令，作为不依赖模型的使用方式。

### 第三阶段：确认、恢复与评测

需要实际修改的签到、在线表格写入等操作，保持明确确认、绑定校验和操作记录。网络中断后区分“尚未提交”“已提交”“结果未知”；结果未知时先核对，不自动重新提交或重复发送。

LangGraph 检查点可用于任务恢复，但不应把 Cookie、API Key、验证码答案或无期限聊天历史放进图状态。群消息的原始回复期限不会因恢复而延长，跨期限继续任务需要新的用户请求及对应回复上下文。

检查点与恢复机制参考 [LangGraph Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)。使用恢复功能前还需要验证副作用去重、权限继承、数据保留与清除方式。

## 规划关系

```mermaid
flowchart LR
    current["当前<br/>create_agent / LangGraph<br/>联网、多轮与看图"] -. "演进方向，未实现" .-> harness["Harness 运行层"]
    harness --> context["上下文治理"]
    harness --> permissions["工具与身份权限"]
    harness --> budget["统一预算与取消"]
    harness --> readonly["只读业务工具"]
    harness --> evaluation["本机观测与评测"]
    harness --> recovery["确认与任务恢复"]

    classDef currentStyle fill:#e6f8f2,stroke:#57bba6,color:#195547;
    classDef plannedStyle fill:#efe9ff,stroke:#a08bde,color:#443163,stroke-dasharray:5 5;
    class current currentStyle;
    class harness,context,permissions,budget,readonly,evaluation,recovery plannedStyle;
```

返回[整体项目流程](项目流程.md) · 返回[使用指南](../README.md)
