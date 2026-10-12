using System.Net.Http;
using System.Security.Cryptography;
using System.Text.Json;

namespace GenshinAssistant;

internal sealed record LauncherBanner(string Id, string ImageUrl, string Link, string ImagePath = "");
internal sealed record LauncherPost(string Id, string Category, string Title, string Link, string Date);
internal sealed record LauncherContent(IReadOnlyList<LauncherBanner> Banners, IReadOnlyList<LauncherPost> Posts, DateTimeOffset CheckedAt, bool Cached);

/// <summary>Public launcher content only. It never reads or sends account credentials.</summary>
internal sealed class LauncherNewsClient : IDisposable
{
    internal const string Endpoint = "https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getGameContent?launcher_id=jGHBHlcOq1&game_id=1Z8W5NHUQb&language=zh-cn";
    const int MaxJsonBytes = 2 * 1024 * 1024, MaxImageBytes = 8 * 1024 * 1024;
    readonly string cache;
    readonly HttpClient http;
    readonly SemaphoreSlim imageSlots = new(3, 3);

    internal LauncherNewsClient(string cacheDirectory, HttpMessageHandler? handler = null)
    {
        cache = Path.GetFullPath(cacheDirectory);
        Directory.CreateDirectory(cache);
        http = new HttpClient(handler ?? new SocketsHttpHandler
        {
            AllowAutoRedirect = false, UseCookies = false, ConnectTimeout = TimeSpan.FromSeconds(5)
        }) { Timeout = TimeSpan.FromSeconds(12) };
        http.DefaultRequestHeaders.UserAgent.ParseAdd("GenshinAssistant/1.0");
    }

    internal static bool IsOfficialLink(string value)
    {
        if (!Uri.TryCreate(value, UriKind.Absolute, out var uri) || uri.Scheme != "https" || uri.Port != 443 ||
            uri.UserInfo.Length > 0 || uri.HostNameType != UriHostNameType.Dns || value.Length > 4000) return false;
        return new[] { "mihoyo.com", "miyoushe.com", "hoyoverse.com", "hoyolab.com" }
            .Any(domain => uri.Host.Equals(domain, StringComparison.OrdinalIgnoreCase) || uri.Host.EndsWith("." + domain, StringComparison.OrdinalIgnoreCase));
    }

    internal static bool IsBannerImage(string value)
    {
        if (!Uri.TryCreate(value, UriKind.Absolute, out var uri) || uri.Scheme != "https" || uri.Port != 443 || uri.UserInfo.Length > 0 || value.Length > 2000) return false;
        return uri.Host is "launcher-webstatic.mihoyo.com" or "webstatic.mihoyo.com";
    }

    static string Text(JsonElement node, string name, int limit = 4000) => node.ValueKind == JsonValueKind.Object &&
        node.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String && value.GetString() is string text && text.Length <= limit ? text : "";
    static JsonElement Object(JsonElement node, string name) => node.ValueKind == JsonValueKind.Object && node.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.Object ? value : default;
    static IEnumerable<JsonElement> Array(JsonElement node, string name) => node.ValueKind == JsonValueKind.Object &&
        node.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.Array ? value.EnumerateArray() : Enumerable.Empty<JsonElement>();

    internal static LauncherContent Parse(byte[] raw, DateTimeOffset checkedAt, bool cached = false)
    {
        if (raw.Length > MaxJsonBytes) throw new InvalidDataException("官方动态数据超过大小限制。");
        using var document = JsonDocument.Parse(raw, new JsonDocumentOptions { MaxDepth = 24 });
        var root = document.RootElement;
        if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("retcode", out var code) || !code.TryGetInt32(out int retcode) || retcode != 0)
            throw new InvalidDataException("官方动态服务暂不可用。");
        var content = Object(Object(root, "data"), "content");
        var game = Object(content, "game");
        if (Text(game, "biz") != "hk4e_cn" || Text(game, "id") != "1Z8W5NHUQb") throw new InvalidDataException("未获取到国服原神动态。");
        var banners = Array(content, "banners").Take(16).Select(node =>
        {
            var image = Object(node, "image");
            return new LauncherBanner(Text(node, "id", 80), Text(image, "url", 2000), Text(image, "link"));
        }).Where(row => row.Id.Length > 0 && IsBannerImage(row.ImageUrl) && IsOfficialLink(row.Link))
            .DistinctBy(row => row.ImageUrl).Take(8).ToArray();
        var posts = Array(content, "posts").Take(80).Select(node => new LauncherPost(
            Text(node, "id", 80), Text(node, "type", 40), Text(node, "title", 200), Text(node, "link"), Text(node, "date", 20)))
            .Where(row => row.Id.Length > 0 && row.Title.Length > 0 && IsOfficialLink(row.Link) &&
                row.Category is "POST_TYPE_ACTIVITY" or "POST_TYPE_ANNOUNCE" or "POST_TYPE_INFO")
            .DistinctBy(row => row.Id).Take(60).ToArray();
        if (banners.Length == 0 && posts.Length == 0) throw new InvalidDataException("官方动态暂时为空。");
        return new(banners, posts, checkedAt, cached);
    }

    string ImageFile(string url) => Path.Combine(cache, "banner-" + Convert.ToHexString(SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(url))).ToLowerInvariant() + ".img");
    static bool HasImageHeader(ReadOnlySpan<byte> bytes) => bytes.Length >= 8 &&
        ((bytes[0] == 0xff && bytes[1] == 0xd8 && bytes[2] == 0xff) || bytes[..8].SequenceEqual(new byte[] { 137, 80, 78, 71, 13, 10, 26, 10 }));

    string CachedImage(string url)
    {
        try
        {
            string path = ImageFile(url); var info = new FileInfo(path);
            if (!info.Exists || info.Length < 8 || info.Length > MaxImageBytes) return "";
            using var stream = File.OpenRead(path); Span<byte> signature = stackalloc byte[8];
            return stream.Read(signature) == 8 && HasImageHeader(signature) ? path : "";
        }
        catch (IOException) { return ""; }
        catch (UnauthorizedAccessException) { return ""; }
    }

    internal LauncherContent? Cached()
    {
        try
        {
            string path = Path.Combine(cache, "content.json");
            if (!File.Exists(path) || new FileInfo(path).Length > MaxJsonBytes) return null;
            var content = Parse(File.ReadAllBytes(path), new DateTimeOffset(File.GetLastWriteTimeUtc(path)), true);
            return content with { Banners = content.Banners.Select(row => row with { ImagePath = CachedImage(row.ImageUrl) }).ToArray() };
        }
        catch (Exception ex) when (ex is IOException or InvalidDataException or UnauthorizedAccessException or JsonException or InvalidOperationException) { return null; }
    }

    async Task<byte[]> Get(string url, int limit, CancellationToken token, bool image = false)
    {
        using var response = await http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, token).ConfigureAwait(false);
        response.EnsureSuccessStatusCode();
        if (response.StatusCode != System.Net.HttpStatusCode.OK || response.Headers.Location != null) throw new HttpRequestException("官方服务响应异常。");
        if (response.Content.Headers.ContentLength > limit) throw new InvalidDataException("官方资源超过大小限制。");
        string type = response.Content.Headers.ContentType?.MediaType ?? "";
        if (image && type is not ("image/jpeg" or "image/png" or "application/octet-stream")) throw new InvalidDataException("轮播图片格式不可用。");
        using var stream = await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
        using var result = new MemoryStream(); byte[] buffer = new byte[32768];
        while (true)
        {
            int count = await stream.ReadAsync(buffer, token).ConfigureAwait(false); if (count == 0) break;
            if (result.Length + count > limit) throw new InvalidDataException("官方资源超过大小限制。");
            result.Write(buffer, 0, count);
        }
        byte[] raw = result.ToArray();
        if (image && !HasImageHeader(raw)) throw new InvalidDataException("轮播图片无法读取。");
        return raw;
    }

    static async Task AtomicSave(string path, byte[] raw, CancellationToken token)
    {
        string temporary = path + ".tmp-" + Guid.NewGuid().ToString("N");
        try { await File.WriteAllBytesAsync(temporary, raw, token).ConfigureAwait(false); token.ThrowIfCancellationRequested(); File.Move(temporary, path, true); }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
    }

    async Task<LauncherBanner> FetchImage(LauncherBanner banner, CancellationToken token)
    {
        string cachedImage = CachedImage(banner.ImageUrl);
        if (cachedImage.Length > 0) return banner with { ImagePath = cachedImage };
        await imageSlots.WaitAsync(token).ConfigureAwait(false);
        try
        {
            var raw = await Get(banner.ImageUrl, MaxImageBytes, token, true).ConfigureAwait(false);
            string path = ImageFile(banner.ImageUrl); await AtomicSave(path, raw, token).ConfigureAwait(false);
            return banner with { ImagePath = path };
        }
        catch (Exception ex) when (ex is HttpRequestException or IOException or InvalidDataException or UnauthorizedAccessException or TaskCanceledException) { return banner; }
        finally { imageSlots.Release(); }
    }

    internal async Task<LauncherContent> Refresh(CancellationToken token = default)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token); deadline.CancelAfter(TimeSpan.FromSeconds(25));
        byte[] raw = await Get(Endpoint, MaxJsonBytes, deadline.Token).ConfigureAwait(false);
        var content = Parse(raw, DateTimeOffset.Now);
        await AtomicSave(Path.Combine(cache, "content.json"), raw, deadline.Token).ConfigureAwait(false);
        var images = await Task.WhenAll(content.Banners.Select(row => FetchImage(row, deadline.Token))).ConfigureAwait(false);
        token.ThrowIfCancellationRequested();
        PruneImages();
        return content with { Banners = images };
    }

    void PruneImages()
    {
        try
        {
            foreach (var file in new DirectoryInfo(cache).EnumerateFiles("banner-*.img").Where(file => System.Text.RegularExpressions.Regex.IsMatch(file.Name, "^banner-[0-9a-f]{64}\\.img$"))
                .OrderByDescending(file => file.LastWriteTimeUtc).Skip(32)) file.Delete();
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }
    public void Dispose() { http.Dispose(); }
}
