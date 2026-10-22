# F01：WinUI 回答预览与 RPC 读取

后端的 `ai_answer_preview` 包含 `event`、`id` 和 `text`，不包含 `message`。此前 NativeClient 把所有事件当作进度读取 `message`，导致 RAG 发出预览时读取循环退出，而后端可能仍运行。

当前客户端先验证 JSON 对象，再按事件类型分发：

| 帧类型 | 必须字段 | 行为 |
| --- | --- | --- |
| `progress` | 当前待处理请求的整数 `id`、字符串 `message` | 通知进度订阅者 |
| `ai_answer_preview` | 当前待处理请求的整数 `id`、字符串 `text` | 通过 `AnswerPreview(id, text)` 通知预览订阅者 |
| 正常结果 | 整数 `id`、布尔 `ok`；成功含 `result`，失败含字符串 `error` | 只完成同 ID 的待处理请求 |
| 未知事件、字段缺失/类型错误、无效 JSON、过期 ID | — | 忽略并继续读取 |

每个订阅者单独隔离异常，一个回调抛异常不会终止读取或阻止其他订阅者。客户端公开 `Running`、`Faulted`、`Disposed` 状态。EOF、读写异常会结束待处理请求并进入故障状态；关闭时进入已关闭状态。请求登记与状态检查使用同一把锁，避免读取结束后仍登记无人接收的新请求。已故障的客户端需要重新打开软件。

非写入 `Call` 可传入 `CancellationToken`，取消后移除该请求并忽略后续预览与结果，继续接收下一次 RPC。取消只停止客户端等待，不中止后端任务；Python 当前按顺序处理 RPC，下一次请求仍可能等待旧任务结束。已提交的写入不因本地取消提前返回，避免误认为操作未提交。普通调用仍保留四分钟等待上限。

## 自动化验收

Windows 安装 .NET 8 SDK，使用项目 Python 环境运行：

```powershell
.\scripts\check-native-client.ps1 -DotnetPath 'D:\Apps\开发工具\dotnet8\dotnet.exe' -PythonPath 'D:\项目环境\Scripts\python.exe' -OutputDirectory 'D:\Downloads\outputs\f01-client-checks'
```

检查使用生产 NativeClient 与真实子进程，覆盖 progress → preview → 未知事件 → 缺字段/错误类型事件 → 正常结果 → 下一次 RPC，并检查订阅者抛异常、业务失败、序列化失败、取消前后、写入确认、EOF、管道写失败、关闭与后续请求拒绝。传入 Python 环境后，继续启动真实 `application.native_service.main()` 和 RAG 编排，检索使用隔离替身，模型通过本机回环 HTTP 返回真实 SSE 数据；确认 RAG 命中、预览、最终回复、取消后的迟到结果和后续 RPC。

WinUI 窗口端到端检查需先将 `native_ui/GenshinAssistant.csproj` 发布到 **D: 上全新的 UI 输出目录**，不要复制后端，也不要添加运行时配置，然后运行：

```powershell
.\scripts\check-native-stream-ui.ps1 -PublishDirectory 'D:\Downloads\outputs\f01-ui\publish' -PythonPath 'D:\项目环境\Scripts\python.exe' -OutputDirectory 'D:\Downloads\outputs\f01-ui-checks'
```

脚本只接受没有 `runtime.json` 或 `backend` 的新 UI 构建，创建独立数据目录。窗口通过生产发送方法生成 RAG 回答，检查结果进入聊天列表、预览订阅者异常隔离、页面切换、取消等待及下一次 RPC，并输出 `stream-ui.json` 与截图。它不连接真实 QQ、米游社、外部模型或生产知识库，不证明真实模型内容或数据库部署已验收。

整体通道见 [项目流程](项目流程.md)。
