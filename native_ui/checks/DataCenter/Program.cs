using System.Net;
using System.Text;
using System.Text.Json;

namespace GenshinAssistant;

internal static class Program
{
    const string Fixture = """{"code":200,"version":"测试统计期","last_update":"2026-10-01","result":[{"role":"丝柯克","name":"丝柯克","star":5,"avg_level":"90.1","role_sum":"100","avg_class":0.5,"weapon":[],"artifacts_set":[]}]}""";
    static int checks;
    static void Check(bool okay, string message) { if (!okay) throw new Exception(message); checks++; }
    static JsonElement Json(string text) { using var d = JsonDocument.Parse(text); return d.RootElement.Clone(); }
    static async Task Main(string[] args)
    {
        string root = args.FirstOrDefault(arg => arg.StartsWith("D:", StringComparison.OrdinalIgnoreCase)) ?? @"D:\Apps\GenshinAssistantTests\data-center-checks";
        Directory.CreateDirectory(root);
        var fake = new FakeHandler();
        using var client = new DataCenterClient(Path.Combine(root, Guid.NewGuid().ToString("N")), fake);
        Check(DataCenterClient.Endpoints.Count == 5, "Five public datasets expected");
        var fresh = await client.Refresh(CancellationToken.None);
        Check(fresh.Length == 5 && fresh.All(row => row.Available && !row.Cached), "Parallel refresh did not return all datasets");
        Check(fake.MaximumConcurrent >= 5, "Independent providers were serialized");
        Check(fake.NoCredentials, "Credentials should never be sent to public data providers");
        var fetchedAt = fresh.Single(row => row.Key == "role").FetchedAt;
        fake.Fail = true;
        var stale = await client.Fetch("role", CancellationToken.None);
        Check(stale.Available && stale.Cached && stale.Error.Length > 0, "Failed source should retain its successful cache");
        Check(stale.FetchedAt == fetchedAt, "Cached data was falsely marked as freshly fetched");
        var differentPeriod = await client.Fetch("spiral", CancellationToken.None, "older");
        Check(!differentPeriod.Available, "Latest-period cache leaked into a historical-period request");
        fake.Fail = false; fake.FailRoleOnly = true;
        var partial = await client.Refresh(CancellationToken.None);
        Check(partial.Count(row => row.Cached) == 1 && partial.Count(row => !row.Cached) == 4, "A single-source failure should not suppress the remaining datasets");
        fake.FailRoleOnly = false; fake.Malformed = true;
        Check((await client.Fetch("wish", CancellationToken.None)).Cached, "Invalid JSON should not replace a valid cache");
        fake.Malformed = false; fake.Oversized = true;
        Check((await client.Fetch("wish", CancellationToken.None)).Cached, "Oversized response should not replace a valid cache");
        fake.Oversized = false;
        using (var cancel = new CancellationTokenSource())
        {
            cancel.Cancel(); bool cancelled = false;
            try { await client.Fetch("role", cancel.Token); } catch (OperationCanceledException) { cancelled = true; }
            Check(cancelled, "Cancellation should stop work rather than returning a cache as success");
        }
        Check(DataCenterClient.Query("spiral", "v 7&x=1", "A&B").Contains("role=A%26B") && DataCenterClient.Query("spiral", "v 7&x=1").Contains("version=v%207%26x%3D1"), "Query parameters must be escaped");
        bool unknown = false; try { DataCenterClient.Query("unknown"); } catch (ArgumentException) { unknown = true; }
        Check(unknown, "Unknown provider accepted");
        foreach (string raw in new[] { "{}", "{\"code\":500,\"result\":[]}", "{\"code\":200,\"result\":{}}", "[]" })
        {
            bool rejected = false; try { DataCenterClient.Parse(Encoding.UTF8.GetBytes(raw)); } catch (InvalidDataException) { rejected = true; }
            Check(rejected, "Malformed provider payload accepted");
        }
        var numeric = Json("{\"rate\":\"88.6%\",\"integer\":\"8475\",\"missing\":null}");
        Check(DcJson.Number(numeric, "rate") == 88.6 && DcJson.Number(numeric, "integer") == 8475 && DcJson.Number(numeric, "missing") == null, "Mixed numeric fields were not normalized");
        Check(DcJson.Format(null) == "—", "Missing metrics must not appear as zero");
        var banner = Json("{\"time\":\"2026/10/13 - 2026/11/03\"}");
        Check(DcJson.BannerState(banner, new DateTime(2026, 10, 11)).StartsWith("即将开始"), "Future banner marked active");
        Check(DcJson.BannerState(banner, new DateTime(2026, 10, 13)).StartsWith("进行中"), "Starting banner marked expired");
        Check(DcJson.BannerState(banner, new DateTime(2026, 11, 4)) == "已结束", "Expired banner marked active");
        Check(DcJson.BannerState(Json("{}"), DateTime.Today) == "时间待确认", "Missing dates fabricated");
        Check(DataCenterClient.IsImageUrl("https://inews.gtimg.com/image/0") && !DataCenterClient.IsImageUrl("https://inews.gtimg.com.evil.test/image") && !DataCenterClient.IsImageUrl("https://user:password@inews.gtimg.com/image") && !DataCenterClient.IsImageUrl("http://inews.gtimg.com/image"), "Image host restrictions failed");
        var hostile = Json("{\"code\":200,\"result\":[{\"role\":\"<script>alert(1)</script>\",\"weapon\":[],\"artifacts_set\":[]}]}" );
        string html = DataCenterReport.Build(new Dictionary<string, DataCenterDataset> { ["role"] = new("role", hostile, fetchedAt, true) });
        Check(html.Contains("&lt;script&gt;") && !html.Contains("<script>"), "Report did not escape provider text");
        Check(html.Contains("缓存") && html.Contains("未获取到该栏目"), "Report should identify cached/missing data");
        var battle = Json("{\"result\":[[\"malformed\"],[{\"rank_name\":\"S+\",\"list\":[]}],[{\"use_rate_change\":2}],[{\"role\":[{}]}]],\"has_list\":[]}");
        Check(DcJson.BattleRows(battle, "tiers").Length == 1 && DcJson.BattleRows(battle, "teams").Length == 1 && DcJson.BattleRows(battle, "ranks").Length == 1, "Battle groups were incorrectly classified");
        Check(client.CachedImage("https://evil.test/image") == "", "Untrusted cached image accepted");
        if (args.Contains("--live"))
        {
            using var live = new DataCenterClient(root);
            var datasets = await live.Refresh(CancellationToken.None);
            Check(datasets.All(row => row.Available && !row.Cached), "Live public provider failed: " + string.Join(",", datasets.Where(row => !row.Available || row.Cached).Select(row => row.Key)));
            Check(DcJson.Array(datasets.Single(row => row.Key == "role").Payload, "result").Length > 50, "Live role data empty");
            Check(DcJson.BattleRows(datasets.Single(row => row.Key == "spiral").Payload, "teams").Length > 0, "Live spiral teams empty");
            Check(DcJson.Array(datasets.Single(row => row.Key == "wish").Payload, "weapon").Length > 0, "Live weapon banner history empty");
            var selected = datasets.Single(row => row.Key == "spiral").Payload;
            string history = DcJson.Text(DcJson.Array(selected, "history_list").Skip(1).First(), "value");
            string role = DcJson.Text(DcJson.Array(selected, "select_list").Skip(1).First(), "value");
            Check((await live.Fetch("spiral", CancellationToken.None, history)).Available, "Historical-period endpoint failed");
            Check((await live.Fetch("spiral", CancellationToken.None, "", role)).Available, "Team-filter endpoint failed");
            var urls = DcJson.Array(datasets.Single(row => row.Key == "role").Payload, "result").Take(12).Select(row => DcJson.Text(row, "avatar"))
                .Concat(DcJson.Array(datasets.Single(row => row.Key == "wish").Payload, "result").Take(4).Select(row => DcJson.Text(row, "avatar")));
            var images = await Task.WhenAll(urls.Select(url => live.Image(url, CancellationToken.None)));
            Check(images.Count(path => path.Length > 0) >= 12, "Live image cache unavailable");
            await File.WriteAllTextAsync(Path.Combine(root, "live-report.html"), DataCenterReport.Build(datasets.ToDictionary(row => row.Key)));
            Console.WriteLine(JsonSerializer.Serialize(datasets.Select(row => new { row.Key, role_count = DcJson.Array(row.Payload, "result").Length, version = DcJson.Text(row.Payload, "version") })));
        }
        Console.WriteLine($"Passed {checks} data center checks");
    }
    sealed class FakeHandler : HttpMessageHandler
    {
        int active;
        internal int MaximumConcurrent;
        internal bool Fail, FailRoleOnly, Malformed, Oversized, NoCredentials = true;
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            int current = Interlocked.Increment(ref active); MaximumConcurrent = Math.Max(MaximumConcurrent, current);
            NoCredentials &= request.Headers.Authorization == null && !request.Headers.Contains("Cookie");
            try
            {
                await Task.Delay(25, token);
                if (Fail || FailRoleOnly && request.RequestUri!.AbsolutePath.Contains("getRoleAvg")) return new(HttpStatusCode.TooManyRequests);
                var response = new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(Malformed ? "not json" : Fixture, Encoding.UTF8, "application/json") };
                if (Oversized) response.Content.Headers.ContentLength = 10 * 1024 * 1024;
                return response;
            }
            finally { Interlocked.Decrement(ref active); }
        }
    }
}
