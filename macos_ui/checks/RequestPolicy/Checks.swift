import Foundation

@main struct RequestPolicyChecks {
    static func main() throws {
        var draft = AIRequestPolicyDraft()
        let saved: Object = ["time_limits": ["total": 600, "connect": 60, "answer": 41], "concurrency_limits": ["provider": 6, "model": 1, "queue": 1024, "member": 64]]
        draft.restore(saved)
        let values = try draft.parameters()
        precondition(values.object("time_limits")["total"] as? Int == 600)
        precondition(values.object("time_limits")["answer"] as? Int == 41)
        precondition(values.object("time_limits")["queue"] as? Int == 210)
        precondition(values.object("concurrency_limits")["queue"] as? Int == 1024)
        for invalid in ["", "0", "61", "1.5", "abc"] {
            draft.times["connect"] = invalid
            do { _ = try draft.parameters(); preconditionFailure("invalid connection limit accepted") }
            catch { precondition(error.localizedDescription.contains("模型连接时限")) }
        }
        draft.restore(saved)
        draft.concurrency["member"] = "65"
        do { _ = try draft.parameters(); preconditionFailure("invalid member capacity accepted") }
        catch { precondition(error.localizedDescription.contains("每位成员")) }
        draft.restore([:])
        let reset = try draft.parameters()
        precondition(reset.object("time_limits")["total"] as? Int == 180)
        precondition(reset.object("concurrency_limits")["queue"] as? Int == 256)
        for method in ["ai_chat", "ai_test", "ai_search_test"] {
            precondition(AIRequestPolicyDraft.rpcTimeout(method) > 600_000_000_000)
        }
        precondition(AIRequestPolicyDraft.rpcTimeout("online_save") == 240_000_000_000)
        precondition(AIRecordPresentation.failure("stage_timeout") == "处理阶段超时")
        print("Request policy restore, validation, reset and RPC timeout checks passed.")
    }
}
