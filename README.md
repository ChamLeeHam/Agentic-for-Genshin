# 原神小助手 WinUI 源码

作者 Ricardo.CHEN。前端 C# / WinUI 3，业务服务 Python。

代码先提交到 `CT01` 或开发分支，再通过 Pull Request 合并到 `main`。
每个本机克隆需要单独启用防误推规则，见[本地分支保护说明](docs/本地分支保护.md)。

- native_ui：窗口、原生导航、头像菜单、扫码弹窗、表格预览、设置。
- native_service.py：本地标准输入/输出 JSON 服务，无监听端口。
- core.py：离线 RapidOCR 识图与保留格式的 Excel 更新。
- miyoushe.py：米游社扫码授权、原神游戏与社区签到。
- tencent_docs.py：腾讯普通表格读写、备份、数字类型和读回复核。
- launcher_theme.py：公开国服启动器静态主题，缓存及官方 CDN 校验。
- gacha.py：祈愿临时授权、分页、UID 校验、本地去重合并、统计及 UIGF 导入导出。
- native_ui/WeaponIcons.cs：武器编号/名称匹配、公开 CDN 图片异步加载与 D 盘缓存，最多三路下载。
- native_ui/Assets/weapon-icons.json：武器图片索引；来源及许可见同目录 weapon-icons-LICENSE.txt。
- secure_store.py、avatar_core.py、faq_data.py：加密、头像、FAQ。
- assets：OCR 示例、图标、用户指定背景、表格模板。
- bot_concurrency.py：有界公平指令队列与按资源键保护的锁；test_bot_concurrency.py覆盖突发接收、并行处理、同成员FIFO、正确@、满队列提示、断线保留及扫码取消。

在 D 盘建立 Python 虚拟环境，安装 requirements.txt。
安装官方 .NET 8 SDK；NuGet 与开发缓存也放 D 盘。
本项目已使用 .NET SDK 8.0.425、WindowsAppSDK 1.7.250606001 编译。

在项目目录运行 PowerShell：

```powershell
$env:DOTNET_CLI_HOME = "$PWD\.dotnet-home"
$env:NUGET_PACKAGES = "$PWD\nuget-cache"
$env:PYINSTALLER_CONFIG_DIR = "$PWD\.pyinstaller"
python -m unittest test_native_service test_gacha -v
python -m PyInstaller assistant_service.spec --distpath dist-native-service --workpath build-native-service
dotnet publish native_ui/GenshinAssistant.csproj -c Release -p:Platform=x64 -o dist-winui
Copy-Item dist-native-service/assistant_service dist-winui/backend -Recurse
Copy-Item assets/塔罗牌_UID模板.xlsx dist-winui/塔罗牌.xlsx
```

原生前端从 backend/assistant_service.exe 启动业务服务，并重定向标准输入输出，
不创建控制台窗口。发布使用完整自包含运行库，不依赖目标电脑安装 SDK。
默认“数据”和塔罗牌.xlsx 位于 EXE 旁；可选 runtime.json 仅用于路径设置：

```json
{"data_dir":"数据","workbook":"塔罗牌.xlsx"}
```

开发时可增加 python_path、service_script 指向 D 盘的 Python 与 native_service.py。
发布包中无需这两个字段。授权令牌、Cookie、SToken 不进入源代码或 runtime.json。
米游社授权与腾讯授权均使用 Windows DPAPI，不宜跨 Windows 账户复制。

本机更新时保留数据目录及用户表格。不要把“数据”、账号授权、个人头像缓存
或备份放进公开源码/便携包。真实签到仅由用户明确点击，在线覆盖有本机预览确认。
祈愿获取由用户点击触发，临时授权仅用于官方查询，不写入存档；请求错误不输出链接或令牌。
缓存使用 CreateFileW 的 GENERIC_READ 与 FILE_SHARE_READ/WRITE/DELETE，
兼容游戏浏览器现有映射与删除句柄；所有句柄读取后关闭，不修改游戏文件。
逐文件处理占用与删除竞态，无法读取时继续扫描，并向用户提示其他获取方式。
武器图片下载使用独立无 Cookie 客户端，固定公开 CDN，不发送 UID 或账号授权。
列表仅为实际展示的武器加载图片，同一图片并发请求合并，图片失败不影响记录查看。
离线预览只读缓存。新增 weapon icon checks 可在 native_ui/checks/WeaponIcons 项目中运行，
传入 D 盘测试目录和 Assets/weapon-icons.json；--live 可额外核对三张公开图片下载。
协议参考 DGP-Studio/SnapHutaoArchive、biuuu/genshin-wish-export；互换文件参考 UIGF-org v4.2。

界面布局参考 FufuLauncher；没有复制该项目源码。WinUI、.NET、Python、
RapidOCR、ONNX Runtime 和其他依赖分别适用其自身许可，见依赖官方仓库与 LICENSE 文件。

QQ群机器人：qq_bot.py 为独立的官方 WebSocket 接入与成员业务模块；
native_ui/MainWindow.Bot.cs 为配置页面。引用腾讯公开协议，未复制腾讯 SDK 源码。
新增 websocket-client 依赖，安装在项目 D 盘虚拟环境中。默认不开启、不自动连接。
成员授权按 AppID + 群标识 + 成员标识隔离并加密，扫码仅私聊发送，
回原群确认实际绑定 UID 后才持久化。桌面米游社授权不进入机器人模块。
group / C2C OpenID 不假设相同，通过临时配对码连接并由原群成员二次确认。
bot_status 不返回 AppSecret 或成员令牌，错误仅返回受控说明及数字错误码。
请求队列有界、事件去重、发送关联入站 msg_id，图片下载拒绝跳转与其他域名。
抽卡文件操作与桌面端共享锁，识图临时文件处理后删除，无群命令写入表格。
运行 test_qq_bot.py 使用模拟 QQ、米游社请求，不向真实群发送或执行真实签到。
官方协议参考 https://github.com/tencent-connect/qqbot-nodejs/blob/main/USAGE.md
和 https://github.com/tencent-connect/bot-docs/tree/main/docs/develop/api-v2 。

战绩图片：battle_records.py 负责原神国服三项战绩的 GET 查询、受控结构转换和
Pillow 图片绘制；MainWindow.Battles.cs 负责本地预览与另存，qq_bot.py 新增战绩图片指令。
使用现有 Cookie 授权查询绑定角色，查询型 DS 按实际 query 构造；没有修改可见性设置。
原始返回仅在内存处理，缓存只保留已选字段和公开图片地址，不保存请求头或登录令牌。
缓存按米游社账号 / UID / 类型 / 期数 / 模式隔离；登出和切换账号会清空界面图片。
角色图片采用独立无授权客户端、固定官方域名、禁止重定向、并发与下载大小限制。
协议与模型参考 seriaati/genshin.py 和 BTMuli/TeyvatGuide，独立实现，不复制模板源码。
导出的 PNG/JPG 是小助手生成的战绩图，字体读取 Windows 已有微软雅黑，不额外安装字体。
新增 test_battle_records.py 核对期数选择、缺失状态、账号隔离、只读查询和图片安全边界。

战绩人工验证：record_verification.py 使用同域 card/wapi/createVerification 生成验证码；
原生 WebView2 仅加载验证码供应商组件，不传递米游社 Cookie/SToken，不读取外部浏览器状态。
只有用户主动完成组件返回结果后，才向 card/wapi/verifyVerification 提交一次 POST；服务器返回有效 challenge 后，仅使用 x-rpc-challenge 重试原战绩 GET 一次。
结果按现有账号、授权与设备绑定，仅在内存短期使用；接收浏览器结果不等于服务器已验证成功。
当前接口已核对为极验 v3；遇到尚未支持的格式明确报错，不生成或自动提交虚假结果。
窗口禁用其他导航与外部资源，关闭、退出或换号会取消待处理结果。
新增 test_record_verification.py；--verification-ui-probe 只检查本地测试 HTML 与消息通道，
不创建、展示或解答真实验证码。软件缓存明确放在 D 盘，未新增 C 盘安装项。

验证窗口修复：WinUI NavigateToString 的导航可能使用 data:text/html URL，导航与消息校验仅信任本次生成的完整页面和 nonce。
本地页面检查复用生产 HTML 和限制，模拟组件成功、加载失败及超时，检查错误 nonce 和外部页面跳转被拒绝。测试不请求真实验证码、不产生或提交答案。

战绩验证协议修复：GET createVerification 使用 is_high=true，创建及提交均绑定 x-rpc-challenge_path 到所选战绩的完整端点。
用户完成验证码后只提交一次 POST card/wapi/verifyVerification；仅将服务器返回的 challenge 放入下一次匹配账号、UID、类型、期数和模式的查询。
不再把控件 geetest_* 字段直接附到战绩 GET；服务器拒绝、网络未确认或响应缺失时不生成凭据、不自动重新提交。验证与战绩请求版本一致。

验证码拒绝诊断：生成和提交分别显示错误阶段。未知代码 10306 不被臆断为过期或错误答案，不自动重复提交。
固定诊断字段仅包含时间、阶段、端点名称、战绩类型、HTTP/retcode、软件接口版本和经过严格筛选的简短服务器文字。排除所有请求头、UID、验证码标识及 proof 值。

英文服务器错误仅保留通用错误词表；未知单词、URL、数字和验证码字段值不被显示或写入文件。支持 message/msg 两种说明字段，同时记录服务器是否提供说明。

桌面深境螺旋暂时禁用：下拉项 IsEnabled=False，默认选择幽境危战。界面及桌面服务禁止深渊获取/验证码请求；缓存、归档及其他战绩功能保留。

QQ群战绩：危战/幽境危战与剧诗/幻想真境剧诗分别路由到 onslaught/theater，生成并上传 JPEG 媒体后关联原群消息回复。参数错误先行拒绝；成员授权与 UID 隔离。群深渊指令同步禁用，返回说明而不发起查询。test_qq_bot.py 覆盖两类指令、期数/模式、媒体回复、成员隔离及验证失败时不发送图片。


角色面板：character_panel.py 使用 Enka 公开 UID 展柜接口，唯一允许的 UID 请求为
https://enka.network/api/uid/{UID}（规范路径不带结尾斜杠，避免 308）；只读、无 Cookie、固定 User-Agent、超时/大小限制、拒绝跳转，尊重 ttl。
图标只由受控图标名拼接 https://enka.network/ui/{icon}.png，缓存使用哈希文件名，禁止任意 URL/本地路径。
原始角色装备按单个 UID 缓存，舍弃签名、owner 与不必要的玩家资料，机器人先检查本人群绑定与原神角色归属。
MainWindow.Panel.cs 提供原生选择、缓存预览、评分与图片导出。输入在请求期间禁用；切换 UID/角色/方案清除旧图片。
评分引擎为独立实现的“提瓦特参考 v2”，使用固定系数和角色收益权重，采用未取整分数汇总、half-up显示。
有效词条根据平均档位而非append ID个数计算；小数值词条0.3折算与满级五星100%权重双暴头+20由两张用户截图校验，未校验的头冠补偿不外推。
强化计数仍用官方 affix ID 核对，缺失时 effective_rolls/upgrades 未知，effective 平均词条数可从属性数值计算。
panel-teyvat-weights.json 从刻晴办公桌 Apache-2.0角色配置转换，保留来源commit、许可和NOTICE；旅行者按元素选择权重。
assets/panel-*.json 包含官方元数据；来源见 panel-data-sources.txt，权重许可见 panel-keqing-LICENSE.txt 与 panel-keqing-NOTICE.txt。
喵喵MIT数据仅用于圣遗物名称索引；旧panel-weights.json为历史快照，不再参与计算，许可保留在 panel-miao-LICENSE.txt。
test_character_panel.py 校验两张截图总分/单件/攻击双暴小数词条、换装备后重新评分、头冠条件、基础攻击独立性、总分取整、旅行者元素以及缓存与输入边界。
test_qq_bot.py 和 test_native_service.py 覆盖群指令、成员归属、本地 RPC 和导出保护。离线示例图片不使用真实账号数据。

新角色资料：panel_metadata.py 只读取固定公开JSON，独立匿名请求、超时/大小限制、拒绝跳转，验证完整结构后原子保存到数据/角色面板/资料/metadata-v1.json。
不下载/执行远程JS，不从喵喵引入评分权重。按24小时缓存；失败保留旧资料并抑制自动重试15分钟。
assets/panel-metadata.json 是内置离线快照，补充MIT角色元素/天赋ID与装备ID索引；缺失中文名称时按装备族编号匹配（末位不同的同族圣遗物兼容）。
新角色头像只接受MIAO_CHAR_编号，通过受控中文名称拼接喵喵固定face.webp路径；已有Enka角色图标仍走原来源。奥黛塔、沃雅妮莎和薇斯纳的小头像内置，离线可显示。
assets/panel-guide-weights.json 明确分离养成推定方案，不覆盖公开提瓦特角色表。未能读取视频字幕，不宣称小程序精确百分比。

## 群机器人并发与回复

QQBot使用6个常规任务+2个短指令任务、独立扫码轮询和忙碌提示线程。CommandQueue按(group_openid,member_openid)建立FIFO队列与运行标记，轮转可执行的成员；两张OCR同时处理，等待资源的OCR仍留在队列。接收线程不执行HTTP/OCR，也不等待业务锁。
消息去重键包括场景、目标、msg_id；过滤普通聊天后才登记指令，不再对同一成员实施静默两秒丢弃。总排队上限256，同一成员上限16；过载提示走独立有界队列。断线指令保留收到时间与按事件timestamp计算的deadline，重连不会延长被动回复有效期。
QQApi仅在刷新Token时持锁，每个发送线程使用独立requests.Session。回复为原始msg_id被动消息，msg_seq按每个消息对象原子递增，绝不自动重试已提交业务。群回复在正文首部使用经过验证的author.member_openid生成官方qqbot-at-user标签；正文中的交互尖括号转换为可见普通字符，私聊文本不改变。
角色面板的网络与渲染按数据目录+UID锁定，计算使用独立元数据快照；角色权重文件更新使用另一个共享锁。战绩按具体结果路径锁定，祈愿存档按目录+UID锁定并按排序获取多个UID锁，避免丢失合并与交叉死锁。锁引用计数归零后释放登记项，不无限保留成员/UID锁。
成员扫码状态短时间持QQBot锁，QR HTTP查询在锁外执行，取消后收到的旧验证结果不能恢复授权；成员认证续用/签到按绑定键保护。线程停止后才能修改凭据或重启；队列与扫码状态不会自动持久化。
协议来源：https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_groups_group_openid_messages.post.html
@来源：https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/trans/text-chain.html
群@修正版：群文字使用msg_type=2和markdown.content，不同时传content或media。群图片先上传获取file_info，发送Markdown@与说明，再以msg_type=7发送无content/markdown的纯图片；两条使用同一原始msg_id与相邻msg_seq。QQBot在任何HTTP请求前为该逻辑回复预留两个序号，发送失败的错误提示使用下一序号，避免碰撞、自动重试或重复执行业务。私聊二维码仍是单条富媒体，不改变原有扫码顺序。
Markdown正文转义用户可控的格式与交互字符，只有根据原author.member_openid生成的第一条@标签保留；每次发送前复查原始被动回复deadline。协议层模拟覆盖实际JSON字段、图片分离、序号、部分失败及超时。真实QQ客户端显示效果仍需用户在群内核对，模拟不能替代客户端实测。
Markdown来源：https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/type/markdown.html
saint_image.py为群自动图片本地结构筛选：亮蓝/浅色外框，428px归一化，窄长边界、凸包覆盖率与尖角宽度、均匀三列和行距；不加载OCR、不请求第三方识图服务。只有通过结构筛选才调用BotFeatures.recognize(automatic=True)。少于9个卡槽需至少2个高置信名称校对/冲突记录；多个校对名称确认同一偏移时重新按正确起始圣牌识别，明确手动指令不受该筛选限制。
接收事件携带auto_image标记，普通群图片/带日常说明的图片先作为有界候选排队，未确认的图片返回None且不回复；候选下载异常、过载和超时均不发送群提示。识图/圣牌识图明确指令、帮助等已有指令和私聊扫码维持原流程。test_saint_image.py覆盖真实圣牌截图及两张徽标、裁剪起点、聊天横幅、普通相册、头像、无名称短网格、自动错误和后续指令。
用户权重配置独立原子保存，校验七字段、数值与来源；只可设置当前缓存中的角色，桌面和群服务共享，旅行者按depot隔离。
新增RPC为panel_metadata_refresh/panel_weights_view/panel_weights_save；原生对话框允许保存/恢复默认并立即重画。
test_panel_metadata.py 覆盖新角色与装备、命座天赋、参考优先级、共享手动配置、非法数据、离线不联网、更新成功/回退及匿名请求边界。

## 大模型模块

llm_api.py 实现 OpenAI 兼容聊天、地址规范化、DPAPI 配置保存、公开配置遮蔽、两路调用限制，
每次请求使用独立 Session、禁用重定向、限定超时及响应大小，错误不透传服务商原始响应。
native_ui/MainWindow.Ai.cs + MainWindow.xaml 提供配置、测试和窗口内聊天；
native_service.py 的 ai_* RPC 与群 BotFeatures 共用同一 LLMClient，群 AI 仅处理明确的 @ AI 指令。ai_models 通过只读 GET /models 查询可用 ID，不保存输入草稿或自动选择模型。
bot_concurrency.py 对 AI 作业限制最多两路，其余作业调度和成员 FIFO 保持。
test_llm_api.py 只使用模拟 HTTP/群消息，覆盖密钥隔离、错误、并发、群开启条件及 RPC，共 29 项。
构建入口仍为 assistant_service.spec 与 native_ui/GenshinAssistant.csproj，无额外 SDK 依赖。

聊天协议参数核对来源：[OpenAI Docs · Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)。
官方 OpenAI 和明确的 GPT-5/6、o 系列模型使用 max_completion_tokens；其他兼容接口使用 max_tokens。不自动改用户填写的模型。

## 每个群成员独立多轮会话

ai_sessions.py 的 Conversations 使用 (AppID, group_openid, member_openid) 的 SHA-256 键，分配随机会话 ID；
不向服务商发送此键或会话 ID。最多 256 个内存会话，六小时无交互过期，LRU 限制。
最多五轮、24000 字上下文，整轮裁剪；失败不提交。每键短期锁覆盖该次请求，其他成员不被串行阻塞。
配置更换用 epoch 检查，避免把旧上下文发送给新地址；在途请求完成也不会恢复已清除的历史。
群 AI 新对话、AI 清空、AI 会话属于本地快速作业，仍遵循同一成员 FIFO。
新增 test_ai_sessions.py 验证成员/群隔离、ID、并发、裁剪、过期、失败、重置和配置变化。
模型地址参考：[白山智算官方 API](https://ai.baishan.com/docs/docs/llm-api.html)、[模型清单查询](https://ai.baishan.com/docs/docs/faq.html)。

## 群聊接收与心跳修正

只对可信 GROUP_AT_MESSAGE_CREATE 事件的非功能指令文本启用 direct_ai，保持已有指令优先、图片筛选、私聊与未 @ 的群聊行为。
QQ 网关等待 READY/RESUMED 后才发首次心跳，首次 ACK 后才标记在线；保留会话与序号恢复断线，仅无效会话或鉴权拒绝时清除。
test_qq_chat.py 覆盖直接 @、混用 AI 前缀、功能优先、禁用、图片隔离、鉴权时序、ACK 与 Resume。
协议来源：[腾讯官方事件与连接维护](https://github.com/tencent-connect/bot-docs/blob/main/docs/develop/api-v2/dev-prepare/interface-framework/event-emit.md)。

## GROUP_MESSAGE_CREATE 中的真实 @

qq_bot.bot_mentioned 在清除内容标签之前检查可信事件类型、mentions[].is_you===true，
或精确匹配当前 AppID/READY.user.id 的 @ 标签，与腾讯官方 mentionGate 一致。
直接聊天、AI 前缀与会话管理共用此判定；普通群聊和 @ 其他人保持静默。
空可选字段、文本 msg_elements、引用图片均作区分；仅向模型发送本条正文及自己的上下文。
参考：[腾讯官方 mention-gate](https://github.com/tencent-connect/qqbot-nodejs/blob/main/src/middleware/mention-gate.ts)。
test_qq_chat.py 新增七项模拟测试覆盖新版实际字段结构、标签、会话、功能优先与图片隔离。

## AI 输出上限与长回复

llm_api.py 的 output_tokens 默认 8192，可配置 256..32768；旧 DPAPI 文件只读恢复时缺省使用新额度，密钥、地址和开关保持不变。
原生 AI 页面增加数字输入与保存/恢复/清除检查，只改额度保留会话。finish_reason=length 时显示明确提示，未生成正文时提示提高额度；不输出 reasoning_content、不自动重试。
qq群长回复按转义后 UTF-16 长度安全拆成最多四段，每段 @ 原作者，预留第五个序号作失败提醒。逐段检查被动回复期限，失败不重复发送，容量不足时显式提示“继续”。
test_llm_api.py 覆盖旧配置、额度保存与无效值、真实请求字段、会话保留、部分正文与思考额度耗尽；test_bot_concurrency.py 验证分段完整性、Unicode、@、序号、容量、部分失败与过期。
参考：[智谱输出参数](https://docs.z.ai/api-reference/llm/chat-completion)、[QQ 被动回复限制](https://github.com/tencent-connect/bot-docs/blob/main/docs/develop/api-v2/server-inter/message/send-receive/send.md)。

## 群 AI 图文排版

ai_reply_layout.py 提供 wants_image、plain_reply、render_reply。超过 900 字或含代码围栏/Markdown 表格时，本地 Pillow 排版为 1..3 张 1080px 宽、最高 6000px、每张小于 6MB 的阅读图片；其余短文保守清理 Markdown。系统字体只读，不联网、不解释 HTML、不执行代码、不缓存聊天原文。
QQBot.reply_ai 保留模型原文给排版器，渲染只改变展示，不修改多轮会话上下文。图片先全部上传，再发一条可信作者@标题和所有图片；序号整体预留，最后保留第5条作失败提示。授权刷新后和每次业务请求前都检查被动回复期限。只有本地排版失败才能回退文字，网络发出后失败不重复模型调用、不改类型重发。
短文取消“指令：AI 对话”前缀。文字传输只中和 QQ 控制标签，普通代码<>原符号按 Markdown 转义保留；图片中的原始代码不改写。
test_ai_reply_layout.py 验证中文/代码/数学/路径/表格保真、分页和资源边界；test_ai_reply_transport.py 验证原作者@、多页序号、失败、期限和禁止不确定重试。
参考：[腾讯 Markdown 支持范围](https://github.com/tencent-connect/bot-docs/blob/main/docs/develop/api-v2/server-inter/message/type/markdown.md)、[腾讯被动回复](https://github.com/tencent-connect/bot-docs/blob/main/docs/develop/api-v2/server-inter/message/send-receive/send.md)。

## 多模态模型判断与群看图

新增 llm_vision.py，使用Pillow在内存去EXIF、等比缩放、压缩JPEG，限制单图768KB、最长2048px、最多3图；不抓取用户提供的任意URL。LLMClient支持标准text+image_url内容块；只接收本机处理的数据URL。模型能力参考服务商显式metadata和官方已知模型，未知状态不按名字中出现“vision/flash”猜测。新增vision_mode自动/支持/仅文字配置并DPAPI保存；元数据缓存按endpoint+key指纹+model隔离。

Conversations支持深拷贝图片内容、多轮文字追问、完整配对裁剪、每会话/全局图像缓存上限与旧会话淘汰。群图文消息只处理真实@且在允许群中，原功能命令优先、引用里的图片不附带发送。capability与配置epoch在下载前、发送前复核；图像API拒绝只给脱敏说明、不重试。

新增test_llm_vision.py涵盖模型判断、元数据保存前读取、权限隔离、压缩/元数据、图片编码校验、会话隔离/裁剪/重置/内存上限、配置信息变化、API拒绝、QQ新旧事件分流、原指令优先和发送原作者@。所有调用模拟，真实服务商的图片能力由使用者发图确认。
来源：[GLM官方图片接口说明](https://docs.z.ai/guides/vlm/glm-5.3-flash)。

## create_agent / LangGraph

llm_agent.py 使用 from langchain.agents import create_agent，返回的对象为 CompiledStateGraph。CompatibleModel 实现 LangChain BaseChatModel，将已有有界 OpenAI-compatible HTTP transport 接入 bind_tools/_generate，避免第二套凭据与客户端策略。AgentRunner 每次请求创建独立图，tools=[web_search]，工具用 @tool 定义；不使用外部 checkpointer 或远程 tracing。
agent_search.py 固定使用 DuckDuckGo 公开搜索，HTML结果提取标题/链接/摘要，解开搜索跳转但不访问任意返回URL。响应512KB、查询300字、最多5结果；明确NoAuth、不跟随HTTP重定向。查询含配置密钥时拒绝。用户信息不作为工具参数；真实来源写入最终回答。
运行预算最多3次模型调用、2次搜索、180秒，并通过ContextVar绑定QQ群被动回复期限。失败不重试，未知工具没有执行能力；取消web_enabled后仍走create_agent无工具图。LangSmith tracing_context(enabled=False)隔离环境变量，禁止上传对话。
requirement版本 langchain1.4.3/langgraph1.2.14，完整可重现依赖见 requirements-lock.txt。PyInstaller收集LangGraph命名空间与包metadata，并验证实际frozen Agent工具往返和原生设置。
来源：[LangChain Agents](https://docs.langchain.com/oss/python/langchain/agents)、[LangChain Tools](https://docs.langchain.com/oss/python/langchain/tools)。
