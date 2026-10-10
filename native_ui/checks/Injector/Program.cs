using System.Security.Cryptography;
using System.Text.Json;
using GenshinAssistant;
using GenshinAssistant.GameRuntime;

var success=new FakeApi();uint pid=new InjectorEngine(success).Launch("fake game","fake plugin");
Assert(pid==42&&success.Resumed&&success.Closed.Count==3&&!success.Terminated&&success.Released,"Successful lifecycle");
int failures=0;
foreach(string stage in new[]{"allocate","write","thread","wait","loaded","resume"})
{
    var api=new FakeApi {Fail=stage};bool failed=false;
    try{new InjectorEngine(api).Launch("fake game","fake plugin");}catch(IOException){failed=true;}catch(TimeoutException){failed=true;}
    Assert(failed&&api.Terminated&&!api.Resumed&&api.Closed.Contains(1)&&api.Closed.Contains(2),"Failure cleanup "+stage);failures++;
}
var timeout=new FakeApi {Fail="wait",TerminationFails=true};
try{new InjectorEngine(timeout).Launch("fake game","fake plugin");throw new Exception("Timeout was accepted");}catch(IOException){Assert(!timeout.Released,"Live thread must retain memory");}
var create=new FakeApi {Fail="create"};try{new InjectorEngine(create).Launch("fake game","fake plugin");}catch(IOException){}
Assert(create.Closed.Count==0&&!create.Terminated,"No cleanup of unrelated processes");
string root=args[0];Directory.CreateDirectory(root);string game=Path.Combine(root,"YuanShen.exe");
byte[] pe=new byte[256];pe[0]=0x4d;pe[1]=0x5a;BitConverter.GetBytes(64).CopyTo(pe,60);BitConverter.GetBytes(0x4550).CopyTo(pe,64);BitConverter.GetBytes((ushort)0x8664).CopyTo(pe,68);File.WriteAllBytes(game,pe);
string plugin=Path.Combine(root,"FufuLauncher.UnlockerIsland.dll");File.Copy(args[1],plugin,true);
string config=Path.Combine(root,"config.ini"),uid=Path.Combine(root,"uids.json");File.WriteAllText(config,"[FpsUnlock]\nValue=0\n");File.WriteAllText(uid,"{\"accounts\":[{\"uid\":\"123456789\"}]}");
string Hash(string p)=>Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(p))).ToLowerInvariant();
var request=new InjectionRequest(game,plugin,Hash(plugin),Hash(config),Hash(uid));bool blockedWrite=false;
using(request.LockAndValidate()){try{File.WriteAllText(config,"changed");}catch(IOException){blockedWrite=true;}}
Assert(blockedWrite,"Preflight config lock");
var plan=JsonSerializer.SerializeToElement(new {inject=false,exe=game,arguments=Array.Empty<string>(),working_directory=root});
var normal=GameProcess.Prepare(plan,"unused helper");Assert(normal.ArgumentList.Count==0&&normal.Verb=="open","Normal plan");
bool hashBlocked=false;try{new InjectionRequest(game,plugin,new string('0',64),Hash(config),Hash(uid)).LockAndValidate();}catch(IOException){hashBlocked=true;}
Assert(hashBlocked,"Modified module rejection");
File.WriteAllBytes(plugin,new byte[64]);Assert(!WindowsTrust.Valid(plugin),"Unsigned module rejection");
bool pipeVerified=false;
if(args.Length>2)
{
    string name="GenshinAssistant-Injector-"+Guid.NewGuid().ToString("N");
    using var channel=new System.IO.Pipes.NamedPipeServerStream(name,System.IO.Pipes.PipeDirection.In,1,System.IO.Pipes.PipeTransmissionMode.Byte,System.IO.Pipes.PipeOptions.Asynchronous|System.IO.Pipes.PipeOptions.CurrentUserOnly);
    var start=new System.Diagnostics.ProcessStartInfo {FileName=args[2],UseShellExecute=false,CreateNoWindow=true,RedirectStandardError=true,RedirectStandardOutput=true};
    foreach(string argument in new[]{"--game",game,"--plugin",plugin,"--plugin-sha256",Hash(plugin),"--config-sha256",Hash(config),"--uid-sha256",Hash(uid),"--pipe",name})start.ArgumentList.Add(argument);
    using var helper=System.Diagnostics.Process.Start(start)!;
    await channel.WaitForConnectionAsync().WaitAsync(TimeSpan.FromSeconds(10));
    using var reader=new StreamReader(channel);string response=(await reader.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(10)))!;
    var feedback=JsonDocument.Parse(response).RootElement;await helper.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(10));
    pipeVerified=helper.ExitCode==1&&!feedback.GetProperty("ok").GetBoolean()&&!feedback.GetProperty("game_started").GetBoolean();
    Assert(pipeVerified,"Helper validation failure reported over user-scoped pipe");
}
Console.WriteLine(JsonSerializer.Serialize(new {engine_success_verified=true,failure_cleanup_cases=failures,timeout_memory_safety_verified=true,created_process_scope_verified=true,signed_plugin_preflight_verified=true,config_locked_verified=blockedWrite,modified_plugin_blocked=hashBlocked,unsigned_plugin_blocked=true,normal_plan_verified=true,result_channel_verified=pipeVerified,real_game_launches=0,real_injections=0}));
static void Assert(bool value,string message){if(!value)throw new Exception(message);}

sealed class FakeApi:IInjectionApi
{
    public string Fail="";public bool TerminationFails,Resumed,Terminated,Released;public HashSet<nint> Closed=new();
    public CreatedGame CreateSuspended(string game){if(Fail=="create")throw new IOException();return new(1,2,42);}
    public nint Allocate(nint process,int bytes)=>Fail=="allocate"?0:3;
    public void Write(nint process,nint address,byte[] data){if(Fail=="write")throw new IOException();}
    public nint LoadLibraryThread(nint process,nint address)=>Fail=="thread"?0:4;
    public bool WaitForThread(nint thread,int wait)=>Fail!="wait";
    public bool LibraryLoaded(nint thread,uint pid,string plugin)=>Fail!="loaded";
    public void Resume(nint thread){if(Fail=="resume")throw new IOException();Resumed=true;}
    public bool TerminateAndWait(nint process){Terminated=true;return !TerminationFails;}
    public void Release(nint process,nint address){Released=true;}
    public void Close(nint handle){Closed.Add(handle);}
}
