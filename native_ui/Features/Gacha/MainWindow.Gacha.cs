using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    int wishPage=1,wishPages=1,wishTotal;
    string wishUid="";
    bool wishRendering;
    readonly WeaponCatalog weaponCatalog=new(Path.Combine(AppContext.BaseDirectory,"Assets","weapon-icons.json"));
    WeaponIconCache? weaponImages;
    bool wishClosed;
    async void WishImage_Loaded(object sender,RoutedEventArgs e)=>await LoadWishImage((Image)sender);
    async void WishImage_ContextChanged(FrameworkElement sender,DataContextChangedEventArgs e)=>await LoadWishImage((Image)sender);
    async Task LoadWishImage(Image image)
    {
        if(wishClosed||image.DataContext is not WishRecord row)return;
        image.Tag=row;image.Source=null;
        if(image.Parent is Grid grid&&grid.Children[0] is FontIcon placeholder)placeholder.Visibility=Visibility.Visible;
        if(row.Icon==null||client==null)return;
        try
        {
            weaponImages??=new WeaponIconCache(Path.Combine(DataDir,"祈愿图片"));
            string path=await weaponImages.Get(row.Icon,!Environment.GetCommandLineArgs().Contains("--offline-preview"));
            // A recycled list item must never receive a previous row's image.
            if(!wishClosed&&path!=""&&ReferenceEquals(image.Tag,row)&&ReferenceEquals(image.DataContext,row))image.Source=Picture(path);
        }
        catch(Exception ex) when(ex is IOException or UnauthorizedAccessException or ObjectDisposedException){}
    }
    void WishImage_Opened(object sender,RoutedEventArgs e)
    {
        var image=(Image)sender;if(image.Parent is Grid grid&&grid.Children[0] is FontIcon placeholder)placeholder.Visibility=Visibility.Collapsed;
    }
    void WishImage_Failed(object sender,ExceptionRoutedEventArgs e)
    {
        var image=(Image)sender;if(image.Parent is Grid grid&&grid.Children[0] is FontIcon placeholder)placeholder.Visibility=Visibility.Visible;
    }
    void UpdateWishTheme(bool dark)
    {
        if(WishRows==null)return;foreach(var row in WishRows.Items.OfType<WishRecord>())row.UpdateTheme(dark);
    }
    async Task LoadWishes(int pageNumber=1)
    {
        string uid=(WishAccounts.SelectedItem as WishAccount)?.Uid??wishUid;
        var view=await Rpc("gacha_view",new{uid,pool=(WishPool.SelectedItem as ComboBoxItem)?.Tag?.ToString()??"all",star=(WishStar.SelectedItem as ComboBoxItem)?.Tag?.ToString()??"all",search=WishSearch.Text,page=pageNumber});
        RenderWishes(view);
    }
    void RenderWishes(JsonElement view)
    {
        wishRendering=true;
        try
        {
            wishUid=view.S("uid");var accounts=view.A("accounts").Select(v=>new WishAccount(v.S("uid"),v.S("label"),v.B("can_fetch"))).ToArray();
            WishAccounts.ItemsSource=accounts;WishAccounts.SelectedItem=accounts.FirstOrDefault(v=>v.Uid==wishUid);
            WishStats.ItemsSource=view.A("summary").Select(v=>new WishSummary(v.S("name"),v.S("total"),v.S("five"),v.S("four"),v.S("since_five"),v.S("average"),v.S("five_rate"))).ToArray();
            WishRows.ItemsSource=view.A("rows").Select(v=>new WishRecord(v.S("time"),v.S("display_name"),v.S("star_label"),v.S("pool_name"),v.S("item_type"),v.S("interval"),v.S("rank_type"),weaponCatalog.Match(v.S("item_id"),v.S("name"),v.S("item_type")),Root.RequestedTheme==ElementTheme.Dark)).ToArray();
            wishPage=int.Parse(view.S("page","1"));wishPages=int.Parse(view.S("pages","1"));wishTotal=int.Parse(view.S("total","0"));
            WishCount.Text=$"显示 {view.S("filtered_total","0")} / 保存 {wishTotal} 抽";WishPageNumber.Text=$"{wishPage} / {wishPages}";
            string updated=view.S("updated_at");WishLastUpdate.Text=updated==""?"尚未获取记录":"最近保存："+updated.Replace("T"," ").Split('+')[0];
        }
        finally{wishRendering=false;WishButtons();}
    }
    void WishButtons()
    {
        if(WishFetchButton==null)return;bool idle=ready&&busy==0&&!qrOpen;
        WishFetchButton.IsEnabled=idle&&loggedIn&&(WishAccounts.SelectedItem as WishAccount)?.CanFetch==true;
        WishRolesButton.IsEnabled=idle&&loggedIn;
        WishCacheButton.IsEnabled=WishLinkButton.IsEnabled=WishImportButton.IsEnabled=idle;
        WishExportButton.IsEnabled=idle&&wishTotal>0;WishPrevious.IsEnabled=idle&&wishPage>1;WishNext.IsEnabled=idle&&wishPage<wishPages;
    }
    async void WishAccount_Changed(object sender,SelectionChangedEventArgs e)
    {
        if(!wishRendering&&ready&&busy==0)await Run(async()=>await LoadWishes());
    }
    async void WishFilter_Changed(object sender,SelectionChangedEventArgs e)
    {
        if(!wishRendering&&ready&&busy==0&&page=="gacha")await Run(async()=>await LoadWishes());
    }
    async void WishRoles_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await Rpc("roles_refresh");await LoadWishes();});
    async Task FetchWishes(object parameters)
    {
        var result=await Rpc("gacha_fetch",parameters,true);
        wishRendering=true;WishPool.SelectedIndex=WishStar.SelectedIndex=0;WishSearch.Text="";wishRendering=false;
        RenderWishes(result.GetProperty("view"));var outcome=result.GetProperty("outcome");
        StatusText.Text=$"祈愿读取完成：新增 {outcome.S("added")} 抽，共 {outcome.S("total")} 抽。";
        ShowNotice(StatusText.Text,InfoBarSeverity.Success);
    }
    async void WishFetch_Click(object sender,RoutedEventArgs e)=>await Run(async()=>await FetchWishes(new{source="account",uid=(WishAccounts.SelectedItem as WishAccount)?.Uid,full=WishFull.IsChecked==true}));
    async void WishLink_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        var input=new PasswordBox{Header="游戏内祈愿历史链接",PasswordRevealMode=PasswordRevealMode.Hidden,MinWidth=420};
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="粘贴祈愿历史链接",PrimaryButtonText="读取记录",CloseButtonText="取消",DefaultButton=ContentDialogButton.Primary,Content=new StackPanel{Spacing=14,Children={new TextBlock{Text="粘贴带临时授权的国服官方历史链接。按链接实际 UID 保存，其他账号记录保留。",TextWrapping=TextWrapping.Wrap},input,new TextBlock{Text="链接仅用于本次读取，不保存到记录文件。",FontSize=12,TextWrapping=TextWrapping.Wrap}}}};
        if(await dialog.ShowAsync()!=ContentDialogResult.Primary)return;
        string link=input.Password;input.Password="";
        await FetchWishes(new{source="link",link,uid="",full=WishFull.IsChecked==true});
    });
    async void WishCache_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="读取游戏网页缓存",PrimaryButtonText="选择游戏程序",CloseButtonText="取消",Content=new TextBlock{Text="先在原神中打开“祈愿 → 历史记录”，再选择游戏目录里的 YuanShen.exe（或 GenshinImpact.exe）。软件仅读取该游戏的网页缓存。",TextWrapping=TextWrapping.Wrap}};
        if(await dialog.ShowAsync()!=ContentDialogResult.Primary)return;
        var files=NativeFiles.Pick(Handle,kind:"game");if(files.Length==0)return;
        await FetchWishes(new{source="cache",game_path=files[0],uid="",full=WishFull.IsChecked==true});
    });
    async void WishImport_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        var files=NativeFiles.Pick(Handle,kind:"json");if(files.Length==0)return;
        var result=await Rpc("gacha_import",new{path=files[0]},true);
        wishRendering=true;WishPool.SelectedIndex=WishStar.SelectedIndex=0;WishSearch.Text="";wishRendering=false;
        RenderWishes(result.GetProperty("view"));StatusText.Text="祈愿记录已合并保存。";ShowNotice(StatusText.Text,InfoBarSeverity.Success);
    });
    async void WishExport_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        if(wishUid=="")return;var files=NativeFiles.Pick(Handle,save:true,suggested:$"原神祈愿_{wishUid}.json",kind:"json");if(files.Length==0)return;
        var result=await Rpc("gacha_export",new{uid=wishUid,path=files[0]},true);ShowNotice($"已导出 {result.S("count")} 抽：{result.S("path")}",InfoBarSeverity.Success);
    });
    async void WishSearch_Click(object sender,RoutedEventArgs e)=>await Run(async()=>await LoadWishes());
    async void WishPrevious_Click(object sender,RoutedEventArgs e)=>await Run(async()=>await LoadWishes(Math.Max(1,wishPage-1)));
    async void WishNext_Click(object sender,RoutedEventArgs e)=>await Run(async()=>await LoadWishes(wishPage+1));
    async void GachaGuide_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title="抽卡记录与统计",CloseButtonText="知道了",Content=new TextBlock{Text="1. 扫码登录后读取角色，选择角色并点击“从登录账号获取”。若平台未提供临时授权，可改用游戏缓存或官方祈愿链接。\n\n2. 首次读取会获取接口仍提供的全部记录；之后默认读取到与本地记录重叠处。完整拉取可重新核对全部可见历史。\n\n3. 记录按 UID 与记录编号去重，原有记录会备份。可导入 UIGF 或本软件 JSON，并导出 UIGF v4.2。\n\n4. 角色活动祈愿 1/2 合并统计。首次五星显示“至少”，五星间隔均值仅统计已有记录中的后续五星间隔。历史缺失时数值可能低估。\n\n5. 统计不推断当前大小保底、UP 是否歪或武器定轨；已抽次数按保存的记录计算。缺少星级时相关统计标为信息不完整。",TextWrapping=TextWrapping.Wrap}};
        await dialog.ShowAsync();
    });
}
