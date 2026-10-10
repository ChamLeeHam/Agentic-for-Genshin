using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using GenshinAssistant.GameRuntime;

string? pipe=null;NamedPipeClientStream? connection=null;object result;int exit=1;
try
{
    bool check=args.Contains("--check");string[] input=args.Where(v=>v!="--check").ToArray();
    int at=Array.IndexOf(input,"--pipe");
    if(at>=0&&at+1<input.Length)pipe=input[at+1];
    if(!check&&(pipe==null||!System.Text.RegularExpressions.Regex.IsMatch(pipe,"^GenshinAssistant-Injector-[a-f0-9]{32}$")))throw new ArgumentException("启动通道无效。");
    if(!check)
    {
        connection=new NamedPipeClientStream(".",pipe!,PipeDirection.Out,PipeOptions.Asynchronous);
        await connection.ConnectAsync(5000);
    }
    var request=InjectionRequest.Parse(input);
    using var files=request.LockAndValidate();
    if(check){result=new {ok=true,phase="validated",game_started=false};exit=0;}
    else
    {
        using var gate=new Mutex(false,"Local\\GenshinAssistant-GameStartup");
        bool acquired=false;
        try
        {
            try{acquired=gate.WaitOne(0);}catch(AbandonedMutexException){acquired=true;}
            if(!acquired)throw new InvalidOperationException("另一次游戏启动正在处理，请稍后再试。");
            InjectionRequest.EnsureGameStopped();
            uint pid=new InjectorEngine(new WindowsInjectionApi()).Launch(request.Game,request.Plugin);
            result=new {ok=true,phase="started",pid,game_started=true};exit=0;
        }
        finally {if(acquired)gate.ReleaseMutex();}
    }
}
catch(Exception ex){result=new {ok=false,phase="failed",error=ex.Message,game_started=false};}
string response=JsonSerializer.Serialize(result);
if(connection?.IsConnected==true)
{
    try
    {
        using var writer=new StreamWriter(connection,new UTF8Encoding(false));await writer.WriteLineAsync(response);await writer.FlushAsync();
    }
    catch {exit=1;}
}
else Console.WriteLine(response);
connection?.Dispose();
return exit;
