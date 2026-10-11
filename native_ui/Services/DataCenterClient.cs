using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace GenshinAssistant;

/// <summary>Public player statistics only; independent of login credentials and the backend RPC queue.</summary>
internal sealed class DataCenterClient : IDisposable
{
    internal static readonly IReadOnlyDictionary<string, string> Endpoints = new Dictionary<string, string>
    {
        ["role"] = "https://api.lelaer.com/ys/getRoleAvg.php?star=all&lang=zh-Hans",
        ["spiral"] = "https://api.yshelper.com/ys/getAbyssRank.php?star=all&role=all&lang=zh-Hans",
        ["stygian"] = "https://api.lelaer.com/ys/getAbyssRank2.php?star=all&role=all&lang=zh-Hans",
        ["wish"] = "https://api.yshelper.com/ys/getWishHistory.php?lang=zh-Hans",
        ["rerun"] = "https://api.yshelper.com/ys/getRerunList.php?star=5&role=all&lang=zh-Hans"
    };
    internal const string TimelineUrl = "https://paimon.moe/timeline";
    const int MaxJsonBytes = 4 * 1024 * 1024, MaxImageBytes = 6 * 1024 * 1024;
    readonly string cache;
    readonly HttpClient http;
    readonly SemaphoreSlim imageSlots = new(3, 3);

    internal DataCenterClient(string directory, HttpMessageHandler? handler = null)
    {
        cache = Path.GetFullPath(directory); Directory.CreateDirectory(cache);
        http = new HttpClient(handler ?? new SocketsHttpHandler
        {
            UseCookies = false, AllowAutoRedirect = false, ConnectTimeout = TimeSpan.FromSeconds(5),
            AutomaticDecompression = DecompressionMethods.All
        }) { Timeout = TimeSpan.FromSeconds(15) };
        http.DefaultRequestHeaders.UserAgent.ParseAdd("GenshinAssistant/1.0");
    }

    internal static string Query(string key, string version = "", string role = "all")
    {
        if (!Endpoints.TryGetValue(key, out var url)) throw new ArgumentException("未知统计栏目。");
        if (version.Length > 40 || role.Length > 120) throw new ArgumentException("筛选值过长。");
        if (key is not ("spiral" or "stygian") && (version.Length > 0 || role != "all")) throw new ArgumentException("此栏目不支持期数筛选。");
        if (role.Length > 0 && role != "all") url = url.Replace("role=all", "role=" + Uri.EscapeDataString(role), StringComparison.Ordinal);
        return version.Length == 0 ? url : url + "&version=" + Uri.EscapeDataString(version);
    }
    string CachePath(string url) => Path.Combine(cache, "stats-" + Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(url))) + ".json");

    internal static JsonElement Parse(byte[] bytes)
    {
        if (bytes.Length > MaxJsonBytes) throw new InvalidDataException("统计数据过大。");
        using var document = JsonDocument.Parse(bytes, new JsonDocumentOptions { MaxDepth = 32 });
        var root = document.RootElement;
        if (DcJson.Number(root, "code") != 200 || !root.TryGetProperty("result", out var rows) || rows.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("统计服务未返回有效数据。");
        return root.Clone();
    }

    internal DataCenterDataset Cached(string key, string version = "", string role = "all")
    {
        try
        {
            var path = CachePath(Query(key, version, role));
            if (!File.Exists(path) || new FileInfo(path).Length > MaxJsonBytes + 2048) return new(key, default, default, true);
            using var document = JsonDocument.Parse(File.ReadAllBytes(path));
            var root = document.RootElement;
            var payload = Parse(Encoding.UTF8.GetBytes(root.GetProperty("payload").GetRawText()));
            return new(key, payload, root.GetProperty("fetched_at").GetDateTimeOffset(), true);
        }
        catch (Exception ex) when (ex is IOException or InvalidDataException or UnauthorizedAccessException or JsonException or InvalidOperationException or KeyNotFoundException or FormatException)
        { return new(key, default, default, true); }
    }

    internal async Task<DataCenterDataset[]> Refresh(CancellationToken token) =>
        await Task.WhenAll(Endpoints.Keys.Select(key => Fetch(key, token))).ConfigureAwait(false);

    internal async Task<DataCenterDataset> Fetch(string key, CancellationToken token, string version = "", string role = "all")
    {
        string url = Query(key, version, role);
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token); deadline.CancelAfter(TimeSpan.FromSeconds(15));
        try
        {
            using var response = await http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, deadline.Token).ConfigureAwait(false);
            response.EnsureSuccessStatusCode();
            var bytes = await ReadBounded(response.Content, MaxJsonBytes, deadline.Token).ConfigureAwait(false);
            var payload = Parse(bytes); var fetched = DateTimeOffset.UtcNow;
            try
            {
                var path = CachePath(url); var temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    await File.WriteAllBytesAsync(temp, JsonSerializer.SerializeToUtf8Bytes(new { fetched_at = fetched, payload }), token).ConfigureAwait(false);
                    File.Move(temp, path, true);
                }
                finally { if (File.Exists(temp)) File.Delete(temp); }
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { /* Fresh data remains usable without disk caching. */ }
            return new(key, payload, fetched, false);
        }
        catch (Exception ex) when (ex is HttpRequestException or IOException or InvalidDataException or JsonException or OperationCanceledException)
        {
            token.ThrowIfCancellationRequested();
            var previous = Cached(key, version, role);
            return previous with { Error = ex is OperationCanceledException ? "服务响应超时" : "服务暂不可用" };
        }
    }

    static async Task<byte[]> ReadBounded(HttpContent content, int maximum, CancellationToken token)
    {
        if (content.Headers.ContentLength > maximum) throw new InvalidDataException("响应超过大小限制。");
        await using var stream = await content.ReadAsStreamAsync(token).ConfigureAwait(false);
        using var buffer = new MemoryStream(); var chunk = new byte[16384];
        int count;
        while ((count = await stream.ReadAsync(chunk, token).ConfigureAwait(false)) > 0)
        {
            if (buffer.Length + count > maximum) throw new InvalidDataException("响应超过大小限制。");
            buffer.Write(chunk, 0, count);
        }
        return buffer.ToArray();
    }

    internal static bool IsImageUrl(string value) => Uri.TryCreate(value, UriKind.Absolute, out var uri) && uri.Scheme == "https" &&
        uri.Port == 443 && uri.UserInfo.Length == 0 && value.Length < 2000 && uri.Host is
        "inews.gtimg.com" or "shp.qpic.cn" or "patchwiki.biligame.com" or "upload-bbs.mihoyo.com" or "upload-bbs.miyoushe.com" or "webstatic.mihoyo.com";

    internal async Task<string> Image(string url, CancellationToken token)
    {
        if (!IsImageUrl(url)) return "";
        string path = Path.Combine(cache, "image-" + Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(url))) + ".img");
        try
        {
            if (File.Exists(path) && new FileInfo(path).Length is > 8 and <= MaxImageBytes) return path;
            await imageSlots.WaitAsync(token).ConfigureAwait(false);
            try
            {
                if (File.Exists(path)) return path;
                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token); deadline.CancelAfter(TimeSpan.FromSeconds(12));
                using var response = await http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, deadline.Token).ConfigureAwait(false);
                response.EnsureSuccessStatusCode();
                var bytes = await ReadBounded(response.Content, MaxImageBytes, deadline.Token).ConfigureAwait(false);
                if (bytes.Length < 8 || !(bytes[0] == 0x89 && bytes[1] == 0x50 || bytes[0] == 0xff && bytes[1] == 0xd8 || Encoding.ASCII.GetString(bytes, 0, 4) == "RIFF")) return "";
                var temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try { await File.WriteAllBytesAsync(temp, bytes, token).ConfigureAwait(false); File.Move(temp, path, true); }
                finally { if (File.Exists(temp)) File.Delete(temp); }
                return path;
            }
            finally { imageSlots.Release(); }
        }
        catch (Exception ex) when (ex is HttpRequestException or IOException or InvalidDataException or UnauthorizedAccessException or OperationCanceledException) { return ""; }
    }

    internal string CachedImage(string url)
    {
        if (!IsImageUrl(url)) return "";
        string path = Path.Combine(cache, "image-" + Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(url))) + ".img");
        try { return File.Exists(path) && new FileInfo(path).Length is > 8 and <= MaxImageBytes ? path : ""; }
        catch (IOException) { return ""; } catch (UnauthorizedAccessException) { return ""; }
    }

    internal void Prune()
    {
        foreach (var pattern in new[] { "image-*.img", "stats-*.json" })
            foreach (var file in new DirectoryInfo(cache).EnumerateFiles(pattern).OrderByDescending(file => file.LastWriteTimeUtc).Skip(160))
                try { file.Delete(); } catch (IOException) { } catch (UnauthorizedAccessException) { }
    }
    public void Dispose() => http.Dispose();
}
