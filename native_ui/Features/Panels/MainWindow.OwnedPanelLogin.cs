using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async void PanelOwnedLogin_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        if(PanelOwnRoles.SelectedItem is not BattleRole role)return;
        string uid=role.Uid,nonce="";bool canceled=false,accepted=false;
        var image=new Image{Width=260,Height=260,Stretch=Stretch.Uniform};
        var message=new TextBlock{Text="正在生成米游社授权二维码……",TextWrapping=TextWrapping.Wrap};
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="授权完整角色查询",CloseButtonText="取消",Content=new StackPanel{Spacing=14,Children={image,message,new TextBlock{Text="请用软件当前登录的米游社账号扫码确认。此授权用于读取全部角色，在本机加密保存。",TextWrapping=TextWrapping.Wrap}}}};
        qrOpen=true;Buttons();dialog.Closing+=(_,_)=>canceled=true;var show=dialog.ShowAsync();
        try
        {
            var start=await Rpc("panel_owned_login_start",new{uid});nonce=start.S("nonce");
            if(!canceled){image.Source=Picture(start.S("image"));message.Text="请使用当前米游社账号扫码，并在手机确认授权。";}
            for(int i=0;i<90&&!canceled;i++)
            {
                await Task.Delay(2000);if(canceled)break;
                var result=await Rpc("panel_owned_login_query",new{uid,nonce});if(canceled)break;
                if(result.S("status")=="Confirmed"){accepted=true;dialog.Hide();break;}
                message.Text=result.S("status")=="Scanned"?"已扫码，请在手机确认。":"等待米游社 App 扫码确认。";
            }
            if(!accepted&&!canceled)message.Text="二维码已过期，请关闭后重新授权。";
        }
        catch(Exception ex){if(!canceled)message.Text=ex.Message;}
        finally
        {
            await show;
            try{await Rpc("panel_owned_login_cancel",new{nonce});}finally{qrOpen=false;Buttons();}
        }
        if(accepted)
        {
            panelRendering=true;PanelSource.SelectedIndex=1;PanelUid.Text=uid;panelRendering=false;
            await FetchOwnedPanel(uid);
        }
    });
}
