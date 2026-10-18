using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;

namespace GenshinAssistant;
public sealed partial class MainWindow
{
    sealed record ResinRole(string Uid,string Region,string Label){public override string ToString()=>Label;}
    readonly DispatcherTimer resinTimer=new(){Interval=TimeSpan.FromMinutes(1)};
    string resinAccount="",resinRolesKey="";
    bool resinLoading,resinRendering,resinClosed,resinNeedsVerification;
    int resinVersion;
    DateTimeOffset resinAttempt=DateTimeOffset.MinValue;
    JsonElement? resinSnapshot;
    void ResinButtons()
    {
        if(ResinRefreshButton==null)return;
        ResinRoles.IsEnabled=ready&&loggedIn&&busy==0&&!qrOpen&&!resinLoading;
        ResinRefreshButton.IsEnabled=ResinRoles.IsEnabled&&ResinRoles.SelectedItem is ResinRole;
        ResinVerifyButton.Visibility=resinNeedsVerification?Visibility.Visible:Visibility.Collapsed;
        ResinVerifyButton.IsEnabled=ResinRefreshButton.IsEnabled&&resinNeedsVerification;
    }
    void InitializeResin()
    {
        resinTimer.Tick+=async(_,_)=>
        {
            if(resinClosed||page!="home")return;
            UpdateResinRecovery();
            if(DateTimeOffset.UtcNow-resinAttempt>=TimeSpan.FromMinutes(5))await LoadResin(false);
        };
        resinTimer.Start();_ = LoadResin(false);
    }
    void StopResin(){resinClosed=true;resinVersion++;resinTimer.Stop();}
    void ClearResin(string message)
    {
        resinSnapshot=null;ResinAmount.Text="— / —";ResinProgress.Visibility=Visibility.Collapsed;
        resinNeedsVerification=false;
        ResinRecoveryPanel.Visibility=Visibility.Collapsed;ResinMessage.Text=message;ResinUpdated.Text="";
        AutomationProperties.SetName(ResinAmount,"原粹树脂，尚无数据");
    }
    void ResinAccounts(JsonElement value)
    {
        string account=value.GetProperty("account").S("account_id");var roles=value.A("roles");
        string key=account+":"+string.Join("|",roles.Select(r=>r.S("uid")+r.S("region")+r.S("label")));
        if(key==resinRolesKey)return;
        string previous=account==resinAccount?(ResinRoles.SelectedItem as ResinRole)?.Uid??"":"";
        resinVersion++;resinAccount=account;resinRolesKey=key;resinRendering=true;
        var items=roles.Select(r=>new ResinRole(r.S("uid"),r.S("region"),r.S("label"))).ToArray();
        ResinRoles.ItemsSource=items;ResinRoles.SelectedItem=items.FirstOrDefault(r=>r.Uid==previous)??items.FirstOrDefault();
        resinRendering=false;
        ClearResin(string.IsNullOrEmpty(account)?"请先点击右上角头像登录米游社。":items.Length==0?"请先读取当前账号的原神角色。":"选择角色后读取树脂。" );
        ResinButtons();QueueResinRefresh();
    }
    void QueueResinRefresh()=>DispatcherQueue.TryEnqueue(async()=>await LoadResin(false));
    async Task LoadResin(bool force)
    {
        if(resinClosed||!ready||!loggedIn||busy>0||qrOpen||resinLoading||page!="home"||ResinRoles.SelectedItem is not ResinRole role)return;
        if(Environment.GetCommandLineArgs().Contains("--offline-preview"))return;
        resinLoading=true;int version=++resinVersion;string account=resinAccount;
        resinAttempt=DateTimeOffset.UtcNow;ResinMessage.Text="正在读取米游社便笺…";ResinButtons();
        try
        {
            var result=await Rpc("daily_note",new{uid=role.Uid,region=role.Region,force});
            if(resinClosed||version!=resinVersion||account!=resinAccount||(ResinRoles.SelectedItem as ResinRole)?.Uid!=role.Uid)return;
            if(result.B("available"))RenderResin(result);
            else{ResinFailure(result.S("message","便笺暂时无法读取，请稍后刷新。"));resinNeedsVerification=result.B("verification_required");}
        }
        catch(Exception ex){if(!resinClosed&&version==resinVersion)ResinFailure(ex.Message);}
        finally{resinLoading=false;ResinButtons();}
    }
    void ResinFailure(string message)
    {
        if(resinSnapshot==null)ClearResin(message);
        else{ResinMessage.Text=message+" 当前显示上次数据。";ResinUpdated.Text="上次"+ResinUpdated.Text.Replace("上次","");}
    }
    void RenderResin(JsonElement value)
    {
        resinSnapshot=value.Clone();ResinAmount.Text=value.S("current")+" / "+value.S("maximum");
        resinNeedsVerification=false;ResinButtons();
        double.TryParse(value.S("current"),out double current);double.TryParse(value.S("maximum"),out double maximum);
        ResinProgress.Value=maximum>0?Math.Clamp(current/maximum*100,0,100):0;ResinProgress.Visibility=Visibility.Visible;
        ResinRecoveryPanel.Visibility=Visibility.Visible;
        AutomationProperties.SetName(ResinAmount,"原粹树脂 "+ResinAmount.Text);
        ResinMessage.Text=value.B("full")?"树脂已回满。":"数据来自米游社，游戏内变化可能稍有延迟。";
        ResinUpdated.Text=long.TryParse(value.S("checked_at"),out long stamp)?"更新于 "+Beijing(stamp)+" · 米游社快照":"";
        UpdateResinRecovery();
    }
    static string Beijing(long stamp)=>DateTimeOffset.FromUnixTimeSeconds(stamp).ToOffset(TimeSpan.FromHours(8)).ToString("MM-dd HH:mm");
    void UpdateResinRecovery()
    {
        if(resinSnapshot is not JsonElement value)return;
        if(value.B("full")){ResinRemaining.Text="已回满";ResinFullAt.Text="—";return;}
        if(!long.TryParse(value.S("recovery_at"),out long at)){ResinRemaining.Text="待更新";ResinFullAt.Text="—";return;}
        long minutes=(long)Math.Ceiling(Math.Max(0,at-DateTimeOffset.UtcNow.ToUnixTimeSeconds())/60d);
        ResinRemaining.Text=minutes==0?"预计已满，请刷新":minutes>=60?$"{minutes/60}小时{minutes%60}分":$"{minutes}分钟";
        ResinFullAt.Text=Beijing(at);
    }
    async void ResinRefresh_Click(object sender,RoutedEventArgs e)=>await LoadResin(true);
    async void ResinVerify_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        if(ResinRoles.SelectedItem is not ResinRole role)return;
        var start=await Rpc("daily_note_verify_start",new{uid=role.Uid});string nonce=start.S("nonce"),url=start.S("url");
        bool closed=false,accepted=false,finished=false;
        var message=new TextBlock{Text="已在浏览器打开便笺验证码，请亲自完成。验证通过后继续读取当前角色树脂。",TextWrapping=TextWrapping.Wrap,MaxWidth=480};
        var reopen=new Button{Content="打开验证码页面"};reopen.Click+=(_,_)=>Open(url);
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="验证便笺查询",CloseButtonText="取消",Content=new StackPanel{Spacing=16,Children={message,reopen}}};
        qrOpen=true;Buttons();dialog.Closing+=(_,_)=>closed=true;var show=dialog.ShowAsync();
        try
        {
            Open(url);
            for(int i=0;i<300&&!closed;i++)
            {
                await Task.Delay(1000);if(closed)break;
                var value=await Rpc("daily_note_verify_status",new{uid=role.Uid,nonce});
                if(closed)break;
                if(value.S("status")=="accepted"){accepted=true;dialog.Hide();break;}
                if(ShowResinVerificationFailure(value,message,reopen,dialog)){finished=true;break;}
                if(value.S("status")=="submitting")message.Text="正在等待米游社确认验证码…";
            }
            if(!accepted&&!closed&&!finished)
                ShowResinVerificationFailure(JsonSerializer.SerializeToElement(new{status="expired"}),message,reopen,dialog);
        }
        catch(Exception ex){if(!closed)message.Text=ex.Message;}
        finally
        {
            await show;
            try{await Rpc("daily_note_verify_cancel",new{nonce,keep_accepted=accepted});}
            finally{qrOpen=false;Buttons();}
        }
        if(accepted)await LoadResin(true);
    });
    static bool ShowResinVerificationFailure(JsonElement value,TextBlock message,Button reopen,ContentDialog dialog)
    {
        string status=value.S("status");if(status is not ("failed" or "expired"))return false;
        string detail=value.S("message");
        if(string.IsNullOrWhiteSpace(detail))detail=status=="expired"?"本次验证码已过期。":"米游社未接受本次验证。";
        message.Text=detail+"\n请关闭本窗口，再点击“验证便笺查询”获取新验证码。";
        reopen.IsEnabled=false;dialog.CloseButtonText="关闭";return true;
    }
    async void ResinRoles_Changed(object sender,SelectionChangedEventArgs e)
    {
        if(resinRendering||ResinAmount==null)return;
        resinVersion++;ClearResin("正在切换角色…");await LoadResin(false);
    }
}
