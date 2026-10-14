import SwiftUI
import AppKit
import UniformTypeIdentifiers

@main struct GenshinAssistantApp: App {
    @StateObject private var model = AppModel()
    @AppStorage("applicationTheme") private var theme = "system"
    var body: some Scene {
        WindowGroup("原神小助手") { ContentView().environmentObject(model).frame(minWidth: 940, minHeight: 640).preferredColorScheme(theme == "light" ? .light : theme == "dark" ? .dark : nil).task { await model.start() } }
        .defaultSize(width: 1220, height: 820)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(after: .appInfo) {
                Button("打开数据目录") { NSWorkspace.shared.open(model.backend.data) }
            }
        }
    }
}

@MainActor final class AppModel: ObservableObject {
    let backend = Backend()
    lazy var publicContent = PublicContentModel(directory: backend.data)
    @Published var state: Object = [:]
    @Published var busy = false
    @Published var ready = false
    @Published var error = ""
    @Published var notice = "准备就绪"
    @Published var background = ""
    @Published var aiHistory: [Object] = []
    @Published var aiDisplay: [Object] = []
    @Published var cardsVerified = false
    @Published var cardsFull = false
    @Published var cardsWriteUID = false
    var saveCardOptions: Object { ["verified": cardsVerified, "full": cardsFull, "write_uid": cardsWriteUID] }
    var loggedIn: Bool { state.object("account").flag("logged_in") }
    func assetPath(_ name: String) -> String {
        let candidates = [backend.root.appendingPathComponent("backend/_internal/assets").appendingPathComponent(name), backend.root.appendingPathComponent("assets").appendingPathComponent(name), backend.root.appendingPathComponent("native_ui/Assets").appendingPathComponent(name)]
        return candidates.first(where: { FileManager.default.fileExists(atPath: $0.path) })?.path ?? ""
    }
    var aiSession = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    private var started = false
    init() {
        NotificationCenter.default.addObserver(forName: NSApplication.willTerminateNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.backend.close() }
        }
    }
    func start() async {
        guard !started else { return }; started = true
        do {
            try backend.start(); state = try await backend.call("state") as? Object ?? [:]; ready = true
            let theme = try await backend.call("theme_refresh", ["allow_network": false]) as? Object ?? [:]
            background = theme.text("image")
        } catch { self.error = error.localizedDescription }
    }
    func perform(_ method: String, _ params: Object = [:], then: ((Any) -> Void)? = nil) {
        performSequence([(method, params)], then: then)
    }
    func performSequence(_ operations: [(String, Object)], onStep: ((String, Any) -> Void)? = nil, then: ((Any) -> Void)? = nil) {
        guard !busy, ready, !operations.isEmpty else { return }; busy = true
        let originalNotice = notice
        Task {
            defer { busy = false }
            do {
                let result = try await executeDesktopActions(operations, call: { method, parameters in
                    try await self.backend.call(method, parameters)
                }, didComplete: { method, value in
                    self.accept(value)
                    if ["open_book", "context", "image_add", "image_remove", "image_start", "recognize", "header_add", "save_local", "qq_load", "online_save"].contains(method) { self.cardsVerified = false }
                    onStep?(method, value)
                })
                then?(result)
                if operations.last?.0 != "state" { accept(try await backend.call("state")) }
                if notice == originalNotice { notice = state.text("status", "操作完成") }
            } catch {
                if let refreshed = try? await backend.call("state") { accept(refreshed) }
                self.error = error.localizedDescription
            }
        }
    }
    func accept(_ result: Any) {
        guard let value = result as? Object else { return }
        if value["account"] != nil { state = value }
        if value["state"] != nil { state = value.object("state") }
    }
    func recover() {
        guard !busy else { return }; busy = true
        Task { defer { busy = false }; do { accept(try await backend.recover()); state = try await backend.call("state") as? Object ?? state } catch { self.error = error.localizedDescription } }
    }
    var roles: [Object] { state.rows("roles") }
    var cards: [String] { state.strings("cards") }
}

func chooseFiles(_ extensions: [String], multiple: Bool = false) -> [String] {
    let panel = NSOpenPanel(); panel.canChooseDirectories = false; panel.allowsMultipleSelection = multiple
    panel.allowedContentTypes = extensions.compactMap { UTType(filenameExtension: $0) }
    return panel.runModal() == .OK ? panel.urls.map(\.path) : []
}
func saveFile(_ name: String, extensions: [String]) -> String? {
    let panel = NSSavePanel(); panel.nameFieldStringValue = name; panel.allowedContentTypes = extensions.compactMap { UTType(filenameExtension: $0) }
    return panel.runModal() == .OK ? panel.url?.path : nil
}
struct Picture: View {
    let path: String
    var body: some View {
        if let image = NSImage(contentsOfFile: path) { Image(nsImage: image).resizable().scaledToFit() }
        else { ContentPlaceholder(title: "等待生成图片", symbol: "photo") }
    }
}
struct ContentPlaceholder: View {
    let title: String
    var symbol: String = "sparkles"
    var body: some View { VStack(spacing: 14) { Image(systemName: symbol).font(.system(size: 40)).foregroundStyle(.secondary); Text(title).foregroundStyle(.secondary) }.frame(maxWidth: .infinity, minHeight: 200) }
}
struct Card<Content: View>: View {
    let title: String
    @ViewBuilder var content: Content
    init(_ title: String, @ViewBuilder content: () -> Content) { self.title = title; self.content = content() }
    var body: some View { VStack(alignment: .leading, spacing: 14) { if !title.isEmpty { Text(title).font(.title3.bold()) }; content }.frame(maxWidth: .infinity, alignment: .leading).padding(20).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16)).overlay(RoundedRectangle(cornerRadius: 16).stroke(.primary.opacity(0.08))) }
}
struct RolePicker: View {
    @EnvironmentObject var model: AppModel
    @Binding var uid: String
    var body: some View {
        Picker("绑定角色", selection: $uid) {
            Text("选择角色").tag("")
            ForEach(model.roles.indices, id: \.self) { i in Text(model.roles[i].text("label")).tag(model.roles[i].text("uid")) }
        }.frame(maxWidth: 360)
    }
}
