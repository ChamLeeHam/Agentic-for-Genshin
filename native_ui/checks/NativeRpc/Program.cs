using System.Diagnostics;
using GenshinAssistant;

string python=args[0],script=args[1];int passed=0;
NativeClient Client(string mode="normal",int execution=100)
{
 var info=new ProcessStartInfo(python){UseShellExecute=false,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true};
 info.ArgumentList.Add(script);info.ArgumentList.Add(mode);info.Environment["PYTHONDONTWRITEBYTECODE"]="1";
 return new(info,Path.GetTempPath(),new(TimeSpan.FromMilliseconds(60),TimeSpan.FromMilliseconds(execution),TimeSpan.FromMilliseconds(250),TimeSpan.FromMilliseconds(200)));
}
void Check(bool value,string message){if(!value)throw new Exception(message);}
async Task Throws<T>(Func<Task> action) where T:Exception
{try{await action();}catch(T){return;}throw new Exception("Expected "+typeof(T).Name);}
async Task Ready(NativeClient client){Check((await client.Call("state")).B("ok"),"Startup");}
async Task Test(string name,Func<Task> action){await action();Console.WriteLine("PASS "+name);passed++;}
await Test("business queue deadline and independent state/stop",async()=>{
 using var c=Client(execution:1500);await Ready(c);var slow=c.Call("slow");await Task.Delay(30);
 await Throws<TimeoutException>(async()=>await c.Call("other"));
 Check((await c.Call("state")).B("ok"),"State blocked");Check((await c.Call("bot_stop")).B("ok"),"Stop blocked");Check((await slow).B("ok"),"Slow failed");
});
await Test("read execution deadline",async()=>{
 using var c=Client();await Ready(c);await Throws<TimeoutException>(async()=>await c.Call("slow"));await c.Call("bot_stop");
});
await Test("unknown write blocks replay and later recovers original",async()=>{
 using var c=Client();await Ready(c);await Throws<MutationOutcomeUnknownException>(async()=>await c.Call("mutate",mutation:true));
 Check(c.HasUnresolvedMutation,"Write marker lost");await Throws<MutationOutcomeUnknownException>(async()=>await c.Call("mutate",mutation:true));
 await Task.Delay(350);var result=await c.RecoverMutation();Check(result.GetProperty("result").GetProperty("count").GetInt32()==1,"Replayed");Check(!c.HasUnresolvedMutation,"Recovery failed");
});
await Test("lost reply recovered without replay",async()=>{
 using var c=Client("drop",500);await Ready(c);var r=await c.Call("mutate",new{delay=.01},true);
 Check(r.B("ok")&&r.GetProperty("result").GetProperty("count").GetInt32()==1,"No original result");Check(!c.HasUnresolvedMutation,"Marker");
});
await Test("failed write outcome is recovered",async()=>{
 using var c=Client();await Ready(c);await Throws<MutationOutcomeUnknownException>(async()=>await c.Call("mutate",new{fail=true},true));
 await Task.Delay(350);Check(!(await c.RecoverMutation()).B("ok"),"Failure lost");Check(!c.HasUnresolvedMutation,"Marker");
});
await Test("expired outcome requires manual acknowledgement",async()=>{
 using var c=Client("forget",500);await Ready(c);await Throws<MutationOutcomeUnknownException>(async()=>await c.Call("mutate",new{delay=.01},true));
 try{await c.RecoverMutation();throw new Exception("Unknown accepted");}catch(MutationOutcomeUnknownException e){Check(e.CanAcknowledge,"Manual check unavailable");}
 Check(c.HasUnresolvedMutation,"Cleared automatically");c.AcknowledgeMutationChecked();Check(!c.HasUnresolvedMutation,"Manual check marker");
});
await Test("known mutation classification without caller flag",async()=>{
 using var c=Client();await Ready(c);await Throws<MutationOutcomeUnknownException>(async()=>await c.Call("gacha_fetch"));
 await Task.Delay(350);Check((await c.RecoverMutation()).B("ok"),"Classification");
});
await Test("control response deadline",async()=>{
 using var c=Client("silent-state");await Ready(c);await Throws<TimeoutException>(async()=>await c.Call("state"));
});
await Test("process exit completes pending read",async()=>{
 using var c=Client();await Ready(c);await Throws<IOException>(async()=>await c.Call("exit"));
});
await Test("process exit leaves write pending for manual check",async()=>{
 using var c=Client();await Ready(c);await Throws<MutationOutcomeUnknownException>(async()=>await c.Call("exit",mutation:true));Check(c.HasUnresolvedMutation,"Lost process outcome cleared");
 try{await c.RecoverMutation();throw new Exception("Exited outcome accepted");}catch(MutationOutcomeUnknownException e){Check(e.CanAcknowledge,"Cannot manually recover after process exit");}
});
Console.WriteLine($"{passed} checks passed");
