import SwiftUI
import AppKit

// Match Windows' wrapping action bars using native macOS controls and materials.
struct ActionFlow: Layout {
    var spacing: CGFloat = 10
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        arrangement(width: proposal.width ?? 1000, subviews: subviews).size
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let result = arrangement(width: bounds.width, subviews: subviews)
        for (index, placement) in result.items.enumerated() {
            subviews[index].place(at: CGPoint(x: bounds.minX + placement.origin.x, y: bounds.minY + placement.origin.y), proposal: ProposedViewSize(placement.size))
        }
    }
    private func arrangement(width: CGFloat, subviews: Subviews) -> (size: CGSize, items: [CGRect]) {
        let available = max(1, width)
        var x: CGFloat = 0, y: CGFloat = 0, height: CGFloat = 0
        var items: [CGRect] = []
        for view in subviews {
            let ideal = view.sizeThatFits(.unspecified)
            let size = view.sizeThatFits(ProposedViewSize(width: min(ideal.width, available), height: nil))
            if x > 0 && x + size.width > available { x = 0; y += height + spacing; height = 0 }
            items.append(CGRect(origin: CGPoint(x: x, y: y), size: size))
            x += size.width + spacing; height = max(height, size.height)
        }
        return (CGSize(width: available, height: items.isEmpty ? 0 : y + height), items)
    }
}
struct ModelSelector: View {
    let title: String
    @Binding var text: String
    let models: [String]
    var body: some View {
        HStack {
            TextField(title, text: $text)
            if !models.isEmpty {
                Menu { ForEach(models, id: \.self) { value in Button(value) { text = value } } } label: { Image(systemName: "chevron.down") }
                    .help("选择已读取的模型")
            }
        }
    }
}
struct SettingsPage: View {
    @EnvironmentObject var model: AppModel
    @AppStorage("applicationTheme") private var theme = "system"
    @AppStorage("liquidGlassEnabled") private var glass = true
    @AppStorage("lightPanelOpacity") private var opacity = 0.58
    var body: some View {
        Card("设置") {
            Picker("应用主题", selection: $theme) { Text("跟随系统").tag("system"); Text("浅色").tag("light"); Text("深色").tag("dark") }.frame(maxWidth: 360)
            Toggle("液态玻璃面板", isOn: $glass)
            HStack {
                Text("浅色面板不透明度")
                Slider(value: $opacity, in: 0.40...0.90, step: 0.01).frame(maxWidth: 220).disabled(!glass)
                Text("\(Int((opacity * 100).rounded()))%")
            }
            Text("数值越低越通透；系统降低透明度或提高对比度时使用实色。").font(.caption).foregroundStyle(.secondary)
            Button("更新启动器背景") { model.perform("theme_refresh") { model.background = ($0 as? Object)?.text("image") ?? "" } }
            Button("打开数据文件夹") { NSWorkspace.shared.open(model.backend.data) }
            Text("主题切换沿用原生卡片和液态玻璃材质。").foregroundStyle(.secondary)
        }
    }
}
func copyText(_ value: String) {
    NSPasteboard.general.clearContents(); NSPasteboard.general.setString(value, forType: .string)
}
@MainActor func openTencentDocument(_ value: String, model: AppModel) {
    guard let url = URL(string: value), url.scheme == "https", url.host == "docs.qq.com", url.user == nil, url.password == nil else { model.error = "请填写有效的腾讯文档链接。"; return }
    NSWorkspace.shared.open(url)
}

struct ImageFileDrop: ViewModifier {
    let receive: ([String]) -> Void
    @State private var targeted = false
    func body(content: Content) -> some View {
        content.onDrop(of: ["public.file-url"], isTargeted: $targeted) { providers in
            let group = DispatchGroup(), lock = NSLock()
            var files: [(Int, String)] = []
            for (index, provider) in providers.enumerated() {
                group.enter()
                provider.loadItem(forTypeIdentifier: "public.file-url", options: nil) { value, _ in
                    defer { group.leave() }
                    let url: URL?
                    if let data = value as? Data { url = URL(dataRepresentation: data, relativeTo: nil) }
                    else if let value = value as? URL { url = value }
                    else if let text = value as? String { url = URL(string: text) }
                    else { url = nil }
                    guard let url, url.isFileURL, ["png", "jpg", "jpeg", "bmp", "webp"].contains(url.pathExtension.lowercased()) else { return }
                    lock.lock(); files.append((index, url.path)); lock.unlock()
                }
            }
            group.notify(queue: .main) { let paths = files.sorted { $0.0 < $1.0 }.map { $0.1 }; if !paths.isEmpty { receive(paths) } }
            return !providers.isEmpty
        }
        .overlay { if targeted { RoundedRectangle(cornerRadius: 16).stroke(Color.accentColor, lineWidth: 2).allowsHitTesting(false) } }
    }
}
extension View {
    func imageFileDrop(_ receive: @escaping ([String]) -> Void) -> some View { modifier(ImageFileDrop(receive: receive)) }
}
