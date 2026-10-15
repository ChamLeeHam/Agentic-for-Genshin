# 本机公用攻略知识库与懒更新

桌面对话和显式群 AI 问题共用本机公开攻略库。原有账号业务、图片分析和群聊日报保持独立。RAG 各阶段使用当前主模型，切换 DeepSeek/GLM 时保留攻略与身份资料，不沿用旧服务商的阶段模型。

## 安装与配置

macOS：AI 助手 → 知识库。选择本地模型并启用 RAG；已有 API 配置兼容保留。

| 配置 | 默认与用途 |
| --- | --- |
| Embedding 方式 | 本地，或独立 OpenAI 兼容 API |
| 本地模型 | `multilingual-e5-base-fp16`，768 维 |
| 设备 | 自动：CUDA → Apple GPU/Core ML → CPU；可固定 CPU |
| 相似度阈值 | 本地默认 0.80，范围 0–1；不是正确率或统计置信度 |
| 检索条数 | 3，范围 1–5 |
| 有效期 | 30 天，范围 1–365 天 |
| API 配置 | 独立地址、模型、密钥、维度；不借用聊天/搜索密钥 |

本地使用 [intfloat/multilingual-e5-base](https://huggingface.co/intfloat/multilingual-e5-base) 的 [Xenova ONNX FP16 权重](https://huggingface.co/Xenova/multilingual-e5-base/tree/main/onnx)，模型约 555 MB、tokenizer 约 17 MB。模型支持中英等多种语言；FP16 比先前中文 int8 方案更大，不需要 PyTorch 或独立模型服务。CPU 执行使用已有 ONNX Runtime；CUDA 需要可用的 ONNX GPU 运行时及匹配驱动，避免同时安装相互覆盖的 CPU/GPU 包。

ONNX 不提供 PyTorch 的 `MPSExecutionProvider`。Apple GPU 使用 Core ML，配置 CPUAndGPU；不将 Core ML 标成 MPS。部分算子可能在 CPU 上执行，设置页显示当前注册后端和回退结果。GPU 初始化或推理失败会回退 CPU，不能只因为发现 GPU 后端就断言整张计算图都使用 GPU。

本机完整包包含模型。新环境运行 `.venv/bin/python scripts/install-local-embedding.py`，首次 `scripts/setup-macos.sh` 会调用此脚本。应用内“安装/修复本地模型”对应 `ai_rag_install` RPC，保留自动安装入口。固定远端版本及 SHA256；下载到 `.partial`，验证成功后替换；正确文件不重复下载。普通问题不自动下载模型。

开发模型放在 `.models/embedding/`，完整包只复制当前模型，排除旧模型及运行缓存。应用内安装放在数据目录 `知识库/embedding/`；模型、Core ML 编译缓存和数据库不进入 Git。CLI `--directory` 可指定模型目录；Windows 下载、环境和缓存请放 D 盘。首次 GPU 编译可能较慢，之后复用缓存；可选 `--device cpu` 做 CPU 自检。

DeepSeek 官方没有列出的向量接口不会被自动尝试。若选择 API，请自行填写实际支持 `/embeddings` 的服务；模型名、地址或维度改变后使用独立集合。现有 Token 统计只包含聊天模型调用，不含 Embedding API 用量。

## RAG 优先与联网条件

RAG 开启后，攻略/游戏知识问题先检索本机库。判断是否主动联网使用独立规则，“攻略”“养成”本身不是联网要求：

1. 普通请求：先识别明确角色或检索有来源的身份候选，再检索攻略。命中则依据缓存回答，不调用搜索。
2. 明确要求联网、搜索、最新或实时资料：不以缓存命中阻止搜索，读取新网页资料后再更新知识库。
3. 未命中或索引暂不可用：只有本轮允许联网时才调用现有搜索工具。
4. 禁止联网：本地 Embedding 仍可检索已有攻略；未命中返回说明，搜索次数为零。API Embedding 会跳过，避免发送远端向量请求。

普通聊天及库外知识问答不自动暴露网页工具；明确要求联网时仍允许原有联网流程。该门控针对 AI 搜索工具，不改变用户主动执行签到、角色查询等原有业务接口。

网页搜索复用已注册的 `web_search`（Tavily/Brave），最多五个结果。优先采用 API 提供的正文；缺失时复用受控 HTML 提取器，不执行网页 JavaScript。只得到摘要、正文缺失或清洗不合格时不保存攻略。

## 从资料识别角色，不预设外观关系

程序只保留已有标准角色名/中英文名表，没有预置外观、服装或玩家绰号到具体角色的关联。

清洗模型可以提交 `identity_quote`：引用网页中关于角色身份、别名或外观的原文，不超过 280 字，必须逐字出现在对应来源正文中。虚构的外观描述不入库。身份索引由这些有来源的引文形成，随原攻略有效期过期。

描述式问题先向身份集合检索候选，再让当前主模型依据候选引文核对身份。模型只能从实际返回的候选中选择；资料不支持、描述有否定或多个角色都可能时，要求用户确认，不凭模型记忆硬猜。确认身份后用准确角色名重写查询，并通过 Chroma `topic` 限定攻略检索。

身份资料未命中时，可搜索原描述，保留特征而不猜角色名。网页清洗结果必须同时提供有出处的身份原文和明确的身份判定，才会按该角色回答及入库；否则说明缺口并要求补充信息。不会因为泛化攻略相似就把未知描述绑定到某个角色。

明确角色的命中通常只需一次回答调用；描述角色时额外使用一次身份核对调用。未命中时复用身份判定生成的查询，避免再付一次关键词提取调用；通常仍为关键词/身份、清洗、回答三次。

## 向量与后台更新

仅使用 Chroma `PersistentClient`，数据库在应用数据目录 `知识库/chroma/`，不搭外部向量数据库服务。公用指软件中的会话/用户共用本机资料，不是联网同步库。

集合 ID 包含 schema 版本、Embedding 方式、规范化地址、模型、维度；本地还包含固定权重版本、FP16、mean pooling 与前缀策略。不同模型即使维度相同也不能混用；旧中文模型集合不按新模型查询。聊天模型、聊天密钥和用户身份不参与向量集合身份。

E5 使用 `query: ` 与 `passage: ` 前缀、按 attention mask 的 mean pooling 和 L2 归一化。按真实 token 偏移切分长文本，保留完整的中文、英文及混合正文；不把长段落静默截成前 512 tokens。查询输入仍受限制，最终回答会收到完整的本轮问题和本人对话上下文。

异步更新队列最多八个等待任务，单个工作线程，分批嵌入；本地/远端更新时限分别为 180/90 秒，不继承已结束请求的截止时间。写入保存公开文本、主题、来源和抓取时间，不保存用户问题、聊天正文或密钥。同源同主题刷新会替换旧 Chunk，清除过期资料。更新失败不重复模型回答、不自动重试计费请求。

## 验证与实现

加速器先在独立子进程执行真实推理自检；原生驱动崩溃、初始化失败或超时会回退 CPU，失败记录保存在本机运行缓存。点击安装/修复会清除自检记录和已加载会话，再次检测设备。Mac 使用 Core ML 的兼容 NeuralNetwork 模式和固定输入形状，实际由 Metal GPU/CPU 调度；不是 PyTorch MPS。

CUDA 优先选择以 ONNX Runtime 实际提供 CUDA 后端为前提。Windows/Linux 的普通 CPU 发行版不会自动获得 CUDA；需 GPU 发行版及匹配驱动。本机验证了 Apple Core ML 和 CPU，CUDA 分支通过模拟后端顺序测试，未在真实 NVIDIA 设备执行。

- `tools/providers/local_embeddings.py`：多语言模型、硬件后端、分块与向量计算。
- `ai/rag/entities.py`：从真实引文检索身份候选。
- `ai/rag/service.py`：身份核对、RAG 优先及联网分支。
- `ai/rag/store.py`：持久化、隔离、有效期及后台更新。
- `ai/rag/install.py`：固定资源校验和安装。

运行 `PYTHONPATH=src .venv/bin/python -m unittest tests.ai.test_rag tests.ai.test_local_rag` 验证中英检索、来源约束、GPU 优先/回退和联网分支。`scripts/check-rag-local-package.py` 用真实包内模型与 Chroma，以及本机模拟聊天接口验证跨语言身份检索和 DS/GLM 切换，不请求真实外部模型或搜索服务。Windows 共用后端及 RPC，本次新增界面在 macOS。
