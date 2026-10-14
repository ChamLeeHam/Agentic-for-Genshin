import SwiftUI
import AppKit
import WebKit

struct OfficialNewsCard: View {
    @ObservedObject var publicContent: PublicContentModel
    @State private var category = "POST_TYPE_ACTIVITY"
    @State private var banner = 0
    @State private var image = ""
    @State private var paused = false
    @State private var hovering = false
    @FocusState private var focused: Bool
    var current: Object? { publicContent.news.banners.isEmpty ? nil : publicContent.news.banners[banner % publicContent.news.banners.count] }
    var body: some View {
        Card("官方动态") {
            HStack { Text(publicContent.newsStatus).font(.caption).foregroundStyle(.secondary); Spacer(); Button("刷新") { Task { await publicContent.refreshNews(force: true) } }.disabled(publicContent.newsRefreshing) }
            if let current, let url = PublicSources.officialURL(current.object("image").text("link")) {
                Link(destination: url) {
                    GeometryReader { geometry in
                        if let nsImage = NSImage(contentsOfFile: image) {
                            Image(nsImage: nsImage).resizable().scaledToFill().frame(width: geometry.size.width, height: geometry.size.height).clipped()
                        } else { ContentPlaceholder(title: "加载官方活动图片…", symbol: "photo") }
                    }.frame(height: 220).clipShape(RoundedRectangle(cornerRadius: 12))
                }.focusable().focused($focused).onHover { hovering = $0 }
                .task(id: current.object("image").text("url")) { image = ""; let path = await publicContent.bannerImage(current.object("image").text("url")); if !Task.isCancelled { image = path } }
                HStack {
                    Button("上一张") { banner = (banner + publicContent.news.banners.count - 1) % publicContent.news.banners.count }
                    Text("\(banner % publicContent.news.banners.count + 1) / \(publicContent.news.banners.count)").font(.caption)
                    Button("下一张") { banner = (banner + 1) % publicContent.news.banners.count }
                    Spacer(); Toggle("暂停轮播", isOn: $paused)
                }
            }
            Picker("分类", selection: $category) { Text("活动").tag("POST_TYPE_ACTIVITY"); Text("公告").tag("POST_TYPE_ANNOUNCE"); Text("资讯").tag("POST_TYPE_INFO") }.pickerStyle(.segmented)
            ForEach(publicContent.news.posts.filter { $0.text("type") == category }.prefix(8).indices, id: \.self) { i in
                let rows = Array(publicContent.news.posts.filter { $0.text("type") == category }.prefix(8)); let row = rows[i]
                if let url = PublicSources.officialURL(row.text("link")) { HStack { Link(row.text("title"), destination: url); Spacer(); Text(row.text("date")).font(.caption).foregroundStyle(.secondary) } }
            }
            if publicContent.news.posts.isEmpty && publicContent.news.banners.isEmpty { Text("官方动态暂不可用，可稍后刷新。").foregroundStyle(.secondary) }
        }
        .task { await publicContent.refreshNews() }
        .task {
            while !Task.isCancelled {
                do { try await Task.sleep(nanoseconds: 7_000_000_000) } catch { return }
                if !paused && !hovering && !focused && !publicContent.news.banners.isEmpty { banner = (banner + 1) % publicContent.news.banners.count }
            }
        }
    }
}
enum DataSection: String, CaseIterable, Identifiable {
    case overview = "总览", role = "角色练度", spiral = "深境螺旋", stygian = "幽境危战", wish = "卡池历史", rerun = "复刻间隔", timeline = "活动时间轴"
    var id: String { rawValue }
    var key: String { switch self { case .overview: return "overview"; case .role: return "role"; case .spiral: return "spiral"; case .stygian: return "stygian"; case .wish: return "wish"; case .rerun: return "rerun"; case .timeline: return "timeline" } }
}
func dataName(_ row: Object) -> String { row.text("name", row.text("role", "未命名")) }
func dataNumber(_ row: Object, _ key: String) -> Double { Double(row.text(key).replacingOccurrences(of: "%", with: "")) ?? 0 }
struct DataCenterPage: View {
    @EnvironmentObject var model: AppModel
    @ObservedObject var publicContent: PublicContentModel
    init(publicContent: PublicContentModel) { self.publicContent = publicContent }
    @State private var section: DataSection = .overview
    @State private var search = ""
    @State private var star = "all"
    @State private var sort = "use_rate"
    @State private var version = ""
    @State private var teamRole = "all"
    @State private var wishType = "result"
    @State private var rerunGroup = -1
    @State private var shown = 24
    @State private var detail: Object?
    @State private var timelineID = UUID()
    private var selectedDataset: PublicDataset? {
        if (section == .spiral || section == .stygian) && (!version.isEmpty || teamRole != "all") { guard let query = try? PublicSources.query(section.key, version: version, role: teamRole), publicContent.filteredQueries[section.key] == query else { return nil }
            return publicContent.filteredDatasets[section.key] }
        return publicContent.datasets[section.key]
    }
    private var payload: Object { selectedDataset?.payload ?? [:] }
    private var rawRows: [Object] {
        switch section {
        case .role: return payload.rows("result")
        case .spiral, .stygian: return PublicSources.battleRows(payload, kind: "ranks")
        case .wish: return payload.rows(wishType)
        case .rerun:
            let groups = payload["result"] as? [[Object]] ?? []
            return rerunGroup >= 0 && rerunGroup < groups.count ? groups[rerunGroup] : groups.flatMap { $0 }
        default: return []
        }
    }
    private var rows: [Object] {
        rawRows.filter { row in
            let text = dataName(row) + " " + row.text("version") + " " + (row.strings("star5_role") + row.strings("star4_role")).joined(separator: " ")
            return (search.isEmpty || text.localizedCaseInsensitiveContains(search)) && (section == .wish || section == .rerun || star == "all" || row.text("star") == star)
        }.sorted { a, b in
            if section == .wish { return sort == "oldest" ? a.text("time") < b.text("time") : a.text("time") > b.text("time") }
            if section == .rerun && sort == "avg_days" { return dataNumber(a, sort) < dataNumber(b, sort) }
            if section == .role && ["spiral_use", "stygian_use"].contains(sort) { return roleUsage(a, dataset: sort == "spiral_use" ? "spiral" : "stygian").number > roleUsage(b, dataset: sort == "spiral_use" ? "spiral" : "stygian").number }
            return dataNumber(a, sort) > dataNumber(b, sort)
        }
    }
    var body: some View {
        Card("公开数据中心") {
            Text("玩家样本统计，不代表全体玩家；无需账号登录或模型接口。").foregroundStyle(.secondary)
            HStack { Picker("栏目", selection: $section) { ForEach(DataSection.allCases) { Text($0.rawValue).tag($0) } }; Spacer(); if publicContent.refreshing { ProgressView().controlSize(.small) }; Button("刷新") { Task { await publicContent.refresh() } }.disabled(publicContent.refreshing); Button("导出报告", action: exportReport).disabled(publicContent.datasets.isEmpty) }
            if section != .overview && section != .timeline {
                HStack {
                    TextField("角色、武器或版本搜索", text: $search)
                    if section == .role || section == .spiral || section == .stygian { Picker("星级", selection: $star) { Text("全部").tag("all"); Text("五星").tag("5"); Text("四星").tag("4") } }
                    if section == .wish { Picker("卡池", selection: $wishType) { Text("角色").tag("result"); Text("武器").tag("weapon") } }
                    if section == .rerun { Picker("分类", selection: $rerunGroup) { Text("全部").tag(-1); Text("五星角色").tag(0); Text("四星角色").tag(1); Text("五星武器").tag(2); Text("四星武器").tag(3) } }
                    Picker("排序", selection: $sort) {
                        if section == .wish { Text("日期倒序").tag("newest"); Text("日期正序").tag("oldest") }
                        else if section == .role { Text("深境使用率").tag("spiral_use"); Text("幽境使用率").tag("stygian_use"); Text("平均等级").tag("avg_level"); Text("平均命座").tag("avg_class"); Text("样本量").tag("role_sum") }
                        else if section == .rerun { Text("未 UP 天数").tag("days"); Text("平均间隔").tag("avg_days"); Text("UP 次数").tag("up_times") }
                        else { Text("使用率").tag("use_rate"); Text("持有率").tag("own_rate"); Text("使用率变化").tag("use_rate_change") }
                    }
                }
                if section == .spiral || section == .stygian {
                    HStack {
                        Picker("统计期", selection: $version) { Text("当前统计期").tag(""); ForEach(payload.rows("history_list").indices, id: \.self) { i in let row = payload.rows("history_list")[i]; Text(row.text("title")).tag(row.text("value")) } }
                        Picker("配队角色", selection: $teamRole) { Text("全部角色").tag("all"); ForEach((publicContent.datasets[section.key]?.payload.rows("select_list") ?? []).indices, id: \.self) { i in let rows = publicContent.datasets[section.key]?.payload.rows("select_list") ?? []; let row = rows[i]; if row.text("value") != "all" { Text(row.text("title")).tag(row.text("value")) } } }
                        Button("读取所选期数") { Task { await publicContent.filter(section.key, version: version, role: teamRole) } }.disabled(publicContent.refreshing)
                    }
                }
                source(section.key)
            }
        }
        .task {
            await publicContent.refresh()
            while !Task.isCancelled { do { try await Task.sleep(nanoseconds: 300_000_000_000) } catch { return }; await publicContent.refresh() }
        }
        .onChange(of: section) {
            shown = 24; version = ""; teamRole = "all"
            sort = section == .role ? "spiral_use" : section == .wish ? "newest" : section == .rerun ? "days" : "use_rate"
        }
        .onChange(of: search) { shown = 24 }
        .sheet(isPresented: Binding(get: { detail != nil }, set: { if !$0 { detail = nil } })) {
            if let detail { VStack(alignment: .leading, spacing: 14) { Text(dataName(detail)).font(.title2.bold()); ScrollView { detailText(detail) }; Button("关闭") { self.detail = nil } }.padding(24).frame(width: 650, height: 600) }
        }
        if section == .timeline {
            Card("Paimon.moe 活动时间轴") {
                HStack { Link("浏览器打开", destination: URL(string: "https://paimon.moe/timeline")!); Button("刷新时间轴") { timelineID = UUID() } }
                TimelineView().id(timelineID).frame(height: 650)
            }
        } else if section == .overview { overview }
        else {
            if section == .spiral || section == .stygian { battleSummary }
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 280))], spacing: 14) {
                ForEach(Array(rows.prefix(shown)).indices, id: \.self) { i in let row = rows[i]; dataCard(row) }
            }
            if rows.isEmpty { Card("") { Text(payload.isEmpty ? "数据暂不可用，请稍后刷新。" : "没有符合筛选条件的数据。").foregroundStyle(.secondary) } }
            if rows.count > shown { Button("加载更多（\(shown)/\(rows.count)）") { shown += 24 } }
            if section == .spiral || section == .stygian { teamCards }
        }

    }
    @ViewBuilder private func source(_ key: String) -> some View {
        if let value = (section == .overview ? publicContent.datasets[key] : selectedDataset), !value.payload.isEmpty {
            Text("统计期：\(value.payload.text("version", "未标注")) · 来源更新：\(value.payload.text("last_update", "未标注"))\n获取时间：\(value.fetchedAt.formatted(date: .abbreviated, time: .shortened))\(value.cached ? " · 缓存" : "") \(value.error)").font(.caption).foregroundStyle(.secondary)
        } else { Text("本栏目暂不可用。").font(.caption).foregroundStyle(.secondary) }
    }
    private var overview: some View {
        VStack(spacing: 18) {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 180))], spacing: 14) {
                let spiral = publicContent.datasets["spiral"]?.payload ?? [:]
                Card("深境有效样本") { Text(spiral.text("top_own", "—")).font(.largeTitle.bold()) }
                Card("满星通关率") { Text(spiral.text("star36_rate", "—")).font(.largeTitle.bold()) }
                Card("平均重开次数") { Text(spiral.text("restart_times_avg", "—")).font(.largeTitle.bold()) }
                Card("角色练度样本") { Text(String(publicContent.datasets["role"]?.payload.rows("result").count ?? 0)).font(.largeTitle.bold()) }
            }
            Card("当前与即将开始的卡池") {
                let wish = publicContent.datasets["wish"]?.payload ?? [:]
                let upcoming = (wish.rows("result") + wish.rows("weapon")).filter { bannerState($0) != "已结束" }.prefix(8)
                ForEach(Array(upcoming).indices, id: \.self) { i in let row = Array(upcoming)[i]; Text("\(row.text("version")) · \(row.text("time")) · \(bannerState(row))"); Text((row.strings("star5_role") + row.strings("star4_role")).joined(separator: " · ")).foregroundStyle(.secondary) }
            }
            Card("来源与更新时间") { ForEach(PublicSources.endpoints.keys.sorted(), id: \.self) { key in source(key); if let url = URL(string: PublicSources.endpoints[key]!) { Link(key, destination: url).font(.caption) }; Divider() } }
        }
    }
    @ViewBuilder private func dataCard(_ row: Object) -> some View {
        Card(section == .wish ? row.text("version") : dataName(row)) {
            if section == .role {
                Text("\(row.text("star")) 星 · 样本 \(row.text("role_sum"))")
                Text("平均等级 \(row.text("avg_level")) · 命座 C\(row.text("avg_class"))")
                Text("深境使用率 \(roleUsage(row, dataset: "spiral").text) · 幽境 \(roleUsage(row, dataset: "stygian").text)").font(.caption)
                Text("平均天赋 \(row.text("ability1")) / \(row.text("ability2")) / \(row.text("ability3"))").font(.caption)
                Text("平均圣遗物分 \(row.text("artifacts", "—"))").font(.caption)
                Text("常用套装：" + row.rows("artifacts_set").prefix(2).map { dataName($0) + " " + $0.text("rate") + "%" }.joined(separator: "、")).font(.caption)
                Text("常用武器：" + row.rows("weapon").prefix(2).map { dataName($0) + " " + $0.text("rate") + "%" }.joined(separator: "、")).font(.caption)
            } else if section == .wish {
                Text(row.text("time")); Text(bannerState(row)).foregroundStyle(.secondary)
                Text("★5 " + row.strings("star5_role").joined(separator: " · "))
                Text("★4 " + row.strings("star4_role").joined(separator: " · ")).font(.caption)
            } else if section == .rerun {
                Text(row.text("days", "—") + " 天未 UP").font(.title2.bold())
                Text("平均间隔 \(row.text("avg_days", "—")) 天 · UP \(row.text("up_times", "—")) 次")
                Text("历史 UP：" + stringifyList(row["history"])).font(.caption)
            } else {
                Text("使用率 \(row.text("use_rate", "—"))% · 持有率 \(row.text("own_rate", "—"))%")
                Text("使用率变化 \(row.text("use_rate_change", "—"))").font(.caption).foregroundStyle(.secondary)
            }
            Button("查看详情") { detail = row }
        }
    }
    private var battleSummary: some View {
        Card(payload.text("title", "样本概况")) {
            Text("有效样本 \(payload.text("top_own", "—")) · 满星 \(payload.text("star36_rate", "—")) · 平均重开 \(payload.text("restart_times_avg", "—"))")
            Text(payload.rows("restart_info").map { $0.text("intro") + " " + $0.text("rate") + "%" }.joined(separator: " · ")).font(.caption)
            ForEach(PublicSources.battleRows(payload, kind: "tiers").indices, id: \.self) { i in let row = PublicSources.battleRows(payload, kind: "tiers")[i]; Text(row.text("rank_name") + "：" + row.rows("list").map(dataName).joined(separator: " · ")).font(.caption) }
        }
    }
    private var teamCards: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("配队排行").font(.title2.bold())
            let teams = PublicSources.battleRows(payload, kind: "teams").filter { search.isEmpty || teamNames($0).localizedCaseInsensitiveContains(search) }.sorted { dataNumber($0, "use_rate") > dataNumber($1, "use_rate") }
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 300))], spacing: 14) {
                ForEach(Array(teams.prefix(shown)).indices, id: \.self) { i in let row = teams[i]; Card(teamNames(row)) { Text("使用率 \(row.text("use_rate", "—"))% · 持有率 \(row.text("has_rate", "—"))%"); if section == .stygian { Text("平均时间 \(row.text("time", "—")) 秒") }; Button("配队详情") { detail = row } } }
            }
            if teams.count > shown && rows.count <= shown { Button("加载更多配队") { shown += 24 } }
        }
    }
    private func roleUsage(_ row: Object, dataset: String) -> (number: Double, text: String) {
        let ranking = PublicSources.battleRows(publicContent.datasets[dataset]?.payload ?? [:], kind: "ranks")
        guard let found = ranking.first(where: { dataName($0) == dataName(row) }), found["use_rate"] != nil else { return (0, "—") }
        return (dataNumber(found, "use_rate"), found.text("use_rate") + "%")
    }
    private func teamNames(_ row: Object) -> String {
        let names = Dictionary(payload.rows("has_list").map { ($0.text("avatar"), dataName($0)) }, uniquingKeysWith: { first, _ in first })
        return row.rows("role").map { $0.text("name", names[$0.text("avatar")] ?? "未标注角色") }.joined(separator: " · ")
    }
    @ViewBuilder private func detailText(_ row: Object) -> some View {
        let labels = ["role": "角色", "name": "名称", "star": "星级", "role_sum": "样本量", "avg_level": "平均等级", "avg_class": "平均命座", "ability1": "普通攻击", "ability2": "元素战技", "ability3": "元素爆发", "artifacts": "平均圣遗物分", "weapon": "武器比例", "artifacts_set": "圣遗物套装比例", "damage_name": "样本伤害类别", "damage": "样本伤害", "use_rate": "使用率", "own_rate": "持有率", "use_rate_change": "使用率变化", "has_rate": "配队持有率", "attend_rate": "出场率", "time": "时间", "use": "样本使用次数", "version": "版本", "days": "距上次 UP 天数", "avg_days": "平均间隔", "up_times": "历史 UP 次数", "history": "UP 历史", "max_gap_days": "最长间隔", "max_gap_pool": "最长间隔卡池", "min_gap_days": "最短间隔", "min_gap_pool": "最短间隔卡池", "star5_role": "五星成员", "star4_role": "四星成员", "up_use": "上半使用率", "down_use": "下半使用率"]
        VStack(alignment: .leading, spacing: 10) {
            if row["c0"] != nil { Text("命座分布").bold(); Text((0...6).map { "C\($0) \(row.text("c" + String($0), "—"))%" }.joined(separator: " · ")) }
            forEachDetail(row, labels: labels)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
    @ViewBuilder private func forEachDetail(_ row: Object, labels: [String: String]) -> some View {
        ForEach(row.keys.sorted().filter { labels[$0] != nil }, id: \.self) { key in
            Text(labels[key]!).bold()
            if let items = row[key] as? [Object] { ForEach(items.indices, id: \.self) { i in Text(dataName(items[i]) + " " + items[i].text("rate") + "%").font(.caption) } }
            else if row[key] is [Any] { Text(stringifyList(row[key])) }
            else { Text(row.text(key)).textSelection(.enabled) }
        }
    }
    private func stringifyList(_ value: Any?) -> String { (value as? [Any] ?? []).map { String(describing: $0) }.joined(separator: " · ") }
    private func exportReport() {
        guard let path = saveFile("公开数据报告.html", extensions: ["html"]) else { return }
        func escape(_ text: String) -> String { text.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;").replacingOccurrences(of: "\"", with: "&quot;") }
        var html = "<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>原神公开数据报告</title><style>body{font:16px system-ui;max-width:1000px;margin:40px auto;padding:20px}pre{white-space:pre-wrap;overflow-wrap:anywhere}section{break-inside:avoid}</style><h1>原神公开数据报告</h1><p>玩家样本统计，不代表全体玩家；历史间隔不代表未来排期。</p>"
        for key in PublicSources.endpoints.keys.sorted() {
            guard let data = publicContent.datasets[key], !data.payload.isEmpty, let bytes = try? JSONSerialization.data(withJSONObject: data.payload, options: [.prettyPrinted, .sortedKeys]), let json = String(data: bytes, encoding: .utf8) else { continue }
            html += "<section><h2>\(escape(key))</h2><p>来源：\(escape(PublicSources.endpoints[key]!))<br>获取时间：\(escape(data.fetchedAt.ISO8601Format()))\(data.cached ? " · 缓存" : "")</p><pre>\(escape(json))</pre></section>"
        }
        html += "<p>活动时间轴：https://paimon.moe/timeline</p></html>"
        do { try html.write(toFile: path, atomically: true, encoding: .utf8); model.notice = "公开数据报告已导出。" } catch { model.error = "报告保存失败，请选择可写入的位置。" }
    }
}
func bannerState(_ row: Object, now: Date = Date()) -> String {
    let parts = row.text("time").components(separatedBy: " - ")
    guard parts.count == 2 else { return "时间待确认" }
    let formatter = DateFormatter(); formatter.locale = Locale(identifier: "en_US_POSIX"); formatter.timeZone = TimeZone(secondsFromGMT: 8 * 3600)
    func parse(_ text: String) -> Date? { for format in ["yyyy/MM/dd", "yyyy-MM-dd"] { formatter.dateFormat = format; if let date = formatter.date(from: text.trimmingCharacters(in: .whitespaces)) { return date } }; return nil }
    guard let start = parse(parts[0]), let end = parse(parts[1]) else { return "时间待确认" }
    if now < start { return "即将开始" }
    return now < end.addingTimeInterval(86400) ? "进行中" : "已结束"
}
struct TimelineView: NSViewRepresentable {
    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration(); config.websiteDataStore = .nonPersistent()
        let view = WKWebView(frame: .zero, configuration: config)
        view.load(URLRequest(url: URL(string: "https://paimon.moe/timeline")!)); return view
    }
    func updateNSView(_ view: WKWebView, context: Context) {}
    static func dismantleNSView(_ view: WKWebView, coordinator: ()) { view.stopLoading() }
}
