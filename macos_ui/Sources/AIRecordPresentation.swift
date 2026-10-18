import Foundation

// Fixed labels and optional counts: never substitute zero for missing provider usage.
enum AIRecordPresentation {
    static let stages = ["receive": "接收", "queue": "排队", "route": "指令分流", "intent": "意图判断", "answer": "回答生成", "research": "联网检索", "organize": "内容整理", "format": "模板排版", "presentation": "阅读排版", "send": "回复发送", "queue_wait": "排队等待", "execution": "实际执行", "model": "模型调用", "tools": "工具调用"]
    static let failures = ["queue_timeout": "排队超时", "queue_rejected": "等待队列已满", "connect_timeout": "连接服务超时", "connection_failed": "无法连接服务", "read_timeout": "等待回复数据超时", "model_timeout": "等待模型回复超时", "total_budget": "整次任务时间用完", "stage_timeout": "处理阶段超时", "call_budget": "调用次数用完", "context_budget": "问题或资料过长", "token_budget": "用量预算用完", "output_limit": "输出额度用完，尚未生成正文", "rate_limit": "AI 服务限流或额度不足", "model_not_found": "接口地址或模型不存在", "authentication": "AI 服务鉴权或权限不足", "invalid_response": "返回数据格式无效", "http_error": "服务未接受请求", "tool_timeout": "搜索服务等待超时", "tool_connection": "无法连接搜索服务", "tool_rate_limit": "搜索限流或额度不足", "tool_authentication": "搜索服务鉴权失败", "tool_configuration": "搜索服务配置不完整", "tool_insufficient": "没有足够的可用资料", "cancelled": "任务已取消", "config_changed": "配置已改变", "permission_changed": "使用权限已改变", "send_failed": "回复发送失败"]
    static func route(_ value: String) -> String {
        ["chat": "普通聊天", "knowledge": "知识与分析", "vision": "看图及图片追问", "research": "联网资料整理", "business": "原有业务指令", "clarify": "必要追问", "complex": "复杂任务", "agent": "手动 Agent 模式"][value] ?? "未记录"
    }
    static func state(_ value: String) -> String {
        switch value {
        case "completed": return "已完成"
        case "active", "running": return "处理中"
        case "fallback": return "已给出备用提示"
        case "failed": return "未完成"
        default: return "未记录"
        }
    }
    static func origin(_ value: String) -> String { value == "group" ? "群聊" : value == "private" ? "私聊" : "软件内" }
    static func stage(_ value: String) -> String { stages[value] ?? "其他阶段" }
    static func failure(_ value: String) -> String { failures[value] ?? "任务暂时未完成" }
    static func number(_ value: Object, _ key: String) -> String { value.text(key, "未知") }
    static func seconds(_ value: Object, _ key: String) -> String {
        guard let count = value[key] as? NSNumber, count.doubleValue.isFinite, count.doubleValue >= 0 else { return "未记录" }
        return String(format: "%.2f 秒", count.doubleValue / 1000)
    }
    static func date(_ value: Object) -> String {
        guard let stamp = value["recorded_at"] as? NSNumber, stamp.doubleValue.isFinite, (0...253402300799).contains(stamp.doubleValue) else { return "时间未记录" }
        let formatter = DateFormatter(); formatter.dateFormat = "MM-dd HH:mm:ss"
        return formatter.string(from: Date(timeIntervalSince1970: stamp.doubleValue))
    }
    static func transport(_ value: String) -> String { value == "sse" ? "流式" : value == "json" ? "一次返回" : "返回方式未记录" }
    static func finish(_ value: String) -> String { ["stop": "正常结束", "length": "输出上限", "tool_calls": "转工具调用", "content_filter": "服务商内容过滤"][value] ?? "结束原因未记录" }
    static func validQuery(_ value: String) -> Bool { value.isEmpty || value.range(of: "^[0-9a-f]{4,32}$", options: .regularExpression) != nil }
}
