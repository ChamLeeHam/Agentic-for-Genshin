using System.ComponentModel;
using System.Diagnostics;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using GenshinAssistant.GameRuntime;
namespace GenshinAssistant;

internal static class GameProcess
{
    public static bool HasValidSignature(string path)=>WindowsTrust.Valid(path);
    public static void EnsureGameStopped()=>InjectionRequest.EnsureGameStopped();
    internal static ProcessStartInfo Prepare(JsonElement plan,string helper)
    {
        string exe=plan.S("exe");if(!File.Exists(exe))throw new IOException("启动程序不存在。");
        string[] args=plan.A("arguments").Select(v=>v.GetString()??"").ToArray();
        if(!plan.B("inject"))
        {
            if(args.Length!=0||!new[]{"yuanshen.exe","genshinimpact.exe"}.Contains(Path.GetFileName(exe).ToLowerInvariant()))throw new IOException("游戏启动参数无效。");
        }
        else
        {
            if(!string.Equals(Path.GetFullPath(exe),Path.GetFullPath(helper),StringComparison.OrdinalIgnoreCase)||Path.GetFileName(exe)!="GenshinAssistant.Injector.exe")
                throw new IOException("独立注入程序路径无效。");
            var request=InjectionRequest.Parse(args);
            if(request.Plugin!=plan.S("plugin_path")||request.PluginHash!=plan.S("plugin_hash"))throw new IOException("插件加载计划无效。");
            using var validated=request.LockAndValidate();
        }
        var info=new ProcessStartInfo {FileName=exe,WorkingDirectory=plan.S("working_directory"),UseShellExecute=true,Verb=plan.B("inject")?"runas":"open",WindowStyle=plan.B("inject")?ProcessWindowStyle.Hidden:ProcessWindowStyle.Normal};
        foreach(string arg in args)info.ArgumentList.Add(arg);
        return info;
    }
    public static async Task<string> Launch(JsonElement plan)
    {
        EnsureGameStopped();
        string helper=Path.Combine(AppContext.BaseDirectory,"injector","GenshinAssistant.Injector.exe");
        var info=await Task.Run(()=>Prepare(plan,helper));
        if(!plan.B("inject"))
        {
            using var game=Process.Start(info)??throw new IOException("未能启动游戏。");
            return "已发送正常游戏启动请求。";
        }
        string name="GenshinAssistant-Injector-"+Guid.NewGuid().ToString("N");
        await using var channel=new NamedPipeServerStream(name,PipeDirection.In,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous|PipeOptions.CurrentUserOnly);
        info.ArgumentList.Add("--pipe");info.ArgumentList.Add(name);
        Process helperProcess;
        try {helperProcess=Process.Start(info)??throw new IOException("未能启动独立注入程序。");}
        catch(Win32Exception ex) when(ex.NativeErrorCode==1223){throw new InvalidOperationException("已取消管理员授权，游戏未启动。");}
        using(helperProcess)
        {
            using var cancellation=new CancellationTokenSource(TimeSpan.FromSeconds(60));
            try
            {
                var connected=channel.WaitForConnectionAsync(cancellation.Token);
                var exited=helperProcess.WaitForExitAsync(cancellation.Token);
                if(await Task.WhenAny(connected,exited)==exited&&!channel.IsConnected)throw new IOException("独立注入程序已退出，未返回结果。");
                await connected;
                using var reader=new StreamReader(channel,new UTF8Encoding(false));
                string line=await reader.ReadLineAsync(cancellation.Token)??throw new IOException("启动结果为空。");
                var result=JsonDocument.Parse(line).RootElement;
                if(!result.B("ok"))throw new IOException(result.S("error","独立注入未完成。"));
                await exited;
                if(helperProcess.ExitCode!=0)throw new IOException("独立注入程序返回失败，请检查启动结果。");
                return "独立启动完成，插件已加载。请在游戏中检查设置效果。";
            }
            catch(OperationCanceledException){return "独立启动流程尚未返回，请检查游戏与管理员授权窗口；没有重复启动。";}
        }
    }
}
