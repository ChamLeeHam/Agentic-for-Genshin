using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using System.Text.Json;
using System.Text.Json.Nodes;
using Windows.Graphics;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async Task ProbeControlGlass(string path)
    {
        if(loggedIn)throw new InvalidOperationException("Control glass probe requires isolated offline data.");
        var actual=state.Clone();var fake=JsonNode.Parse(state.GetRawText())!.AsObject();
        fake["account"]=JsonSerializer.SerializeToNode(new{logged_in=true,account_id="control-fixture",nickname="测试旅行者",avatar=""});
        fake["roles"]=JsonSerializer.SerializeToNode(new[]{new{uid="123456789",region="cn_gf01",label="旅行者 · 123456789"},new{uid="234567890",region="cn_gf01",label="另一个用于检验长昵称与角色选择的旅行者 · 234567890"}});
        Render(JsonDocument.Parse(fake.ToJsonString()).RootElement.Clone());Navigate("home");AppWindow.Resize(new SizeInt32(1520,960));await Task.Delay(300);SizeHome();HomePage.ChangeView(null,0,null);
        bool materials=GameSignButton.Background is LinearGradientBrush&&ReadRolesButton.Background is LinearGradientBrush&&GameRoles.Background is LinearGradientBrush&&AiBaseUrl.Background is LinearGradientBrush;
        bool translucent=ControlGlassHasTransparency();
        bool hover=VisualStateManager.GoToState(GameSignButton,"PointerOver",false);
        bool pressed=VisualStateManager.GoToState(GameSignButton,"Pressed",false);
        VisualStateManager.GoToState(GameSignButton,"Normal",false);
        GameRoles.IsDropDownOpen=true;await Task.Delay(120);bool dropdown=GameRoles.IsDropDownOpen;
        GameRoles.SelectedIndex=2;GameRoles.IsDropDownOpen=false;bool selected=GameRoles.SelectedIndex==2;
        bool focused=GameRoles.Focus(FocusState.Keyboard)&&GameRoles.FocusState==FocusState.Keyboard;
        HomePage.ChangeView(null,0,null);StatusText.Text="离线玻璃控件检查 · 演示数据";await Task.Delay(180);await Capture(path+".light.png");
        theme="dark";ApplyTheme();await Task.Delay(180);await Capture(path+".dark.png");
        GlassChoice.IsOn=false;bool solid=ControlGlassIsSolid();
        GlassChoice.IsOn=true;bool restored=ControlGlassHasTransparency();
        GameSignButton.IsEnabled=false;bool disabled=!GameSignButton.IsEnabled;
        Render(actual);theme="light";ApplyTheme();
        bool passed=materials&&translucent&&hover&&pressed&&dropdown&&selected&&focused&&solid&&restored&&disabled;
        File.WriteAllText(path,JsonSerializer.Serialize(new{passed,materials,translucent,hover,pressed,dropdown,selected,focused,solid,restored,disabled,real_sign_requests=0,real_qq_sends=0,real_model_calls=0},new JsonSerializerOptions{WriteIndented=true}));
        if(!passed)throw new InvalidOperationException("Control glass probe failed.");
    }
}
