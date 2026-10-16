import Foundation

@main struct CapabilityDraftChecks {
    static func main() {
        var draft = ModelCapabilityDraft()
        let first: Object = ["base_url": "https://one.example/v1", "model": "text-model", "intent_model": "intent-model", "capability_profiles": [["base_url": "https://one.example/v1", "model": "text-model", "modes": ["vision": "disabled"]], ["base_url": "https://one.example/v1", "model": "image-model", "modes": ["vision": "enabled", "streaming": "disabled"]], ["base_url": "https://other.example/v1", "model": "foreign-model", "modes": ["vision": "enabled"]]]]
        draft.restore(first)
        precondition(draft.modes["vision"] == "disabled")
        precondition(!draft.candidates.contains("foreign-model"), "different provider candidates must stay isolated")
        draft.choose("image-model ")
        precondition(draft.model == "image-model" && draft.modes["vision"] == "enabled" && draft.modes["streaming"] == "disabled")
        let pendingProvider = draft.provider, pendingModel = draft.model
        draft.choose("model-with-vision-in-name")
        precondition(draft.modes.values.allSatisfy { $0 == "auto" } && draft.states.isEmpty, "unknown model must not inherit flags or infer from its name")
        let stale: Object = ["base_url": pendingProvider, "model": pendingModel, "capabilities": ["vision": ["mode": "enabled", "state": "supported"]]]
        precondition(!draft.apply(stale, expectedProvider: pendingProvider, expectedModel: pendingModel), "late model response rejected")
        draft.restore(["base_url": "https://two.example/v1", "model": "image-model", "capability_profiles": []])
        precondition(draft.modes["vision"] == "auto", "same model name on another provider must not share flags")
        precondition(!draft.apply(stale, expectedProvider: pendingProvider, expectedModel: pendingModel), "late provider response rejected")
        let current: Object = ["base_url": draft.provider, "model": draft.model, "capabilities": ["vision": ["mode": "disabled", "state": "unsupported", "description": "不支持图片输入（手动配置）"]]]
        let applied = draft.apply(current, expectedProvider: draft.provider, expectedModel: draft.model)
        precondition(applied && draft.modes["vision"] == "disabled")
        precondition(AIRecordPresentation.route("research") == "联网资料整理" && AIRecordPresentation.route("future") == "未记录")
        print("Capability UI state checks passed (no UI, HTTP or encryption).")
    }
}
