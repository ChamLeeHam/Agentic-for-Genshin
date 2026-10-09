using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async void PanelOwnedVerify_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        string uid=PanelUid.Text.Trim();var start=await Rpc("panel_owned_verify_start",new{uid});
        string nonce=start.S("nonce"),url=start.S("url");bool closed=false,accepted=false;
        var message=new TextBlock{Text="已在浏览器打开本次验证码。请亲自完成验证，程序将等待米游社接受后继续获取角色。",TextWrapping=TextWrapping.Wrap,MaxWidth=500};
        var reopen=new Button{Content="打开验证码页面"};reopen.Click+=(_,_)=>Open(url);
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="验证米游社角色查询",CloseButtonText="取消",Content=new StackPanel{Spacing=16,Children={message,reopen,new TextBlock{Text="验证码页面仅接收公开验证参数，登录 Cookie 保留在软件中。",TextWrapping=TextWrapping.Wrap}}}};
        qrOpen=true;Buttons();dialog.Closing+=(_,_)=>closed=true;var show=dialog.ShowAsync();
        try
        {
            Open(url);
            for(int i=0;i<300&&!closed;i++)
            {
                await Task.Delay(1000);if(closed)break;
                var value=await Rpc("panel_owned_verify_status",new{uid,nonce});if(closed)break;
                if(value.S("status")=="accepted"){accepted=true;dialog.Hide();break;}
                if(value.S("status") is "failed" or "expired")
                {message.Text=value.S("message", "验证码已过期，请取消后重新打开。");if(string.IsNullOrEmpty(message.Text))message.Text="验证码已过期，请取消后重新打开。";break;}
                if(value.S("status")=="submitting")message.Text="验证码已完成，正在等待米游社校验……";
            }
            if(!accepted&&!closed&&message.Text.StartsWith("已在浏览器"))message.Text="等待验证码已超时，请取消后重新打开。";
        }
        catch(Exception ex){if(!closed)message.Text=ex.Message;}
        finally
        {
            await show;
            try{await Rpc("panel_owned_verify_cancel");}finally{qrOpen=false;Buttons();}
        }
        if(accepted)
        {
            PanelMessage.Text="米游社已接受验证码，正在获取全部角色……";
            await FetchOwnedPanel(uid);
        }
    });
}
