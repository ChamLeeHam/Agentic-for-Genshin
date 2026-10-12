import Foundation
import SwiftUI
import CryptoKit

struct PublicDataset {
    let payload: Object
    let fetchedAt: Date
    let cached: Bool
    var error = ""
}
struct OfficialNews {
    var banners: [Object] = []
    var posts: [Object] = []
}
enum PublicSources {
    static let endpoints = [
        "role": "https://api.lelaer.com/ys/getRoleAvg.php?star=all&lang=zh-Hans",
        "spiral": "https://api.yshelper.com/ys/getAbyssRank.php?star=all&role=all&lang=zh-Hans",
        "stygian": "https://api.lelaer.com/ys/getAbyssRank2.php?star=all&role=all&lang=zh-Hans",
        "wish": "https://api.yshelper.com/ys/getWishHistory.php?lang=zh-Hans",
        "rerun": "https://api.yshelper.com/ys/getRerunList.php?star=5&role=all&lang=zh-Hans"]
    static let news = "https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getGameContent?launcher_id=jGHBHlcOq1&game_id=1Z8W5NHUQb&language=zh-cn"
    static func officialURL(_ text: String) -> URL? {
        guard let url = URL(string: text), url.scheme == "https", (url.port ?? 443) == 443,
              url.user == nil, url.password == nil, text.count <= 2000, let host = url.host?.lowercased(),
              ["mihoyo.com", "miyoushe.com", "hoyoverse.com", "hoyolab.com"].contains(where: { host == $0 || host.hasSuffix("." + $0) }) else { return nil }
        return url
    }
    static func query(_ key: String, version: String = "", role: String = "all") throws -> String {
        guard var text = endpoints[key], version.count <= 40, role.count <= 120,
              (["spiral", "stygian"].contains(key) || (version.isEmpty && role == "all")) else { throw LocalError(message: "统计筛选无效。") }
        var components = URLComponents(string: text)!
        var items = components.queryItems ?? []
        if let index = items.firstIndex(where: { $0.name == "role" }) { items[index].value = role }
        if !version.isEmpty { items.append(URLQueryItem(name: "version", value: version)) }
        components.queryItems = items; text = components.url!.absoluteString
        return text
    }
    static func statistics(_ bytes: Data) throws -> Object {
        guard bytes.count <= 4 * 1024 * 1024, let value = try JSONSerialization.jsonObject(with: bytes) as? Object,
              value.text("code") == "200", value["result"] is [Any] else { throw LocalError(message: "统计数据格式无效。") }
        return value
    }
    static func officialNews(_ value: Object) throws -> OfficialNews {
        let content = value.object("data").object("content"), game = content.object("game")
        guard value.text("retcode") == "0", game.text("biz") == "hk4e_cn", game.text("id") == "1Z8W5NHUQb" else { throw LocalError(message: "官方动态数据无效。") }
        var seen = Set<String>()
        let banners = content.rows("banners").prefix(16).filter { row in
            let image = row.object("image"), text = image.text("url")
            guard let url = officialURL(text), ["launcher-webstatic.mihoyo.com", "webstatic.mihoyo.com"].contains(url.host ?? ""), officialURL(image.text("link")) != nil, !row.text("id").isEmpty else { return false }
            return seen.insert(text).inserted
        }
        seen = []
        let posts = content.rows("posts").prefix(80).filter { row in
            officialURL(row.text("link")) != nil && !row.text("title").isEmpty && row.text("title").count <= 200 &&
            ["POST_TYPE_ACTIVITY", "POST_TYPE_ANNOUNCE", "POST_TYPE_INFO"].contains(row.text("type")) && !row.text("id").isEmpty && seen.insert(row.text("id")).inserted
        }
        guard !banners.isEmpty || !posts.isEmpty else { throw LocalError(message: "官方动态暂时为空。") }
        return OfficialNews(banners: Array(banners.prefix(8)), posts: Array(posts.prefix(60)))
    }
    static func battleRows(_ payload: Object, kind: String) -> [Object] {
        for group in payload["result"] as? [Any] ?? [] {
            guard let rows = group as? [Object], let first = rows.first else { continue }
            if kind == "tiers" && !first.text("rank_name").isEmpty { return rows }
            if kind == "ranks" && first["use_rate_change"] != nil { return rows }
            if kind == "teams" && !first.rows("role").isEmpty { return rows }
        }
        return kind == "ranks" ? payload.rows("has_list") : []
    }
}
private final class NoPublicRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
}
actor PublicDataClient {
    private let directory: URL
    private let session: URLSession
    init(directory: URL) {
        self.directory = directory
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil; config.httpShouldSetCookies = false; config.urlCredentialStorage = nil
        config.timeoutIntervalForRequest = 15; config.timeoutIntervalForResource = 15
        config.urlCache = nil
        session = URLSession(configuration: config, delegate: NoPublicRedirects(), delegateQueue: nil)
    }
    private func file(_ url: String) -> URL {
        let hash = SHA256.hash(data: Data(url.utf8)).map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent("public-\(hash).json")
    }
    func cached(_ url: String) -> PublicDataset? {
        let path = file(url)
        guard let size = try? path.resourceValues(forKeys: [.fileSizeKey]).fileSize, size <= 4 * 1024 * 1024 + 2048,
              let data = try? Data(contentsOf: path), let value = try? JSONSerialization.jsonObject(with: data) as? Object,
              let timestamp = value["fetched_at"] as? Double, !value.object("payload").isEmpty else { return nil }
        return PublicDataset(payload: value.object("payload"), fetchedAt: Date(timeIntervalSince1970: timestamp), cached: true)
    }
    func bannerImage(_ text: String) async -> String {
        guard let url = PublicSources.officialURL(text), ["launcher-webstatic.mihoyo.com", "webstatic.mihoyo.com"].contains(url.host ?? "") else { return "" }
        let destination = file(text).deletingPathExtension().appendingPathExtension("img")
        if let size = try? destination.resourceValues(forKeys: [.fileSizeKey]).fileSize, size > 8, size <= 8 * 1024 * 1024 { return destination.path }
        do {
            let (stream, response) = try await session.bytes(from: url)
            guard (response as? HTTPURLResponse)?.statusCode == 200, response.expectedContentLength <= 8 * 1024 * 1024 else { return "" }
            var data = Data()
            for try await byte in stream { if data.count >= 8 * 1024 * 1024 { return "" }; data.append(byte) }
            guard data.starts(with: [0x89, 0x50, 0x4e, 0x47]) || data.starts(with: [0xff, 0xd8, 0xff]) else { return "" }
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            try data.write(to: destination, options: .atomic)
            return destination.path
        } catch { return "" }
    }
    func fetch(_ url: String, news: Bool = false) async -> PublicDataset {
        do {
            var request = URLRequest(url: URL(string: url)!)
            request.setValue("GenshinAssistant/1.0", forHTTPHeaderField: "User-Agent")
            let (stream, response) = try await session.bytes(for: request)
            let maximum = news ? 2 * 1024 * 1024 : 4 * 1024 * 1024
            guard let http = response as? HTTPURLResponse, http.statusCode == 200, response.expectedContentLength <= maximum else { throw LocalError(message: "公开接口暂不可用。") }
            var bytes = Data(); let start = Date()
            for try await byte in stream {
                if bytes.count >= maximum || (bytes.count % 16384 == 0 && Date().timeIntervalSince(start) > 15) { throw LocalError(message: "公开接口响应超过限制。") }
                bytes.append(byte)
            }
            let payload: Object
            if news {
                guard let value = try JSONSerialization.jsonObject(with: bytes) as? Object else { throw LocalError(message: "官方动态格式无效。") }
                _ = try PublicSources.officialNews(value); payload = value
            } else { payload = try PublicSources.statistics(bytes) }
            let date = Date()
            try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            if let cache = try? JSONSerialization.data(withJSONObject: ["payload": payload, "fetched_at": date.timeIntervalSince1970]) { try? cache.write(to: file(url), options: .atomic) }
            // Bound history-period caches as filters change over time.
            let files = (try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
            let caches = files.filter { $0.lastPathComponent.hasPrefix("public-") }.sorted { ((try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast) > ((try? $1.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast) }
            for old in caches.dropFirst(160) { try? FileManager.default.removeItem(at: old) }
            return PublicDataset(payload: payload, fetchedAt: date, cached: false)
        } catch {
            var previous = cached(url) ?? PublicDataset(payload: [:], fetchedAt: .distantPast, cached: true)
            previous.error = "服务暂不可用，保留已有缓存。"; return previous
        }
    }
}
@MainActor final class PublicContentModel: ObservableObject {
    @Published var datasets: [String: PublicDataset] = [:]
    @Published var filteredDatasets: [String: PublicDataset] = [:]
    @Published var filteredQueries: [String: String] = [:]
    @Published var news = OfficialNews()
    @Published var newsStatus = ""
    @Published var refreshing = false
    @Published var newsRefreshing = false
    private let client: PublicDataClient
    init(directory: URL) { client = PublicDataClient(directory: directory.appendingPathComponent("公开内容")) }
    func bannerImage(_ url: String) async -> String { await client.bannerImage(url) }
    func refresh() async {
        guard !refreshing else { return }; refreshing = true; defer { refreshing = false }
        for (key, url) in PublicSources.endpoints { if datasets[key] == nil { datasets[key] = await client.cached(url) } }
        await withTaskGroup(of: (String, PublicDataset).self) { group in
            for (key, url) in PublicSources.endpoints { group.addTask { (key, await self.client.fetch(url)) } }
            for await (key, data) in group { datasets[key] = data }
        }
    }
    func filter(_ key: String, version: String, role: String) async {
        guard !refreshing, let url = try? PublicSources.query(key, version: version, role: role) else { return }
        refreshing = true; defer { refreshing = false }
        filteredQueries[key] = url
        if let previous = await client.cached(url) { filteredDatasets[key] = previous }
        else { filteredDatasets.removeValue(forKey: key) }
        filteredDatasets[key] = await client.fetch(url)
    }
    func refreshNews(force: Bool = false) async {
        guard !newsRefreshing else { return }; newsRefreshing = true; defer { newsRefreshing = false }
        if let cache = await client.cached(PublicSources.news), let value = try? PublicSources.officialNews(cache.payload) {
            news = value; newsStatus = "缓存 · \(cache.fetchedAt.formatted(date: .abbreviated, time: .shortened))"
            if !force && Date().timeIntervalSince(cache.fetchedAt) < 600 { return }
        }
        let data = await client.fetch(PublicSources.news, news: true)
        if let value = try? PublicSources.officialNews(data.payload) { news = value }
        newsStatus = data.error.isEmpty ? "更新于 \(data.fetchedAt.formatted(date: .abbreviated, time: .shortened))" : data.error
    }
}
