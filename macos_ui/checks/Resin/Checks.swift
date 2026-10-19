import Foundation

typealias Object = [String: Any]
extension Dictionary where Key == String, Value == Any {
    func flag(_ key: String) -> Bool { self[key] as? Bool ?? false }
}
@main struct ResinChecks {
    static func main() {
        let now = Date(timeIntervalSince1970: 0)
        precondition(ResinPresentation.date([:], key: "recovery_at") == "—")
        precondition(ResinPresentation.date(["checked_at": 0], key: "checked_at") == "01-01 08:00")
        precondition(ResinPresentation.date(["checked_at": Double.nan], key: "checked_at") == "—")
        precondition(ResinPresentation.remaining([:], now: now) == "恢复时间待更新")
        precondition(ResinPresentation.remaining(["full": true], now: now) == "已回满")
        precondition(ResinPresentation.remaining(["recovery_at": 0], now: now) == "预计已满，请刷新")
        precondition(ResinPresentation.remaining(["recovery_at": 1], now: now) == "距离回满 1分钟")
        precondition(ResinPresentation.remaining(["recovery_at": 3660], now: now) == "距离回满 1小时1分")
        precondition(ResinPresentation.remaining(["recovery_at": Double.infinity], now: now) == "恢复时间待更新")
        print("Resin missing values, Beijing time, countdown and full-state checks passed.")
    }
}
