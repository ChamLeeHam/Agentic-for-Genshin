using System.Collections.Concurrent;
using System.Net.Http;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace GenshinAssistant;

public sealed record WeaponIcon(string Id,string Name,string Icon);

public sealed class WeaponCatalog
{
    readonly Dictionary<string,WeaponIcon> byId=new();
    readonly Dictionary<string,WeaponIcon> byName=new(StringComparer.OrdinalIgnoreCase);
    public WeaponCatalog(string file)
    {
        try
        {
            using var document=JsonDocument.Parse(File.ReadAllText(file));
            foreach(var value in document.RootElement.A("items"))
            {
                string id=value.S("id"),icon=value.S("icon");
                if(!Regex.IsMatch(id,@"^[0-9]{1,10}$")||!Regex.IsMatch(icon,@"^UI_EquipIcon_[A-Za-z0-9_]+$"))continue;
                var item=new WeaponIcon(id,value.S("name"),icon);byId[id]=item;
                foreach(var name in value.A("names"))if(name.GetString() is string text&&text.Length>0)byName.TryAdd(text,item);
            }
        }
        catch(Exception ex) when(ex is IOException or JsonException or UnauthorizedAccessException){}
    }
    public WeaponIcon? Match(string id,string name,string kind)
    {
        if(kind is "角色" or "Character" or "character")return null;
        return byId.GetValueOrDefault(id)??byName.GetValueOrDefault(name);
    }
}

public sealed class WeaponIconCache : IDisposable
{
    const int MaxBytes=1024*1024;
    readonly string directory;
    readonly HttpClient http;
    readonly SemaphoreSlim downloads=new(3,3);
    readonly CancellationTokenSource lifetime=new();
    readonly ConcurrentDictionary<string,Lazy<Task<string>>> pending=new();
    public WeaponIconCache(string directory):this(directory,new HttpClientHandler{AllowAutoRedirect=false,UseCookies=false}){}
    internal WeaponIconCache(string directory,HttpMessageHandler handler)
    {
        this.directory=directory;http=new HttpClient(handler){Timeout=TimeSpan.FromSeconds(12)};
    }
    public Task<string> Get(WeaponIcon icon,bool allowNetwork=true)
    {
        if(!Regex.IsMatch(icon.Icon,@"^UI_EquipIcon_[A-Za-z0-9_]+$"))return Task.FromResult("");
        string path=Path.Combine(directory,icon.Icon+".png");
        if(File.Exists(path)&&new FileInfo(path).Length is >0 and <=MaxBytes)return Task.FromResult(path);
        if(!allowNetwork)return Task.FromResult("");
        return pending.GetOrAdd(icon.Icon,_=>new Lazy<Task<string>>(()=>Download(icon.Icon,path))).Value;
    }
    async Task<string> Download(string filename,string path)
    {
        bool entered=false;string temporary=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        try
        {
            await downloads.WaitAsync(lifetime.Token);entered=true;
            // A separate public-assets client sends no account cookies or UID.
            using var response=await http.GetAsync("https://upload-os-bbs.mihoyo.com/game_record/genshin/equip/"+filename+".png",HttpCompletionOption.ResponseHeadersRead,lifetime.Token);
            if(!response.IsSuccessStatusCode||response.Content.Headers.ContentLength>MaxBytes)return "";
            await using var body=await response.Content.ReadAsStreamAsync(lifetime.Token);
            using var content=new MemoryStream();byte[] buffer=new byte[16384];int count;
            while((count=await body.ReadAsync(buffer,lifetime.Token))>0)
            {
                if(content.Length+count>MaxBytes)return "";
                content.Write(buffer,0,count);
            }
            byte[] bytes=content.ToArray();
            if(bytes.Length<24||!bytes.AsSpan(0,8).SequenceEqual(new byte[]{137,80,78,71,13,10,26,10}))return "";
            uint width=System.Buffers.Binary.BinaryPrimitives.ReadUInt32BigEndian(bytes.AsSpan(16,4));
            uint height=System.Buffers.Binary.BinaryPrimitives.ReadUInt32BigEndian(bytes.AsSpan(20,4));
            if(width is 0 or >2048||height is 0 or >2048)return "";
            Directory.CreateDirectory(directory);await File.WriteAllBytesAsync(temporary,bytes,lifetime.Token);File.Move(temporary,path,true);
            return path;
        }
        catch(Exception ex) when(ex is HttpRequestException or IOException or UnauthorizedAccessException or OperationCanceledException){return "";}
        finally
        {
            if(entered)downloads.Release();
            try{if(File.Exists(temporary))File.Delete(temporary);}catch(IOException){}catch(UnauthorizedAccessException){}
        }
    }
    public void Dispose(){lifetime.Cancel();http.Dispose();}
}
