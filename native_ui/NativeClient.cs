using System.Diagnostics;
using System.Text;
using System.Text.Json;
namespace GenshinAssistant;

internal sealed record RpcTimeouts(TimeSpan Queue,TimeSpan Execution,TimeSpan Control,TimeSpan Write)
{
    public static RpcTimeouts Default {get;}=new(TimeSpan.FromSeconds(30),TimeSpan.FromMinutes(4),TimeSpan.FromSeconds(10),TimeSpan.FromSeconds(10));
}

internal sealed class MutationOutcomeUnknownException(int requestId,bool canAcknowledge=false)
    : IOException(canAcknowledge?"上次操作的详细结果已不可用，请人工核对后再继续。":"上次操作尚未确认，请点击“核对上次操作”；不要重复提交。")
{
    public int RequestId {get;}=requestId;
    public bool CanAcknowledge {get;}=canAcknowledge;
}

public sealed class NativeClient : IDisposable
{
    readonly Process process;
    readonly RpcTimeouts timeouts;
    readonly SemaphoreSlim gate=new(1,1),writer=new(1,1);
    readonly Dictionary<int,TaskCompletionSource<JsonElement>> pending=new();
    static readonly HashSet<string> Controls=["state","request_status","bot_status","bot_stop","ai_runs","ai_cancel"];
    static readonly HashSet<string> Writes=["save_local","header_add","online_save","gacha_fetch","gacha_import","gacha_export","sign","qr_commit","logout","qq_connect","qq_forget","bot_configure","bot_panel_configure","bot_start","bot_group","bot_forget","ai_configure","ai_forget","panel_weights_save","panel_export","battle_export","panel_owned_verify_finish","battle_verify_finish"];
    int sequence,uncertainMutation;
    public event Action<string>? Progress;
    public string DataDirectory {get;}
    public bool HasUnresolvedMutation=>Volatile.Read(ref uncertainMutation)>0;
    public NativeClient():this(DefaultLaunch()){}
    NativeClient((ProcessStartInfo Info,string Directory) launch):this(launch.Info,launch.Directory){}
    internal NativeClient(ProcessStartInfo info,string dataDirectory,RpcTimeouts? limits=null)
    {
        DataDirectory=dataDirectory;timeouts=limits??RpcTimeouts.Default;
        process=Process.Start(info)??throw new IOException("本地功能服务启动失败。");
        _=ReadReplies();_=Task.Run(async()=>{while(await process.StandardError.ReadLineAsync()!=null){} });
    }
    static (ProcessStartInfo,string) DefaultLaunch()
    {
        string root=AppContext.BaseDirectory;
        var configPath=Path.Combine(root,"runtime.json");
        JsonElement config=File.Exists(configPath)?JsonDocument.Parse(File.ReadAllText(configPath)).RootElement.Clone():default;
        string Config(string name,string fallback)=>config.ValueKind==JsonValueKind.Object&&config.TryGetProperty(name,out var v)?v.GetString()??fallback:fallback;
        string directory=Path.GetFullPath(Path.Combine(root,Config("data_dir","数据")));
        var info=new ProcessStartInfo {FileName=Path.Combine(root,"backend","assistant_service.exe"),UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardInputEncoding=new UTF8Encoding(false),StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8,WorkingDirectory=root};
        if(!File.Exists(info.FileName)){info.FileName=Config("python_path","");info.ArgumentList.Add(Config("service_script",""));}
        info.ArgumentList.Add("--data-dir");info.ArgumentList.Add(directory);
        info.ArgumentList.Add("--workbook");info.ArgumentList.Add(Path.GetFullPath(Path.Combine(root,Config("workbook","塔罗牌.xlsx"))));
        return (info,directory);
    }
    async Task ReadReplies()
    {
        try {while(await process.StandardOutput.ReadLineAsync() is string line)
        {
            JsonElement value;
            try {using var document=JsonDocument.Parse(line);value=document.RootElement.Clone();}catch(JsonException){continue;}
            if(value.TryGetProperty("event",out _)){Progress?.Invoke(value.GetProperty("message").GetString()??"");continue;}
            if(!value.TryGetProperty("id",out var id)||!id.TryGetInt32(out int number))continue;
            TaskCompletionSource<JsonElement>? completion;
            lock(pending){pending.Remove(number,out completion);}
            completion?.TrySetResult(value);
        }}catch(IOException){}finally {lock(pending){foreach(var item in pending.Values)item.TrySetException(new IOException("本地功能服务已停止，请重新打开软件。"));pending.Clear();}}
    }
    public async Task<JsonElement> Call(string method,object? parameters=null,bool mutation=false)
    {
        bool business=!Controls.Contains(method);mutation=business&&(mutation||Writes.Contains(method));
        if(business&&!await gate.WaitAsync(timeouts.Queue))throw new TimeoutException("排队超时，本次未发送。请稍后再试。");
        int id=Interlocked.Increment(ref sequence);
        var completion=new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        try
        {
            if(mutation&&HasUnresolvedMutation)throw new MutationOutcomeUnknownException(Volatile.Read(ref uncertainMutation));
            if(process.HasExited)throw new IOException("本地功能服务已停止，请重新打开软件。");
            if(!await writer.WaitAsync(timeouts.Write))throw new TimeoutException("请求发送排队超时，本次未发送。");
            try
            {
                lock(pending)pending[id]=completion;
                if(mutation)Volatile.Write(ref uncertainMutation,id);
                using var cancellation=new CancellationTokenSource(timeouts.Write);
                string wire=JsonSerializer.Serialize(new{id,method,@params=parameters??new{},queue_timeout=timeouts.Queue.TotalSeconds});
                await process.StandardInput.WriteLineAsync(wire.AsMemory(),cancellation.Token);
                await process.StandardInput.FlushAsync(cancellation.Token);
            }
            finally {writer.Release();}
            var response=await completion.Task.WaitAsync(business?timeouts.Execution:timeouts.Control);
            if(mutation)Interlocked.CompareExchange(ref uncertainMutation,0,id);
            return response;
        }
        catch(Exception ex) when(mutation&&Volatile.Read(ref uncertainMutation)==id&&ex is not MutationOutcomeUnknownException)
        {
            try
            {
                var status=await QueryStatus(id);
                if(status.TryGetProperty("response",out var response))
                {Interlocked.CompareExchange(ref uncertainMutation,0,id);return response.Clone();}
            }
            catch(Exception){}
            throw new MutationOutcomeUnknownException(id);
        }
        finally {lock(pending)pending.Remove(id);if(business)gate.Release();}
    }
    async Task<JsonElement> QueryStatus(int id)
    {
        var response=await Call("request_status",new{request_id=id});
        if(!response.B("ok"))throw new IOException(response.S("error","结果核对未完成。"));
        return response.GetProperty("result").Clone();
    }
    public async Task<JsonElement> RecoverMutation()
    {
        int id=Volatile.Read(ref uncertainMutation);
        if(id==0)throw new InvalidOperationException("当前没有待核对操作。");
        if(process.HasExited)throw new MutationOutcomeUnknownException(id,true);
        var status=await QueryStatus(id);
        if(status.TryGetProperty("response",out var response))
        {Interlocked.CompareExchange(ref uncertainMutation,0,id);return response.Clone();}
        throw new MutationOutcomeUnknownException(id,status.S("status") is "unknown" or "completed" or "failed" or "cancelled");
    }
    public void AcknowledgeMutationChecked()=>Interlocked.Exchange(ref uncertainMutation,0);
    public void Dispose()
    {
        try {process.StandardInput.Close();if(!process.WaitForExit(1000))process.Kill(true);}catch(InvalidOperationException){}process.Dispose();
    }
}

internal static class JsonFields
{
    public static string S(this JsonElement e,string key,string fallback="")=>e.ValueKind==JsonValueKind.Object&&e.TryGetProperty(key,out var v)&&v.ValueKind!=JsonValueKind.Null?v.ValueKind==JsonValueKind.String?v.GetString()??fallback:v.ToString():fallback;
    public static bool B(this JsonElement e,string key)=>e.ValueKind==JsonValueKind.Object&&e.TryGetProperty(key,out var v)&&v.ValueKind==JsonValueKind.True;
    public static JsonElement[] A(this JsonElement e,string key)=>e.ValueKind==JsonValueKind.Object&&e.TryGetProperty(key,out var v)&&v.ValueKind==JsonValueKind.Array?v.EnumerateArray().ToArray():[];
}

internal sealed class NativeRequestException(string message,string status,string code):InvalidOperationException(message)
{
    public string Status {get;}=status;
    public string Code {get;}=code;
}
