import SwiftUI
import AppKit

struct ResinCard: View {
    @EnvironmentObject var model: AppModel
    @State private var uid = ""
    @State private var snapshot: Object = [:]
    @State private var message = "请先登录并读取角色。"
    @State private var needsVerification = false
    @State private var verifying = false
    @State private var loading = false
    @State private var attempted = Date.distantPast
    var account: String { model.state.object("account").text("account_id") }
    var rolesKey: String { account + ":" + model.roles.map { $0.text("uid") + $0.text("region") }.joined(separator: "|") }
    var scope: String { rolesKey + ":" + uid }
    var body: some View {
        Card("原神便笺") {
            Picker("便笺角色", selection: $uid) {
                Text("选择角色").tag("")
                ForEach(model.roles.indices, id: \.self) { i in
                    Text(model.roles[i].text("label")).tag(model.roles[i].text("uid"))
                }
            }.disabled(loading)
            Text(snapshot.text("current", "—") + " / " + snapshot.text("maximum", "—"))
                .font(.largeTitle.bold()).accessibilityLabel("原粹树脂 " + snapshot.text("current", "尚无数据") + " / " + snapshot.text("maximum", "未知上限"))
            if let current = snapshot["current"] as? NSNumber, let maximum = snapshot["maximum"] as? NSNumber, maximum.doubleValue > 0 {
                ProgressView(value: min(current.doubleValue / maximum.doubleValue, 1))
            }
            if !snapshot.isEmpty {
                SwiftUI.TimelineView(.periodic(from: .now, by: 30)) { context in
                    Text(ResinPresentation.remaining(snapshot, now: context.date))
                    Text("预计回满：" + ResinPresentation.date(snapshot, key: "recovery_at") + "（北京时间）").font(.caption)
                }
                Text("更新于 " + ResinPresentation.date(snapshot, key: "checked_at") + " · 米游社快照").font(.caption).foregroundStyle(.secondary)
            }
            Text(message).font(.caption).foregroundStyle(.secondary)
            ActionFlow {
                Button(loading ? "正在读取…" : "刷新便笺") { Task { await refresh(force: true) } }.disabled(loading || uid.isEmpty || !model.loggedIn)
                if needsVerification {
                    Button("验证便笺查询") { verifying = true }.disabled(loading)
                }
            }
        }
        .onChange(of: rolesKey, initial: true) {
            snapshot = [:]; needsVerification = false; attempted = .distantPast
            if !model.roles.contains(where: { $0.text("uid") == uid }) || account.isEmpty { uid = model.roles.first?.text("uid") ?? "" }
        }
        .task(id: scope) {
            snapshot = [:]; needsVerification = false; attempted = .distantPast
            message = model.loggedIn ? "选择角色后读取树脂。" : "请先登录并读取角色。"
            while !Task.isCancelled {
                if Date().timeIntervalSince(attempted) >= 300 { await refresh(force: false) }
                do { try await Task.sleep(nanoseconds: 2_000_000_000) } catch { return }
            }
        }
        .sheet(isPresented: $verifying) {
            NoteVerificationSheet(uid: uid) { verifying = false; Task { await refresh(force: true) } }.environmentObject(model)
        }
    }
    @MainActor func refresh(force: Bool) async {
        guard model.ready, model.loggedIn, !model.busy, !loading, !verifying, !uid.isEmpty,
              let role = model.roles.first(where: { $0.text("uid") == uid }) else { return }
        let expectedScope = scope
        loading = true; attempted = Date(); message = "正在读取米游社便笺…"
        defer { loading = false }
        do {
            let value = try await model.backend.call("daily_note", ["uid": uid, "region": role.text("region"), "force": force]) as? Object ?? [:]
            guard !Task.isCancelled, scope == expectedScope else { return }
            needsVerification = value.flag("verification_required")
            if value.flag("available") {
                snapshot = value
                message = value.flag("full") ? "树脂已回满。" : "数据来自米游社，游戏内变化可能稍有延迟。"
            } else { message = value.text("message", "便笺暂时无法读取。") + (snapshot.isEmpty ? "" : " 当前显示上次数据。") }
        } catch {
            guard !Task.isCancelled, scope == expectedScope else { return }
            message = error.localizedDescription + (snapshot.isEmpty ? "" : " 当前显示上次数据。")
        }
    }
}

struct NoteVerificationSheet: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    let uid: String
    let onAccepted: () -> Void
    @State private var nonce = ""
    @State private var url = ""
    @State private var status = "正在创建便笺验证码…"
    @State private var loading = true
    @State private var accepted = false
    @State private var finished = false
    @State private var polling: Task<Void, Never>?
    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            Text("验证便笺查询").font(.title2.bold())
            Text("请在浏览器亲自完成官方验证码。米游社接受后继续读取当前角色树脂。")
            Text(status).foregroundStyle(.secondary)
            HStack {
                Button("打开验证码页面", action: open).disabled(url.isEmpty || finished)
                Spacer()
                Button(accepted || finished ? "关闭" : "取消") { close() }.disabled(loading)
            }
        }.padding(28).frame(width: 520).interactiveDismissDisabled()
        .task {
            polling = Task {
                do {
                    let first = try await model.backend.call("daily_note_verify_start", ["uid": uid]) as? Object ?? [:]
                    nonce = first.text("nonce"); url = first.text("url"); loading = false; status = "请在浏览器完成本次验证码。"; open()
                    for _ in 0..<300 {
                        try await Task.sleep(nanoseconds: 1_000_000_000)
                        let value = try await model.backend.call("daily_note_verify_status", ["uid": uid, "nonce": nonce]) as? Object ?? [:]
                        guard !Task.isCancelled else { return }
                        switch value.text("status") {
                        case "accepted": accepted = true; close(); return
                        case "failed", "expired":
                            finished = true; status = value.text("message", "验证已失效。") + " 请关闭后重新发起验证。"; return
                        case "submitting": status = "正在等待米游社确认验证码…"
                        default: break
                        }
                    }
                    finished = true; status = "验证等待超时，请关闭后重新发起验证。"
                } catch is CancellationError {} catch { status = error.localizedDescription; loading = false; finished = true }
            }
        }
        .onDisappear { polling?.cancel() }
    }
    func open() {
        if let address = URL(string: url), address.host == "127.0.0.1", address.scheme == "http" { NSWorkspace.shared.open(address) }
    }
    func close() {
        loading = true; polling?.cancel()
        Task {
            do {
                if !nonce.isEmpty { _ = try await model.backend.call("daily_note_verify_cancel", ["nonce": nonce, "keep_accepted": accepted]) }
                dismiss()
                if accepted { onAccepted() }
            } catch { status = error.localizedDescription; loading = false }
        }
    }
}
