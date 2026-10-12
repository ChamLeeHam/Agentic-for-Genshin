# AI 基线冻结与对比（A01-05）

将同一批案例的回放和质量检查结果冻结为基线，再按案例、请求、检查项对比后续改动。整个过程不调用线上模型、搜索或群接口。

## 使用

先按 A01-03 回放、A01-04 检查，再冻结报告：

```powershell
.\scripts\freeze-ai-baseline.ps1 -ReplayReport D:\Downloads\replay.json -QualityReport D:\Downloads\quality.json -Label "改动前" -OutputPath D:\Downloads\baseline.json
.\scripts\freeze-ai-baseline.ps1 -ReplayReport D:\Downloads\new-replay.json -QualityReport D:\Downloads\new-quality.json -Label "改动后" -OutputPath D:\Downloads\candidate.json
.\scripts\compare-ai-baselines.ps1 -Baseline D:\Downloads\baseline.json -Candidate D:\Downloads\candidate.json -OutputPath D:\Downloads\comparison.json
```

`-PythonPath` 可指定项目开发环境。对比命令同时生成 HTML 阅读页。Python CLI 对应 `python -m genshin_assistant.ai.evaluation baseline` 和 `compare`。

## 记录与边界

- 基线保存代码提交号、是否存在源码改动、实际运行源码哈希、案例 Schema 和案例集版本、模型阶段配置。源码哈希识别尚未提交的改动；旧回放没有版本信息时保留未知，不使用当前代码版本补填旧记录。
- 案例指纹包含问题、夹具、预期和图片。修改其中任一内容会标为不可比，不把换案例当作效果改善。新增、移除案例、变更请求和检查项单独列出。
- 质量报告必须绑定原回放。未填人工复核继续待复核；新增失败按检查项列出。已有结论变成待复核会提示结论丢失。回答变成兜底、错误或夹具异常另列执行异常。
- 保存每个请求的虚拟耗时、模型和工具调用数。并发请求耗时从该请求开始到完成计算，不能直接把完成时刻当耗时。请求耗时合计不等于整批运行时间。
- 离线模型名是 replay-*，耗时是虚拟时间，token 是夹具明确提供的 usage，不代表真实供应商性能或费用。不读取日常模型配置或密钥。本阶段建立的是离线基线；在线耗时、费用对比需要后续真实运行观测接入，不能用这份离线报告代替。
- 未返回 usage、仅部分调用返回、布尔或不一致计数均记为未知。完整 token 合计及差值必须有全部调用的有效 usage；部分返回独立保存，不能当完整总量。无模型调用的请求可以确定为零。
- 冻结文件不可覆盖，并以快照指纹检查后续意外修改。该指纹防止误用，不认证人为重新签写的文件。新版本应另存快照，对比输出不得覆盖输入。

固定模型回复只验证调用流程和检查机制，真实回答质量仍需针对实际输入和输出复核。A01-04 的在线观察记录不能直接套用到离线夹具回答上。

CLI 返回0表示冻结成功，或可比案例未发现新增异常；1表示对比报告已生成但含新增失败、执行异常或需要核对的版本/结论；2表示输入或输出问题。没有新增失败不代表所有待复核项已通过。
