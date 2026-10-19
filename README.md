<div align="center">
  <img src="native_ui/Assets/app-logo.png" alt="原神小助手图标" width="128" />
  <h1>原神小助手</h1>
  <p>原神桌面工具 · QQ 群机器人 · AI Agent</p>

  <p>
    <img src="https://img.shields.io/badge/Platform-Windows_10%2F11_x64-0078D4?style=flat-square" alt="平台：Windows 10/11 x64" />
    <img src="https://img.shields.io/badge/macOS-14%2B_Apple_Silicon-333333?style=flat-square" alt="macOS：14 及以上 Apple Silicon" />
    <img src="https://img.shields.io/badge/UI-WinUI_3-5C2D91?style=flat-square" alt="界面：WinUI 3" />
    <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square" alt="Python 3.12" />
    <img src="https://img.shields.io/badge/.NET-8-512BD4?style=flat-square" alt=".NET 8" />
    <img src="https://img.shields.io/badge/Agent-LangChain_%2B_LangGraph-1C3C3C?style=flat-square" alt="Agent：LangChain 与 LangGraph" />
  </p>

  <p>
    <a href="docs/用户安装版说明.md">安装说明</a> ·
    <a href="docs/功能使用指南.md">使用指南</a> ·
    <a href="CHANGELOG.md">更新历史</a> ·
    <a href="docs/项目结构.md">项目结构</a> ·
    <a href="docs/工具扩展.md">工具扩展</a>
  </p>
</div>

原神小助手把米游社签到、抽卡记录、角色面板、战绩图片、月谕圣牌管理、群机器人和 AI 对话放在同一个桌面应用里。Windows 版使用 WinUI 3，macOS 本地开发版使用 SwiftUI，共用 Python 业务后端。

项目从月谕圣牌识别起步，逐步扩展为桌面与群聊共用的工具。作者 **Ricardo.CHEN**；如果它对你有帮助，欢迎 Star、反馈问题或参与改进。

![原神小助手首页与签到入口](docs/images/home.png)

## 主要功能

- **米游社登录与签到**：扫码登录，读取绑定角色，分别执行原神游戏签到与社区签到。
- **抽卡记录与统计**：从登录账号、游戏缓存或历史链接读取记录，按 UID 去重合并，查看卡池统计，支持 UIGF 导入与导出。
- **角色面板与圣遗物评分**：查询公开展柜，或通过米游社授权获取本人全部已拥有角色；展示等级、命座、天赋、装备武器、圣遗物、有效词条与参考评分，生成可分享的图片。
- **战绩图片**：读取幽境危战和幻想真境剧诗，查看成绩、阵容与本期/上期记录，并保存图片。
- **月谕圣牌管理**：识别截图里的数量与 UID，核对后更新 Excel 或腾讯文档，保留已有公式与格式。
- **游戏启动与插件（Windows）**：独立启动程序与随包开源插件，提供 21 项设置，包含帧率、渲染精度、视角、反角色虚化等独立开关，支持预设与配置备份。
- **QQ 群机器人**：支持签到、抽卡、角色面板、战绩、识图与 AI 指令；按群和成员隔离账号与会话，并行处理不同成员的请求，回复 `@` 原发起人。
- **AI 助手与群看图**：自行填写 API Key、Base URL、Model，支持多轮聊天、模型列表、图片输入和长回复阅读图片；看图需使用支持图片输入的模型。
- **联网与多 Agent**：可选 Tavily 或 Brave 搜索 API、B站账号与直播查询；支持意图识别、资料整理和模板排版，未配置模板模型时使用本地程序排版。
- **意图识别切换（Windows）**：在“流程”中选择原有聊天模型或 TypeSafe Jev；Jev 使用独立地址与密钥，仅替换需要模型分类的阶段，已有规则、主回答和资料整理继续沿用原流程，详见 [Jev 配置说明](docs/Jev意图识别.md)。
- **中文 RAG 攻略库**：启用后优先检索本机 PostgreSQL + pgvector；默认 BGE 中文 FP32、无需 Embedding 密钥。未命中时把公开证据写入待验证层；基础资料按角色六维、来源和适用版本独立校验与发布，后台不额外调用聊天模型；DeepSeek/GLM 切换可共用知识库。
- **AI 运行记录**：Windows 内置请求编号查找、阶段耗时与服务商用量查看、失败归因和脱敏诊断导出；支持评测案例关联、保留天数设置与重启恢复。
- **界面与维护**：Windows WinUI 3 与 macOS SwiftUI、系统主题、启动器主题背景；业务、Agent 工具、测试、构建与文档按目录分类，便于后续扩充。

详细操作与群指令见[功能使用指南](docs/功能使用指南.md)。

AI 请求的处理路径、优先级与调用预算见 [AI 路由规则](docs/AI路由规则.md)。

当前本地实现与验证范围见[整体项目流程及现状](docs/项目流程.md#当前状态2026-10-19)。最新本地 macOS 包已补齐树脂、Jev 与外观设置，并修复 Jev 误接管 RAG 内部结构化任务；尚未将本轮改动提交、推送或发布。

## 如何使用

以下安装步骤针对 Windows。macOS 本地开发版可打开 `build-macos/原神小助手.app`，已对齐官方动态、公开数据中心、AI 九组设置、每模型能力、运行记录及中文知识库；macOS 26 的卡片及浮动操作栏支持可配置液态玻璃，旧系统回退为普通材质。构建方式、数据位置与平台差异见 [macOS 使用与开发](docs/macOS使用与开发.md)。

1. **安装并打开**：运行维护者提供的用户安装包，选择安装目录。有 D 盘时默认安装到 D 盘；从开始菜单或桌面的“原神小助手（用户版）”打开。使用便携包时完整解压，保留所有文件。
2. **登录自己的账号**：点击右上角头像 → **扫码登录**，用米游社 App 确认；涉及查询验证码时，由本人按提示完成。
3. **选择需要的功能**：展开左侧导航，进入签到、抽卡、战绩、角色面板或圣牌页面。查询本人全部角色时，先完成 **授权完整角色查询**，再点击 **米游社全部角色**。
4. **配置 AI**：在 **AI 助手**填写自己的接口信息，读取或选择实际支持的模型，保存后连接测试。联网搜索还需选择提供商并填写对应搜索密钥。
5. **配置群机器人**：填写自己的 QQ 机器人 AppID、AppSecret，启动并允许指定群。群友从成员列表真实 `@` 机器人发送“帮助”，按提示完成自己的绑定与授权。
6. **配置游戏插件**：选择本机游戏程序、填写自己的 UID，调整开关并保存预设；需要注入时再开启总开关、应用配置并启动，按 Windows 提示授权。

Windows 与 macOS 均可在 **AI 助手 → 流程** 启用多 Agent，并选择原有方式或 TypeSafe Jev；Jev 只做路由分类，RAG 内部结构化任务使用主聊天模型。

macOS 可在 **AI 助手 → 知识库** 选择本地模型、启用并保存。当前完整包包含约 95 MB 的中文 BGE FP32；PostgreSQL + pgvector 服务需单独安装运行，应用包只包含驱动；缺失时点击“安装/修复本地模型”。只有明确要求联网、未命中或所需维度缺失，且本轮允许联网时才搜索。旧向量集合不与新模型混用，切换后需在对应空间重新构建基础资料；构建入口与质量门禁见 [基础知识库构建](docs/基础知识库构建.md)。详见 [RAG 知识库与迁移说明](docs/RAG知识库.md)和 [RAG 流程图](docs/images/rag-flow.svg)。

面向 **Windows 10 1809 及以上 x64 系统**，建议使用 Windows 11。完整运行包已包含所需运行环境，使用者无需安装 Python 或 .NET SDK。源码开发与自行打包见[开发说明](docs/开发说明.md)。

安装包由维护者分发；当前尚未在 GitHub Releases 发布下载版本。安装、升级及卸载的数据保留方式见[用户安装版说明](docs/用户安装版说明.md)。

## 界面预览

截图由程序离线生成。角色、抽卡和战绩使用示例数据，不代表真实在线查询结果；插件截图只展示配置页面，没有启动游戏。主题背景会随启动器更新。

<details>
<summary>角色面板、抽卡记录与战绩图片</summary>

**角色面板与圣遗物评分**

![角色与圣遗物参考评分](docs/images/character-panel.png)

**抽卡记录**

![卡池统计与抽卡记录](docs/images/gacha.png)

**幽境危战**

![幽境危战示例](docs/images/battle-onslaught.png)

**幻想真境剧诗**

![幻想真境剧诗示例](docs/images/battle-theater.png)

</details>

<details>
<summary>圣牌管理与腾讯文档</summary>

![圣牌识别与数量核对](docs/images/saint-cards.png)

![腾讯文档读取与保存](docs/images/tencent-docs.png)

</details>

<details>
<summary>QQ 群机器人、AI 助手与阅读图片</summary>

![QQ 群机器人配置](docs/images/qq-bot.png)

![AI 助手配置与聊天](docs/images/ai-assistant.png)

<img src="docs/images/ai-program-layout.png" width="600" alt="AI 长回复的本地阅读版式示例" />

</details>

<details>
<summary>独立游戏启动与插件设置</summary>

![独立启动、插件总开关与预设](docs/images/game-launcher.png)

完整的 21 项开关、数值与使用步骤见[游戏启动与插件](docs/游戏启动与插件.md)。

</details>

## 注意事项

- **账号分别授权**：桌面登录与群成员绑定独立；完整角色查询可能需要额外网页授权与人工验证码。手机 App 能查看战绩，并不保证电脑这次查询无需验证。
- **深境螺旋暂时禁用**：当前桌面和群机器人支持危战与剧诗，不发起深渊查询。
- **评分是参考结果**：采用角色权重快照并支持自定义；部分新角色使用明确标注的推定方案，不提供官方伤害评级或排名。
- **机器人需要持续运行**：启动软件后需手动启动机器人；关机、睡眠或退出软件后无法回复。异地群友自行验证米游社查询还需要部署公网 HTTPS 验证页，见[部署说明](docs/QQ群米游社面板部署.md)。
- **接口由用户配置**：模型与搜索服务的可用性、图片能力和费用以所选提供商为准。密钥在软件里填写，不写进源码或截图；会话保存在内存，重启后清空。
- **插件按需开启**：注入总开关和反角色虚化默认关闭；启用注入时 Windows 会请求管理员授权。功能由随包插件提供，实际游戏版本兼容性和游戏内效果仍需手动确认。
- **更新前退出软件**：安装新版到同一位置，保留自己的数据与表格。安装包目前没有发布者代码签名；获取后可核对维护者提供的 SHA-256。

反馈问题时，请说明软件版本、系统版本、复现步骤和错误文字；截图请隐藏账号授权与接口密钥。使用维护者提供的最新版后再复测，有助于定位问题。

## 项目架构与开发

```text
src/genshin_assistant/
├─ application/    桌面服务入口与业务装配
├─ ai/             模型客户端、LangGraph 编排与 Harness
├─ tools/          工具定义、参数、注册与请求上下文
│  └─ providers/   搜索、文章读取与 B站接口
├─ bot/            QQ 事件、成员绑定与指令路由
├─ features/       圣牌、抽卡、战绩、角色面板与游戏插件
├─ integrations/   米游社、腾讯文档及启动器主题
├─ presentation/   阅读图片、头像与展示
└─ common/         资源路径、加密、并发与验证 HTTP 服务
```

WinUI 按 `Features / Services / Models / Shell` 分类，macOS 原生前端在 `macos_ui/Sources/`；`tests/`、`scripts/`、`packaging/`、`deploy/` 与 `docs/` 分别管理测试、开发脚本、打包输入、部署模板和文档。

新增 Agent 工具，在 `tools/` 定义参数与工厂，将平台接口放入 `providers/`，再在 `catalog.py` 显式注册。标准 Agent 取得本次允许的工具；多 Agent 的专用意图或固定流程仍需接入对应路由。

[新成员本地启动指南](docs/新成员本地启动指南.md) · [项目结构](docs/项目结构.md) · [工具扩展与示例](docs/工具扩展.md) · [开发、测试与打包](docs/开发说明.md) · [Harness 架构](docs/HarnessAgent规划.md) · [模块说明](docs/模块说明.md)

<details>
<summary>查看整体项目流程图</summary>

![桌面、群聊、业务服务与数据流](docs/images/project-flow.png)

可编辑流程与说明见[项目流程](docs/项目流程.md)。

</details>

## 支持语言

![简体中文](https://img.shields.io/badge/Language-简体中文-4C9F70?style=flat-square)

当前界面与文档使用简体中文。

## 致谢与第三方组件

- [FufuLauncher](https://github.com/FufuLauncher/FufuLauncher)：界面与 README 版式参考。
- [FufuLauncher.UnlockerIsland](https://github.com/FufuLauncher/FufuLauncher.UnlockerIsland)：随包未修改的游戏插件；按 AGPL-3.0 保留许可证与对应源码，MinHook 许可与源码一并提供。
- [Enka.Network](https://enka.network/)：公开角色展柜数据；[genshin.py](https://github.com/seriaati/genshin.py)：米游社角色查询实现参考。
- [LangChain](https://github.com/langchain-ai/langchain)、[LangGraph](https://github.com/langchain-ai/langgraph)：Agent 与工作流；[RapidOCR](https://github.com/RapidAI/RapidOCR)、[ONNX Runtime](https://github.com/microsoft/onnxruntime)：截图识别运行组件。
- 中文攻略检索使用 PostgreSQL + pgvector 与 BGE ONNX 模型；固定模型来源、版本及使用方式见 [Embedding 声明](assets/embedding-NOTICE.txt)。

第三方组件与资源分别适用其自身许可证。插件来源、固定版本和许可说明见[游戏启动与插件说明](docs/游戏启动与插件.md)与[构建清单](packaging/FuFuPlugin.lock.json)。

## 贡献者与反馈

### 作者

<table>
  <tr>
    <td align="center">
      <a href="https://github.com/ChamLeeHam">
        <img src="docs/images/authors/ChamLeeHam-circle.svg" width="80" height="80" alt="ChamLeeHam 的圆形 GitHub 头像" /><br />
        <b>Ricardo.CHEN</b><br />
        <sub>@ChamLeeHam</sub>
      </a>
    </td>
    <td align="center">
      <a href="https://github.com/peterpei666">
        <img src="docs/images/authors/peterpei666-circle.svg" width="80" height="80" alt="peterpei666 的圆形 GitHub 头像" /><br />
        <b>Peter</b><br />
        <sub>@peterpei666</sub>
      </a>
    </td>
  </tr>
</table>

感谢参与开发、测试、文档整理与问题反馈的同伴。查看[贡献者](https://github.com/ChamLeeHam/Agentic-for-Genshin/graphs/contributors)，或在 [Issues](https://github.com/ChamLeeHam/Agentic-for-Genshin/issues) 中提交问题与建议。

贡献请使用功能分支，通过 Pull Request 提交；账号凭据、个人数据和构建产物不进入源码仓库。
