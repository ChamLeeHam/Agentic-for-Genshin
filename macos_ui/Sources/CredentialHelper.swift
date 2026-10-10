import Foundation
import Security
import CryptoKit

// The AES key never leaves this process or the user's login Keychain.
let service = "com.genshin-assistant.local-encryption"
let account = "authorization-v1"
let prefix = Data("GAMAC1\0".utf8)
func key(create: Bool) throws -> SymmetricKey {
    let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: service, kSecAttrAccount as String: account]
    var item: CFTypeRef?
    let status = SecItemCopyMatching((query.merging([kSecReturnData as String: true,
        kSecMatchLimit as String: kSecMatchLimitOne]) { _, new in new }) as CFDictionary, &item)
    if status == errSecSuccess, let data = item as? Data, data.count == 32 { return SymmetricKey(data: data) }
    guard status == errSecItemNotFound, create else { throw NSError(domain: "Keychain", code: Int(status)) }
    var bytes = [UInt8](repeating: 0, count: 32)
    guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else { throw NSError(domain: "Random", code: 1) }
    let data = Data(bytes)
    let add = SecItemAdd(query.merging([kSecValueData as String: data,
        kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly]) { _, new in new } as CFDictionary, nil)
    if add == errSecDuplicateItem { return try key(create: false) }
    guard add == errSecSuccess else { throw NSError(domain: "Keychain", code: Int(add)) }
    return SymmetricKey(data: data)
}
do {
    let decrypt = CommandLine.arguments.dropFirst().first == "decrypt"
    guard CommandLine.arguments.count == 2, ["encrypt", "decrypt"].contains(CommandLine.arguments[1]) else { exit(2) }
    let input = FileHandle.standardInput.readDataToEndOfFile()
    let output: Data
    if decrypt {
        guard input.starts(with: prefix) else { throw NSError(domain: "Format", code: 1) }
        output = try AES.GCM.open(AES.GCM.SealedBox(combined: input.dropFirst(prefix.count)), using: key(create: false), authenticating: prefix)
    } else {
        output = prefix + (try AES.GCM.seal(input, using: key(create: true), authenticating: prefix).combined!)
    }
    FileHandle.standardOutput.write(output)
} catch {
    FileHandle.standardError.write(Data("macOS 钥匙串加密或解密失败，请确认登录钥匙串已解锁。\n".utf8))
    exit(1)
}
