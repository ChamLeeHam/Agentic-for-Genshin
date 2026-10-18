import Foundation
import AppKit

typealias Object = [String: Any]
extension Dictionary where Key == String, Value == Any {
    func text(_ key: String, _ fallback: String = "") -> String {
        guard let value = self[key], !(value is NSNull) else { return fallback }
        return value as? String ?? String(describing: value)
    }
    func flag(_ key: String) -> Bool { self[key] as? Bool ?? false }
    func object(_ key: String) -> Object { self[key] as? Object ?? [:] }
    func rows(_ key: String) -> [Object] { self[key] as? [Object] ?? [] }
    func strings(_ key: String) -> [String] { self[key] as? [String] ?? [] }
}
struct LocalError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

@MainActor final class Backend: ObservableObject {
    @Published var progress = "正在启动本地服务…"
    @Published var aiPreview = ""
    private var aiRequestID: Int?
    @Published var unresolved: Int?
    private var process: Process?
    private var input: FileHandle?
    private var sequence = 0
    private var pending: [Int: CheckedContinuation<Object, Error>] = [:]
    private var timers: [Int: Task<Void, Never>] = [:]
    private var mutations = Set<Int>()
    private var recoveredReply: Object?
    let root: URL
    let data: URL
    private let controls = Set(["state", "bot_status", "bot_stop", "ai_runs"])
    private let writes = Set(["save_local", "header_add", "online_save", "gacha_fetch", "gacha_import", "gacha_export", "sign", "qr_commit", "logout", "qq_connect", "qq_forget", "bot_configure", "bot_panel_configure", "bot_start", "bot_group", "bot_forget", "ai_configure", "ai_forget", "panel_weights_save", "panel_export", "battle_export", "panel_owned_verify_finish", "battle_verify_finish", "ai_record_link", "ai_record_export", "ai_record_settings", "ai_capabilities_configure", "ai_rag_install"])
    init() {
        let resources = Bundle.main.resourceURL!
        let bundled = resources.appendingPathComponent("backend/assistant_service")
        let savedRoot = (try? String(contentsOf: resources.appendingPathComponent("project-path.txt"), encoding: .utf8))
        root = FileManager.default.fileExists(atPath: bundled.path) ? resources : URL(fileURLWithPath: ProcessInfo.processInfo.environment["GENSHIN_PROJECT_ROOT"] ?? savedRoot ?? FileManager.default.currentDirectoryPath)
        data = URL(fileURLWithPath: ProcessInfo.processInfo.environment["GENSHIN_DATA_DIR"] ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/GenshinAssistant/数据").path)
    }
    func start() throws {
        guard process == nil else { return }
        try FileManager.default.createDirectory(at: data, withIntermediateDirectories: true)
        let child = Process(), stdin = Pipe(), stdout = Pipe(), stderr = Pipe()
        let packaged = root.appendingPathComponent("backend/assistant_service")
        let python = ProcessInfo.processInfo.environment["GENSHIN_PYTHON"] ?? root.appendingPathComponent(".venv/bin/python").path
        if FileManager.default.isExecutableFile(atPath: packaged.path) {
            child.executableURL = packaged; child.arguments = []
        } else {
            guard FileManager.default.isExecutableFile(atPath: python) else { throw LocalError(message: "缺少 Python 运行环境，请先运行 scripts/setup-macos.sh。") }
            child.executableURL = URL(fileURLWithPath: python)
            child.arguments = [root.appendingPathComponent("run_service.py").path]
        }
        child.arguments! += ["--data-dir", data.path, "--workbook", data.deletingLastPathComponent().appendingPathComponent("塔罗牌.xlsx").path]
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONPATH"] = root.appendingPathComponent("src").path
        environment["PYTHONUNBUFFERED"] = "1"
        environment["GENSHIN_DATA_DIR"] = data.path
        environment["GENSHIN_CREDENTIAL_HELPER"] = Bundle.main.resourceURL!.appendingPathComponent("credential-helper").path
        child.environment = environment; child.currentDirectoryURL = root
        child.standardInput = stdin; child.standardOutput = stdout; child.standardError = stderr
        // Drain diagnostics without publishing credentials or backend tracebacks.
        stderr.fileHandleForReading.readabilityHandler = { handle in _ = handle.availableData }
        try child.run(); process = child; input = stdin.fileHandleForWriting
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var buffer = Data()
            while true {
                let bytes = stdout.fileHandleForReading.availableData
                if bytes.isEmpty { break }
                buffer.append(bytes)
                while let newline = buffer.firstIndex(of: 10) {
                    let line = Data(buffer[..<newline]); buffer.removeSubrange(...newline)
                    guard let reply = try? JSONSerialization.jsonObject(with: line) as? Object else { continue }
                    DispatchQueue.main.async { self?.receive(reply) }
                }
            }
            DispatchQueue.main.async { self?.ended() }
        }
    }
    private func receive(_ reply: Object) {
        if reply.text("event") == "ai_answer_preview" {
            if let id = reply["id"] as? Int, id == aiRequestID, pending[id] != nil { aiPreview = reply.text("text") }
            return
        }
        if reply["event"] != nil { progress = reply.text("message"); return }
        guard let id = reply["id"] as? Int else { return }
        timers.removeValue(forKey: id)?.cancel()
        let waiting = pending.removeValue(forKey: id)
        if aiRequestID == id { aiPreview = ""; aiRequestID = nil }
        if waiting == nil, unresolved == id {
            recoveredReply = reply
            progress = "上次操作已返回结果，请点击核对上次操作。"
        }
        mutations.remove(id)
        waiting?.resume(returning: reply)
    }
    private func ended() {
        aiPreview = ""; aiRequestID = nil
        progress = "本地服务已停止，请重新打开软件。"
        for (_, continuation) in pending { continuation.resume(throwing: LocalError(message: progress)) }
        pending.removeAll(); timers.values.forEach { $0.cancel() }; timers.removeAll()
    }
    func call(_ method: String, _ params: Object = [:]) async throws -> Any {
        guard let process, process.isRunning, let input else { throw LocalError(message: "本地服务未运行，请重新打开软件。") }
        if unresolved != nil && !controls.contains(method) { throw LocalError(message: "上次操作尚未确认，请先核对上次操作。") }
        sequence += 1; let id = sequence; let mutation = writes.contains(method)
        if method == "ai_chat" { aiPreview = ""; aiRequestID = id }
        let wire = try JSONSerialization.data(withJSONObject: ["id": id, "method": method, "params": params]) + Data([10])
        guard wire.count <= 4_000_000 else { throw LocalError(message: "请求内容过大，请压缩图片或减少图片数量后再发送。") }
        let reply = try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Object, Error>) in
            pending[id] = continuation
            if mutation { mutations.insert(id) }
            timers[id] = Task { [weak self] in
                try? await Task.sleep(nanoseconds: self?.controls.contains(method) == true ? 10_000_000_000 : AIRequestPolicyDraft.rpcTimeout(method))
                guard !Task.isCancelled, let self, let waiting = self.pending.removeValue(forKey: id) else { return }
                self.timers.removeValue(forKey: id)
                if self.aiRequestID == id { self.aiPreview = ""; self.aiRequestID = nil }
                if mutation { self.unresolved = id }
                waiting.resume(throwing: LocalError(message: mutation ? "操作结果尚未确认，请核对上次操作，避免重复提交。" : "请求超时，请稍后读取状态。"))
            }
            do { try input.write(contentsOf: wire) }
            catch {
                timers.removeValue(forKey: id)?.cancel(); pending.removeValue(forKey: id)
                if aiRequestID == id { aiPreview = ""; aiRequestID = nil }
                if mutation { unresolved = id }
                continuation.resume(throwing: LocalError(message: "本地请求发送失败，请核对操作结果。"))
            }
        }
        guard reply.flag("ok") else { throw LocalError(message: reply.text("error", "操作未完成。")) }
        return reply["result"] ?? [:]
    }
    func recover() async throws -> Any {
        guard let id = unresolved else { return [:] }
        guard let response = recoveredReply else {
            let message = process?.isRunning == true ? "原请求尚未返回结果，请继续等待，避免重复提交。" : "服务已停止，无法确认原请求结果；请人工核对文件或在线表格后重新打开软件。"
            throw LocalError(message: message)
        }
        recoveredReply = nil; unresolved = nil; mutations.remove(id)
        guard response.flag("ok") else { throw LocalError(message: response.text("error")) }
        return response["result"] ?? [:]
    }
    func close() {
        // EOF lets the backend drain writes and stop the bot; never kill a write.
        try? input?.close(); input = nil
    }
}
