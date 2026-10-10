import Foundation
import CryptoKit
import Darwin

// Local file protection only. Never access the login Keychain or show prompts.
let prefix = Data("GAMAC2\0".utf8)
func storageError() -> NSError { NSError(domain: "LocalCredentialStore", code: Int(errno)) }
func key(create: Bool) throws -> SymmetricKey {
    let defaultDirectory = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/GenshinAssistant/数据")
    let dataDirectory = ProcessInfo.processInfo.environment["GENSHIN_DATA_DIR"].map { URL(fileURLWithPath: $0) } ?? defaultDirectory
    let directory = dataDirectory.appendingPathComponent(".authorization", isDirectory: true)
    let path = directory.appendingPathComponent("key-v2").path
    if create { try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700]) }
    var info = stat()
    guard lstat(directory.path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR,
          info.st_uid == geteuid(), chmod(directory.path, 0o700) == 0 else { throw storageError() }
    func readKey() throws -> SymmetricKey {
        let descriptor = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
        guard descriptor >= 0 else { throw storageError() }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        var attributes = stat()
        guard fstat(descriptor, &attributes) == 0, attributes.st_mode & S_IFMT == S_IFREG,
              attributes.st_uid == geteuid(), attributes.st_mode & 0o077 == 0,
              attributes.st_size == 32 else { throw storageError() }
        let data = try handle.readToEnd() ?? Data()
        guard data.count == 32 else { throw storageError() }
        return SymmetricKey(data: data)
    }
    var existing = stat()
    if lstat(path, &existing) == 0 { return try readKey() }
    guard errno == ENOENT, create else { throw storageError() }
    let fresh = SymmetricKey(size: .bits256)
    let bytes = fresh.withUnsafeBytes { Data($0) }
    var template = Array(directory.appendingPathComponent("key-XXXXXX").path.utf8CString)
    let descriptor = mkstemp(&template)
    guard descriptor >= 0 else { throw storageError() }
    let temporary = String(cString: template)
    defer { unlink(temporary) }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
    guard fchmod(descriptor, 0o600) == 0 else { throw storageError() }
    try handle.write(contentsOf: bytes)
    guard fsync(descriptor) == 0 else { throw storageError() }
    // Publish the complete key atomically without replacing another process's key.
    if link(temporary, path) != 0, errno != EEXIST { throw storageError() }
    return try readKey()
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
    FileHandle.standardError.write(Data("本机授权文件无法读取或保存；旧版授权请重新登录或配置。\n".utf8))
    exit(1)
}
