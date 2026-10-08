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
        BotStopButton.IsEnabled=idle&&botRunning;
        BotAllowButton.IsEnabled=BotDenyButton.IsEnabled=idle&&BotGroups.SelectedItem is BotGroup;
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
        if(botInitial){BotAppId.Text=value.S("app_id");BotRemember.IsChecked=value.B("remember");botInitial=false;}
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
    async void BotStart_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await SaveBot();RenderBot(await Rpc("bot_start"));botTimer.Start();});
    async void BotStop_Click(object sender,RoutedEventArgs e)=>await Run(async()=>RenderBot(await Rpc("bot_stop")));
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
}
