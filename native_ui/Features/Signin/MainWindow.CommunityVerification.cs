using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async void CommunityVerify_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        var start=await Rpc("community_verify_start");
        string nonce=start.S("nonce"),url=start.S("url");bool closed=false,accepted=false;
        var message=new TextBlock{Text="请在浏览器亲自完成本次社区签到验证码。验证通过后，再点击“一键社区签到”。",TextWrapping=TextWrapping.Wrap,MaxWidth=500};
        var reopen=new Button{Content="打开验证码页面"};reopen.Click+=(_,_)=>Open(url);
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="验证社区签到",CloseButtonText="取消",Content=new StackPanel{Spacing=16,Children={message,reopen}}};
        qrOpen=true;Buttons();dialog.Closing+=(_,_)=>closed=true;var show=dialog.ShowAsync();
        try
        {
            Open(url);
            for(int i=0;i<300&&!closed;i++)
            {
                await Task.Delay(1000);if(closed)break;
                var value=await Rpc("community_verify_status",new{nonce});if(closed)break;
                if(value.S("status")=="accepted"){accepted=true;dialog.Hide();break;}
                if(value.S("status") is "failed" or "expired")
                {message.Text=value.S("message");if(string.IsNullOrEmpty(message.Text))message.Text="社区验证码已过期，请取消后重新打开。";break;}
                if(value.S("status")=="submitting")message.Text="验证码已完成，正在等待米游社校验……";
            }
            if(!accepted&&!closed&&message.Text.StartsWith("请在浏览器"))message.Text="等待社区验证码已超时，请取消后重新打开。";
        }
        catch(Exception ex){if(!closed)message.Text=ex.Message;}
        finally
        {
            await show;
            try{await Rpc("community_verify_cancel",new{nonce,keep_accepted=accepted});}finally{qrOpen=false;Buttons();}
        }
        if(accepted)ShowNotice("社区验证码已通过，请在 5 分钟内点击“一键社区签到”。");
    });
}
