import Foundation

@main struct AIRecordChecks {
    static func main() {
        func check(_ condition: @autoclosure () -> Bool, _ label: String) { precondition(condition(), label) }
        check(AIRecordPresentation.number([:], "total_tokens") == "未知", "missing usage remains unknown")
        check(AIRecordPresentation.number(["total_tokens": NSNull()], "total_tokens") == "未知", "null usage remains unknown")
        check(AIRecordPresentation.number(["reasoning_tokens": 0], "reasoning_tokens") == "0", "reported zero preserved")
        check(AIRecordPresentation.seconds(["duration_ms": NSNull()], "duration_ms") == "未记录", "unexecuted duration stays absent")
        check(AIRecordPresentation.seconds(["duration_ms": 0], "duration_ms") == "0.00 秒", "zero duration preserved")
        check(AIRecordPresentation.seconds(["duration_ms": -5], "duration_ms") == "未记录", "invalid duration rejected")
        check(AIRecordPresentation.date([:]) == "时间未记录", "legacy missing timestamp")
        check(AIRecordPresentation.date(["recorded_at": Double.infinity]) == "时间未记录", "invalid timestamp rejected")
        for query in ["", "abcd", String(repeating: "a", count: 32)] { check(AIRecordPresentation.validQuery(query), "valid diagnostic query") }
        for query in ["abc", "../../", "ABCD", String(repeating: "a", count: 33), "private-id"] { check(!AIRecordPresentation.validQuery(query), "invalid diagnostic query") }
        check(AIRecordPresentation.state("active") == "处理中", "active request state")
        check(AIRecordPresentation.transport("unknown") == "返回方式未记录", "unknown transport")
        check(AIRecordPresentation.finish("") == "结束原因未记录", "absent completion reason")
        check(AIRecordPresentation.failure("tool_timeout") == "搜索服务等待超时", "tool attribution")
        check(AIRecordPresentation.stage("organize") == "内容整理", "stage label")
        print("AI record presentation checks passed (no UI, model calls or encryption).")
    }
}
