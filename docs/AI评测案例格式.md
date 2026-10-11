# AI 评测案例格式（A01-01）

统一使用版本 `1.0` 的 JSON 对象表达一条案例。文本、多轮、图片、失败注入和并发场景共用同一结构。预期结果写成可复核检查项，不要求模型逐字生成某个标准答案。

## 开始使用

在项目开发环境安装可选评测依赖：

```powershell
python -m pip install "jsonschema>=4.23,<5"
```

复制 `tests/fixtures/ai_evaluation/case-template.json` 并修改案例编号、问题、夹具和检查项。在项目根目录校验：

```powershell
.\scripts\validate-ai-cases.ps1 -CasePath .\tests\fixtures\ai_evaluation\case-template.json
.\scripts\validate-ai-cases.ps1 -CasePath .\tests\fixtures\ai_evaluation\examples.json -CheckFiles
```

Python 入口支持单条 JSON、JSON 数组及每行一例的 JSONL：

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m genshin_assistant.ai.evaluation validate tests/fixtures/ai_evaluation/examples.json --check-files --json
python -m genshin_assistant.ai.evaluation schema --output D:\Downloads\ai-evaluation-case.schema.json
```

校验通过退出码为 `0`，案例不合法为 `1`，依赖或资源环境错误为 `2`。报告只显示文件、字段位置和错误分类，不打印案例原文或凭据值。PowerShell 包装脚本在不通过时返回失败。

## 顶层字段

| 字段 | 要求 | 用途 |
| --- | --- | --- |
| `schema_version` | 必填，固定 `1.0` | 防止新旧格式混用 |
| `case_id` | 必填，小写字母开头，可含数字、下划线和短横线 | 稳定案例编号，同次校验中不可重复 |
| `title` | 必填 | 对人可读的案例标题 |
| `scenario_tags` | 必填，至少一个 | 场景分类，可同时标注追问与账号查找等标签 |
| `identity` | 必填 | 桌面或群来源、用户、群和会话的脱敏别名 |
| `request` | 必填 | 本轮问题、前文及需要使用的夹具编号 |
| `fixtures` | 必填，三类数组可为空 | 合成图片、模拟模型返回、模拟工具返回或错误 |
| `expectations` | 必填，至少一个必须通过的检查项 | 记录如何验收本例 |
| `concurrent_requests` | 并发场景必填 | 附加请求、身份、问题和相对启动时间 |
| `notes` | 可选 | 补充案例假设与来源说明 |

场景标签：`chat` 普通聊天，`guide` 攻略，`follow_up` 追问，`account_lookup` 账号查找，`image` 图片，`timeout` 超时，`rate_limit` 限流，`malformed_response` 异常返回，`concurrency` 并发，`missing_parameters` 缺少参数。

## 身份与前文

`identity` 包含 `origin`、`user_alias`、`group_alias`、`session_alias`。`origin` 为 `desktop` 或 `qq_group`。所有别名以 `anon_` 开头，使用人工构造或稳定脱敏映射，例如 `anon_user_a`；不要填真实群号、QQ openid、米游社凭据。

群请求必须有群别名，桌面请求的 `group_alias` 为 `null`。同群同用户连续请求可复用会话别名，不同群或不同用户必须使用不同会话别名。并发请求携带独立身份和 `start_after_ms`，相对于主请求开始时间计时。

`request` 的五个字段均必填：`prompt`、`history`、`image_fixture_ids`、`model_fixture_ids`、`tool_fixture_ids`。没有前文或夹具时写空数组。`history` 按发生顺序列出 `user` / `assistant` 消息，不允许伪造系统权限消息。带 `follow_up` 标签时需要非空前文。

## 图片与模拟返回

夹具按图片、模型、工具分开保存，编号在同类夹具中唯一，引用必须存在于正确的类别。夹具描述本地数据，不执行工具、不读保存的账号、不调用真实模型，也不会按 `delay_ms` 真的等待。

- 图片：`id`、相对 `path`、`media_type`、`description`。支持 PNG、JPEG、WebP。路径相对案例文件目录，只能指向该目录内，不能使用绝对路径、网络 URL 或 `..` 跳出目录。`--check-files` 额外检查文件存在和实际解析后的路径边界。
- 模型：`id`、`stage`、`delay_ms`、`outcome`。阶段为 `intent`、`answer`、`organize`、`review`、`format` 或 `agent`。
- 工具：`id`、`name`、`arguments`、`delay_ms`、`outcome`。`name` 是将来回放时匹配工具的名字，不会通过校验器自动加载或执行同名代码。
- 成功返回：`outcome` 为 `{"type":"response","value":{...}}`，保存模拟响应的结构化对象。
- 错误返回：`outcome` 为 `{"type":"error","code":"timeout","message":"人工构造的超时"}`。可用分类包括超时、限流、鉴权失败、模型不存在、异常返回、工具失败、取消、预算耗尽。

`examples.json` 是格式演示，图片为人工生成的红色方块，不使用群友截图。A01-02 的首版 40 条案例、来源说明和合成图片另见[首版案例集](AI评测首版案例集.md)。实际调用链的离线回放见 [A01-03 使用说明](AI离线回放.md)。

## 预期行为检查

每项需要 `id`、`kind`、`description`、布尔值 `required`。编号不重复，一例至少有一项 `required: true`。

可选 `request_id` 指定主请求或声明的并发请求；默认 primary。可选 `scope: "case"` 聚合整例计数，与 request_id 互斥。隔离检查不能对整例混合上下文进行扫描。[A01-04 检查与复核](AI行为检查.md)负责执行这些要求。

| 类型 | 额外必填字段 | 验收含义 |
| --- | --- | --- |
| `semantic` | `criterion` | 人工或后续评测流程判断含义是否满足要求，允许不同措辞 |
| `event_count` | `event`、`count.min`、`count.max` | 模型、工具、回复或追问的次数范围；零次可用于禁止不必要的查询 |
| `event_fields` | `event`、`fields` | 核对事件中的对象、工具或来源字段等结构化事实 |
| `response_format` | `format` | 回复展示方式为 `text`、`image` 或 `either` |
| `failure` | `error_code` | 确认失败归因，而不是比较失败提示的固定句子 |
| `session_isolation` | `forbidden_aliases` | 当前请求不能使用所列其他用户的会话数据 |

`event` 可为 `model_call`、`tool_call`、`reply`、`clarification`，可用 `stage` 限定阶段。事件次数下限不能超过上限。写“给出装备结论并说明依据”，而不是添加 `exact_answer` 固定整句；固定答案字段不属于本格式。

格式校验与实际检查分开。A01-03负责回放，A01-04负责客观检查和人工复核，A01-05负责汇总比较。结构校验通过不等于模型回答质量通过。

## 约束与脱敏

权威 Schema 为 `assets/ai-evaluation-case.schema.json`，基于 [JSON Schema 2020-12](https://json-schema.org/understanding-json-schema/reference/conditionals)；本地实现使用 [python-jsonschema 校验接口](https://python-jsonschema.readthedocs.io/en/stable/validate/)。同一份 Schema 同时供命令行和编辑器使用。

每个文件上限 1 MiB、1～200 例，嵌套上限 32 层；拒绝重复 JSON 字段、未知字段、未知版本、非有限数字、重复编号、不存在的夹具引用和会话别名冲突。无图片的案例不要求图片文件。

校验器拦截常见凭据字段及明显的令牌文本，允许 `<redacted>`、`[redacted]`、`REDACTED`、`***` 等占位符。它不能识别所有自然语言中的个人信息，收集真实问题时仍需审查并脱敏。
