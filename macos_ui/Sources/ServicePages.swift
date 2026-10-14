import SwiftUI
import AppKit

struct BotPage: View {
    @EnvironmentObject var model: AppModel
    @State private var appID = ""
    @State private var secret = ""
    @State private var domain = ""
    @State private var port = "18765"
    @State private var remember = true
    @State private var enabled = false
    @State private var snapshot: Object = [:]
    @State private var statusRefreshError = false
    @State private var statusUpdatedAt: Date?
    func received(_ result: Any) {
        snapshot = result as? Object ?? [:]
        statusRefreshError = false; statusUpdatedAt = Date()
    }
    func refreshStatus() async {
        guard model.ready, !model.busy else { return }
        do {
            let value = try await model.backend.call("bot_status")
            guard !Task.isCancelled else { return }
            received(value)
        } catch {
            if !Task.isCancelled { statusRefreshError = true }
        }
    }
    var body: some View {
        Card("QQ群机器人") {
            TextField("AppID", text: $appID)
            SecureField("AppSecret（留空保留已保存密钥）", text: $secret)
            Toggle("在本机加密保存凭据", isOn: $remember)
            ActionFlow {
                Button("保存配置") { model.perform("bot_configure", ["app_id": appID, "secret": secret, "remember": remember]) { received($0); secret = "" } }.disabled(snapshot.flag("running"))
                Button("启动机器人") { model.performSequence([("bot_configure", ["app_id": appID, "secret": secret, "remember": remember]), ("bot_start", [:])], onStep: { method, value in if method == "bot_configure" { received(value); secret = "" } }) { received($0) } }.buttonStyle(.borderedProminent).disabled(snapshot.flag("running"))
                Button("停止") { model.perform("bot_stop", then: received) }.disabled(!snapshot.flag("running"))
                Button("刷新") { model.perform("bot_status", then: received) }
                Button("清除凭据") { model.perform("bot_forget", then: received) }.disabled(snapshot.flag("running"))
            }
            Label(snapshot.text("status", "正在读取状态…"), systemImage: snapshot.flag("online") ? "checkmark.circle.fill" : "arrow.triangle.2.circlepath")
                .foregroundStyle(snapshot.flag("online") ? .green : .secondary)
            if let updated = statusUpdatedAt { Text("状态更新于 " + updated.formatted(date: .omitted, time: .standard)).font(.caption).foregroundStyle(.secondary) }
            if statusRefreshError { Text("本地状态暂未刷新，稍后会继续读取；也可点击刷新状态。").font(.caption).foregroundStyle(.orange) }
            if snapshot.flag("running") && !snapshot.flag("online") { Text("连接尚未确认，请查看下方处理日志中的连接或重连提示。").font(.caption).foregroundStyle(.secondary) }
            Text("软件须保持运行；先在群内真实 @机器人发送“帮助”，再允许该群。账号绑定在机器人私聊中完成。").font(.caption).foregroundStyle(.secondary)
        }
        Card("已发现的群") {
            ForEach(snapshot.rows("groups").indices, id: \.self) { i in let row = snapshot.rows("groups")[i]
                HStack { Text(row.text("label")); Spacer(); Button("允许此群") { model.perform("bot_group", ["group": row.text("id"), "allowed": true], then: received) }.disabled(row.flag("allowed")); Button("停用此群") { model.perform("bot_group", ["group": row.text("id"), "allowed": false], then: received) }.disabled(!row.flag("allowed")) }
            }
            if snapshot.rows("groups").isEmpty { Text("等待群消息事件。").foregroundStyle(.secondary) }
        }
        Card("群友面板 · 公网验证入口") {
            Toggle("启用 HTTPS 验证入口", isOn: $enabled)
            TextField("HTTPS 域名，例如 https://verify.example.com", text: $domain)
            TextField("本机监听端口", text: $port)
            Button("保存验证配置") { guard let number = Int(port), (1024...65535).contains(number) else { model.error = "端口请填写 1024 至 65535 之间的整数。"; return }; model.performSequence([("bot_panel_configure", ["enabled": enabled, "origin": domain, "port": number]), ("bot_status", [:])], then: received) }.disabled(snapshot.flag("running"))
            Text("需自行部署域名和反向代理。未部署时保持关闭。").font(.caption).foregroundStyle(.secondary)
        }
        Card("群聊报告") {
            Text("在已允许的群内真实 @机器人发送“群聊报告 今天”或“群聊报告 昨天”；日期按北京时间划分。报告沿用 AI 流程中的整理模型，留空时使用主模型。")
            Text("仅覆盖机器人在线期间实际收到的群消息。需由群主在手机 QQ 的机器人设置中允许获取群内全部消息；离线或设置前的历史无法补取。停用群会清除该群素材。").font(.caption).foregroundStyle(.secondary)
        }
        Card("处理日志") {
            ForEach(snapshot.strings("logs").indices, id: \.self) { i in Text(snapshot.strings("logs")[i]).font(.caption).textSelection(.enabled) }
            Text("心跳已发送 \(snapshot.text("heartbeat_sent", "0")) · 已确认 \(snapshot.text("heartbeat_acks", "0"))").font(.caption)
            Text("排队 \(snapshot.text("queued", "0")) · 处理中 \(snapshot.text("processing", "0"))").font(.caption)
        }
        .task {
            // Local snapshots only; polling never reconnects or sends QQ messages.
            while !Task.isCancelled {
                await refreshStatus()
                do { try await Task.sleep(nanoseconds: 2_000_000_000) } catch { return }
            }
        }
        .onAppear { model.perform("bot_status") { received($0); appID = snapshot.text("app_id"); remember = snapshot.flag("remember"); let cfg = snapshot.object("panel_verification"); enabled = cfg.flag("enabled"); domain = cfg.text("origin"); port = cfg.text("port", "18765") } }
    }
}
struct AIPage: View {
    @EnvironmentObject var model: AppModel
    @State private var base = ""
    @State private var key = ""
    @State private var selectedModel = ""
    @State private var searchKey = ""
    @State private var provider = "tavily"
    @State private var query = "原神 官方"
    @State private var input = ""
    @State private var intent = ""
    @State private var review = ""
    @State private var format = ""
    @State private var reviewMode = "auto"
    @State private var capabilities = ModelCapabilityDraft()
    @State private var requestPolicy = AIRequestPolicyDraft()
    @State private var formatMode = "program"
    @State private var modelListProvider = ""
    @State private var tokens = "8192"
    @State private var remember = true
    @State private var group = false
    @State private var web = true
    @State private var multi = false
    @State private var stream = true
    @State private var fast = true
    @State private var models: [String] = []
    @State private var attachments: [String] = []
    @State private var preview: [String] = []
    @State private var showPreview = false
    @State private var searchResult: Object = [:]
    @State private var settingTab = "接口"
    @State private var offline = false
    @State private var requestInfo: Object = [:]
    @State private var showRequests = false
    @State private var clearConfiguration = false
    var config: Object { ["base_url": base, "api_key": key, "model": selectedModel, "search_api_key": searchKey, "search_provider": provider, "remember": remember, "group_enabled": group, "web_enabled": web, "multi_agent_enabled": multi, "intent_model": intent, "review_model": review, "format_model": format, "format_mode": formatMode, "review_mode": reviewMode, "output_tokens": Int(tokens) ?? 8192, "stream_enabled": stream, "fast_mode": fast] }
    func restore(_ result: Any) {
        let value = result as? Object ?? [:]
        requestPolicy.restore(value)
        base = value.text("base_url"); selectedModel = value.text("model"); provider = value.text("search_provider", "tavily"); remember = value.flag("remember"); group = value.flag("group_enabled"); web = value.flag("web_enabled"); multi = value.flag("multi_agent_enabled"); intent = value.text("intent_model"); review = value.text("review_model"); format = value.text("format_model"); reviewMode = value.text("review_mode", "auto"); formatMode = value.text("format_mode", "program"); capabilities.restore(value); tokens = value.text("output_tokens", "8192"); stream = value.flag("stream_enabled"); fast = value.flag("fast_mode")
    }
    var body: some View {
        HStack(alignment: .top, spacing: 18) {
            Card("AI 设置") {
                Picker("设置分组", selection: $settingTab) { ForEach(["接口", "输出", "联网", "流程", "群聊", "能力", "预算", "并发"], id: \.self) { Text($0).tag($0) } }.pickerStyle(.menu)
                settingsContent
                Divider()
                ActionFlow {
                    Button("保存配置") { saveConfiguration() }.buttonStyle(.borderedProminent)
                    Button("连接测试", action: testConnection)
                    Button("清除 API 配置") { clearConfiguration = true }
                }
            }.frame(width: 370)
            Card("对话") {
                ActionFlow {
                    Button("新对话") { model.aiHistory = []; model.aiDisplay = []; attachments = []; model.aiSession = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased() }
                    Button("阅读版") { if let last = model.aiDisplay.last(where: { $0.text("role") == "assistant" }) { model.perform("ai_reply_preview", ["text": last.text("content")]) { preview = ($0 as? Object)?.strings("pages") ?? []; showPreview = true } } }.disabled(!model.aiDisplay.contains(where: { $0.text("role") == "assistant" }))
                }
                if model.aiDisplay.isEmpty { ContentPlaceholder(title: "保存模型配置后开始对话") }
                ForEach(model.aiDisplay.indices, id: \.self) { i in let message = model.aiDisplay[i]
                    VStack(alignment: .leading, spacing: 8) { Text(message.text("role") == "user" ? "你" : "AI 助手").font(.caption.bold()).foregroundStyle(.secondary); Text(message.text("content")).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }.padding(14).background(message.text("role") == "user" ? Color.accentColor.opacity(0.08) : Color.primary.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
                }
                Toggle("本次离线回答（不调用联网工具）", isOn: $offline)
                TextEditor(text: $input).font(.body).frame(minHeight: 110).overlay(RoundedRectangle(cornerRadius: 8).stroke(.secondary.opacity(0.3)))
                ForEach(attachments, id: \.self) { Text(URL(fileURLWithPath: $0).lastPathComponent).font(.caption) }
                HStack { Button("添加图片") { attachments = Array(chooseFiles(["png", "jpg", "jpeg", "webp"], multiple: true).prefix(3)) }; if !attachments.isEmpty { Button("移除图片") { attachments = [] } }; Spacer(); Button("发送", action: send).buttonStyle(.borderedProminent).disabled(input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) }
                if !requestInfo.isEmpty { Text("最近请求：\(requestInfo.text("request_id")) · 耗时 \(requestInfo.text("elapsed_ms", "—")) ms · 模型调用 \(requestInfo.text("model_calls", "—")) 次").font(.caption).foregroundStyle(.secondary) }
                if requestInfo["usage"] is Object {
                    let usage = requestInfo.object("usage")
                    Text("服务商用量：输入 \(AIRecordPresentation.number(usage, "input_tokens")) · 输出 \(AIRecordPresentation.number(usage, "output_tokens")) · 合计 \(AIRecordPresentation.number(usage, "total_tokens")) token").font(.caption).foregroundStyle(.secondary)
                    if !usage.flag("usage_complete") { Text("本次用量不完整；完整诊断请查看运行记录。").font(.caption).foregroundStyle(.secondary) }
                }
                Button("查看运行记录") { showRequests = true }
                Text("聊天仅保留在内存中。模型和搜索请求按服务商额度计费。").font(.caption).foregroundStyle(.secondary)
            }
        }
        .onAppear { model.perform("ai_config", then: restore) }
        .confirmationDialog("清除 API 配置？", isPresented: $clearConfiguration) {
            Button("清除", role: .destructive) { model.perform("ai_forget") { restore($0); key = ""; searchKey = ""; model.aiHistory = []; model.aiDisplay = [] } }
            Button("取消", role: .cancel) {}
        } message: { Text("删除本机保存的聊天与搜索密钥、地址和模型，并关闭群 AI。") }
        .sheet(isPresented: $showRequests) {
            VStack { ScrollView { AIRecordsPage().environmentObject(model).padding(20) }; Button("关闭") { showRequests = false }.disabled(model.busy) }
                .padding(12).frame(minWidth: 820, idealWidth: 1000, minHeight: 640, idealHeight: 760)
                .interactiveDismissDisabled(model.busy)
        }
        .sheet(isPresented: $showPreview) {
            VStack { ScrollView { ForEach(preview.indices, id: \.self) { i in if let data = Data(base64Encoded: preview[i]), let image = NSImage(data: data) { Image(nsImage: image).resizable().scaledToFit() } } }; Button("关闭") { showPreview = false } }.padding().frame(width: 720, height: 720)
        }
    }
    func saveConfiguration(clearSearchKey: Bool = false) {
        guard let budget = Int(tokens), (256...32768).contains(budget) else { model.error = "输出上限请填写 256 到 32768 之间的整数。"; return }
        guard let configuration = validatedConfiguration() else { return }
        var actions: [(String, Object)] = [("ai_configure", configuration.merging(["search_clear_key": clearSearchKey]) { _, new in new })]
        let savedProvider = capabilities.provider, savedModel = capabilities.model, savedModes = capabilities.modes
        let saveProfile = settingTab == "能力" && !savedModel.isEmpty && !savedProvider.isEmpty && base.trimmingCharacters(in: .whitespacesAndNewlines) == savedProvider
        if saveProfile { actions.append(("ai_capabilities_configure", ["model": savedModel, "modes": savedModes])) }
        model.performSequence(actions, onStep: { method, value in
            if method == "ai_configure" { restore(value); key = ""; searchKey = "" }
        }, then: { value in
            if saveProfile {
                let result = value as? Object ?? [:]; restore(result.object("configuration"))
                _ = capabilities.apply(result, expectedProvider: savedProvider, expectedModel: savedModel)
            }
            model.notice = clearSearchKey ? "当前提供商的搜索密钥已清除，其他配置保留。" : "AI 配置已更新。"
        })
    }
    func testConnection() {
        guard let budget = Int(tokens), (256...32768).contains(budget) else { model.error = "输出上限请填写 256 到 32768 之间的整数。"; return }
        guard let configuration = validatedConfiguration() else { return }
        model.performSequence([("ai_configure", configuration), ("ai_test", [:])], onStep: { method, value in if method == "ai_configure" { restore(value); key = ""; searchKey = "" } }) { value in
            let result = value as? Object ?? [:]; key = ""; searchKey = ""
            model.notice = "连接成功 · \(result.text("model")) · \(result.text("elapsed_ms")) ms · \(result.text("text"))"
        }
    }
    func testSearch() {
        guard !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { model.error = "请填写测试关键词。"; return }
        guard let budget = Int(tokens), (256...32768).contains(budget) else { model.error = "输出上限请填写 256 到 32768 之间的整数。"; return }
        guard let configuration = validatedConfiguration() else { return }
        model.performSequence([("ai_configure", configuration), ("ai_search_test", ["query": query])], onStep: { method, value in if method == "ai_configure" { restore(value); key = ""; searchKey = "" } }) { searchResult = $0 as? Object ?? [:]; key = ""; searchKey = "" }
    }
    func validatedConfiguration() -> Object? {
        do { return config.merging(try requestPolicy.parameters()) { _, new in new } }
        catch { model.error = error.localizedDescription; return nil }
    }
    @ViewBuilder var settingsContent: some View {
        switch settingTab {
        case "接口":
            TextField("Base URL", text: $base)
            SecureField("API Key（留空保留已保存密钥）", text: $key)
            ModelSelector(title: "Model", text: $selectedModel, models: models)
            Button("读取模型") { model.perform("ai_models", ["base_url": base, "api_key": key]) { let value = $0 as? Object ?? [:]; models = value.strings("models"); modelListProvider = value.text("base_url") } }
            Toggle("在本机加密保存配置", isOn: $remember)
        case "输出":
            TextField("输出上限 tokens", text: $tokens)
            Text("图片输入及流式支持请在“能力”页为每个模型分别设置。").font(.caption).foregroundStyle(.secondary)
            Toggle("流式接收回复", isOn: $stream)
            Toggle("优先快速响应", isOn: $fast)
        case "联网":
            Toggle("允许 Agent 联网查询", isOn: $web)
            Picker("提供商", selection: $provider) { Text("Tavily").tag("tavily"); Text("Brave").tag("brave") }
                .onChange(of: provider) { searchKey = "" }
            SecureField("搜索 API Key", text: $searchKey)
            TextField("测试关键词", text: $query)
            ActionFlow {
                Button("测试搜索", action: testSearch)
                Button("清除当前密钥") { searchKey = ""; saveConfiguration(clearSearchKey: true) }
                Link("Tavily 密钥", destination: URL(string: "https://app.tavily.com/")!)
                Link("Brave 密钥", destination: URL(string: "https://api-dashboard.search.brave.com/")!)
            }
            ForEach(searchResult.rows("results").indices, id: \.self) { i in let row = searchResult.rows("results")[i]; if let url = URL(string: row.text("url")), url.scheme == "https" || url.scheme == "http" { Link(row.text("title"), destination: url).font(.caption) } }
        case "流程":
            Toggle("启用多 Agent", isOn: $multi)
            ModelSelector(title: "意图识别模型（留空沿用主模型）", text: $intent, models: models)
            ModelSelector(title: "资料整理模型（留空沿用主模型）", text: $review, models: models)
            Picker("回复排版", selection: $formatMode) { Text("程序排版（默认，无额外模型调用）").tag("program"); Text("模型规划（可选）").tag("model") }
            ModelSelector(title: "样式规划模型（可选；不改写正文）", text: $format, models: models).disabled(formatMode != "model")
            Picker("整理模式", selection: $reviewMode) { Text("按意图").tag("auto"); Text("全部回答整理").tag("all") }
            Button("使用本地程序排版") { formatMode = "program"; saveConfiguration() }
        case "能力":
            capabilitySettings
        case "预算":
            Text("单位为秒。整次请求包含排队和后续调用；阶段及接口只使用剩余时间。修改后点击保存配置。").font(.caption).foregroundStyle(.secondary)
            policyFields(Array(AIRequestPolicyDraft.timeFields.prefix(5)), values: $requestPolicy.times, unit: "秒")
            DisclosureGroup("阶段时限") {
                Text("同一阶段的多次调用共用时限，平台及工具的安全时限可能更短。").font(.caption).foregroundStyle(.secondary)
                policyFields(Array(AIRequestPolicyDraft.timeFields.suffix(5)), values: $requestPolicy.times, unit: "秒")
            }
        case "并发":
            Text("按服务商实际配额调整。保存后生效，重开软件会恢复；更换接口后请核对配额。").font(.caption).foregroundStyle(.secondary)
            policyFields(AIRequestPolicyDraft.concurrencyFields, values: $requestPolicy.concurrency, unit: "")
            Text("同一模型的文字、图片、整理和报告接口共同计数；等待名额计入剩余预算。成员上限包含正在处理的请求。缩小队列会保留已接收指令，容量腾出前拒绝新增请求；帮助和停止保留独立处理能力。").font(.caption).foregroundStyle(.secondary)
        default:
            Toggle("开启群机器人 AI 指令", isOn: $group)
            Text("群聊仍需启动机器人并允许指定群；每位成员有独立会话。").font(.caption).foregroundStyle(.secondary)
        }
    }
    @ViewBuilder func policyFields(_ fields: [AIRequestPolicyDraft.Field], values: Binding<[String: String]>, unit: String) -> some View {
        ForEach(fields, id: \.key) { field in
            VStack(alignment: .leading, spacing: 4) {
                Text(field.label).font(.callout)
                TextField("1～\(field.maximum)\(unit)", text: Binding(get: { values.wrappedValue[field.key] ?? "" }, set: { values.wrappedValue[field.key] = $0 }))
            }
        }
    }
    @ViewBuilder var capabilitySettings: some View {
        Text(capabilities.provider.isEmpty ? "请先保存接口配置。" : "已保存服务商：" + capabilities.provider).font(.caption).textSelection(.enabled)
        ModelSelector(title: "配置能力的模型", text: Binding(get: { capabilities.model }, set: { capabilities.choose($0) }), models: Array(Set(capabilities.candidates + (modelListProvider == capabilities.provider ? models : []))).sorted())
        ForEach(ModelCapabilityDraft.fields, id: \.self) { field in
            Picker(ModelCapabilityDraft.labels[field]!, selection: Binding(get: { capabilities.modes[field] ?? "auto" }, set: { capabilities.modes[field] = $0 })) {
                Text("服务商信息").tag("auto"); Text("支持").tag("enabled"); Text("不支持").tag("disabled")
            }
            Text(capabilities.states.object(field).text("description", "尚未确认；选择后保存，或读取已保存的能力。")).font(.caption).foregroundStyle(.secondary)
        }
        ActionFlow {
            Button("读取保存的能力", action: readCapabilities)
            Button("保存本模型能力", action: saveCapabilities)
        }.disabled(capabilities.provider.isEmpty || capabilities.model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        Text("能力绑定到已保存服务商和准确模型 ID。更换地址请先保存接口配置。图片未确认时不会发送；不支持流式时使用普通响应。").font(.caption).foregroundStyle(.secondary)
    }
    func readCapabilities() {
        let savedProvider = capabilities.provider, savedModel = capabilities.model
        model.perform("ai_capabilities", ["model": savedModel]) { value in
            _ = capabilities.apply(value as? Object ?? [:], expectedProvider: savedProvider, expectedModel: savedModel)
        }
    }
    func saveCapabilities() {
        let savedProvider = capabilities.provider, savedModel = capabilities.model, modes = capabilities.modes
        model.perform("ai_capabilities_configure", ["model": savedModel, "modes": modes]) { value in
            let result = value as? Object ?? [:]
            restore(result.object("configuration"))
            _ = capabilities.apply(result, expectedProvider: savedProvider, expectedModel: savedModel)
            model.notice = "本模型能力已保存。"
        }
    }
    func send() {
        let question = input.trimmingCharacters(in: .whitespacesAndNewlines)
        var content: Any = question
        if !attachments.isEmpty {
            var blocks: [Object] = [["type": "text", "text": question]]
            for path in attachments {
                guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)), data.count <= 8 * 1024 * 1024 else { model.error = "图片无法读取或超过 8 MB。"; return }
                let ext = URL(fileURLWithPath: path).pathExtension.lowercased(); let mime = ext == "webp" ? "image/webp" : ext == "png" ? "image/png" : "image/jpeg"
                blocks.append(["type": "image_url", "image_url": ["url": "data:\(mime);base64,\(data.base64EncodedString())"]])
            }
            content = blocks
        }
        let request: [Object] = Array(model.aiHistory.suffix(10)) + [["role": "user", "content": content]]
        model.perform("ai_chat", ["messages": request, "session_id": model.aiSession, "offline": offline]) {
            let response = $0 as? Object ?? [:]; let text = response.text("text"); requestInfo = response
            if response["commit_allowed"] as? Bool != false { model.aiHistory = request + [["role": "assistant", "content": text]] }
            model.aiDisplay += [["role": "user", "content": question], ["role": "assistant", "content": text]]
            input = ""; attachments = []
        }
    }
}
struct FAQPage: View {
    @EnvironmentObject var model: AppModel
    @State private var sections: [Object] = []
    var body: some View {
        VStack(spacing: 18) { ForEach(sections.indices, id: \.self) { i in let section = sections[i]; Card(section.text("section")) { ForEach(section.rows("items").indices, id: \.self) { j in let item = section.rows("items")[j]; DisclosureGroup(item.text("question")) { Text(item.text("answer")).frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 10).textSelection(.enabled) } } } } }
        .onAppear { model.perform("faq") { sections = $0 as? [Object] ?? [] } }
    }
}
