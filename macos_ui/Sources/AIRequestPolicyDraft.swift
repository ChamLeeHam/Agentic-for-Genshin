import Foundation

struct AIRequestPolicyDraft {
    struct Field {
        let key: String
        let label: String
        let initial: Int
        let maximum: Int
    }
    static let timeFields = [
        Field(key: "total", label: "整次请求总预算", initial: 180, maximum: 600),
        Field(key: "queue", label: "群消息排队时限", initial: 210, maximum: 600),
        Field(key: "model", label: "每次模型接口时限", initial: 120, maximum: 600),
        Field(key: "connect", label: "模型连接时限", initial: 10, maximum: 60),
        Field(key: "tools", label: "每次工具接口时限", initial: 25, maximum: 600),
        Field(key: "intent", label: "意图判断", initial: 60, maximum: 600),
        Field(key: "answer", label: "回答生成", initial: 120, maximum: 600),
        Field(key: "research", label: "联网检索", initial: 60, maximum: 600),
        Field(key: "organize", label: "内容整理", initial: 60, maximum: 600),
        Field(key: "format", label: "模板排版", initial: 30, maximum: 600)
    ]
    static let concurrencyFields = [
        Field(key: "provider", label: "服务商同时处理的请求上限", initial: 2, maximum: 6),
        Field(key: "model", label: "每个模型的接口并行上限", initial: 2, maximum: 6),
        Field(key: "queue", label: "机器人等待队列容量", initial: 256, maximum: 1024),
        Field(key: "member", label: "每位成员每个群的待处理上限", initial: 16, maximum: 64)
    ]
    var times = Dictionary(uniqueKeysWithValues: timeFields.map { ($0.key, String($0.initial)) })
    var concurrency = Dictionary(uniqueKeysWithValues: concurrencyFields.map { ($0.key, String($0.initial)) })
    mutating func restore(_ configuration: Object) {
        times = Self.restored(Self.timeFields, configuration.object("time_limits"))
        concurrency = Self.restored(Self.concurrencyFields, configuration.object("concurrency_limits"))
    }
    private static func restored(_ fields: [Field], _ value: Object) -> [String: String] {
        Dictionary(uniqueKeysWithValues: fields.map { ($0.key, value.text($0.key, String($0.initial))) })
    }
    private static func validated(_ fields: [Field], _ values: [String: String]) throws -> [String: Int] {
        var result: [String: Int] = [:]
        for field in fields {
            guard let number = Int((values[field.key] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)), (1...field.maximum).contains(number) else {
                throw LocalError(message: "\(field.label)请填写 1 到 \(field.maximum) 之间的整数。")
            }
            result[field.key] = number
        }
        return result
    }
    func parameters() throws -> Object {
        ["time_limits": try Self.validated(Self.timeFields, times), "concurrency_limits": try Self.validated(Self.concurrencyFields, concurrency)]
    }
    // The backend owns deadlines. Allow its maximum budget plus reply/cleanup time.
    static func rpcTimeout(_ method: String) -> UInt64 {
        ["ai_chat", "ai_test", "ai_search_test", "ai_rag_install"].contains(method) ? 630_000_000_000 : 240_000_000_000
    }
}
