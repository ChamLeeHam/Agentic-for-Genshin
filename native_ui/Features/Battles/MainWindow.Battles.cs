using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    sealed record BattleRole(string Uid,string Label){public override string ToString()=>Label;}
    bool battleRendering;
    bool battleNeedsVerification;
    string battleOwner="",battleImage="";
    string BattleKind=>(BattleKindChoice.SelectedItem as ComboBoxItem)?.Tag?.ToString()??"onslaught";
    object BattleParams()=>new{uid=(BattleRoles.SelectedItem as BattleRole)?.Uid??"",kind=BattleKind,
        phase=(BattlePhase.SelectedItem as ComboBoxItem)?.Tag?.ToString()??"current",mode=(BattleMode.SelectedItem as ComboBoxItem)?.Tag?.ToString()??"single"};
    void BattleButtons()
    {
        if(BattleFetchButton==null)return;bool idle=ready&&busy==0&&!qrOpen;bool available=BattleKind!="abyss";
        BattleFetchButton.IsEnabled=available&&idle&&loggedIn&&BattleRoles.SelectedItem is BattleRole;
        BattleVerifyButton.Visibility=available&&battleNeedsVerification?Visibility.Visible:Visibility.Collapsed;
        BattleVerifyButton.IsEnabled=available&&idle&&loggedIn&&BattleRoles.SelectedItem is BattleRole;
        BattleReadRoles.IsEnabled=idle&&loggedIn;BattleSaveButton.IsEnabled=idle&&loggedIn&&battleImage!="";
        BattleMode.Visibility=BattleKind=="onslaught"?Visibility.Visible:Visibility.Collapsed;
    }
    void BattleAccounts(JsonElement value)
    {
        if(BattleRoles==null)return;battleRendering=true;
        try
        {
            string owner=value.GetProperty("account").S("account_id");string selected=(BattleRoles.SelectedItem as BattleRole)?.Uid??"";
            if(owner!=battleOwner){ClearBattle();battleOwner=owner;selected="";}
            var roles=value.A("roles").Select(r=>new BattleRole(r.S("uid"),r.S("label"))).ToArray();
            var chosen=roles.FirstOrDefault(r=>r.Uid==selected)??roles.FirstOrDefault();
            if((chosen?.Uid??"")!=selected)ClearBattle();
            BattleRoles.ItemsSource=roles;BattleRoles.SelectedItem=chosen;
            if(!loggedIn)ClearBattle();
        }
        finally{battleRendering=false;BattleButtons();}
    }
    void ClearBattle()
    {
        battleImage="";battleNeedsVerification=false;BattlePicture.Source=null;BattleMessage.Text="选择原神角色和战绩，点击获取图片。";BattleEmpty.Visibility=Visibility.Visible;
    }
    void RenderBattle(JsonElement value)
    {
        battleImage=value.S("image");BattlePicture.Source=Picture(battleImage);BattleEmpty.Visibility=battleImage==""?Visibility.Visible:Visibility.Collapsed;
        if(value.TryGetProperty("report",out var report)&&report.ValueKind==JsonValueKind.Object&&report.S("title")!="")
            BattleMessage.Text=report.S("title")+" · UID "+report.S("uid")+" · "+report.S("period")+" · "+report.S("dates")+"\n"+(value.B("cached")?"已保存图片 · ":"已获取 · ")+report.S("fetched_at").Replace("T"," ").Split('+')[0]+(report.S("empty")==""?"":" · "+report.S("empty"));
        else BattleMessage.Text=loggedIn?"尚未保存这项战绩，点击获取图片。":"请先通过右上角头像扫码登录。";
        BattleButtons();
    }
    async Task LoadBattle()
    {
        ClearBattle();if(BattleKind=="abyss"){BattleMessage.Text="深境螺旋暂不可用，请选择幽境危战或幻想真境剧诗。";return;}
        if(BattleRoles.SelectedItem is not BattleRole||!loggedIn)return;
        RenderBattle(await Rpc("battle_view",BattleParams()));
    }
    async void BattleChoice_Changed(object sender,SelectionChangedEventArgs e)
    {
        if(battleRendering||!ready)return;ClearBattle();BattleButtons();
        if(page=="battles"&&busy==0)await Run(LoadBattle);
    }
    async void BattleRoles_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await Rpc("roles_refresh");await LoadBattle();});
    async void BattleFetch_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        if(BattleKind=="abyss")return;
        ClearBattle();BattleMessage.Text="正在读取米游社战绩并生成图片……";
        try{RenderBattle(await Rpc("battle_fetch",BattleParams()));}
        catch(NativeRequestException ex) when(ex.Status=="需验证")
        {
            battleNeedsVerification=true;BattleButtons();BattleMessage.Text="这次电脑端查询需要人工验证。手机 App 能查看战绩，也需要在此完成本次验证。";
            ShowNotice(ex.Message,InfoBarSeverity.Warning);
        }
        catch{BattleMessage.Text="获取未完成，请查看上方提示后重试。";throw;}
    });
    async void BattleSave_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        string uid=(BattleRoles.SelectedItem as BattleRole)?.Uid??"";
        var files=NativeFiles.Pick(Handle,save:true,suggested:$"原神战绩_{BattleKind}_{uid}.png",kind:"battle");if(files.Length==0)return;
        var parameters=JsonSerializer.SerializeToElement(BattleParams());var result=await Rpc("battle_export",new{uid,kind=BattleKind,phase=parameters.S("phase"),mode=parameters.S("mode"),path=files[0]},true);
        ShowNotice("已保存图片："+result.S("path"),InfoBarSeverity.Success);
    });
}
