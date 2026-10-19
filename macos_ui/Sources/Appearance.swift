import SwiftUI
import AppKit

// Backgrounds fill their viewport; report images continue using Picture's fit mode.
struct LauncherBackdrop: View {
    let path: String
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        GeometryReader { geometry in
            ZStack {
                Color(nsColor: .windowBackgroundColor)
                if let image = NSImage(contentsOfFile: path) {
                    Image(nsImage: image).resizable().scaledToFill()
                        .frame(width: geometry.size.width, height: geometry.size.height).clipped()
                    (scheme == .dark ? Color.black : Color.white).opacity(scheme == .dark ? 0.40 : 0.45)
                }
            }.frame(width: geometry.size.width, height: geometry.size.height).clipped()
        }.ignoresSafeArea().allowsHitTesting(false).accessibilityHidden(true)
    }
}
struct FloatingGlass: ViewModifier {
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.colorScheme) private var scheme
    @AppStorage("liquidGlassEnabled") private var enabled = true
    @AppStorage("lightPanelOpacity") private var opacity = 0.58
    private var tint: Color { scheme == .dark ? Color(nsColor: .windowBackgroundColor).opacity(0.35) : Color.white.opacity(min(0.90, max(0.40, opacity))) }
    @ViewBuilder func body(content: Content) -> some View {
        if !enabled || reduceTransparency || contrast == .increased {
            content.background(Color(nsColor: .windowBackgroundColor), in: RoundedRectangle(cornerRadius: 18))
        } else {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                content.glassEffect(.regular.tint(tint), in: RoundedRectangle(cornerRadius: 18))
            } else {
                content.background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18)).background(tint, in: RoundedRectangle(cornerRadius: 18))
            }
            #else
            content.background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18)).background(tint, in: RoundedRectangle(cornerRadius: 18))
            #endif
        }
    }
}
extension View {
    func floatingGlass() -> some View { modifier(FloatingGlass()) }
}
