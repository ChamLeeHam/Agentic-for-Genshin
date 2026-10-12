import SwiftUI
import AppKit

struct CommunityVerificationSheet: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) var dismiss
    @State private var nonce = ""
    @State private var url = ""
    @State private var status = "正在创建社区签到验证…"
    @State private var accepted = false
    @State private var loading = true
    @State private var polling: Task<Void, Never>?
    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            Text("验证社区签到").font(.title2.bold())
            Text("请在浏览器亲自完成验证码。验证通过后，在五分钟内再次点击“一键社区签到”。")
            Text(status).foregroundStyle(.secondary)
            HStack {
                Button("打开验证码页面") { if let address = URL(string: url), address.host == "127.0.0.1", address.scheme == "http" { NSWorkspace.shared.open(address) } }.disabled(url.isEmpty)
                Spacer()
                Button(accepted ? "完成" : "取消") {
                    loading = true; polling?.cancel()
                    Task {
                        do {
                            model.accept(try await model.backend.call("community_verify_cancel", ["nonce": nonce, "keep_accepted": accepted]))
                            if accepted { model.notice = "社区验证码已通过，请再次点击一键社区签到。" }
                        } catch { model.error = error.localizedDescription }
                        dismiss()
                    }
                }.disabled(loading)
            }
        }.padding(28).frame(width: 520).interactiveDismissDisabled()
        .task {
            polling = Task {
                do {
                    let first = try await model.backend.call("community_verify_start") as? Object ?? [:]
                    nonce = first.text("nonce"); url = first.text("url"); loading = false
                    status = "请在浏览器完成本次验证码。"
                    if let address = URL(string: url), address.host == "127.0.0.1", address.scheme == "http" { NSWorkspace.shared.open(address) }
                    for _ in 0..<300 {
                        try await Task.sleep(nanoseconds: 1_000_000_000)
                        let value = try await model.backend.call("community_verify_status", ["nonce": nonce]) as? Object ?? [:]
                        if Task.isCancelled { return }
                        switch value.text("status") {
                        case "accepted": accepted = true; status = "验证已通过，点击完成后重新签到。"; return
                        case "failed", "expired": status = value.text("message", "验证已失效，请取消后重新打开。"); return
                        case "submitting": status = "正在等待米游社校验…"
                        default: break
                        }
                    }
                    status = "验证等待超时，请取消后重新打开。"
                } catch is CancellationError {} catch { status = error.localizedDescription; loading = false }
            }
        }
        .onDisappear { polling?.cancel() }
    }
}
