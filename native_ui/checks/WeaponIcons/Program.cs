using GenshinAssistant;
using System.Net;
using System.Text.Json;

string root=Path.GetFullPath(args[0]);Directory.CreateDirectory(root);
var catalog=new WeaponCatalog(Path.GetFullPath(args[1]));
void Check(bool value,string label){if(!value)throw new Exception(label);}
var five=catalog.Match("11502","","武器")!;var four=catalog.Match("","西风剑","武器")!;var three=catalog.Match("11301","冷刃","武器")!;
Check(five.Icon=="UI_EquipIcon_Sword_Dvalin"&&four.Id=="11401"&&three.Id=="11301","Weapon ID/name matching");
Check(catalog.Match("","Favonius Sword","Weapon")==four,"Imported English name");
Check(catalog.Match("11502","迪卢克","角色")==null&&catalog.Match("","不存在的武器","武器")==null,"No false character/unknown matching");
byte[] png=Convert.FromBase64String("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLttAAAAABJRU5ErkJggg==");
var ok=new FakeHandler(HttpStatusCode.OK,png);
using(var cache=new WeaponIconCache(Path.Combine(root,"duplicate"),ok))
{
    Check(await cache.Get(five,false)==""&&ok.Count==0,"Offline missing icon has no network");
    string[] paths=await Task.WhenAll(Enumerable.Range(0,15).Select(_=>cache.Get(five)));
    Check(paths.All(p=>p==paths[0])&&File.ReadAllBytes(paths[0]).SequenceEqual(png)&&ok.Count==1,"Concurrent duplicate icon requests fetch once");
    Check(await cache.Get(five,false)==paths[0]&&ok.Count==1,"Cached icon works offline");
    Check(await cache.Get(new WeaponIcon("1","bad","../escape"))==""&&ok.Count==1,"Reject path traversal");
}
foreach(var scenario in new[]{(Name:"404",Status:HttpStatusCode.NotFound,Payload:png),(Name:"html",Status:HttpStatusCode.OK,Payload:"<html>error</html>"u8.ToArray()),(Name:"huge",Status:HttpStatusCode.OK,Payload:new byte[1024*1024+1])})
{
    string dir=Path.Combine(root,scenario.Name);var handler=new FakeHandler(scenario.Status,scenario.Payload);
    using var cache=new WeaponIconCache(dir,handler);
    Check(await cache.Get(four)=="","Graceful unavailable image: "+scenario.Name);
    Check(await cache.Get(four)==""&&handler.Count==1,"Failed images do not repeatedly block scrolling");
    Check(!Directory.Exists(dir)||!Directory.EnumerateFiles(dir).Any(),"Failure leaves no partial files");
}
string broken=Path.Combine(root,"broken.json");File.WriteAllText(broken,"bad json");
Check(new WeaponCatalog(broken).Match("11502","","武器")==null,"Bad catalog never blocks records");
Console.WriteLine(JsonSerializer.Serialize(new{icon_mapping=true,concurrent_fetch_once=true,offline_cache=true,unavailable_fallback=true,no_partial_files=true,path_validation=true}));
if(args.Contains("--live"))
{
    using var cache=new WeaponIconCache(Path.Combine(root,"live"));
    var paths=await Task.WhenAll(new[]{five,four,three}.Select(icon=>cache.Get(icon)));
    Check(paths.All(File.Exists),"Official weapon CDN download");
    Console.WriteLine(JsonSerializer.Serialize(new{official_cdn_icons=paths.Length,paths}));
}

sealed class FakeHandler(HttpStatusCode status,byte[] payload):HttpMessageHandler
{
    public int Count;
    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,CancellationToken token)
    {
        Interlocked.Increment(ref Count);
        if(request.RequestUri!.Host!="upload-os-bbs.mihoyo.com"||request.Headers.Contains("Cookie")||request.RequestUri.Query!="")throw new Exception("Unexpected request destination/account data");
        await Task.Delay(30,token);return new HttpResponseMessage(status){Content=new ByteArrayContent(payload)};
    }
}
