import Foundation

@main struct PublicContentChecks {
    static func main() async throws {
        func check(_ condition: @autoclosure () -> Bool, _ label: String) { precondition(condition(), label) }
        check(PublicSources.officialURL("https://www.miyoushe.com/ys/1") != nil, "official link")
        for link in ["http://www.mihoyo.com", "https://mihoyo.com.attacker.test", "https://user:secret@www.mihoyo.com", "https://www.mihoyo.com:8443"] { check(PublicSources.officialURL(link) == nil, "unsafe link rejected") }
        let query = try PublicSources.query("spiral", version: "6.0 / 前期", role: "雷电 将军&x=1")
        let components = URLComponents(string: query)!
        check(components.queryItems!.first { $0.name == "role" }!.value == "雷电 将军&x=1", "filter encoding")
        check(components.queryItems!.first { $0.name == "version" }!.value == "6.0 / 前期", "history encoding")
        do { _ = try PublicSources.query("role", version: "6.0"); preconditionFailure("unsupported filter") } catch {}
        let statistics = try PublicSources.statistics(Data("{\"code\":200,\"result\":[[ {\"name\":\"角色\",\"use_rate_change\":\"3.5\"} ], [ {\"role\":[ {\"name\":\"角色\"} ]} ]]}".utf8))
        check(PublicSources.battleRows(statistics, kind: "ranks").count == 1, "mixed result ranks")
        check(PublicSources.battleRows(statistics, kind: "teams").count == 1, "mixed result teams")
        do { _ = try PublicSources.statistics(Data("{\"code\":500,\"result\":[]}".utf8)); preconditionFailure("failed response") } catch {}
        do { _ = try PublicSources.statistics(Data(repeating: 0, count: 4 * 1024 * 1024 + 1)); preconditionFailure("oversize") } catch {}
        let payload: Object = ["retcode": 0, "data": ["content": ["game": ["biz": "hk4e_cn", "id": "1Z8W5NHUQb"], "posts": [["id": "1", "title": "公告", "type": "POST_TYPE_ANNOUNCE", "link": "https://www.mihoyo.com/news/1"], ["id": "2", "title": "伪造", "type": "POST_TYPE_ANNOUNCE", "link": "https://attacker.test"]]]]]
        let news = try PublicSources.officialNews(payload)
        check(news.posts.count == 1 && news.posts[0].text("title") == "公告", "official news validation")
        let cacheRoot = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: cacheRoot, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: cacheRoot) }
        let cache = PublicDataClient(directory: cacheRoot)
        let absent = await cache.cached(PublicSources.endpoints["role"]!)
        check(absent == nil, "missing cache")
        print("Public content offline checks passed (no network, UI or encryption).")
    }
}
