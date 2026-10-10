using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    readonly DispatcherTimer botTimer=new(){Interval=TimeSpan.FromSeconds(3)};
    bool botLoading,botRunning,botInitial=true;
    string botLogText="";
    sealed record BotGroup(string Id,string Label,bool Allowed){public override string ToString()=>Label;}
    void BotButtons()
    {
        if(BotStartButton==null)return;
        bool idle=ready&&busy==0&&!qrOpen;
        BotStartButton.IsEnabled=BotSaveButton.IsEnabled=BotForgetButton.IsEnabled=idle&&!botRunning;
        BotStopButton.IsEnabled=ready&&botRunning;
        BotAllowButton.IsEnabled=BotDenyButton.IsEnabled=idle&&BotGroups.SelectedItem is BotGroup;
        BotPanelSaveButton.IsEnabled=BotPanelOrigin.IsEnabled=BotPanelPort.IsEnabled=BotPanelEnabled.IsEnabled=idle&&!botRunning;
    }
    async Task LoadBot()
    {
        if(botLoading||client==null)return;botLoading=true;
        try {RenderBot(await Rpc("bot_status"));}
        finally {botLoading=false;}
    }
    void RenderBot(JsonElement value)
    {
        botRunning=value.B("running");BotStatus.Text=value.S("status")+" · 收到消息 "+value.S("message_events","0")+" · @消息 "+value.S("mention_events","0")+" · 心跳确认 "+value.S("heartbeat_acks","0")+" · 处理中 "+value.S("processing","0")+" · 排队 "+value.S("queued","0")+" / "+value.S("queue_capacity","256");
        if(botInitial){BotAppId.Text=value.S("app_id");BotRemember.IsChecked=value.B("remember");var settings=value.GetProperty("panel_verification");BotPanelOrigin.Text=settings.S("origin");BotPanelPort.Value=settings.GetProperty("port").GetInt32();BotPanelEnabled.IsChecked=settings.B("enabled");botInitial=false;}
        var verification=value.GetProperty("panel_verification");BotPanelStatus.Text=verification.B("running")?"本机验证入口已启动；公网访问取决于 HTTPS 反向代理配置。":verification.B("enabled")?"已保存验证配置，启动机器人后监听本机端口。":"公网验证未启用；需要验证码的群查询会提示部署。";
        BotSecret.Header=value.B("saved")?"AppSecret（已保存；留空沿用）":"AppSecret（机器人密钥）";
        string chosen=(BotGroups.SelectedItem as BotGroup)?.Id??"";
        var groups=value.A("groups").Select(g=>new BotGroup(g.S("id"),g.S("label"),g.B("allowed"))).ToArray();
        BotGroups.ItemsSource=groups;BotGroups.SelectedItem=groups.FirstOrDefault(g=>g.Id==chosen)??groups.FirstOrDefault();
        string logs=string.Join("\n",value.A("logs").Select(v=>v.GetString()));
        if(logs!=botLogText){BotLog.Text=logs;botLogText=logs;}
        BotButtons();
    }
    async Task SaveBot()
    {
        RenderBot(await Rpc("bot_configure",new{app_id=BotAppId.Text,secret=BotSecret.Password,remember=BotRemember.IsChecked==true},true));
        BotSecret.Password="";
    }
    async void BotSave_Click(object sender,RoutedEventArgs e)=>await Run(SaveBot);
    async void BotPanelSave_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        await Rpc("bot_panel_configure",new{origin=BotPanelOrigin.Text,port=(int)BotPanelPort.Value,enabled=BotPanelEnabled.IsChecked==true},true);
        await LoadBot();ShowNotice("已保存米游社公网验证配置。",InfoBarSeverity.Success);
    });
    async void BotStart_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await SaveBot();RenderBot(await Rpc("bot_start"));botTimer.Start();});
    async void BotStop_Click(object sender,RoutedEventArgs e)
    {
        try{RenderBot(await Rpc("bot_stop"));}catch(Exception ex){ShowNotice(ex.Message,InfoBarSeverity.Error);}
    }
    async void BotRefresh_Click(object sender,RoutedEventArgs e)=>await Run(LoadBot);
    async void BotAllow_Click(object sender,RoutedEventArgs e)=>await SetBotGroup(true);
    async void BotDeny_Click(object sender,RoutedEventArgs e)=>await SetBotGroup(false);
    async Task SetBotGroup(bool allowed)=>await Run(async()=>
    {
        if(BotGroups.SelectedItem is BotGroup group)RenderBot(await Rpc("bot_group",new{group=group.Id,allowed},true));
    });
    void BotGroup_Changed(object sender,SelectionChangedEventArgs e)=>BotButtons();
    async void BotForget_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        var confirm=new ContentDialog{XamlRoot=Root.XamlRoot,Title="清除机器人凭据？",Content="下次启动需要重新填写 AppID 和 AppSecret。成员授权和抽卡历史保留。",PrimaryButtonText="清除凭据",CloseButtonText="取消"};
        if(await confirm.ShowAsync()!=ContentDialogResult.Primary)return;
        RenderBot(await Rpc("bot_forget",mutation:true));BotAppId.Text="";BotSecret.Password="";
    });
    async Task ProbeBotPanelUI(string destination)
    {
        // Run only against a clean offline fixture; never starts QQ or TLS.
        Navigate("bot");await LoadBot();
        var initial=await Rpc("bot_status");
        bool defaultsOff=!initial.GetProperty("panel_verification").B("enabled")&&!initial.GetProperty("panel_verification").B("running");
        bool editable=BotPanelSaveButton.IsEnabled&&BotPanelOrigin.IsEnabled&&BotPanelPort.IsEnabled;
        BotPanelOrigin.Text="https://verify.example.test";BotPanelPort.Value=18731;BotPanelEnabled.IsChecked=false;
        await Rpc("bot_panel_configure",new{origin=BotPanelOrigin.Text,port=(int)BotPanelPort.Value,enabled=false},true);
        var saved=(await Rpc("bot_status")).GetProperty("panel_verification");
        bool persisted=saved.S("origin")==BotPanelOrigin.Text&&saved.GetProperty("port").GetInt32()==18731&&!saved.B("enabled")&&!saved.B("running");
        botRunning=true;BotButtons();bool disabledWhenRunning=!BotPanelSaveButton.IsEnabled&&!BotPanelOrigin.IsEnabled&&!BotPanelPort.IsEnabled;
        botRunning=false;BotButtons();
        await Rpc("bot_panel_configure",new{origin="",port=18731,enabled=false},true);await LoadBot();
        File.WriteAllText(destination,JsonSerializer.Serialize(new{defaultsOff,editable,persisted,disabledWhenRunning,no_qq_connection=true,no_public_listener=true}));
        if(!(defaultsOff&&editable&&persisted&&disabledWhenRunning))throw new InvalidOperationException("QQ owned panel UI probe failed.");
    }
}
