using System.Net;
using System.Text;
using System.Text.Json;
using GenshinAssistant;

string root = args.Length > 0 ? Path.GetFullPath(args[0]) : Path.Combine(Path.GetTempPath(), "genshin-news-" + Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(root);
const string imageUrl = "https://launcher-webstatic.mihoyo.com/launcher-public/news-test.png";
const string link = "https://www.miyoushe.com/ys/article/123";
var fixture = new { retcode = 0, data = new { content = new { game = new { id = "1Z8W5NHUQb", biz = "hk4e_cn" },
    banners = new[] { new { id = "banner1", image = new { url = imageUrl, link } } },
    posts = new[] { new { id = "post1", type = "POST_TYPE_ACTIVITY", title = "官方活动", link, date = "10/11" },
        new { id = "post2", type = "POST_TYPE_ANNOUNCE", title = "官方公告", link, date = "10/10" },
        new { id = "post3", type = "POST_TYPE_INFO", title = "官方资讯", link, date = "10/09" } } } } };
byte[] json = JsonSerializer.SerializeToUtf8Bytes(fixture);
byte[] image = Convert.FromBase64String("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jBz8AAAAASUVORK5CYII=");
int checks = 0;
void Check(bool value, string message) { if (!value) throw new Exception(message); checks++; }
void Reject(Action action, string message) { try { action(); } catch (Exception ex) when (ex is InvalidDataException or JsonException or InvalidOperationException) { checks++; return; } throw new Exception(message); }
Check(LauncherNewsClient.IsOfficialLink(link), "Official link rejected.");
foreach (string value in new[] { "http://www.miyoushe.com/ys/", "https://mihoyo.com.evil.test/", "https://mihoyo.com@evil.test/", "file:///D:/private", "javascript:alert(1)", "https://127.0.0.1/", "https://www.mihoyo.com:8443/" })
    Check(!LauncherNewsClient.IsOfficialLink(value), "Unsafe link accepted: " + value);
Check(LauncherNewsClient.IsBannerImage(imageUrl), "Official image rejected.");
Check(!LauncherNewsClient.IsBannerImage("https://evil.test/image.png"), "Untrusted image host accepted.");
var parsed = LauncherNewsClient.Parse(json, DateTimeOffset.UtcNow);
Check(parsed.Banners.Count == 1 && parsed.Posts.Count == 3, "Categories or banners lost.");
Reject(() => LauncherNewsClient.Parse(Encoding.UTF8.GetBytes(Encoding.UTF8.GetString(json).Replace("hk4e_cn", "hkrpg_cn")), DateTimeOffset.UtcNow), "Different game accepted.");
Reject(() => LauncherNewsClient.Parse(Encoding.UTF8.GetBytes("{\"retcode\":500}"), DateTimeOffset.UtcNow), "API error accepted.");
Reject(() => LauncherNewsClient.Parse(new byte[2 * 1024 * 1024 + 1], DateTimeOffset.UtcNow), "Oversized feed accepted.");
var handler = new FakeHandler(json, image);
using (var client = new LauncherNewsClient(Path.Combine(root, "normal"), handler))
{
    Check(client.Cached() == null, "Unexpected initial cache.");
    var fresh = await client.Refresh();
    Check(!fresh.Cached && File.Exists(fresh.Banners[0].ImagePath), "Banner was not cached.");
    var cached = client.Cached();
    Check(cached?.Cached == true && cached.Posts.Count == 3, "Offline cache lost posts.");
    int imagesBefore = handler.ImageRequests;
    await client.Refresh();
    Check(handler.ImageRequests == imagesBefore, "Unchanged banner downloaded twice.");
    handler.Fail = true;
    try { await client.Refresh(); throw new Exception("Server failure unexpectedly accepted."); } catch (HttpRequestException) { }
    Check(client.Cached()?.Posts.Count == 3, "Failure erased usable cache.");
    Check(handler.CredentialHeaders == 0, "Credentials were sent to public API.");
}
using (var client = new LauncherNewsClient(Path.Combine(root, "invalid-cache"), new FakeHandler(json, image)))
{
    File.WriteAllText(Path.Combine(root, "invalid-cache", "content.json"), "{\"retcode\":500}");
    Check(client.Cached() == null, "Invalid cache crashed or was accepted.");
}
using (var client = new LauncherNewsClient(Path.Combine(root, "bad-image"), new FakeHandler(json, Encoding.UTF8.GetBytes("<html>bad image</html>"))))
{
    var content = await client.Refresh();
    Check(content.Posts.Count == 3 && content.Banners[0].ImagePath == "", "Image failure removed usable posts.");
}
using (var client = new LauncherNewsClient(Path.Combine(root, "cancelled"), new FakeHandler(json, image)))
{
    using var cancel = new CancellationTokenSource(); cancel.Cancel();
    try { await client.Refresh(cancel.Token); throw new Exception("Cancelled call succeeded."); } catch (OperationCanceledException) { }
    Check(!Directory.EnumerateFiles(Path.Combine(root, "cancelled")).Any(), "Cancelled request left files.");
}
object? liveResult = null;
if (args.Contains("--live"))
{
    using var live = new LauncherNewsClient(Path.Combine(root, "live"));
    var result = await live.Refresh();
    Check(result.Banners.Count > 0 && result.Posts.Count > 0, "Official live endpoint returned no content.");
    Check(result.Banners.Any(row => File.Exists(row.ImagePath)), "Official banner did not load.");
    liveResult = new { banners = result.Banners.Count, posts = result.Posts.Count, images = result.Banners.Count(row => File.Exists(row.ImagePath)), categories = result.Posts.Select(row => row.Category).Distinct().ToArray(), credentials_used = false };
}
Console.WriteLine(JsonSerializer.Serialize(new { checks, passed = true, live = liveResult }));

sealed class FakeHandler(byte[] json, byte[] image) : HttpMessageHandler
{
    internal bool Fail;
    internal int ImageRequests, CredentialHeaders;
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        if (request.Headers.Authorization != null || request.Headers.Contains("Cookie")) CredentialHeaders++;
        if (Fail) return Task.FromResult(new HttpResponseMessage(HttpStatusCode.ServiceUnavailable));
        bool picture = request.RequestUri!.Host == "launcher-webstatic.mihoyo.com";
        if (picture) ImageRequests++;
        var response = new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(picture ? image : json) };
        response.Content.Headers.ContentType = new(picture ? "image/png" : "application/json");
        return Task.FromResult(response);
    }
}
