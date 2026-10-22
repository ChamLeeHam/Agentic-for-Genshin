using System.Diagnostics;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using GenshinAssistant;

if(args.Contains("--fixture")) {await Fixture();return;}
int passed=0;
if(args.Length>0&&args[0]=="--service")
{
    // Real native_service process and RAG streaming, using isolated data and a loopback model fixture.
    var info=StartInfo(args[1]);
    for(int i=2;i<args.Length;i++)info.ArgumentList.Add(args[i]);
    using var client=new NativeClient(info,Path.GetTempPath());
    var previews=new List<string>();
    var firstPreview=new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
    client.AnswerPreview+=(_,_)=>throw new InvalidOperationException("isolated subscriber");
    client.AnswerPreview+=(_,text)=>{lock(previews)previews.Add(text);firstPreview.TrySetResult();};
    var answer=await client.Call("ai_chat",new{messages=new[]{new{role="user",content="丝柯克怎么配队"}},session_id=new string('a',32)}).WaitAsync(TimeSpan.FromSeconds(40));
    Check(answer.GetProperty("ok").GetBoolean(),"RAG stream completes");
    Check(answer.GetProperty("result").GetProperty("rag").GetProperty("status").GetString()=="hit","RAG retrieval hit");
    Check(previews.Count>0&&previews.All(t=>t.Contains("离线流式")),"RAG previews delivered");
    Check((await client.Call("state")).GetProperty("ok").GetBoolean(),"RPC after RAG preview");
    firstPreview=new(TaskCreationOptions.RunContinuationsAsynchronously);
    using var cancel=new CancellationTokenSource();
    var cancelled=client.Call("ai_chat",new{messages=new[]{new{role="user",content="丝柯克怎么配队"}},session_id=new string('b',32)},cancellationToken:cancel.Token);
    await firstPreview.Task.WaitAsync(TimeSpan.FromSeconds(40));cancel.Cancel();
    await Throws<OperationCanceledException>(cancelled,"cancel RAG client wait");
    int count=previews.Count;
    Check((await client.Call("state").WaitAsync(TimeSpan.FromSeconds(40))).GetProperty("ok").GetBoolean(),"drain late RAG result and receive next RPC");
    Check(previews.Count==count&&client.State==NativeClientState.Running,"ignore cancelled RAG previews without stopping reader");
    Console.WriteLine($"PASS: {passed} Windows native-service/RAG transport checks (loopback model, isolated retrieval fixture).");
    return;
}
using(var client=Client())
{
    var progress=new List<string>();var previews=new List<(int,string)>();
    client.Progress+=_=>throw new InvalidOperationException("bad progress subscriber");
    client.Progress+=progress.Add;
    client.AnswerPreview+=(_,_)=>throw new InvalidOperationException("bad preview subscriber");
    client.AnswerPreview+=(id,text)=>previews.Add((id,text));
    var result=await client.Call("sequence").WaitAsync(TimeSpan.FromSeconds(8));
    Check(result.GetProperty("result").GetString()=="complete","progress/preview/unknown/malformed frames preserve normal result");
    Check(progress.SequenceEqual(new[]{"working"}),"only valid active-request progress, subscriber exception isolated");
    Check(previews.SequenceEqual(new[]{(1,"流式预览")}),"preview text and active request ID validated, subscriber exception isolated");
    Check((await client.Call("echo")).GetProperty("result").GetInt32()==2,"next RPC usable");
    var error=await client.Call("error");
    Check(!error.GetProperty("ok").GetBoolean()&&client.State==NativeClientState.Running,"business error does not fault transport");
    var cyclic=new Dictionary<string,object>();cyclic["self"]=cyclic;
    await Throws<JsonException>(client.Call("echo",cyclic),"serialization failure does not register a stranded call");
    Check((await client.Call("echo")).GetProperty("ok").GetBoolean(),"RPC after serialization failure");
}
using(var client=Client())
{
    using var cancel=new CancellationTokenSource();
    var started=new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
    client.Progress+=_=>started.TrySetResult();
    int previews=0;client.AnswerPreview+=(_,_)=>previews++;
    var slow=client.Call("slow",cancellationToken:cancel.Token);
    await started.Task.WaitAsync(TimeSpan.FromSeconds(8));cancel.Cancel();
    await Throws<OperationCanceledException>(slow,"cancel in-flight read waiting");
    Check((await client.Call("echo")).GetProperty("result").GetInt32()==2,"late reply does not complete next RPC");
    Check(previews==0&&client.State==NativeClientState.Running,"cancelled preview ignored; reader remains healthy");
}
using(var client=Client())
{
    using var cancel=new CancellationTokenSource();
    var started=new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
    client.Progress+=_=>started.TrySetResult();
    var slow=client.Call("slow");await started.Task.WaitAsync(TimeSpan.FromSeconds(8));
    var queued=client.Call("echo",cancellationToken:cancel.Token);cancel.Cancel();
    await Throws<OperationCanceledException>(queued,"cancel gate waiter");await slow;
    Check((await client.Call("echo")).GetProperty("result").GetInt32()==2,"cancelled gate waiter never written");
}
using(var client=Client())
{
    using var cancel=new CancellationTokenSource();
    client.Progress+=_=>cancel.Cancel();
    Check((await client.Call("slow",mutation:true,cancellationToken:cancel.Token)).GetProperty("ok").GetBoolean(),"submitted mutation still awaits confirmation");
    await Throws<OperationCanceledException>(client.Call("echo",cancellationToken:cancel.Token),"already cancelled call not sent");
    Check((await client.Call("echo")).GetProperty("result").GetInt32()==2,"pre-cancel does not consume request");
}
using(var client=Client())
{
    var broken=client.Call("close-output");var queued=client.Call("echo");
    await Throws<IOException>(broken,"EOF faults active request even while child stays alive");
    await Throws<IOException>(queued,"EOF rejects gate waiter");
    Check(client.State==NativeClientState.Faulted,"explicit reader fault state");
    await Throws<IOException>(client.Call("echo"),"faulted reader rejects future RPC promptly");
}
using(var client=Client())
{
    await client.Call("close-input");
    await Throws<IOException>(client.Call("echo"),"write failure faults channel");
    Check(client.State==NativeClientState.Faulted,"explicit writer fault state");
    await Throws<IOException>(client.Call("echo"),"failed writer rejects future RPC promptly");
}
var disposed=Client();
var active=disposed.Call("slow");var waiting=disposed.Call("echo");disposed.Dispose();disposed.Dispose();
await Throws<ObjectDisposedException>(active,"dispose completes active request");
await Throws<ObjectDisposedException>(waiting,"dispose rejects gate waiter");
await Throws<ObjectDisposedException>(disposed.Call("echo"),"disposed client rejects future call");
Check(disposed.State==NativeClientState.Disposed,"disposed state not overwritten by reader shutdown");
Console.WriteLine($"PASS: {passed} NativeClient protocol/lifecycle checks.");

void Check(bool condition,string name) {if(!condition)throw new Exception(name);passed++;Console.WriteLine("PASS "+name);}
async Task Throws<T>(Task call,string name) where T:Exception
{
    try {await call.WaitAsync(TimeSpan.FromSeconds(8));}
    catch(T) {Check(true,name);return;}
    throw new Exception("Expected "+typeof(T).Name+": "+name);
}
static ProcessStartInfo StartInfo(string program)=>new(program){UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardInputEncoding=new UTF8Encoding(false),StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
static NativeClient Client()
{
    var info=StartInfo(Environment.ProcessPath!);
    if(Path.GetFileNameWithoutExtension(info.FileName).Equals("dotnet",StringComparison.OrdinalIgnoreCase))info.ArgumentList.Add(Assembly.GetExecutingAssembly().Location);
    info.ArgumentList.Add("--fixture");return new(info,Path.GetTempPath());
}
static async Task Fixture()
{
    Console.InputEncoding=Console.OutputEncoding=new UTF8Encoding(false);
    int count=0;
    while(await Console.In.ReadLineAsync() is string line)
    {
        using var request=JsonDocument.Parse(line);int id=request.RootElement.GetProperty("id").GetInt32();
        string? method=request.RootElement.GetProperty("method").GetString();count++;
        void Send(object value){Console.WriteLine(JsonSerializer.Serialize(value));Console.Out.Flush();}
        if(method=="sequence")
        {
            Send(new{ @event="progress",id,message="working"});
            Send(new{ @event="ai_answer_preview",id,text="流式预览"});
            Send(new{ @event="future_event",id,ok=true,result="must not complete"});
            foreach(string bad in new[]{"not json","[]","null","42","\"text\"",
                $$"""{"event":"progress","id":{{id}}}""",
                $$"""{"event":"progress","id":{{id}},"message":4}""",
                $$"""{"event":"ai_answer_preview","id":{{id}}}""",
                $$"""{"event":"ai_answer_preview","id":{{id}},"text":null}""",
                JsonSerializer.Serialize(new{@event="ai_answer_preview",id,text=new{}}),
                "{\"event\":\"ai_answer_preview\",\"text\":\"no id\"}",
                "{\"event\":\"progress\",\"id\":null,\"message\":\"bad\"}",
                "{\"event\":\"progress\",\"id\":\"1\",\"message\":\"bad\"}",
                "{\"event\":\"ai_answer_preview\",\"id\":1.5,\"text\":\"bad\"}",
                "{\"event\":\"ai_answer_preview\",\"id\":2147483648,\"text\":\"bad\"}",
                "{\"event\":\"ai_answer_preview\",\"id\":999,\"text\":\"bad\"}",
                "{\"event\":\"progress\",\"id\":999,\"message\":\"bad\"}",
                $$"""{"event":4,"id":{{id}},"message":"bad"}""",
                $$"""{"id":{{id}},"ok":"true","result":"bad"}""",
                $$"""{"id":{{id}},"ok":true}""",
                $$"""{"id":{{id}},"ok":false,"error":null}""",
                "{\"id\":\"1\",\"ok\":true,\"result\":\"bad\"}"})Console.WriteLine(bad);
            Send(new{id,ok=true,result="complete"});continue;
        }
        if(method=="error") {Send(new{id,ok=false,error="expected business failure"});continue;}
        if(method=="slow")
        {
            Send(new{@event="progress",id,message="started"});await Task.Delay(400);
            Send(new{@event="ai_answer_preview",id,text="late preview"});
        }
        if(method=="close-output")
        {
            NativeHandles.CloseHandle(NativeHandles.GetStdHandle(-11));await Task.Delay(15000);return;
        }
        if(method=="close-input")NativeHandles.CloseHandle(NativeHandles.GetStdHandle(-10));
        Send(new{id,ok=true,result=count});
        if(method=="close-input"){await Task.Delay(15000);return;}
    }
}
static class NativeHandles
{
    [DllImport("kernel32.dll")]internal static extern IntPtr GetStdHandle(int number);
    [DllImport("kernel32.dll")]internal static extern bool CloseHandle(IntPtr handle);
}
