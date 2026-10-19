import Foundation

enum ResinPresentation {
    static func date(_ value: Object, key: String) -> String {
        guard let number = value[key] as? NSNumber, number.doubleValue.isFinite,
              (0...253402300799).contains(number.doubleValue) else { return "—" }
        let format = DateFormatter(); format.timeZone = TimeZone(secondsFromGMT: 8 * 3600); format.dateFormat = "MM-dd HH:mm"
        return format.string(from: Date(timeIntervalSince1970: number.doubleValue))
    }
    static func remaining(_ value: Object, now: Date) -> String {
        if value.flag("full") { return "已回满" }
        guard let at = value["recovery_at"] as? NSNumber, at.doubleValue.isFinite else { return "恢复时间待更新" }
        let minutes = ceil(max(0, at.doubleValue - now.timeIntervalSince1970) / 60)
        guard minutes > 0 else { return "预计已满，请刷新" }
        guard minutes <= 10080 else { return "恢复时间待更新" }
        let count = Int(minutes)
        return count >= 60 ? "距离回满 \(count / 60)小时\(count % 60)分" : "距离回满 \(count)分钟"
    }
}

