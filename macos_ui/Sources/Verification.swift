import SwiftUI
import WebKit

// Only public GeeTest configuration reaches WebKit; login credentials stay in Python.
struct CaptchaWidget: NSViewRepresentable {
    let configuration: Object
    let onProof: (Object) -> Void
    func makeCoordinator() -> Coordinator { Coordinator(onProof) }
    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.userContentController.add(context.coordinator, name: "captcha")
        let view = WKWebView(frame: .zero, configuration: config)
        var fields = configuration
        fields.removeValue(forKey: "version"); fields["product"] = "bind"; fields["https"] = true; fields["lang"] = "zh-cn"
        let bytes = (try? JSONSerialization.data(withJSONObject: fields)) ?? Data("{}".utf8)
        let json = String(data: bytes, encoding: .utf8)!.replacingOccurrences(of: "<", with: "\\u003c")
        let html = """
        <!doctype html><meta charset="utf-8"><style>body{font:17px system-ui;padding:28px;color:#334}button{font:inherit;padding:12px 24px}p{line-height:1.8}</style>
        <h2>验证米游社战绩查询</h2><p>请亲自完成官方验证码，完成后由小助手提交结果。</p><button id="verify">开始验证</button><p id="status">正在加载验证码…</p>
        <script src="https://static.geetest.com/static/tools/gt.js"></script><script>
        const cfg=\(json);let submitted=false;const status=document.getElementById('status');
        if(typeof initGeetest!=='function')status.textContent='验证码未能加载，请检查网络后重试。';
        else initGeetest(cfg,widget=>{widget.onReady(()=>{status.textContent='请亲自完成验证码';widget.verify()});
        document.getElementById('verify').onclick=()=>{if(!submitted)widget.verify()};
        widget.onError(()=>{status.textContent='验证码加载失败，请返回软件取消后重新打开。'});
        widget.onSuccess(()=>{const proof=widget.getValidate();if(!proof||submitted)return;submitted=true;status.textContent='正在提交验证结果…';window.webkit.messageHandlers.captcha.postMessage(proof)});});
        </script>
        """
        view.loadHTMLString(html, baseURL: URL(string: "https://webstatic.mihoyo.com/"))
        return view
    }
    func updateNSView(_ view: WKWebView, context: Context) {}
    static func dismantleNSView(_ view: WKWebView, coordinator: Coordinator) { view.configuration.userContentController.removeScriptMessageHandler(forName: "captcha"); view.stopLoading() }
    final class Coordinator: NSObject, WKScriptMessageHandler {
        let onProof: (Object) -> Void
        init(_ callback: @escaping (Object) -> Void) { onProof = callback }
        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.frameInfo.isMainFrame, let proof = message.body as? Object else { return }
            onProof(proof)
        }
    }
}
struct BattleVerificationSheet: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) var dismiss
    let challenge: Object
    @State private var submitting = false
    var body: some View {
        VStack {
            CaptchaWidget(configuration: challenge.object("config")) { proof in
                guard !submitting else { return }; submitting = true
                model.perform("battle_verify_finish", ["nonce": challenge.text("nonce"), "proof": proof]) { _ in dismiss() }
            }
            Button("取消验证") { model.perform("battle_verify_cancel") { _ in dismiss() } }.disabled(model.busy)
        }.padding().frame(width: 640, height: 450).interactiveDismissDisabled()
    }
}
