using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;
using System.Text.Json.Nodes;
using Windows.Foundation;
using Windows.Graphics;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async Task ProbeDesktopLayout(string path)
    {
        if(loggedIn)throw new InvalidOperationException("Layout probe requires isolated offline data.");
        var actual=state.Clone();var fake=JsonNode.Parse(state.GetRawText())!.AsObject();
        fake["account"]=JsonSerializer.SerializeToNode(new{logged_in=true,account_id="layout-fixture",nickname="测试旅行者",avatar=""});
        fake["roles"]=JsonSerializer.SerializeToNode(new[]{new{uid="123456789",region="cn_gf01",label="旅行者 · 123456789"}});
        fake["results"]=JsonSerializer.SerializeToNode(new[]{new{kind="游戏签到",target="旅行者 · 123456789",status="演示",detail="离线界面样例，没有执行签到"}});
        Render(JsonDocument.Parse(fake.ToJsonString()).RootElement.Clone());
        var snapshot=JsonSerializer.SerializeToElement(new{available=true,current=76,maximum=200,full=false,checked_at=DateTimeOffset.UtcNow.ToUnixTimeSeconds(),recovery_at=DateTimeOffset.UtcNow.AddHours(8).AddMinutes(20).ToUnixTimeSeconds()});
        RenderResin(snapshot);
        Rect Bounds(FrameworkElement element)=>element.TransformToVisual(HomeBodyGrid).TransformBounds(new Rect(0,0,element.ActualWidth,element.ActualHeight));
        var views=new List<object>();bool checks=true;
        async Task View(string label,int width,int height,string appearance)
        {
            theme=appearance;ApplyTheme();Navigate("home");AppWindow.Resize(new SizeInt32(width,height));
            await Task.Delay(450);SizeHome();HomePage.ChangeView(null,0,null);Root.UpdateLayout();await Task.Delay(200);
            StatusText.Text="离线界面检查 · 演示数据";
            var actions=Bounds(HomeCardsGrid);var sidebar=Bounds(HomeSidebar);var news=Bounds(HomeNewsCard);
            bool wide=HomeDashboard.Width>=900;
            bool ordered=wide?sidebar.Left>=actions.Right+12&&news.Top>=actions.Bottom+12:sidebar.Top>=actions.Bottom+12&&news.Top>=sidebar.Bottom+12;
            bool contained=actions.Right<=HomeDashboard.Width+1&&sidebar.Right<=HomeDashboard.Width+1&&news.Right<=HomeDashboard.Width+1;
            bool readable=HomeGameCard.ActualWidth>=240&&HomeCommunityCard.ActualWidth>=240&&HomeResinCard.ActualWidth>=240;
            checks&=ordered&&contained&&readable;
            views.Add(new{label,width,height,root_width=Root.ActualWidth,content_width=HomeDashboard.Width,wide,ordered,contained,readable});
            await Capture(path+"."+label+".png");
        }
        await View("wide-light",1760,1000,"light");
        await View("wide-dark",1760,1000,"dark");
        await View("medium",1440,960,"light");
        await View("narrow",960,960,"light");
        HomePage.ChangeView(null,HomeSidebar.TransformToVisual(HomeDashboard).TransformPoint(new Windows.Foundation.Point()).Y,null);
        await Task.Delay(250);await Capture(path+".narrow-resin.png");
        Render(actual);bool cleared=ResinAmount.Text=="— / —"&&HomeSignResultsCard.Visibility==Visibility.Collapsed;
        AppWindow.Resize(new SizeInt32(1520,960));await Task.Delay(350);SizeHome();
        // Only read isolated configuration; no bot start, sign-in, or provider request.
        Navigate("bot");await LoadBot();await Task.Delay(250);await Capture(path+".bot.png");
        Navigate("ai");await LoadAi();await Task.Delay(250);await Capture(path+".ai.png");
        var homeItem=Navigation.MenuItems.OfType<NavigationViewItem>().First(value=>value.Tag?.ToString()=="home");
        Navigation.SelectedItem=homeItem;await Task.Delay(250);
        bool navigation=page=="home"&&WorkspaceSectionName.Text=="首页签到";
        bool passed=checks&&cleared&&navigation;
        File.WriteAllText(path,JsonSerializer.Serialize(new{passed,views,cleared,navigation,real_model_calls=0,real_qq_sends=0,real_sign_requests=0},new JsonSerializerOptions{WriteIndented=true}));
        if(!passed)throw new InvalidOperationException("Desktop layout probe failed.");
    }
}
