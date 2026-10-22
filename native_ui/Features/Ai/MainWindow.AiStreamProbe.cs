using System.Text.Json;
namespace GenshinAssistant;

public sealed partial class MainWindow
{
    async Task ProbeAiStreamUI(string path)
    {
        if(client is null||loggedIn)throw new InvalidOperationException("Stream probe requires isolated data.");
        var config=await Rpc("ai_config");
        if(config.S("model")!="native-reader-fixture"||!Uri.TryCreate(config.S("base_url"),UriKind.Absolute,out var endpoint)||!endpoint.IsLoopback)
            throw new InvalidOperationException("Stream probe requires the loopback native-stream fixture.");
        Navigate("ai");await LoadAi();
        int previews=0;
        var seen=new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        Action<int,string> preview=(_,_)=>{Interlocked.Increment(ref previews);seen.TrySetResult();};
        Action<int,string> throwing=(_,_)=>throw new InvalidOperationException("isolated preview subscriber");
        client.AnswerPreview+=throwing;client.AnswerPreview+=preview;
        bool rendered=false,nextRpc=false,canceled=false,lateIgnored=false,navigation=false;
        try
        {
            AiInput.Text="丝柯克怎么配队";
            await SendAi();
            rendered=aiLines.Count==2&&aiLines.Last().Text.Contains("离线流式")&&aiHistory.Count==2&&AiInput.Text==""&&previews>0;
            nextRpc=(await Rpc("state")).ValueKind==JsonValueKind.Object;
            seen=new(TaskCreationOptions.RunContinuationsAsynchronously);
            using var cancel=new CancellationTokenSource();
            var pendingCall=client.Call("ai_chat",new{messages=new[]{new{role="user",content="丝柯克怎么配队"}},session_id=new string('c',32)},cancellationToken:cancel.Token);
            await seen.Task.WaitAsync(TimeSpan.FromSeconds(30));
            Navigate("home");Navigate("ai");navigation=page=="ai";
            cancel.Cancel();
            try {await pendingCall;}catch(OperationCanceledException){canceled=true;}
            int atCancel=previews;
            await Rpc("state");
            lateIgnored=previews==atCancel&&aiLines.Count==2&&client.State==NativeClientState.Running;
            await Capture(path+".png");
        }
        finally {client.AnswerPreview-=throwing;client.AnswerPreview-=preview;}
        bool passed=rendered&&nextRpc&&canceled&&lateIgnored&&navigation;
        await File.WriteAllTextAsync(path,JsonSerializer.Serialize(new{passed,rendered,nextRpc,canceled,lateIgnored,navigation,
            real_winui_window=true,real_python_service_and_rag=true,retrieval="isolated fixture",model="loopback SSE",backend_cancel=false,external_model_calls=0,qq_sends=0}));
        if(!passed)throw new InvalidOperationException("Native stream UI probe failed.");
    }
}
