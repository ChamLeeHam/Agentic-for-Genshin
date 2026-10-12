using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.Web.WebView2.Core;
using System.Text.Json;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async void BattleVerify_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        if(BattleKind=="abyss")return;
        var start=await Rpc("battle_verify_start",BattleParams());string nonce=start.S("nonce");
        var completion=new TaskCompletionSource<JsonElement?>(TaskCreationOptions.RunContinuationsAsynchronously);
        var browser=new WebView2{Width=560,Height=460};bool initializationFailed=false,disposed=false,pageLoaded=false,componentReady=false;
        using var loadDeadline=new CancellationTokenSource();
        var message=new TextBlock{Text="正在打开验证码窗口……请亲自完成验证，登录授权保留在本机。",TextWrapping=TextWrapping.Wrap,MaxWidth=560};
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="验证本次战绩查询",CloseButtonText="取消",Content=new StackPanel{Spacing=12,Children={message,browser}}};
        qrOpen=true;Buttons();
        try
        {
            dialog.Opened+=async(_,_)=>
            {
                _=WatchCaptchaPage(()=>pageLoaded,()=>componentReady,reason=>message.Text=reason,loadDeadline.Token);
                try
                {
                    var environment=await CoreWebView2Environment.CreateWithOptionsAsync("",Path.Combine(DataDir,"验证浏览器"),new CoreWebView2EnvironmentOptions());
                    if(disposed)return;
                    await browser.EnsureCoreWebView2Async(environment);
                    if(disposed)return;
                    string html=CaptchaHtml(start.GetProperty("config"),nonce);
                    ConfigureCaptchaPage(browser.CoreWebView2,environment,html,nonce,value=>
                    {
                        if(value.S("type")=="success"&&value.TryGetProperty("proof",out var proof)&&proof.ValueKind==JsonValueKind.Object)
                        {completion.TrySetResult(proof.Clone());dialog.Hide();}
                        else if(value.S("type")=="ready"){componentReady=true;message.Text="验证码已加载，请点击下方按钮亲自完成验证。";}
                        else if(value.S("type")=="loaded"){pageLoaded=true;message.Text="验证页面已打开，正在加载验证码组件……";}
                        else if(value.S("type")=="error")message.Text="验证码组件加载未完成，请检查网络后取消并重新打开。没有提交验证结果。";
                    },reason=>message.Text=reason);
                    browser.CoreWebView2.NavigateToString(html);

                }
                catch(Exception)
                {initializationFailed=true;message.Text="验证窗口未能启动，请检查 Microsoft Edge WebView2 Runtime 是否可用，然后重新打开验证窗口。";}
            };
            await dialog.ShowAsync();
            if(initializationFailed||!completion.Task.IsCompletedSuccessfully)return;
            var proof=await completion.Task;if(proof==null)return;
            BattleMessage.Text="验证码已完成，正在等待米游社校验……";
            JsonElement verified;
            try{verified=await Rpc("battle_verify_finish",new{nonce,proof},true);}
            catch(NativeRequestException ex)
            {
                BattleMessage.Text="验证码结果未获服务端接受，尚未重试战绩查询。";
                ShowNotice(ex.Message,InfoBarSeverity.Warning);return;
            }
            BattleMessage.Text="米游社已接受验证码，正在重新获取战绩……";
            try
            {
                RenderBattle(await Rpc("battle_fetch",new{uid=verified.S("uid"),kind=verified.S("kind"),phase=verified.S("phase"),mode=verified.S("mode")}));
                battleNeedsVerification=false;Notice.IsOpen=false;
            }
            catch(NativeRequestException ex) when(ex.Status=="需验证")
            {
                battleNeedsVerification=true;BattleMessage.Text=$"米游社已接受验证码，但战绩查询仍受限制（代码 {ex.Code}）。请稍后重试。";
                ShowNotice("验证码已通过米游社校验；战绩接口仍受限制，可稍后重试或在米游社 App 查看。",InfoBarSeverity.Warning);
            }
        }
        finally
        {
            disposed=true;loadDeadline.Cancel();browser.Close();qrOpen=false;
            try{await Rpc("battle_verify_cancel");}catch(Exception){}
            Buttons();
        }
    });
    static async Task WatchCaptchaPage(Func<bool> loaded,Func<bool> ready,Action<string> failure,CancellationToken cancellation)
    {
        try
        {
            await Task.Delay(TimeSpan.FromSeconds(25),cancellation);
            if(!ready())failure(loaded()?"验证码组件加载超时，请检查网络后取消并重新打开。没有提交验证结果。":"验证页面加载超时，请取消后重新打开。没有提交验证结果。");
        }
        catch(OperationCanceledException){}
    }
    static bool AllowedCaptchaHost(string host)=>host=="geetest.com"||host.EndsWith(".geetest.com",StringComparison.OrdinalIgnoreCase)||host=="geevisit.com"||host.EndsWith(".geevisit.com",StringComparison.OrdinalIgnoreCase)||host=="geetest.net"||host.EndsWith(".geetest.net",StringComparison.OrdinalIgnoreCase);
    static void ConfigureCaptchaPage(CoreWebView2 core,CoreWebView2Environment environment,string html,string nonce,Action<JsonElement> receive,Action<string> failure,Action<CoreWebView2WebResourceRequestedEventArgs>? fixture=null)
    {
        // WinUI can expose NavigateToString as a data URL. Trust only this exact local document.
        string dataSource="data:text/html;charset=utf-8;base64,"+Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes(html));
        bool initialNavigation=true;
        core.Settings.AreDevToolsEnabled=false;core.Settings.AreDefaultContextMenusEnabled=false;core.Settings.IsStatusBarEnabled=false;
        core.NewWindowRequested+=(_,args)=>args.Handled=true;
        core.NavigationStarting+=(_,args)=>
        {
            bool ownPage=args.Uri==dataSource||args.Uri=="about:blank";
            args.Cancel=!(initialNavigation&&ownPage);
            if(!args.Cancel)initialNavigation=false;
        };
        core.NavigationCompleted+=(_,args)=>{if(!args.IsSuccess&&args.WebErrorStatus!=CoreWebView2WebErrorStatus.OperationCanceled)failure("验证页面未能打开，请取消后重试。");};
        core.ProcessFailed+=(_,_)=>failure("验证页面进程已停止，请取消后重新打开。");
        core.AddWebResourceRequestedFilter("*",CoreWebView2WebResourceContext.All);
        core.WebResourceRequested+=(_,args)=>
        {
            if(fixture!=null){fixture(args);return;}
            if(Uri.TryCreate(args.Request.Uri,UriKind.Absolute,out var local)&&local.Scheme is "data" or "blob" or "about")return;
            if(!Uri.TryCreate(args.Request.Uri,UriKind.Absolute,out var uri)||uri.Scheme!="https"||uri.Port!=443||uri.UserInfo!=""||!AllowedCaptchaHost(uri.Host))
                args.Response=environment.CreateWebResourceResponse(null,403,"Blocked","");
        };
        core.WebMessageReceived+=(_,args)=>
        {
            if(args.Source!="about:blank"&&args.Source!=dataSource)return;
            try
            {
                if(args.WebMessageAsJson.Length>20000)return;
                var value=JsonDocument.Parse(args.WebMessageAsJson).RootElement.Clone();
                if(value.S("nonce")==nonce)receive(value);
            }
            catch(JsonException){}
        };
    }
    async Task ProbeVerificationUI(string destination)
    {
        // Actual production HTML and restrictions; the SDK is a local stub, with no network or proof.
        using var deadline=new CancellationTokenSource();
        bool failSdk=Environment.GetCommandLineArgs().Contains("--verification-sdk-failure-probe");
        bool hangSdk=Environment.GetCommandLineArgs().Contains("--verification-sdk-timeout-probe");
        var browser=new WebView2{Width=560,Height=460};var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="验证页面检查",Content=browser,CloseButtonText="关闭"};
        var completion=new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        bool sdkRequested=false,loaded=false,ready=false,error=false,wrongNonceRejected=true,navigationBlocked=false;int accepted=0;string folder="";
        dialog.Opened+=async(_,_)=>
        {
            _=WatchCaptchaPage(()=>loaded,()=>ready,_=>{error=true;completion.TrySetResult(true);},deadline.Token);
            try
            {
                var environment=await CoreWebView2Environment.CreateWithOptionsAsync("",Path.Combine(DataDir,"验证页面检查"),new CoreWebView2EnvironmentOptions());
                folder=environment.UserDataFolder;await browser.EnsureCoreWebView2Async(environment);
                var core=browser.CoreWebView2;
                string html=CaptchaHtml(JsonSerializer.SerializeToElement(new{version=3,gt="local-fixture",challenge="local-fixture"}),"local-probe");
                ConfigureCaptchaPage(core,environment,html,"local-probe",value=>
                {
                    accepted++;
                    if(value.S("type")=="loaded")loaded=true;
                    if(value.S("type")=="ready"){ready=true;completion.TrySetResult(true);}
                    if(value.S("type")=="error"){error=true;completion.TrySetResult(true);}
                },_=>completion.TrySetResult(false),args=>
                {
                    if(args.Request.Uri=="https://static.geetest.com/static/js/gt.0.4.9.js"&&!failSdk)
                    {
                        sdkRequested=true;
                        string stub="window.initGeetest=(options,callback)=>callback({appendTo:selector=>document.querySelector(selector).textContent='本地测试组件',onReady:callback=>setTimeout(callback,10),onSuccess:callback=>{},onError:callback=>{}});";
                        if(hangSdk)stub=stub.Replace("onReady:callback=>setTimeout(callback,10)","onReady:callback=>{}");
                        var stream=new Windows.Storage.Streams.InMemoryRandomAccessStream();using var writer=new Windows.Storage.Streams.DataWriter(stream);writer.WriteString(stub);
                        writer.StoreAsync().AsTask().GetAwaiter().GetResult();writer.DetachStream();stream.Seek(0);
                        args.Response=environment.CreateWebResourceResponse(stream,200,"OK","Content-Type: application/javascript; charset=utf-8");return;
                    }
                    if(args.Request.Uri=="https://static.geetest.com/static/js/gt.0.4.9.js")sdkRequested=true;
                    if(Uri.TryCreate(args.Request.Uri,UriKind.Absolute,out var local)&&local.Scheme is "data" or "blob" or "about")return;
                    args.Response=environment.CreateWebResourceResponse(null,403,"Blocked","");
                });
                core.NavigationStarting+=(_,args)=>{if(args.Uri=="https://blocked.invalid/")navigationBlocked=args.Cancel;};
                core.NavigateToString(html);
            }
            catch(Exception ex){completion.TrySetException(new InvalidOperationException("本地页面检查未完成："+ex.GetType().Name));}
        };
        var shown=dialog.ShowAsync();
        try
        {
            bool received=await completion.Task.WaitAsync(TimeSpan.FromSeconds(30));
            var core=browser.CoreWebView2;
            string body=await core.ExecuteScriptAsync("document.body.innerText");
            int before=accepted;
            await core.ExecuteScriptAsync("window.chrome.webview.postMessage({type:'success',nonce:'wrong-nonce',proof:{}})");
            await Task.Delay(100);wrongNonceRejected=accepted==before;
            core.Navigate("https://blocked.invalid/");await Task.Delay(100);
            Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
            File.WriteAllText(destination,JsonSerializer.Serialize(new{webview_initialized=received,production_page_visible=(JsonSerializer.Deserialize<string>(body)??"").Contains("请完成本次"),sdk_request_intercepted=sdkRequested,expected_sdk_result=failSdk||hangSdk?error&&!ready:ready&&!error,page_loaded_message=loaded,wrong_nonce_rejected=wrongNonceRejected,external_navigation_blocked=navigationBlocked,data_folder_on_D=Path.GetPathRoot(folder)?.StartsWith("D:",StringComparison.OrdinalIgnoreCase)==true}));
        }
        finally{deadline.Cancel();dialog.Hide();await shown;browser.Close();}
    }
    static string CaptchaHtml(JsonElement config,string nonce)
    {
        string json=JsonSerializer.Serialize(config);string key=JsonSerializer.Serialize(nonce);
        return """
        <!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' https://*.geetest.com https://*.geevisit.com https://*.geetest.net; style-src 'unsafe-inline' https://*.geetest.com https://*.geevisit.com https://*.geetest.net; font-src data: https://*.geetest.com https://*.geevisit.com; worker-src blob:; img-src data: https://*.geetest.com https://*.geevisit.com https://*.geetest.net; connect-src https://*.geetest.com https://*.geevisit.com https://*.geetest.net; frame-src https://*.geetest.com https://*.geevisit.com https://*.geetest.net">
        <style>body{margin:0;padding:24px;font-family:'Microsoft YaHei',sans-serif;background:#f6f8fc;color:#243951}h3{font-size:18px}#captcha{margin-top:24px}#status{font-size:14px;margin:12px 0}</style></head><body>
        <h3>请完成本次米游社验证码</h3><div id="status">正在加载官方验证码组件……</div><div id="captcha"></div>
        <script>
        const cfg=CONFIG_JSON,nonce=NONCE_JSON;
        let done=false,ready=false,failed=false;
        function post(type,proof){window.chrome.webview.postMessage({type,nonce,proof})}
        const deadline=setTimeout(error,20000);
        function error(){if(done||failed||ready)return;failed=true;clearTimeout(deadline);document.getElementById('status').textContent='验证码加载未完成，请检查网络后取消并重试';post('error')}
        post('loaded');
        const sdk=document.createElement('script');sdk.src=cfg.version===4?'https://static.geetest.com/v4/gt4.js':'https://static.geetest.com/static/js/gt.0.4.9.js';sdk.onerror=error;
        sdk.onload=()=>{if(failed)return;try{
            const options=cfg.version===4?{captchaId:cfg.gt,riskType:cfg.risk_type,product:'popup',lang:'zho',https:true,protocol:'https'}:{gt:cfg.gt,challenge:cfg.challenge,offline:cfg.offline??false,new_captcha:cfg.new_captcha??true,product:'popup',width:'300px',https:true};
            const init=cfg.version===4?window.initGeetest4:window.initGeetest;if(typeof init!=='function'){error();return}
            init(options,obj=>{if(failed)return;obj.appendTo('#captcha');
                obj.onReady(()=>{ready=true;clearTimeout(deadline);document.getElementById('status').textContent='点击验证码按钮，亲自完成验证';post('ready')});
                obj.onSuccess(async()=>{if(done)return;try{const proof=await obj.getValidate();if(!proof){ready=false;error();return}done=true;clearTimeout(deadline);document.getElementById('status').textContent='已完成，正在提交本次验证';post('success',proof)}catch(_){ready=false;error()}});
                if(obj.onError)obj.onError(()=>{ready=false;error()});
            });
        }catch(_){error()}};
        document.head.appendChild(sdk);
        </script></body></html>
        """.Replace("CONFIG_JSON",json).Replace("NONCE_JSON",key);
    }
}
