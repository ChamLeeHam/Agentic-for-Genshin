using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;
using System.Text.Json.Nodes;
using Windows.Graphics;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async Task ProbeResinUI(string path)
    {
        if(loggedIn)throw new InvalidOperationException("Resin probe requires isolated offline data.");
        Navigate("home");AppWindow.Resize(new SizeInt32(1520,960));await Task.Delay(350);SizeHome();Root.UpdateLayout();
        bool empty=ResinAmount.Text=="— / —"&&!ResinRefreshButton.IsEnabled;
        var fake=JsonNode.Parse(state.GetRawText())!.AsObject();
        fake["account"]=JsonSerializer.SerializeToNode(new{logged_in=true,account_id="fixture-account",nickname="测试旅行者",avatar=""});
        fake["roles"]=JsonSerializer.SerializeToNode(new[]{new{uid="123456789",region="cn_gf01",label="旅行者 · 123456789"},new{uid="234567890",region="cn_gf01",label="另一角色 · 234567890"}});
        Render(JsonDocument.Parse(fake.ToJsonString()).RootElement.Clone());
        JsonElement Snapshot(int current)=>JsonSerializer.SerializeToElement(new{available=true,current,maximum=200,full=current>=200,checked_at=DateTimeOffset.UtcNow.ToUnixTimeSeconds(),recovery_at=DateTimeOffset.UtcNow.AddHours(8).AddMinutes(20).ToUnixTimeSeconds()});
        RenderResin(Snapshot(76));await Task.Delay(300);Root.UpdateLayout();
        bool wide=Grid.GetColumn(HomeSidebar)==1&&ResinAmount.Text=="76 / 200"&&ResinProgress.Visibility==Visibility.Visible;
        await Capture(path+".wide.png");
        ResinRoles.SelectedIndex=1;bool switched=ResinAmount.Text=="— / —";
        RenderResin(Snapshot(240));bool overflow=ResinAmount.Text=="240 / 200"&&ResinProgress.Value==100&&ResinRemaining.Text=="已回满";
        ResinFailure("网络暂时不可用。");bool stale=ResinMessage.Text.Contains("上次数据");
        var verificationMessage=new TextBlock();var reopen=new Button();var verificationDialog=new ContentDialog();
        bool verificationFailure=ShowResinVerificationFailure(JsonSerializer.SerializeToElement(new{status="failed",message="米游社验证码结果提交未完成（代码 10306）。"}),verificationMessage,reopen,verificationDialog)
            &&verificationMessage.Text.Contains("10306")&&verificationMessage.Text.Contains("新验证码")&&!reopen.IsEnabled&&verificationDialog.CloseButtonText=="关闭";
        bool verificationExpiry=ShowResinVerificationFailure(JsonSerializer.SerializeToElement(new{status="expired",message=""}),verificationMessage,reopen,verificationDialog)
            &&verificationMessage.Text.Contains("过期");
        bool verificationWaiting=!ShowResinVerificationFailure(JsonSerializer.SerializeToElement(new{status="waiting"}),verificationMessage,reopen,verificationDialog);
        AppWindow.Resize(new SizeInt32(960,920));await Task.Delay(350);SizeHome();Root.UpdateLayout();
        bool narrow=Grid.GetColumn(HomeSidebar)==0&&Grid.GetRow(HomeSidebar)==1&&Grid.GetRow(HomeCardsGrid)==0;
        HomePage.ChangeView(null,200,null);await Task.Delay(250);await Capture(path+".narrow.png");
        Render(await Rpc("state"));bool logoutClear=ResinAmount.Text=="— / —"&&ResinProgress.Visibility==Visibility.Collapsed;
        HomePage.ChangeView(null,0,null);await Task.Delay(200);await Capture(path+".empty.png");
        bool passed=empty&&wide&&switched&&overflow&&stale&&narrow&&logoutClear&&verificationFailure&&verificationExpiry&&verificationWaiting;
        File.WriteAllText(path,JsonSerializer.Serialize(new{passed,empty,wide,switched,overflow,stale,narrow,logoutClear,verificationFailure,verificationExpiry,verificationWaiting,real_network_calls=0,real_qq_sends=0}));
        if(!passed)throw new InvalidOperationException("Resin UI probe failed.");
    }
}
