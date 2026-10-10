using System.Diagnostics;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;
namespace GenshinAssistant.GameRuntime;

public sealed record InjectionRequest(string Game,string Plugin,string PluginHash,string ConfigHash,string UidHash)
{
    public static InjectionRequest Parse(string[] args)
    {
        var values=new Dictionary<string,string>();
        for(int i=0;i<args.Length;i+=2)
        {
            if(i+1>=args.Length||!new[]{"--game","--plugin","--plugin-sha256","--config-sha256","--uid-sha256","--pipe"}.Contains(args[i])||!values.TryAdd(args[i],args[i+1]))
                throw new ArgumentException("独立注入参数无效。");
        }
        return new InjectionRequest(values["--game"],values["--plugin"],values["--plugin-sha256"],values["--config-sha256"],values["--uid-sha256"]);
    }
    public static void EnsureGameStopped()
    {
        foreach(string name in new[]{"YuanShen","GenshinImpact"})
        {
            var processes=Process.GetProcessesByName(name);
            try {if(processes.Length>0)throw new InvalidOperationException("游戏已经在运行，请先关闭游戏再启动。");}
            finally {foreach(var p in processes)p.Dispose();}
        }
    }
    static FileStream Locked(string file,string hash)
    {
        var stream=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read);
        try
        {
            if(!Regex.IsMatch(hash,"^[0-9a-fA-F]{64}$")||!string.Equals(Convert.ToHexString(SHA256.HashData(stream)),hash,StringComparison.OrdinalIgnoreCase))
                throw new IOException("插件或配置在准备期间发生变化，请重新读取。");
            stream.Position=0;return stream;
        }
        catch {stream.Dispose();throw;}
    }
    public static void CheckAmd64(string path,bool dll)
    {
        using var stream=File.OpenRead(path);using var reader=new BinaryReader(stream);
        if(stream.Length<64||reader.ReadUInt16()!=0x5a4d)throw new IOException("不是有效的 Windows 程序。");
        stream.Position=0x3c;int offset=reader.ReadInt32();
        if(offset<64||offset>stream.Length-26)throw new IOException("Windows 程序头损坏。");
        stream.Position=offset;
        if(reader.ReadUInt32()!=0x00004550||reader.ReadUInt16()!=0x8664)throw new IOException("仅支持 64 位游戏和插件。");
        stream.Position=offset+22;ushort flags=reader.ReadUInt16();
        if(((flags&0x2000)!=0)!=dll)throw new IOException("程序类型与插件类型不匹配。");
    }
    public IDisposable LockAndValidate()
    {
        if(!new[]{"yuanshen.exe","genshinimpact.exe"}.Contains(Path.GetFileName(Game).ToLowerInvariant())||!Path.IsPathFullyQualified(Game)||!File.Exists(Game))
            throw new IOException("请选择原神游戏程序。");
        if(Path.GetFileName(Plugin)!="FufuLauncher.UnlockerIsland.dll"||!Path.IsPathFullyQualified(Plugin))
            throw new IOException("插件路径无效。");
        CheckAmd64(Game,false);CheckAmd64(Plugin,true);
        var opened=new List<IDisposable>();
        try
        {
            opened.Add(Locked(Plugin,PluginHash));
            string folder=Path.GetDirectoryName(Plugin)!;
            opened.Add(Locked(Path.Combine(folder,"config.ini"),ConfigHash));
            var uid=Locked(Path.Combine(folder,"uids.json"),UidHash);opened.Add(uid);
            using var json=JsonDocument.Parse(uid);var accounts=json.RootElement.GetProperty("accounts");
            if(accounts.GetArrayLength()!=1||!Regex.IsMatch(accounts[0].GetProperty("uid").GetString()??"","^[1-9][0-9]{7,9}$"))
                throw new IOException("请填写当前游戏 UID，保留插件原有校验。");
            if(!WindowsTrust.Valid(Plugin))throw new IOException("开源插件的 Windows 签名校验未通过，请更换完整的签名插件包。");
            return new FileLocks(opened);
        }
        catch {foreach(var file in opened)file.Dispose();throw;}
    }
    sealed class FileLocks(List<IDisposable> files):IDisposable
    {public void Dispose(){foreach(var file in files)file.Dispose();}}
}
