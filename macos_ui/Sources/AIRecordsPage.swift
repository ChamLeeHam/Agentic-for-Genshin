import SwiftUI
import AppKit

struct AIRecordsPage: View {
    @EnvironmentObject var model: AppModel
    @State private var query = ""
    @State private var listing: Object = [:]
    @State private var selectedID = ""
    @State private var detail: Object = [:]
    @State private var caseID = ""
    @State private var days = "7"
    @State private var message = ""
    @State private var availableWidth: CGFloat = 0
    private var request: Object { detail.object("request") }
    private var records: [Object] { listing.rows("records") }
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Card("AI 运行记录") {
                Text("查看本机的请求耗时、用量和失败原因，不重新执行任务，也不调用模型、搜索或 QQ 接口。").foregroundStyle(.secondary)
                HStack {
                    TextField("完整请求编号或至少 4 位前缀", text: $query).onSubmit { load() }
                    Button("查找") { load() }.disabled(model.busy)
                    Button("刷新全部") { query = ""; load() }.disabled(model.busy)
                }
                if listing.flag("warning") { Label("部分记录未能读取或保存，请检查数据目录。", systemImage: "exclamationmark.triangle").foregroundStyle(.orange) }
                Text(message).font(.caption).foregroundStyle(.secondary)
            }
            let wide = availableWidth >= 720
            let layout = wide ? AnyLayout(HStackLayout(alignment: .top, spacing: 18)) : AnyLayout(VStackLayout(spacing: 18))
            layout {
                recordList.frame(width: wide ? 300 : nil)
                recordDetail.frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
            }
            Card("记录保留") {
                HStack {
                    TextField("保留天数", text: $days).frame(width: 100)
                    Text("天（1～90）").foregroundStyle(.secondary)
                    Button("保存保留设置") { saveRetention() }.disabled(model.busy)
                }
                Text("最多保留 \(listing.text("max_records", "100")) 条已结束记录；缩短保留期限时，到期记录会立即清理。正在执行的任务不会因此取消。").font(.caption).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background {
            GeometryReader { proxy in
                Color.clear.onAppear { availableWidth = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, width in availableWidth = width }
            }
        }
        .task { if listing.isEmpty { load() } }
    }
    private var recordList: some View {
        Card("请求列表") {
            if records.isEmpty { ContentPlaceholder(title: "没有符合条件的记录", symbol: "list.bullet.rectangle") }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 8) {
                    ForEach(records.indices, id: \.self) { i in
                        let record = records[i]
                        Button { read(record.text("request_id")) } label: {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(AIRecordPresentation.origin(record.text("origin")) + " · " + AIRecordPresentation.state(record.text("status"))).font(.headline)
                                Text(AIRecordPresentation.date(record)).font(.caption).foregroundStyle(.secondary)
                                Text("模型 \(AIRecordPresentation.number(record, "model_calls")) 次 · 工具 \(AIRecordPresentation.number(record, "tool_calls")) 次\n\(AIRecordPresentation.number(record, "total_tokens")) token").font(.caption)
                                Text(record.text("request_id")).font(.system(.caption2, design: .monospaced)).lineLimit(1)
                            }.frame(maxWidth: .infinity, alignment: .leading).padding(12)
                                .background(selectedID == record.text("request_id") ? Color.accentColor.opacity(0.15) : Color.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 10))
                        }.buttonStyle(.plain).disabled(model.busy)
                    }
                }
            }.frame(height: records.isEmpty ? 40 : 460)
        }
    }
    @ViewBuilder private var recordDetail: some View {
        Card("记录详情") {
            if request.isEmpty { ContentPlaceholder(title: "选择一条运行记录查看详情", symbol: "doc.text.magnifyingglass") }
            else {
                Text(selectedID).font(.system(.callout, design: .monospaced)).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                Text(AIRecordPresentation.state(request.text("status")) + " · " + AIRecordPresentation.date(request)).foregroundStyle(.secondary)
                Text("总用时：" + AIRecordPresentation.seconds(request, "elapsed_ms"))
                if request["route"] is Object {
                    let route = request.object("route")
                    Text("处理路径：" + AIRecordPresentation.route(route.text("path")))
                    Text("本次调用上限：模型 \(route.text("model_calls", "未知")) 次 · 工具 \(route.text("tool_calls", "未知")) 次")
                    Text("上限包含意图识别和可选排版，不表示实际次数，也不估算用量。").font(.caption).foregroundStyle(.secondary)
                }
                if request.text("recorded_at_source") == "file_time" { Text("旧版时间取自记录文件，不能代表准确的提问时间。").font(.caption).foregroundStyle(.secondary) }
                if request.rows("events").contains(where: { $0.text("kind") == "jev_intent" }) {
                    Text("意图识别调用了 TypeSafe Jev。").font(.caption)
                    if request.rows("events").contains(where: { $0.text("kind") == "jev_intent_fallback" }) {
                        Text("未得到可靠分类，已使用兜底流程。").font(.caption).foregroundStyle(.secondary)
                    }
                }
                timingSection
                usageSection
                failureSection
                Text("事件记录 \(request.rows("events").count) 条 · 丢弃 \(request.text("dropped_events", "未知")) 条；完整事件和关联编号可通过诊断导出查看。").font(.caption).foregroundStyle(.secondary)
                Divider()
                Picker("评测案例", selection: $caseID) {
                    Text("不关联评测案例").tag("")
                    ForEach(listing.rows("cases").indices, id: \.self) { i in let item = listing.rows("cases")[i]; Text(item.text("case_id") + " · " + item.text("title")).tag(item.text("case_id")) }
                }
                HStack {
                    Button("保存案例关联") { saveCase() }
                    Button("导出这条诊断记录") { export() }.buttonStyle(.borderedProminent)
                }.disabled(model.busy)
                Text("导出只包含匿名运行记录，不含问题、回答正文或账号密钥。请选择数据目录以外的位置。").font(.caption).foregroundStyle(.secondary)
            }
        }
    }
    @ViewBuilder private var timingSection: some View {
        if request["timings"] is Object {
            let timing = request.object("timings")
            DisclosureGroup("阶段耗时") {
                VStack(alignment: .leading, spacing: 8) {
                    Text("首条回复：\(AIRecordPresentation.seconds(timing, "first_reply_ms")) · 完整回复：\(AIRecordPresentation.seconds(timing, "complete_reply_ms"))")
                    let metrics = timing.object("metrics")
                    ForEach(metrics.keys.sorted(), id: \.self) { key in
                        let value = metrics.object(key)
                        HStack { Text(AIRecordPresentation.stage(key)); Spacer(); Text(AIRecordPresentation.seconds(value, "duration_ms")); if value.text("status") == "interrupted" { Text("中断，部分耗时").font(.caption).foregroundStyle(.secondary) } }
                    }
                    Text("模型、工具与阶段耗时有重叠，不能全部相加。").font(.caption).foregroundStyle(.secondary)
                }.padding(.vertical, 8)
            }
        } else { Text("旧版未记录阶段耗时。").foregroundStyle(.secondary) }
    }
    @ViewBuilder private var usageSection: some View {
        if request["usage"] is Object {
            let usage = request.object("usage")
            DisclosureGroup("调用与用量") {
                VStack(alignment: .leading, spacing: 10) {
                    Text("模型 \(AIRecordPresentation.number(usage, "model_calls")) 次 · 工具 \(AIRecordPresentation.number(usage, "tool_calls")) 次")
                    Text("输入 \(AIRecordPresentation.number(usage, "input_tokens")) · 输出 \(AIRecordPresentation.number(usage, "output_tokens")) · 合计 \(AIRecordPresentation.number(usage, "total_tokens")) token")
                    Text("思考 \(AIRecordPresentation.number(usage, "reasoning_tokens")) token（已包含在输出中）").font(.caption)
                    if !usage.flag("usage_complete") { Text("部分调用未返回完整用量；未知字段不作为零或估算值。").font(.caption).foregroundStyle(.secondary) }
                    let stages = usage.object("stages")
                    ForEach(stages.keys.sorted(), id: \.self) { key in let value = stages.object(key); Text("\(AIRecordPresentation.stage(key))：模型 \(value.text("model_calls", "未知")) 次 · 工具 \(value.text("tool_calls", "未知")) 次 · \(AIRecordPresentation.number(value, "total_tokens")) token").font(.caption) }
                    Divider()
                    Text("逐次模型调用").bold()
                    ForEach(usage.rows("calls").indices, id: \.self) { i in let call = usage.rows("calls")[i]
                        Text("\(AIRecordPresentation.stage(call.text("stage"))) · \(AIRecordPresentation.state(call.text("status"))) · \(AIRecordPresentation.transport(call.text("transport")))\n\(AIRecordPresentation.number(call, "total_tokens")) token · \(AIRecordPresentation.finish(call.text("finish_reason")))").font(.caption)
                    }
                }.padding(.vertical, 8)
            }
        } else { Text("旧版未记录调用用量。").foregroundStyle(.secondary) }
    }
    private var failureSection: some View {
        DisclosureGroup("失败归因") {
            VStack(alignment: .leading, spacing: 10) {
                let failures = request.rows("failures")
                if failures.isEmpty { Text(request.text("trace_version") == "1.3" ? "本次没有失败记录。" : "旧版没有失败明细。") }
                ForEach(failures.indices, id: \.self) { i in let failure = failures[i]
                    Text(AIRecordPresentation.stage(failure.text("stage")) + " · " + AIRecordPresentation.failure(failure.text("category"))).bold()
                    if failure["http_status"] != nil && !(failure["http_status"] is NSNull) { Text("HTTP " + failure.text("http_status")).font(.caption) }
                    let budget = failure.object("remaining_budget")
                    Text("实际重试 \(failure.text("retry_count", "未知")) 次 · 当时剩余时间 \(AIRecordPresentation.seconds(budget, "time_ms"))").font(.caption)
                    Text("剩余模型次数 \(AIRecordPresentation.number(budget, "model_calls")) · 工具次数 \(AIRecordPresentation.number(budget, "tool_calls"))\n输入字符 \(AIRecordPresentation.number(budget, "input_chars")) · 用量额度 \(AIRecordPresentation.number(budget, "reported_tokens"))").font(.caption).foregroundStyle(.secondary)
                    Divider()
                }
                if !failures.isEmpty { Text("失败明细保留发生过的问题；请结合最终状态判断是否已恢复。").font(.caption).foregroundStyle(.secondary) }
            }.padding(.vertical, 8)
        }
    }
    private func load() {
        let normalized = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard AIRecordPresentation.validQuery(normalized) else { model.error = "请输入至少 4 位的请求编号，或清空后查看全部。"; return }
        model.perform("ai_records", ["query": normalized]) {
            listing = $0 as? Object ?? [:]; query = normalized
            days = listing.text("retention_days", "7")
            selectedID = ""; detail = [:]; caseID = ""
            message = records.isEmpty ? "没有符合条件的记录；新提问后可刷新。" : "显示 \(records.count) 条记录，点击一条查看详情。"
        }
    }
    private func read(_ id: String) {
        guard !model.busy, !id.isEmpty else { return }
        model.perform("ai_record", ["request_id": id]) {
            detail = $0 as? Object ?? [:]; selectedID = detail.object("request").text("request_id"); caseID = detail.text("case_id")
        }
    }
    private func saveCase() {
        let value: Any = caseID.isEmpty ? NSNull() : caseID
        model.perform("ai_record_link", ["request_id": selectedID, "case_id": value]) { result in
            let saved = result as? Object ?? [:]; caseID = saved.text("case_id"); message = "已保存评测案例关联。"
        }
    }
    private func export() {
        guard let path = saveFile("AI诊断_\(selectedID).json", extensions: ["json"]) else { return }
        model.perform("ai_record_export", ["request_id": selectedID, "path": path]) { _ in message = "诊断记录已导出。" }
    }
    private func saveRetention() {
        guard let count = Int(days), (1...90).contains(count) else { model.error = "保留天数请填写 1 到 90 的整数。"; return }
        model.perform("ai_record_settings", ["retention_days": count]) {
            let value = $0 as? Object ?? [:]; days = value.text("retention_days", String(count))
            listing["retention_days"] = count
            selectedID = ""; detail = [:]; caseID = ""; listing["records"] = [Object]()
            message = "保留设置已保存，到期记录已清理；请点击刷新全部查看剩余记录。"
        }
    }
}
