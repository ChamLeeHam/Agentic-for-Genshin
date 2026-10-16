import Foundation

// A later operation runs only after the previous operation has succeeded.
// Failed writes and failed tests are never automatically replayed.
@MainActor func executeDesktopActions(
    _ operations: [(String, Object)],
    call: (String, Object) async throws -> Any,
    didComplete: (String, Any) -> Void
) async throws -> Any {
    var last: Any = [:]
    for (method, parameters) in operations {
        last = try await call(method, parameters)
        didComplete(method, last)
    }
    return last
}
