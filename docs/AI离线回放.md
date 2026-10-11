# AI 离线回放（A01-03）

用固定输入替换模型、搜索和 B站的传输层，经过实际的 `LLMClient → Harness → LangGraph/create_agent`，记录阶段、工具参数、模型收到的文字、图片数量、回复及错误分类。预期检查项不参与生成回答，质量评分由 A01-04～05实现。

## 使用

在项目开发环境安装项目依赖及评测可选依赖，使用独立开发进程运行。默认回放首版六组案例：

```powershell
.\scripts\replay-ai-cases.ps1
.\scripts\replay-ai-cases.ps1 -CaseId p1_guide_01,p1_follow_02
.\scripts\replay-ai-cases.ps1 -RetryFailed D:\Downloads\outputs\ai-evaluation-replay\回放报告.json -ReportPath D:\Downloads\outputs\ai-evaluation-replay\重跑报告.json
```

`-PythonPath` 指定开发环境 Python，`-CasePath` 指定自己的 JSON/JSONL，`-ReportPath` 和 `-WorkDirectory` 指定报告及临时目录。默认输出在 D 盘，每例创建独立临时软件数据，完成后删除，不读取日常软件配置。

最小模板只有 answer 阶段，可以使用单 Agent 模式：

```powershell
.\scripts\replay-ai-cases.ps1 -CasePath .\tests\fixtures\ai_evaluation\case-template.json -SingleAgent
```

默认是当前多阶段流水线，显式意图、回答、整理、排版返回要写在相应模型夹具中并由请求引用。同阶段多条返回按声明顺序消耗，缺少返回记录 `fixture_error`，不会调用真实模型补齐。

Python CLI 与阅读页：

```powershell
python -m genshin_assistant.ai.evaluation replay tests/fixtures/ai_evaluation/phase1/guides.json --case p1_guide_01 --output D:\Downloads\replay.json --work-dir D:\Downloads\replay-temp
python scripts/render-ai-replay-report.py D:\Downloads\replay.json --output D:\Downloads\replay.html
```

## 执行边界

- 实际执行消息转换、意图路由、工具注册、证据整理、阶段预算、会话提交。搜索、账号、正文的外部传输替换为固定返回，不评测真实搜索 API 的在线质量。
- 不导入 QQ 发送接口，不发送群消息。网络保护阻止 HTTP、socket 连接及 DNS，采用进程范围保护，因此不要在运行真实机器人或其他联网任务的同一个 Python 进程里调用回放库。
- 输入经过实际图片准备和能力检查；报告只存图片数量与编号，不写 Base64。`supports_images: false` 是显式前置能力配置，不假装成真实模型调用。
- 看图回答及保留原图的追问经过 intent → answer → format，原图送入回答模型，跳过只接收文字的 organize 阶段。排版保留回答正文；离线固定返回只能验证这条调用链，不能证明真实模型识图准确。
- B站测试替身适配 A01-02 的工具视图到 provider 的 profile/recent_videos 结构，UID 必须匹配预设值。搜索记录实际关键词与预设关键词，允许系统按追问展开。
- 各会话首次加载起始历史，后续同会话请求读实际提交的新历史。已确认的公开账号可以从声明的历史恢复绑定。
- 延迟使用虚拟时间，暂停当前请求让另一个请求开始，不真的等待。虚拟延迟超过 Harness 时间预算会触发预算异常。每例最多8个请求，另有20秒真实调度保护。
- 日期固定为2026-10-11以复核相同输入，报告省略真实 UUID 和实际耗时。同一案例重复回放得到相同结构记录；虚拟时间不代表线上延迟。

## 报告与重跑

`completed` 表示调用链已形成完整记录，包含正常回答、兜底或错误。`fixture_error` 表示缺模拟输入或触碰网络保护等回放问题。`outcome` 区分 answer、fallback、error、fixture_error，`error_code` 记录分类，`injected_errors` 标注主动注入故障。未使用夹具单独记录，不能当作真实调用。

事件按 request_id 归属，包括开始、模型/工具调用、图片输入、能力检查、缺夹具、Harness统计和回复。每条包含虚拟时刻和请求内 sequence。模型事件保存实际文字输入，工具事件保存实际参数。多个用户分别记录，避免串用。

`--case` 可重复，失败重跑依据旧报告的 retryable 选择夹具问题、兜底及错误；主动注入故障也会入选，这不是自动重试线上服务。无可重跑案例时输出0条报告。未知编号、图片丢失、格式及报告版本错误会拒绝执行。

CLI 返回0表示选中案例都形成执行记录，1表示夹具问题，2表示输入/资源/环境问题。0不表示回答已达标。

## 首版输入补充

40条原问题、来源分类、编号和预期检查保留，数据版本为1.1，补充实际调用链需要的显式 intent/organize 返回以及前置、补充搜索。原答复夹具不会悄悄跨阶段复用。

`p1_follow_03` 的“一般几点开播？”目前走通用搜索，未使用绑定账号夹具。本例为此路径预设空搜索，报告保留兜底和未使用的账号返回，留待后续行为检查。此次没有修改线上 Agent 路由。
