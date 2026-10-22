using System.Diagnostics;
using System.Text;
using System.Text.Json;
namespace GenshinAssistant;

public enum NativeClientState { Running, Faulted, Disposed }

public sealed class NativeClient : IDisposable
{
    readonly Process process;
    readonly SemaphoreSlim gate = new(1,1);
    readonly Dictionary<int,TaskCompletionSource<JsonElement>> pending = new();
    NativeClientState state = NativeClientState.Running;
    Exception? failure;
    int sequence;
    public event Action<string>? Progress;
    public event Action<int,string>? AnswerPreview;
    public NativeClientState State {get {lock(pending)return state;}}
    public string DataDirectory {get;}
    public NativeClient()
    {
        string root=AppContext.BaseDirectory;
        var configPath=Path.Combine(root,"runtime.json");
        JsonElement config=File.Exists(configPath)?JsonDocument.Parse(File.ReadAllText(configPath)).RootElement.Clone():default;
        string Config(string name,string fallback)=>config.ValueKind==JsonValueKind.Object&&config.TryGetProperty(name,out var v)?v.GetString()??fallback:fallback;
        var paths=RuntimePaths.Resolve(root,config);
        DataDirectory=paths.DataDirectory;
        var info=new ProcessStartInfo {FileName=Path.Combine(root,"backend","assistant_service.exe"),UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardInputEncoding=new UTF8Encoding(false),StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8,WorkingDirectory=root};
        if(!File.Exists(info.FileName)) {info.FileName=Config("python_path","");info.ArgumentList.Add(Config("service_script",""));}
        info.ArgumentList.Add("--data-dir");info.ArgumentList.Add(DataDirectory);
        info.ArgumentList.Add("--workbook");info.ArgumentList.Add(paths.Workbook);
        process=Process.Start(info)??throw new IOException("本地功能服务启动失败。");
        _=ReadReplies();_=DrainErrors();
    }
    // The checks run the production reader/writer against an isolated child process.
    internal NativeClient(ProcessStartInfo info,string dataDirectory)
    {
        DataDirectory=dataDirectory;
        process=Process.Start(info)??throw new IOException("本地功能服务启动失败。");
        _=ReadReplies();_=DrainErrors();
    }
    async Task DrainErrors()
    {
        try {while(await process.StandardError.ReadLineAsync()!=null){} }
        catch(Exception ex) when(ex is IOException or InvalidOperationException) { }
    }
    static void Notify<T>(T? subscribers,Action<T> invoke) where T:Delegate
    {
        if(subscribers is null)return;
        foreach(T subscriber in subscribers.GetInvocationList())
        {
            try {invoke(subscriber);}
            catch(Exception ex) {Debug.WriteLine("NativeClient event subscriber failed: "+ex.GetType().Name);}
        }
    }
    static bool RequestId(JsonElement value,out int number)
    {
        number=0;
        return value.TryGetProperty("id",out var id)&&id.ValueKind==JsonValueKind.Number&&id.TryGetInt32(out number)&&number>0;
    }
    void Receive(JsonElement value)
    {
        if(value.ValueKind!=JsonValueKind.Object)return;
        if(value.TryGetProperty("event",out var kind))
        {
            if(kind.ValueKind!=JsonValueKind.String||!RequestId(value,out int requestId))return;
            lock(pending) {if(state!=NativeClientState.Running||!pending.ContainsKey(requestId))return;}
            switch(kind.GetString())
            {
                case "progress":
                    if(value.TryGetProperty("message",out var message)&&message.ValueKind==JsonValueKind.String)
                        Notify(Progress,subscriber=>subscriber(message.GetString()!));
                    break;
                case "ai_answer_preview":
                    if(value.TryGetProperty("text",out var text)&&text.ValueKind==JsonValueKind.String)
                        Notify(AnswerPreview,subscriber=>subscriber(requestId,text.GetString()!));
                    break;
            }
            return;
        }
        if(!RequestId(value,out int number)||!value.TryGetProperty("ok",out var ok)||
            ok.ValueKind is not (JsonValueKind.True or JsonValueKind.False))return;
        if(ok.GetBoolean()?!value.TryGetProperty("result",out _):
            !value.TryGetProperty("error",out var error)||error.ValueKind!=JsonValueKind.String)return;
        TaskCompletionSource<JsonElement>? completion;
        lock(pending)pending.Remove(number,out completion);
        completion?.TrySetResult(value);
    }
    void Stop(NativeClientState stopped,Exception reason)
    {
        lock(pending)
        {
            if(state==NativeClientState.Disposed||state==NativeClientState.Faulted&&stopped==NativeClientState.Faulted)return;
            state=stopped;failure=reason;
            foreach(var item in pending.Values)item.TrySetException(reason);
            pending.Clear();
        }
    }
    void CheckRunning()
    {
        // Called with the pending lock, including registration, so EOF cannot strand a new request.
        if(state==NativeClientState.Disposed)throw new ObjectDisposedException(nameof(NativeClient));
        if(state==NativeClientState.Faulted)throw new IOException("本地功能服务已停止，请重新打开软件。",failure);
    }
    async Task ReadReplies()
    {
        Exception reason=new IOException("本地功能服务已停止，请重新打开软件。");
        try {while(await process.StandardOutput.ReadLineAsync() is string line)
        {
            try {using var document=JsonDocument.Parse(line);Receive(document.RootElement.Clone());}
            catch(JsonException) { }
        }}
        catch(Exception ex) {reason=new IOException("本地功能服务回复通道已停止，请重新打开软件。",ex);}
        finally {Stop(NativeClientState.Faulted,reason);}
    }
    public async Task<JsonElement> Call(string method,object? parameters=null,bool mutation=false,CancellationToken cancellationToken=default)
    {
        lock(pending)CheckRunning();
        await gate.WaitAsync(cancellationToken);int id=Interlocked.Increment(ref sequence);
        var completion=new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        try
        {
            cancellationToken.ThrowIfCancellationRequested();
            // Serialize before registering; invalid parameters do not poison a healthy channel.
            string request=JsonSerializer.Serialize(new{id,method,@params=parameters??new{}});
            lock(pending) {CheckRunning();pending[id]=completion;}
            try
            {
                if(process.HasExited)throw new IOException("本地功能服务已停止，请重新打开软件。");
                // Do not cancel a partially written JSON frame. Cancellation below stops only local waiting.
                await process.StandardInput.WriteLineAsync(request);
                await process.StandardInput.FlushAsync();
            }
            catch(Exception ex) when(ex is IOException or InvalidOperationException or System.ComponentModel.Win32Exception)
            {
                Stop(NativeClientState.Faulted,new IOException("本地功能服务请求通道已停止，请重新打开软件。",ex));
            }
            // Once submitted, mutations must still await confirmation, even if the caller stops waiting for reads.
            return mutation?await completion.Task:await completion.Task.WaitAsync(TimeSpan.FromMinutes(4),cancellationToken);
        }
        finally {lock(pending)pending.Remove(id);gate.Release();}
    }
    public void Dispose()
    {
        lock(pending) {if(state==NativeClientState.Disposed)return;Stop(NativeClientState.Disposed,new ObjectDisposedException(nameof(NativeClient)));}
        try {process.StandardInput.Close();if(!process.WaitForExit(1000))process.Kill(true);}
        catch(Exception ex) when(ex is IOException or InvalidOperationException or System.ComponentModel.Win32Exception) { }
        finally {process.Dispose();}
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
