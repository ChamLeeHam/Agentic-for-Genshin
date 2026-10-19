import SwiftUI
import AppKit

enum Page: String, CaseIterable, Identifiable {
    case home = "首页签到", dataCenter = "数据中心", gacha = "抽卡记录", panel = "角色面板", battles = "战绩图片", cards = "圣牌管理", test = "识图测试", tencent = "腾讯文档", launcher = "游戏启动与插件", bot = "QQ群机器人", ai = "AI 助手", aiRecords = "AI 运行记录", faq = "常见问题", settings = "设置"
    var id: String { rawValue }
    var icon: String {
        switch self {
        case .home: return "house"; case .dataCenter: return "chart.bar.xaxis"; case .gacha: return "star.circle"; case .panel: return "person.crop.rectangle"; case .battles: return "trophy"; case .cards: return "rectangle.stack"; case .test: return "viewfinder"; case .tencent: return "tablecells"; case .launcher: return "gamecontroller"; case .bot: return "bubble.left.and.bubble.right"; case .ai: return "sparkles"; case .aiRecords: return "list.bullet.rectangle"; case .settings: return "gearshape"; case .faq: return "questionmark.circle"
        }
    }
}
struct ContentView: View {
    @EnvironmentObject var model: AppModel
    @State private var page: Page? = .home
    @State private var login = false
    var body: some View {
        NavigationSplitView {
            List(selection: $page) {
                Section { ForEach(Page.allCases) { item in Label(item.rawValue, systemImage: item.icon).tag(item) } }
            }.listStyle(.sidebar).navigationTitle("原神小助手").navigationSplitViewColumnWidth(min: 190, ideal: 210, max: 260)
            Text("macOS · 原生界面").font(.caption).foregroundStyle(.secondary).padding()
        } detail: {
            ZStack {
                LauncherBackdrop(path: model.background)
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        switch page ?? .home {
                        case .home: HomePage(page: $page)
                        case .dataCenter: DataCenterPage(publicContent: model.publicContent)
                        case .gacha: GachaPage()
                        case .panel: PanelPage()
                        case .battles: BattlesPage()
                        case .cards: CardsPage()
                        case .test: RecognitionPage()
                        case .tencent: TencentPage()
                        case .bot: BotPage()
                        case .ai: AIPage()
                        case .aiRecords: AIRecordsPage()
                        case .faq: FAQPage()
                        case .settings: SettingsPage()
                        case .launcher: Card("游戏启动与插件") {
                            Label("Windows 专用功能", systemImage: "desktopcomputer").font(.headline)
                            Text("当前游戏启动和插件注入依赖 Windows 游戏程序、DLL 与系统接口，macOS 版不提供注入操作。签到、查询、圣牌、机器人和 AI 功能可通过左侧页面使用。").foregroundStyle(.secondary)
                        }
                        }
                    }.padding(24).frame(maxWidth: 1400, alignment: .leading)
                    .disabled((model.busy || !model.ready) && page != .dataCenter && page != .settings)
                }
            }
            .navigationTitle((page ?? .home).rawValue)
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Menu {
                        Button("扫码登录") { login = true }
                        Button("读取角色") { model.perform("roles_refresh") }
                        Button("退出登录", role: .destructive) { model.perform("logout") }
                    } label: { Label(model.state.object("account").text("nickname", "未登录"), systemImage: "person.crop.circle") }
                    .disabled(model.busy || !model.ready)
                }
            }
            .safeAreaInset(edge: .bottom) { StatusBar() }
        }
        .sheet(isPresented: $login) { LoginSheet().environmentObject(model).interactiveDismissDisabled() }
        .alert("操作提示", isPresented: Binding(get: { !model.error.isEmpty }, set: { if !$0 { model.error = "" } })) { Button("知道了") { model.error = "" } } message: { Text(model.error) }
    }
}
struct StatusBar: View {
    @EnvironmentObject var model: AppModel
    var body: some View { StatusContent(backend: model.backend) }
}
struct StatusContent: View {
    @EnvironmentObject var model: AppModel
    @ObservedObject var backend: Backend
    var body: some View {
        HStack(spacing: 10) {
            if model.busy { ProgressView().controlSize(.small) }
            Text(model.busy ? backend.progress : model.notice).font(.caption).lineLimit(2)
            Spacer()
            if backend.unresolved != nil { Button("核对上次操作") { model.recover() }.disabled(model.busy) }
            Button { NSWorkspace.shared.open(backend.data) } label: { Image(systemName: "folder") }.help("打开本机数据目录")
        }.padding(12).floatingGlass().padding(.horizontal, 16).padding(.bottom, 10)
    }
}
struct HomePage: View {
    @EnvironmentObject var model: AppModel
    @Binding var page: Page?
    @State private var uid = ""
    @State private var communityVerification = false
    @State private var width: CGFloat = 0
    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            if width >= 900 {
                HStack(alignment: .top, spacing: 20) {
                    mainContent
                    auxiliary.frame(width: 304)
                }
            } else {
                signIn
                auxiliary
                newsAndResults
            }
        }
        .background(GeometryReader { geometry in Color.clear.onAppear { width = geometry.size.width }.onChange(of: geometry.size.width) { width = geometry.size.width } })
        .sheet(isPresented: $communityVerification) { CommunityVerificationSheet().environmentObject(model) }
    }
    var mainContent: some View { VStack(spacing: 20) { signIn; newsAndResults } }
    var signIn: some View {
        Card("你好，旅行者") {
            Text("把签到、角色养成和日常工具放在一起。").font(.title3).foregroundStyle(.secondary)
            HStack { Picker("绑定角色", selection: $uid) { Text("全部绑定角色").tag(""); ForEach(model.roles.indices, id: \.self) { i in Text(model.roles[i].text("label")).tag(model.roles[i].text("uid")) } }; Button("读取角色") { model.perform("roles_refresh") }.disabled(!model.loggedIn) }
            ActionFlow {
                Button("一键游戏签到") { model.perform("sign", ["kind": "game", "role_index": model.roles.firstIndex(where: { $0.text("uid") == uid }) ?? -1]) }.buttonStyle(.borderedProminent).disabled(!model.loggedIn || model.roles.isEmpty)
                Button("一键社区签到") { model.perform("sign", ["kind": "community"]) }.disabled(!model.loggedIn)
                Button("验证社区签到") { communityVerification = true }.disabled(!model.loggedIn)
                Link("官方签到页", destination: URL(string: "https://webstatic.mihoyo.com/bbs/event/signin-ys/index.html?act_id=e202009291139501")!)
                Link("打开原神社区", destination: URL(string: "https://www.miyoushe.com/ys/")!)
            }
        }
    }
    var auxiliary: some View {
        VStack(spacing: 20) {
            ResinCard()
            Card("常用入口") {
                ActionFlow {
                    Button("角色面板") { page = .panel }
                    Button("AI 助手") { page = .ai }
                    Button("QQ群机器人") { page = .bot }
                    Button("游戏启动与插件") { page = .launcher }
                }
            }
        }
    }
    @ViewBuilder var newsAndResults: some View {
        OfficialNewsCard(publicContent: model.publicContent)
        if !model.state.rows("results").isEmpty {
        Card("签到记录") {
            ForEach(model.state.rows("results").indices, id: \.self) { i in
                let row = model.state.rows("results")[i]
                HStack { Text(row.text("kind")); Text(row.text("target")); Spacer(); Text(row.text("status")).bold(); Text(row.text("detail")).foregroundStyle(.secondary) }
                Divider()
            }
        }
        }
    }
}
struct LoginSheet: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) var dismiss
    @State private var image = ""
    @State private var status = "正在获取二维码…"
    @State private var identity = 0
    @State private var finished = false
    @State private var loading = true
    @State private var polling: Task<Void, Never>?
    var ownedUID: String? = nil
    var body: some View {
        VStack(spacing: 20) {
            Text(ownedUID == nil ? "米游社扫码登录" : "授权完整角色查询").font(.title2.bold())
            Picture(path: image).frame(width: 240, height: 240)
            Text(status).multilineTextAlignment(.center)
            Link("官方登录验证", destination: URL(string: "https://user.mihoyo.com/")!)
            Button(finished ? "完成" : "取消") {
                polling?.cancel()
                Task {
                    if !finished {
                        do { model.accept(try await model.backend.call(ownedUID == nil ? "qr_cancel" : "panel_owned_login_cancel", ["login_id": identity])) }
                        catch { model.error = error.localizedDescription }
                    }
                    dismiss()
                }
            }.disabled(loading)
        }.padding(32).frame(width: 420)
        .task {
            polling = Task {
                defer { loading = false }
                do {
                    let first = try await model.backend.call(ownedUID == nil ? "qr_start" : "panel_owned_login_start", ownedUID.map { ["uid": $0] } ?? [:]) as? Object ?? [:]
                    image = first.text("image"); identity = first["login_id"] as? Int ?? 0; status = "请使用米游社 App 扫码确认。"; loading = false
                    for _ in 0..<150 {
                        try await Task.sleep(nanoseconds: 2_000_000_000)
                        let params: Object = ownedUID.map { ["uid": $0, "nonce": first.text("nonce")] } ?? ["login_id": identity]
                        let result = try await model.backend.call(ownedUID == nil ? "qr_query" : "panel_owned_login_query", params) as? Object ?? [:]
                        switch result.text("status") {
                        case "Confirmed":
                            if ownedUID == nil {
                                model.accept(try await model.backend.call("qr_commit", ["login_id": identity]))
                                model.accept(try await model.backend.call("profile_refresh"))
                                model.accept(try await model.backend.call("roles_refresh"))
                            }
                            finished = true; status = "授权成功"; return
                        case "Expired", "Canceled": status = "二维码已失效，请关闭后重新打开。"; return
                        default: if result.text("status") == "Scanned" { status = "已扫描，请在米游社 App 确认。" }
                        }
                    }
                    status = "二维码等待超时，请关闭后重新打开。"
                } catch is CancellationError {} catch { status = error.localizedDescription }
            }
        }
        .onDisappear { polling?.cancel() }
    }
}
