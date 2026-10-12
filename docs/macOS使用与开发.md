# macOS 使用与开发

macOS 版使用 SwiftUI 原生窗口，参考 Windows 版的侧边导航、卡片布局和功能入口，与 WinUI 共用 `src/genshin_assistant/` 中的 Python 业务服务。

本地实现已于 2026-10-12 同步云端 `support-macos-ui`，并更新到最新 `origin/main`（`ee4e05f`），后续改动保存在 `codex/macos-liquid-glass` 分支。当前是本机开发版本，尚未发布到 GitHub Releases。

## 打开应用

本机构建结果位于项目的 `build-macos/原神小助手.app`，可双击打开。完整打包后的 `.app` 包含 Python 后端、OCR 组件与资源，无需用户另外安装 Python 或 .NET。不要只复制 `Contents/MacOS` 中的可执行文件。

当前构建为 Apple Silicon（arm64），最低系统版本为 macOS 14。构建脚本按本机架构编译；Intel 构建和其他电脑上的运行尚未验证，不把本机产物称为通用二进制。

首次启动会准备本机数据和默认表格。需要账号功能时，点击右上角账号菜单，使用米游社 App 扫码确认，再读取绑定角色。

## 功能入口与平台差异

| 页面 | macOS 操作 |
| --- | --- |
| 首页签到 | 扫码登录、读取角色、游戏签到、社区签到、社区人工验证、官方动态轮播与结果查看 |
| 数据中心 | 公开样本总览、角色练度、深境/幽境排行与配队、卡池历史、复刻间隔、活动时间轴及 HTML 导出 |
| 抽卡记录 | 从账号或历史链接获取，按卡池、星级和名称筛选，分页查看，导入 JSON、导出 UIGF |
| 角色面板 | 公开展柜或本人米游社角色、专用扫码授权、查询验证、评分图片、权重配置与图片导出 |
| 战绩图片 | 幽境危战和幻想真境剧诗、本期或上期、单人或联机、人工验证与图片导出 |
| 圣牌管理 | 打开 XLSX、选择工作表和角色列、新增列名、添加截图、识别、人工修改数量、保存或另存 |
| 识图测试 | 选择图片、起始圣牌与角色，查看结果；不写入表格 |
| 腾讯文档 | 配置授权、读取工作表、预览替换、确认提交、核对上次保存及复制种类公式 |
| QQ群机器人 | 配置和启停、允许群、查看日志、配置公网验证入口 |
| AI 助手 | 接口/输出/联网/流程/群聊分组设置、搜索、多 Agent、图片输入、多轮对话、单次离线回答、请求摘要及阅读图片 |
| 常见问题 | 读取共用后端的 FAQ |
| 游戏启动与插件 | 显示 Windows 专用功能说明，不执行 macOS 游戏注入 |

macOS 版没有 Windows 本机游戏缓存获取入口，请使用登录账号或粘贴祈愿历史链接。游戏启动、DLL 注入和随包插件依赖 Windows，不在 macOS 上执行。本人账号的深境螺旋查询仍按共用后端规则暂停；数据中心的公开深境样本统计独立于账号查询，可以使用。

圣牌截图通过文件选择器添加；文件打开和保存使用 macOS 原生对话框。Windows 使用指南中的拖放或游戏缓存步骤不适用于此版本。

账号、接口和机器人操作仍需用户提供自己的授权。查询验证码由用户亲自完成；群友的公网验证还需要自行部署 HTTPS 域名及反向代理。

## 背景与液态玻璃

启动器背景按内容区域尺寸等比放大并居中裁剪，填满区域；背景宽高比与窗口不同时会裁掉边缘，不再按报告图片的完整显示模式留下两侧空白。二维码、角色评分图、战绩图片仍完整显示，不按背景方式裁剪。

macOS 26 及以上使用原生 `glassEffect` 绘制浮动操作栏，导航和工具栏沿用系统样式；主要阅读卡片保持普通材质，不叠加整页玻璃。macOS 14/15 回退为普通材质，“降低透明度”开启时浮动操作栏使用实体底色。接口依据 [Apple Liquid Glass 文档](https://developer.apple.com/documentation/technologyoverviews/adopting-liquid-glass)，本次使用 macOS SDK 26.5 编译，最低系统版本仍为 macOS 14。

官方动态从米哈游启动器公开接口读取，提供活动、公告和资讯，以及可暂停的轮播；悬停和键盘聚焦时暂停轮播。数据中心使用 Windows 版相同的五个公开数据接口，支持筛选、历史统计期、分页和导出。公开请求使用不保存 Cookie 的独立网络会话，不占用账号业务队列；失败保留原获取时间的缓存。活动时间轴使用独立非持久 WebKit 会话，报告内容不包括账号授权或 AI 对话。详细来源见 [官方动态](UI布局说明.md) 与 [数据中心](数据中心.md)。

社区签到提示需要验证时，点击“验证社区签到”，在浏览器本人完成后点击“完成”，再执行签到。验证成功本身不会自动重复提交签到。

AI 设置集中为五个分组，保存、连接测试和清除配置保持可见。“本次离线回答”只禁止当前请求调用联网工具，不改变已保存的联网配置；回答仍会请求用户配置的模型接口，并非本机离线模型。请求记录仅显示编号、状态与耗时。

## 数据、升级与移除

默认目录：

```text
~/Library/Application Support/GenshinAssistant/
├─ 塔罗牌.xlsx
└─ 数据/
```

应用底部的文件夹按钮或应用菜单“打开数据目录”可打开 `数据/`。替换应用前先退出，保留上面的整个目录；新的应用不会覆盖已经存在的默认表格。移除 `.app` 不会自动删除账号配置、存档或表格。

Windows 使用 DPAPI；macOS 使用数据目录下 `.authorization/key-v2` 中的本机文件密钥，通过 AES-GCM 保存授权，不访问 macOS 钥匙串或显示钥匙串授权窗口。密钥目录权限为 `0700`，密钥文件为 `0600`。此方式依赖本机文件权限，不具有钥匙串的访问控制；备份和迁移时需连同密钥目录保留。旧版钥匙串授权不自动迁移，请重新登录或填写接口配置。Windows 授权文件不能直接作为 macOS 登录授权使用，迁移后需重新扫码和填写接口配置。聊天历史仅在内存中保留，关闭应用后清空。

开发时可以通过 `GENSHIN_DATA_DIR` 指定数据目录；默认表格位于该目录的上一级。不要让多个应用实例同时写入同一数据目录。

## 源码运行

准备 Python 3.12 或以上、可用的 Swift 编译器和 macOS Command Line Tools。Python、OCR 和其他依赖安装在项目 `.venv/`，下载缓存使用 `.pip-cache/`，生成文件使用 `build-macos/`，均不进入 Git。

在项目根目录执行：

```bash
# 首次安装与编译；Python 版本不合适时显式指定解释器
GENSHIN_PYTHON_BOOTSTRAP=/opt/homebrew/bin/python3.13 bash scripts/setup-macos.sh

# 开发启动
bash scripts/run-macos.sh

# 只重新编译原生前端，不运行测试
bash scripts/build-macos.sh

# 完整打包原生前端、Python 后端和资源，不运行测试
bash scripts/build-macos.sh --bundle
```

仅编译前端的开发包会使用项目 `.venv` 和 `run_service.py`，依赖当前源码位置；包含 `Contents/Resources/backend/assistant_service` 的完整包优先使用内置后端。修改 Python 后端后需重新执行 `--bundle` 才会更新完整包中的代码。

脚本使用本机签名构建可测试的开发包，没有完成 Developer ID 发布签名、公证或安装包发布。`GENSHIN_BUILD_DIR` 可修改构建目录；`GENSHIN_PYTHON` 可覆盖开发运行的 Python 解释器路径。

## 实现位置

- `macos_ui/Sources/App.swift`：应用入口、共享状态和原生文件选择。
- `macos_ui/Sources/Backend.swift`：子进程、JSON 行协议、进度、超时与未确认写入核对。
- `macos_ui/Sources/ContentView.swift`：导航、首页和扫码登录。
- `macos_ui/Sources/Appearance.swift`：背景填充、液态玻璃及可访问性回退。
- `macos_ui/Sources/PublicContent.swift` / `PublicPages.swift`：独立公开 HTTP、缓存、官方动态与数据中心页面。
- `macos_ui/Sources/CommunityVerification.swift`：社区签到验证生命周期。
- `macos_ui/Sources/RecordsPages.swift`：抽卡、面板和战绩。
- `macos_ui/Sources/CardsPages.swift`：圣牌、识图测试和腾讯文档。
- `macos_ui/Sources/ServicePages.swift`：机器人、AI 和常见问题。
- `macos_ui/Sources/Verification.swift`：仅接收公开验证码配置的 WebKit 验证窗口。
- `macos_ui/Sources/CredentialHelper.swift`：平台授权保护组件。
- `src/genshin_assistant/common/fonts.py`：Windows/macOS 中文报告字体候选。
- `packaging/macos/`：应用信息和后端打包输入。
- `scripts/*macos*`：环境准备、编译、启动与图标封装。

前端通过标准输入输出连接共用服务，不另外实现签到、识别、评分或模型接口。写入超时后等待原请求结果，通过“核对上次操作”读取迟到的返回，不自动重发；服务停止时需要人工核对文件或在线表格后再重新打开。退出通过关闭标准输入让后端处理已提交操作并停止机器人。

## 2026-10-12 更新验证

- 原生前端和完整 `.app` 编译、打包通过，使用 macOS SDK 26.5；未打开应用或进行截图、视觉检验。
- 公开内容离线检查通过：官方链接与动态校验、筛选参数编码、混合统计数据解析、响应限制和无缓存状态；不访问网络。
- 社区签到、社区验证和桌面单次离线路由 10 项针对性 Python 测试通过，使用模拟接口；未运行加密或钥匙串测试。
- 当前周期未重复全量回归，真实接口可用性、图片构图、系统材质效果和窗口缩放由用户手动确认。

## 初始实现验证记录

- 原生前端编译通过，用户已手动检查界面；按用户要求不继续重复基础 UI 操作测试。
- 非加密回归共 114 项，113 项通过、1 项跳过，覆盖表格、抽卡、导出安全、战绩、公开角色面板和 AI 阅读图片。
- 全量 621 项测试曾尝试运行，但包含依赖本机授权保护的失败，不能视为完整回归通过。用户随后要求停止加密测试，未继续运行此类测试。
- 真实账号登录、实际签到、接口计费请求、QQ 群接入及公网验证未作为本次自动验证结论。

改动仅保存在本地；提交、推送或创建 Pull Request 需要用户测试后另行明确授权。
