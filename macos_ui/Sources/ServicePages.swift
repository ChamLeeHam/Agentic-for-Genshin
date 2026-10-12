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
    func received(_ result: Any) { snapshot = result as? Object ?? [:] }
    var body: some View {
        Card("QQ群机器人") {
            TextField("AppID", text: $appID)
            SecureField("AppSecret（留空保留已保存密钥）", text: $secret)
            Toggle("在本机加密保存凭据", isOn: $remember)
            HStack {
                Button("保存配置") { model.perform("bot_configure", ["app_id": appID, "secret": secret, "remember": remember]) { received($0); secret = "" } }.disabled(snapshot.flag("running"))
                Button("启动机器人") { model.perform("bot_start", then: received) }.buttonStyle(.borderedProminent).disabled(snapshot.flag("running"))
                Button("停止机器人") { model.perform("bot_stop", then: received) }.disabled(!snapshot.flag("running"))
                Button("刷新状态") { model.perform("bot_status", then: received) }
                Button("清除凭据") { model.perform("bot_forget", then: received) }.disabled(snapshot.flag("running"))
            }
            Text(snapshot.text("status")).foregroundStyle(.secondary)
            Text("软件须保持运行；先在群内真实 @机器人发送“帮助”，再允许该群。账号绑定在机器人私聊中完成。").font(.caption).foregroundStyle(.secondary)
        }
        Card("已发现的群") {
            ForEach(snapshot.rows("groups").indices, id: \.self) { i in let row = snapshot.rows("groups")[i]
                HStack { Text(row.text("label")); Spacer(); Button(row.flag("allowed") ? "停用此群" : "允许此群") { model.perform("bot_group", ["group": row.text("id"), "allowed": !row.flag("allowed")], then: received) } }
            }
            if snapshot.rows("groups").isEmpty { Text("等待群消息事件。").foregroundStyle(.secondary) }
        }
        Card("群友面板 · 公网验证入口") {
            Toggle("启用 HTTPS 验证入口", isOn: $enabled)
            TextField("HTTPS 域名，例如 https://verify.example.com", text: $domain)
            TextField("本机监听端口", text: $port)
            Button("保存验证配置") { guard let number = Int(port) else { model.error = "请填写有效端口。"; return }; model.perform("bot_panel_configure", ["enabled": enabled, "origin": domain, "port": number]) { _ in Task { await Task.yield(); while model.busy { try? await Task.sleep(nanoseconds: 100_000_000) }; model.perform("bot_status", then: received) } } }.disabled(snapshot.flag("running"))
            Text("需自行部署域名和反向代理。未部署时保持关闭。").font(.caption).foregroundStyle(.secondary)
        }
        Card("处理日志") { ForEach(snapshot.strings("logs").indices, id: \.self) { i in Text(snapshot.strings("logs")[i]).font(.caption).textSelection(.enabled) }; Text("排队 \(snapshot.text("queued", "0")) · 处理中 \(snapshot.text("processing", "0"))").font(.caption) }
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
    @State private var vision = "auto"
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
    @State private var requestRecords: Object = [:]
    var config: Object { ["base_url": base, "api_key": key, "model": selectedModel, "search_api_key": searchKey, "search_provider": provider, "remember": remember, "group_enabled": group, "web_enabled": web, "multi_agent_enabled": multi, "intent_model": intent, "review_model": review, "format_model": format, "review_mode": reviewMode, "vision_mode": vision, "output_tokens": Int(tokens) ?? 8192, "stream_enabled": stream, "fast_mode": fast] }
    func restore(_ result: Any) {
        let value = result as? Object ?? [:]
        base = value.text("base_url"); selectedModel = value.text("model"); provider = value.text("search_provider", "tavily"); remember = value.flag("remember"); group = value.flag("group_enabled"); web = value.flag("web_enabled"); multi = value.flag("multi_agent_enabled"); intent = value.text("intent_model"); review = value.text("review_model"); format = value.text("format_model"); reviewMode = value.text("review_mode", "auto"); vision = value.text("vision_mode", "auto"); tokens = value.text("output_tokens", "8192"); stream = value.flag("stream_enabled"); fast = value.flag("fast_mode")
    }
    var body: some View {
        HStack(alignment: .top, spacing: 18) {
            Card("AI 设置") {
                Picker("设置分组", selection: $settingTab) { ForEach(["接口", "输出", "联网", "流程", "群聊"], id: \.self) { Text($0).tag($0) } }.pickerStyle(.segmented)
                settingsContent
                Divider()
                HStack {
                    Button("保存配置", action: saveConfiguration).buttonStyle(.borderedProminent)
                    Button("连接测试") { model.perform("ai_test") { model.notice = ($0 as? Object)?.text("text", "连接测试完成") ?? "连接测试完成" } }
                    Button("清除配置") { model.perform("ai_forget") { restore($0); key = ""; searchKey = ""; model.aiHistory = []; model.aiDisplay = [] } }
                }
            }.frame(width: 370)
            Card("对话") {
                HStack { Button("新对话") { model.aiHistory = []; model.aiDisplay = []; attachments = []; model.aiSession = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased() }; Spacer(); Button("阅读版") { if let last = model.aiDisplay.last(where: { $0.text("role") == "assistant" }) { model.perform("ai_reply_preview", ["text": last.text("content")]) { preview = ($0 as? Object)?.strings("pages") ?? []; showPreview = true } } }.disabled(!model.aiDisplay.contains(where: { $0.text("role") == "assistant" })) }
                if model.aiDisplay.isEmpty { ContentPlaceholder(title: "保存模型配置后开始对话") }
                ForEach(model.aiDisplay.indices, id: \.self) { i in let message = model.aiDisplay[i]
                    VStack(alignment: .leading, spacing: 8) { Text(message.text("role") == "user" ? "你" : "AI 助手").font(.caption.bold()).foregroundStyle(.secondary); Text(message.text("content")).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }.padding(14).background(message.text("role") == "user" ? Color.accentColor.opacity(0.08) : Color.primary.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
                }
                Toggle("本次离线回答（不调用联网工具）", isOn: $offline)
                TextEditor(text: $input).font(.body).frame(minHeight: 110).overlay(RoundedRectangle(cornerRadius: 8).stroke(.secondary.opacity(0.3)))
                ForEach(attachments, id: \.self) { Text(URL(fileURLWithPath: $0).lastPathComponent).font(.caption) }
                HStack { Button("添加图片") { attachments = Array(chooseFiles(["png", "jpg", "jpeg", "webp"], multiple: true).prefix(3)) }; if !attachments.isEmpty { Button("移除图片") { attachments = [] } }; Spacer(); Button("发送", action: send).buttonStyle(.borderedProminent).disabled(input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) }
                if !requestInfo.isEmpty { Text("最近请求：\(requestInfo.text("request_id")) · 耗时 \(requestInfo.text("elapsed_ms", "—")) ms · 模型调用 \(requestInfo.text("model_calls", "—")) 次").font(.caption).foregroundStyle(.secondary) }
                Button("查看运行记录") { model.perform("ai_runs") { requestRecords = $0 as? Object ?? [:]; showRequests = true } }
                Text("聊天仅保留在内存中。模型和搜索请求按服务商额度计费。").font(.caption).foregroundStyle(.secondary)
            }
        }
        .onAppear { model.perform("ai_config", then: restore) }
        .sheet(isPresented: $showRequests) {
            VStack(alignment: .leading, spacing: 14) {
                Text("AI 请求记录").font(.title2.bold())
                ScrollView {
                    let traces = requestRecords.object("requests").rows("active") + requestRecords.object("requests").rows("recent")
                    ForEach(traces.indices, id: \.self) { i in let trace = traces[i]; Text("请求 \(trace.text("request_id")) · \(trace.text("status")) · \(trace.text("elapsed_ms", "—")) ms").font(.caption) }
                    if traces.isEmpty { Text("尚无可显示的请求摘要。") }
                }
                Button("关闭") { showRequests = false }
            }.padding(24).frame(width: 620, height: 420)
        }
        .sheet(isPresented: $showPreview) {
            VStack { ScrollView { ForEach(preview.indices, id: \.self) { i in if let data = Data(base64Encoded: preview[i]), let image = NSImage(data: data) { Image(nsImage: image).resizable().scaledToFit() } } }; Button("关闭") { showPreview = false } }.padding().frame(width: 720, height: 720)
        }
    }
    func saveConfiguration() {
        guard let budget = Int(tokens), (256...32768).contains(budget) else { model.error = "输出上限请填写 256 到 32768 之间的整数。"; return }
        model.perform("ai_configure", config) { restore($0); key = ""; searchKey = ""; model.aiHistory = []; model.aiDisplay = [] }
    }
    @ViewBuilder var settingsContent: some View {
        switch settingTab {
        case "接口":
            TextField("Base URL", text: $base)
            SecureField("API Key（留空保留已保存密钥）", text: $key)
            TextField("Model", text: $selectedModel)
            if !models.isEmpty { Picker("模型列表", selection: $selectedModel) { Text(selectedModel).tag(selectedModel); ForEach(models.filter { $0 != selectedModel }, id: \.self) { Text($0).tag($0) } } }
            Button("读取模型") { model.perform("ai_models", ["base_url": base, "api_key": key]) { models = ($0 as? Object)?.strings("models") ?? [] } }
            Toggle("在本机保存配置", isOn: $remember)
        case "输出":
            TextField("输出上限 tokens", text: $tokens)
            Picker("图片能力", selection: $vision) { Text("自动").tag("auto"); Text("支持图片").tag("enabled"); Text("不支持图片").tag("disabled") }
            Toggle("流式接收回复", isOn: $stream)
            Toggle("优先快速响应", isOn: $fast)
        case "联网":
            Toggle("允许 Agent 联网查询", isOn: $web)
            Picker("提供商", selection: $provider) { Text("Tavily").tag("tavily"); Text("Brave").tag("brave") }
                .onChange(of: provider) { searchKey = "" }
            SecureField("搜索 API Key", text: $searchKey)
            TextField("测试关键词", text: $query)
            Button("测试已保存搜索配置") { model.perform("ai_search_test", ["query": query]) { searchResult = $0 as? Object ?? [:] } }
            ForEach(searchResult.rows("sources").indices, id: \.self) { i in let row = searchResult.rows("sources")[i]; if let url = URL(string: row.text("url")), url.scheme == "https" || url.scheme == "http" { Link(row.text("title"), destination: url).font(.caption) } }
        case "流程":
            Toggle("启用多 Agent", isOn: $multi)
            TextField("意图识别模型（留空沿用主模型）", text: $intent)
            TextField("资料整理模型（留空沿用主模型）", text: $review)
            TextField("模板排版模型（留空使用本地排版）", text: $format)
            Picker("整理模式", selection: $reviewMode) { Text("按意图").tag("auto"); Text("全部回答整理").tag("all") }
            Button("使用本地程序排版") { format = ""; saveConfiguration() }
        default:
            Toggle("开启群机器人 AI 指令", isOn: $group)
            Text("群聊仍需启动机器人并允许指定群；每位成员有独立会话。").font(.caption).foregroundStyle(.secondary)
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
