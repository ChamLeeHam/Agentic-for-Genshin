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
    @ViewBuilder func body(content: Content) -> some View {
        if reduceTransparency {
            content.background(Color(nsColor: .windowBackgroundColor), in: RoundedRectangle(cornerRadius: 18))
        } else {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                content.glassEffect(.regular, in: RoundedRectangle(cornerRadius: 18))
            } else {
                content.background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18))
            }
            #else
            content.background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18))
            #endif
        }
    }
}
extension View {
    func floatingGlass() -> some View { modifier(FloatingGlass()) }
}
