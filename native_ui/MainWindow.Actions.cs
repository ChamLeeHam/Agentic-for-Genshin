using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using System.Diagnostics;
using System.Text.Json;
using Windows.ApplicationModel.DataTransfer;
using Windows.Storage;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async void Login_Click(object sender,RoutedEventArgs e)=>await Run(LoginDialog);
    async Task LoginDialog()
    {
        if(qrOpen||busy>0)return;qrOpen=true;Buttons();
        var image=new Image{Width=260,Height=260,Stretch=Stretch.Uniform};var text=new TextBlock{Text="正在获取二维码……",TextWrapping=TextWrapping.Wrap};
        var verify=new HyperlinkButton{Content="官方登录验证",HorizontalAlignment=HorizontalAlignment.Center};verify.Click+=(_,_)=>Open("https://user.mihoyo.com/");
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="扫码登录米游社",CloseButtonText="取消",Content=new StackPanel{Spacing=16,Children={image,text,new TextBlock{Text="使用米游社 App 扫码并确认。登录信息在本机加密保存。",TextWrapping=TextWrapping.Wrap},verify}}};
        bool canceled=false,accepted=false;int id=0;
        dialog.Closing+=(_,_)=>canceled=true;
        var show=dialog.ShowAsync();
        try
        {
            var start=await Rpc("qr_start");id=int.Parse(start.S("login_id"));if(!canceled){image.Source=Picture(start.S("image"));text.Text=start.S("status");}
            for(int i=0;i<90&&!canceled;i++)
            {
                await Task.Delay(2000);if(canceled)break;
                var response=await Rpc("qr_query",new{login_id=id});if(canceled)break;
                string status=response.S("status");
                if(status=="Confirmed"){await Rpc("qr_commit",new{login_id=id},true);if(canceled)break;accepted=true;dialog.Hide();break;}
                if(status is "Expired" or "Canceled"){text.Text="二维码已失效，请关闭后重新扫码。";break;}
                text.Text=status=="Scanned"?"已扫描，请在米游社 App 确认。":"请使用米游社 App 扫码确认。";
            }
            if(!accepted&&!canceled)text.Text="二维码已失效，请关闭后重新扫码。";
        }
        catch(Exception ex){if(!canceled)text.Text=ex.Message;}
        finally
        {
            await show;
            try{if(id!=0)await Rpc("qr_cancel",new{login_id=id,rollback=!accepted});}finally{qrOpen=false;Buttons();}
        }
        if(accepted){await Rpc("profile_refresh");await Rpc("roles_refresh");}
    }
    async void Logout_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{if(busy==0){await Rpc("logout",mutation:true);ShowNotice("已退出登录。登录菜单可重新扫码。");}});
    async void ReadRoles_Click(object sender,RoutedEventArgs e)=>await Run(async()=>await Rpc("roles_refresh"));
    async void GameSign_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await Rpc("sign",new{kind="game",role_index=GameRoles.SelectedIndex-1},true);});
    async void CommunitySign_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await Rpc("sign",new{kind="community"},true);});
    static void Open(string url)=>Process.Start(new ProcessStartInfo(url){UseShellExecute=true});
    void OfficialGame_Click(object s,RoutedEventArgs e)=>Open("https://webstatic.mihoyo.com/bbs/event/signin-ys/index.html?act_id=e202009291139501");
    void OfficialCommunity_Click(object s,RoutedEventArgs e)=>Open("https://www.miyoushe.com/ys/");
    void TencentGuide_Click(object s,RoutedEventArgs e)=>Open("https://docs.qq.com/open/document/app/get_started.html");
    void DataFolder_Click(object s,RoutedEventArgs e)=>Open(DataDir);
    async void OpenBook_Click(object s,RoutedEventArgs e)=>await Run(async()=>{var paths=NativeFiles.Pick(Handle);if(paths.Length>0){await Rpc("open_book",new{path=paths[0]});Verified.IsChecked=false;}});
    async void BookContext_Changed(object s,SelectionChangedEventArgs e){if(!rendering&&ready&&BookSheets.SelectedItem!=null&&BookRoles.SelectedItem!=null)await SetContext();}
    async void BookRole_LostFocus(object s,RoutedEventArgs e){if(!rendering&&ready&&BookRoles.Text!=state.S("role"))await SetContext();}
    async Task SetContext()=>await Run(async()=>{await Rpc("context",new{sheet=BookSheets.SelectedItem?.ToString(),role=BookRoles.Text});Verified.IsChecked=false;});
    async void AddImages_Click(object s,RoutedEventArgs e)=>await Run(async()=>{var files=NativeFiles.Pick(Handle,true);if(files.Length>0){await Rpc("image_add",new{paths=files});Verified.IsChecked=false;}});
    async void RemoveImage_Click(object s,RoutedEventArgs e)=>await Run(async()=>{if(ImageFiles.SelectedIndex>=0)await Rpc("image_remove",new{index=ImageFiles.SelectedIndex});Verified.IsChecked=false;});
    string ExamplePath=>Asset("reference.jpg");
    async void Example_Click(object s,RoutedEventArgs e)=>await Run(async()=>{await Rpc("image_add",new{paths=new[]{ExamplePath}});Verified.IsChecked=false;});
    void Images_DragOver(object s,DragEventArgs e){if(e.DataView.Contains(StandardDataFormats.StorageItems)){e.AcceptedOperation=DataPackageOperation.Copy;e.DragUIOverride.Caption="拖入截图";}}
    async void Cards_Drop(object s,DragEventArgs e)=>await Run(async()=>{var files=await e.DataView.GetStorageItemsAsync();await Rpc("image_add",new{paths=files.OfType<StorageFile>().Select(v=>v.Path).ToArray()});Verified.IsChecked=false;});
    void Image_SelectionChanged(object s,SelectionChangedEventArgs e)
    {
        if(rendering)return;if(ImageFiles.SelectedItem is ImageItem image){CardImage.Source=Picture(image.Path);rendering=true;ImageStart.SelectedItem=image.Start;rendering=false;}
    }
    async void ImageStart_Changed(object s,SelectionChangedEventArgs e){if(!rendering&&ready&&ImageFiles.SelectedIndex>=0&&ImageStart.SelectedItem!=null)await Run(async()=>{await Rpc("image_start",new{index=ImageFiles.SelectedIndex,start=ImageStart.SelectedItem.ToString()});Verified.IsChecked=false;});}
    async void Recognize_Click(object s,RoutedEventArgs e)=>await Run(async()=>{await Rpc("recognize");Verified.IsChecked=false;var warnings=state.A("warnings");if(warnings.Length>0)ShowNotice(string.Join("；",warnings.Select(v=>v.ToString())),InfoBarSeverity.Warning);});
    async void CardApply_Click(object s,RoutedEventArgs e){if((s as CheckBox)?.DataContext is CardRow row)await Run(async()=>{await Rpc("row_toggle",new{name=row.Name,apply=((CheckBox)s).IsChecked==true});});}
    async void ApplyQuantity_Click(object s,RoutedEventArgs e)=>await Run(async()=>{if(CardRows.SelectedItem is not CardRow row)throw new InvalidOperationException("请先选择一张圣牌。");await Rpc("row_edit",new{name=row.Name,quantity=ManualQuantity.Text});});
    async void KeepQuantity_Click(object s,RoutedEventArgs e)=>await Run(async()=>{if(CardRows.SelectedItem is CardRow row)await Rpc("row_toggle",new{name=row.Name,apply=false});});
    async void Card_SelectionChanged(object s,SelectionChangedEventArgs e)
    {
        if(rendering||CardRows.SelectedItem is not CardRow row)return;ManualQuantity.Text=row.NewText;
        await Run(async()=>{var highlight=await Rpc("highlight",new{name=row.Name,path=(ImageFiles.SelectedItem as ImageItem)?.Path});SetHighlight(highlight,CardImage,CardImageScroll);});
    }
    static void SetHighlight(JsonElement value,Image image,ScrollViewer scroll)
    {
        double.TryParse(value.S("scroll"),out var ratio);
        image.ImageOpened+=Once;image.Source=Picture(value.S("image"));
        void Once(object s,RoutedEventArgs e){image.ImageOpened-=Once;scroll.ChangeView(null,Math.Clamp(ratio,0,1)*scroll.ScrollableHeight,null);}
    }
    static void ClipboardText(string value){var data=new DataPackage();data.SetText(value);Clipboard.SetContent(data);}
    void CopyUid_Click(object s,RoutedEventArgs e){string uid=state.S("uid");if(uid!=""){ClipboardText(uid);ShowNotice("UID 已复制。");}}
    object SaveFlags()=>new{verified=Verified.IsChecked==true,full=FullInventory.IsChecked==true,write_uid=WriteUid.IsChecked==true};
    async void SaveCards_Click(object s,RoutedEventArgs e)=>await Run(async()=>
    {
        if(state.B("online")){await OnlineDialog();return;}
        string destination=state.S("book");if(OverwriteBook.IsChecked!=true){var selected=NativeFiles.Pick(Handle,save:true,suggested:Path.GetFileNameWithoutExtension(destination)+"_更新.xlsx");if(selected.Length==0)return;destination=selected[0];}
        await Rpc("save_local",new{verified=Verified.IsChecked==true,full=FullInventory.IsChecked==true,write_uid=WriteUid.IsChecked==true,destination},true);Verified.IsChecked=false;ShowNotice("保存完成，已有数量已替换；未拥有的单元格留空。",InfoBarSeverity.Success);
    });
    async void AddHeader_Click(object s,RoutedEventArgs e)=>await Run(async()=>
    {
        var targets=await Rpc("header_targets");var list=targets.EnumerateArray().ToArray();var name=new TextBox{Header="新增列名 / 角色"};var selector=new ComboBox{Header="填写位置（优先已有空列）",HorizontalAlignment=HorizontalAlignment.Stretch,ItemsSource=list.Select(v=>v.S("title",v.S("column"))).ToArray(),SelectedIndex=0};
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="新增列名",PrimaryButtonText="添加",CloseButtonText="取消",DefaultButton=ContentDialogButton.Primary,Content=new StackPanel{Spacing=16,Children={name,selector,new TextBlock{Text="保留所在列的种类公式和表格格式。",TextWrapping=TextWrapping.Wrap}}}};
        if(await dialog.ShowAsync()!=ContentDialogResult.Primary)return;
        if(selector.SelectedIndex<0)throw new InvalidOperationException("没有可填写的位置。");
        await Rpc("header_add",new{name=name.Text,column=list[selector.SelectedIndex].GetProperty("column").Clone()},true);Verified.IsChecked=false;ShowNotice("列名已添加。",InfoBarSeverity.Success);
    });
    async void TestUpload_Click(object s,RoutedEventArgs e)=>await Run(async()=>{var files=NativeFiles.Pick(Handle,true);if(files.Length>0){testPath=files[0];TestImage.Source=Picture(testPath);await TestRun();}});
    async void TestExample_Click(object s,RoutedEventArgs e)=>await Run(async()=>{testPath=ExamplePath;TestImage.Source=Picture(testPath);await TestRun();});
    async void Test_Drop(object s,DragEventArgs e)=>await Run(async()=>{var files=await e.DataView.GetStorageItemsAsync();testPath=files.OfType<StorageFile>().FirstOrDefault()?.Path??"";if(testPath!=""){TestImage.Source=Picture(testPath);await TestRun();}});
    async void TestRun_Click(object s,RoutedEventArgs e)=>await Run(TestRun);
    async Task TestRun()
    {
        if(testPath=="")throw new InvalidOperationException("请上传或拖入一张测试图片。");
        var result=await Rpc("test_recognize",new{path=testPath,start=TestStart.SelectedItem?.ToString(),role=TestRole.Text});
        TestRows.ItemsSource=result.A("rows").Select(v=>new TestRecord(v.S("name"),v.S("status"),v.S("quantity"),v.S("note"))).ToArray();
        TestSummary.Text=result.S("role_check")+" · UID："+result.S("uid","未识别")+" · 仅测试，不写入表格";
    }
    async void TestRow_SelectionChanged(object s,SelectionChangedEventArgs e){if(TestRows.SelectedItem is TestRecord row)await Run(async()=>SetHighlight(await Rpc("highlight",new{name=row.Name,test=true}),TestImage,TestImageScroll));}
    async void TencentConnect_Click(object s,RoutedEventArgs e)=>await Run(async()=>{await Rpc("qq_connect",new{client_id=ClientId.Text,open_id=OpenId.Text,access_token=AccessToken.Password,link=TencentLink.Text,remember=RememberTencent.IsChecked==true});AccessToken.Password="";});
    async void TencentLoad_Click(object s,RoutedEventArgs e)=>await Run(async()=>{if(TencentSheets.SelectedItem==null)throw new InvalidOperationException("请连接并选择工作表。");await Rpc("qq_load",new{sheet=TencentSheets.SelectedItem.ToString()});Navigate("cards");Verified.IsChecked=false;});
    async void TencentForget_Click(object s,RoutedEventArgs e)=>await Run(async()=>{await Rpc("qq_forget",mutation:true);AccessToken.Password="";ClientId.Text="";OpenId.Text="";TencentLink.Text="";});
    void TencentBrowser_Click(object s,RoutedEventArgs e){if(Uri.TryCreate(TencentLink.Text,UriKind.Absolute,out var uri)&&uri.Scheme=="https"&&uri.Host=="docs.qq.com")Open(uri.ToString());else ShowNotice("请填写有效的腾讯文档链接。",InfoBarSeverity.Warning);}
    async void OnlinePreview_Click(object s,RoutedEventArgs e)=>await Run(OnlineDialog);
    async Task OnlineDialog()
    {
        var preview=await Rpc("online_preview",SaveFlags());var plan=preview.A("plan");
        var stack=new StackPanel{Spacing=12};stack.Children.Add(new TextBlock{Text="目标："+preview.S("sheet")+" / "+preview.S("role"),FontWeight=Microsoft.UI.Text.FontWeights.SemiBold});
        foreach(var row in plan)stack.Children.Add(new TextBlock{Text=FormatPlan(row),TextWrapping=TextWrapping.Wrap});
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="确认覆盖在线表格",PrimaryButtonText="确认写入",CloseButtonText="取消",DefaultButton=ContentDialogButton.Close,Content=new ScrollViewer{MaxHeight=460,Content=stack}};
        if(await dialog.ShowAsync()!=ContentDialogResult.Primary)return;
        var result=await Rpc("online_save",new{token=preview.S("token")},true);
        ShowNotice(result.B("pending")?result.S("message"):"在线保存并读回核对完成，种类公式保持原样。",result.B("pending")?InfoBarSeverity.Warning:InfoBarSeverity.Success);Verified.IsChecked=false;
    }
    static string FormatPlan(JsonElement row)=>row.S("address")+"  "+row.S("label")+"："+row.S("before","空白")+" → "+(row.S("after")==""?"空白":row.S("after"));
    async void Recheck_Click(object s,RoutedEventArgs e)=>await Run(async()=>{await Rpc("recheck");ShowNotice("上次保存已完成只读核对。",InfoBarSeverity.Success);});
    async void CopyFormula_Click(object s,RoutedEventArgs e)=>await Run(async()=>{ClipboardText((await Rpc("total_formula")).S("formula"));ShowNotice("公式已复制。可在在线表格中手动粘贴为公式。");});
    void PopulateFaq()
    {
        var questions=JsonDocument.Parse(File.ReadAllText(Asset("faq.json"))).RootElement;
        foreach(var section in questions.EnumerateArray())
        {
            var stack=new StackPanel{Spacing=12};
            foreach(var item in section.GetProperty("items").EnumerateArray())stack.Children.Add(new Expander{Style=(Style)Root.Resources["FaqExpanderStyle"],Header=item.S("question"),HorizontalAlignment=HorizontalAlignment.Stretch,HorizontalContentAlignment=HorizontalAlignment.Stretch,Content=new TextBlock{Text=item.S("answer"),TextWrapping=TextWrapping.Wrap,MaxWidth=850}});
            FaqSections.Children.Add(new TextBlock{Text=section.S("section"),FontSize=20,FontWeight=Microsoft.UI.Text.FontWeights.SemiBold,Margin=new Thickness(0,12,0,0)});FaqSections.Children.Add(stack);
        }
    }
}
