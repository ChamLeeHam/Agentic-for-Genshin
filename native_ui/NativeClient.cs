using System.Diagnostics;
using System.Text;
using System.Text.Json;
namespace GenshinAssistant;

public sealed class NativeClient : IDisposable
{
    readonly Process process;
    readonly SemaphoreSlim gate = new(1,1);
    readonly Dictionary<int,TaskCompletionSource<JsonElement>> pending = new();
    int sequence;
    public event Action<string>? Progress;
    public string DataDirectory {get;}
    public NativeClient()
    {
        string root=AppContext.BaseDirectory;
        var configPath=Path.Combine(root,"runtime.json");
        JsonElement config=File.Exists(configPath)?JsonDocument.Parse(File.ReadAllText(configPath)).RootElement.Clone():default;
        string Config(string name,string fallback)=>config.ValueKind==JsonValueKind.Object&&config.TryGetProperty(name,out var v)?v.GetString()??fallback:fallback;
        DataDirectory=Path.GetFullPath(Path.Combine(root,Config("data_dir","数据")));
        var info=new ProcessStartInfo {FileName=Path.Combine(root,"backend","assistant_service.exe"),UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardInputEncoding=new UTF8Encoding(false),StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8,WorkingDirectory=root};
        if(!File.Exists(info.FileName)) {info.FileName=Config("python_path","");info.ArgumentList.Add(Config("service_script",""));}
        info.ArgumentList.Add("--data-dir");info.ArgumentList.Add(DataDirectory);
        info.ArgumentList.Add("--workbook");info.ArgumentList.Add(Path.GetFullPath(Path.Combine(root,Config("workbook","塔罗牌.xlsx"))));
        process=Process.Start(info)??throw new IOException("本地功能服务启动失败。");
        _=ReadReplies();_=Task.Run(async()=>{while(await process.StandardError.ReadLineAsync()!=null){} });
    }
    async Task ReadReplies()
    {
        try {while(await process.StandardOutput.ReadLineAsync() is string line)
        {
            JsonElement value;
            try {value=JsonDocument.Parse(line).RootElement.Clone();}catch(JsonException){continue;}
            if(value.TryGetProperty("event",out _)){Progress?.Invoke(value.GetProperty("message").GetString()??"");continue;}
            if(!value.TryGetProperty("id",out var id)||!id.TryGetInt32(out int number))continue;
            TaskCompletionSource<JsonElement>? completion;
            lock(pending){pending.Remove(number,out completion);}
            completion?.TrySetResult(value);
        }}catch(IOException){}finally {lock(pending){foreach(var item in pending.Values)item.TrySetException(new IOException("本地功能服务已停止，请重新打开软件。"));pending.Clear();}}
    }
    public async Task<JsonElement> Call(string method,object? parameters=null,bool mutation=false)
    {
        await gate.WaitAsync();int id=Interlocked.Increment(ref sequence);
        var completion=new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        try
        {
            if(process.HasExited)throw new IOException("本地功能服务已停止，请重新打开软件。");
            lock(pending)pending[id]=completion;
            await process.StandardInput.WriteLineAsync(JsonSerializer.Serialize(new{id,method,@params=parameters??new{}}));
            await process.StandardInput.FlushAsync();
            return mutation?await completion.Task:await completion.Task.WaitAsync(TimeSpan.FromMinutes(4));
        }
        finally {lock(pending)pending.Remove(id);gate.Release();}
    }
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
