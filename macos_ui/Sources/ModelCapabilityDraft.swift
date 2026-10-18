import Foundation

struct ModelCapabilityDraft {
    static let fields = ["vision", "tools", "structured_output", "streaming"]
    static let labels = ["vision": "图片输入", "tools": "模型工具调用", "structured_output": "结构化输出", "streaming": "流式响应"]
    var provider = ""
    var model = ""
    var modes = Dictionary(uniqueKeysWithValues: fields.map { ($0, "auto") })
    var states: Object = [:]
    private var configuration: Object = [:]
    var candidates: [String] {
        let names = [configuration.text("model"), configuration.text("intent_model"), configuration.text("review_model"), configuration.text("format_model")]
            + configuration.rows("capability_profiles").filter { $0.text("base_url") == provider }.map { $0.text("model") }
        return Array(Set(names.filter { !$0.isEmpty })).sorted()
    }
    mutating func restore(_ value: Object) {
        let previousProvider = provider, previousModel = model
        configuration = value; provider = value.text("base_url")
        choose(previousProvider == provider && !previousModel.isEmpty ? previousModel : value.text("model"))
        if model == value.text("model") { states = value.object("capabilities") }
    }
    mutating func choose(_ name: String) {
        model = name.trimmingCharacters(in: .whitespacesAndNewlines); states = [:]
        let profile = configuration.rows("capability_profiles").first { $0.text("base_url") == provider && $0.text("model") == model }
        let saved = profile?.object("modes") ?? [:]
        modes = Dictionary(uniqueKeysWithValues: Self.fields.map { ($0, saved.text($0, "auto")) })
    }
    mutating func apply(_ result: Object, expectedProvider: String, expectedModel: String) -> Bool {
        guard provider == expectedProvider, model == expectedModel,
              result.text("base_url") == expectedProvider, result.text("model") == expectedModel else { return false }
        states = result.object("capabilities")
        modes = Dictionary(uniqueKeysWithValues: Self.fields.map { ($0, states.object($0).text("mode", "auto")) })
        return true
    }
}
