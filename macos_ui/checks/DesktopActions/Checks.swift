import Foundation

@main struct DesktopActionChecks {
    @MainActor static func main() async throws {
        let plan: [(String, Object)] = [("ai_configure", ["remember": false]), ("ai_test", [:])]
        var calls: [String] = [], saved = false
        let reply = try await executeDesktopActions(plan, call: { method, _ in
            if method == "ai_test" { precondition(saved, "configuration callback must complete before connection test") }
            calls.append(method); return ["result": method]
        }, didComplete: { method, _ in if method == "ai_configure" { saved = true } }) as? Object ?? [:]
        precondition(calls == ["ai_configure", "ai_test"] && reply.text("result") == "ai_test")
        calls = []; saved = false
        do {
            _ = try await executeDesktopActions(plan, call: { method, _ in calls.append(method); throw LocalError(message: "save failed") }, didComplete: { _, _ in saved = true })
            preconditionFailure("failed configuration must stop the chain")
        } catch {}
        precondition(calls == ["ai_configure"] && !saved, "must not test or retry after failed save")
        calls = []; saved = false
        do {
            _ = try await executeDesktopActions(plan, call: { method, _ in
                calls.append(method)
                if method == "ai_test" { throw LocalError(message: "connection failed") }
                return [:] as Object
            }, didComplete: { method, _ in if method == "ai_configure" { saved = true } })
            preconditionFailure("connection failure must surface")
        } catch {}
        precondition(saved && calls == ["ai_configure", "ai_test"], "saved state preserved; no retry of failed test")
        print("Desktop action sequence checks passed (mock calls; no UI, network or encryption).")
    }
}
