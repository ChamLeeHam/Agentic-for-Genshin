using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Microsoft.UI.Windowing;
using System.Collections.ObjectModel;
using System.Diagnostics;
using System.Text.Json;
using System.Runtime.InteropServices.WindowsRuntime;
using Windows.ApplicationModel.DataTransfer;
using Windows.Graphics;
using Windows.Graphics.Imaging;
using Windows.Storage;
using Windows.UI.ViewManagement;
namespace GenshinAssistant;

public sealed partial class MainWindow : Window
{
    NativeClient? client;
    JsonElement state;
    readonly ObservableCollection<CardRow> rows=new();
    bool rendering,ready,loggedIn,qrOpen;
    int busy,writes;
    string page="home",testPath="",theme="system",avatarPath="",wallpaperVersion="";
    readonly UISettings windowsSettings=new();
    readonly DispatcherTimer themeTimer=new(){Interval=TimeSpan.FromMinutes(5)};
    DateTime themeUpdated=DateTime.MinValue;
    nint Handle=>WinRT.Interop.WindowNative.GetWindowHandle(this);
    string Asset(string name)=>Path.Combine(AppContext.BaseDirectory,"Assets",name);
    string DataDir=>client?.DataDirectory??AppContext.BaseDirectory;
    public MainWindow()
    {
        InitializeComponent();InitializeGlassMaterial();SystemBackdrop=new MicaBackdrop();ExtendsContentIntoTitleBar=true;
        AppWindow.TitleBar.PreferredHeightOption=TitleBarHeightOption.Tall;
        var area=DisplayArea.GetFromWindowId(AppWindow.Id,DisplayAreaFallback.Primary).WorkArea;
        AppWindow.Resize(new SizeInt32(Math.Min(1520,area.Width-60),Math.Min(960,area.Height-60)));AppWindow.SetIcon(Asset("app.ico"));
        AppLogo.Source=Picture(Asset("app-logo.png"));CardRows.ItemsSource=rows;
        Root.SizeChanged+=(_,_)=>SizeHome();Navigation.PaneOpened+=(_,_)=>SizeHome();Navigation.PaneClosed+=(_,_)=>SizeHome();
        windowsSettings.ColorValuesChanged+=(_,_)=>DispatcherQueue.TryEnqueue(ApplyTheme);
        AppWindow.Closing+=(_,e)=>{if(writes>0){e.Cancel=true;ShowNotice("当前操作正在提交，请完成后再关闭。",InfoBarSeverity.Warning);}};
        Closed+=(_,_)=>{wishClosed=true;themeTimer.Stop();botTimer.Stop();StopHomeNews();StopResin();StopGlassMaterial();StopDataCenter();weaponImages?.Dispose();client?.Dispose();};
        botTimer.Tick+=async(_,_)=>{if(ready&&busy==0&&!qrOpen&&(page=="bot"||botRunning))try{await LoadBot();}catch(Exception ex){BotStatus.Text=ex.Message;}};
        themeTimer.Tick+=async(_,_)=>{if(page=="home"&&busy==0)await RefreshTheme();};
    }
    static BitmapImage? Picture(string path)=>string.IsNullOrWhiteSpace(path)||!File.Exists(path)?null:new BitmapImage(new Uri(Path.GetFullPath(path))){CreateOptions=BitmapCreateOptions.IgnoreImageCache};
    void ShowNotice(string text,InfoBarSeverity severity=InfoBarSeverity.Informational){Notice.Message=text;Notice.Severity=severity;Notice.IsOpen=true;}
    void Buttons()
    {
        BusyRing.IsActive=busy>0;BusyRing.Visibility=busy>0?Visibility.Visible:Visibility.Collapsed;
        GameSignButton.IsEnabled=ready&&loggedIn&&busy==0&&state.A("roles").Length>0;
        CommunitySignButton.IsEnabled=CommunityVerifyButton.IsEnabled=ReadRolesButton.IsEnabled=ready&&loggedIn&&busy==0&&!qrOpen;
        RecognizeButton.IsEnabled=TestRunButton.IsEnabled=ConnectTencentButton.IsEnabled=SaveCardsButton.IsEnabled=ready&&busy==0;
        LoginMenu.IsEnabled=LogoutMenu.IsEnabled=ready&&busy==0&&!qrOpen;LogoutMenu.Visibility=loggedIn?Visibility.Visible:Visibility.Collapsed;
        WishButtons();
        BotButtons();
        BattleButtons();
        PanelButtons();
        AiButtons();
        AiRecordButtons();
        LauncherButtons();
        ResinButtons();
    }
    async Task<JsonElement> Rpc(string method,object? parameters=null,bool mutation=false)
    {
        if(client==null)throw new InvalidOperationException("功能服务尚未就绪。");
        busy++;if(mutation)writes++;Buttons();
        try
        {
            var response=await client.Call(method,parameters,mutation);
            if(response.TryGetProperty("state",out var refreshed))Render(refreshed);
            if(!response.B("ok"))throw new NativeRequestException(response.S("error","操作未完成。"),response.S("status"),response.S("code"));
            var result=response.GetProperty("result");
            if(result.ValueKind==JsonValueKind.Object){if(result.TryGetProperty("state",out var nested))Render(nested);else if(result.TryGetProperty("account",out _))Render(result);}
            return result;
        }
        finally {busy--;if(mutation)writes--;Buttons();}
    }
    async Task Run(Func<Task> action){if(!ready||busy>0||qrOpen)return;try{await action();}catch(Exception ex){ShowNotice(ex.Message,InfoBarSeverity.Error);StatusText.Text="操作未完成，请核对提示。";}}
    async void Root_Loaded(object sender,RoutedEventArgs e)
    {
        if(ready)return;
        try
        {
            client=new NativeClient();client.Progress+=text=>DispatcherQueue.TryEnqueue(()=>StatusText.Text=text);
            DataDirectoryText.Text=client.DataDirectory;
            string settings=Path.Combine(DataDir,"WinUI设置.json");
            ReadAppearanceSettings(settings);
            rendering=true;ThemeChoice.SelectedIndex=theme=="light"?1:theme=="dark"?2:0;GlassChoice.IsOn=glassEnabled;GlassOpacityChoice.Value=glassOpacity*100;GlassOpacityValue.Text=$"{glassOpacity*100:0}%";rendering=false;ApplyTheme();
            Render(await Rpc("state"));PopulateFaq();ready=true;Buttons();
            string[] args=Environment.GetCommandLineArgs();
            Navigate(args.Contains("--open-gacha")?"gacha":args.Contains("--open-test")?"test":args.Contains("--open-tencent")?"tencent":args.Contains("--open-cards")?"cards":"home");
            await RefreshTheme(!args.Contains("--offline-preview"));
            InitializeHomeNews();
            InitializeResin();
            if(args.Contains("--glass-ui-probe")&&args.Contains("--offline-preview")){await ProbeGlassUI(args[Array.IndexOf(args,"--glass-ui-probe")+1],args.Contains("--expect-glass-off"));Close();return;}
            if(args.Contains("--desktop-layout-probe")&&args.Contains("--offline-preview")){await ProbeDesktopLayout(args[Array.IndexOf(args,"--desktop-layout-probe")+1]);Close();return;}
            if(args.Contains("--resin-ui-probe")&&args.Contains("--offline-preview")){await ProbeResinUI(args[Array.IndexOf(args,"--resin-ui-probe")+1]);Close();return;}
            if(args.Contains("--open-gacha"))await LoadWishes();
            if(args.Contains("--open-bot")){Navigate("bot");await LoadBot();}
            if(args.Contains("--bot-panel-ui-probe")&&args.Contains("--offline-preview")){await ProbeBotPanelUI(args[Array.IndexOf(args,"--bot-panel-ui-probe")+1]);Close();return;}
            if(args.Contains("--open-battles")){Navigate("battles");await LoadBattle();}
            if(args.Contains("--open-panel")){Navigate("panel");await LoadPanel();}
            if(args.Contains("--panel-ui-probe")&&args.Contains("--offline-preview")){await ProbeOwnedPanelUI(args[Array.IndexOf(args,"--panel-ui-probe")+1]);Close();return;}
            if(args.Contains("--open-ai")){Navigate("ai");await LoadAi();}
            if(args.Contains("--ai-stream-ui-probe")&&args.Contains("--offline-preview")){await ProbeAiStreamUI(args[Array.IndexOf(args,"--ai-stream-ui-probe")+1]);Close();return;}
            if(args.Contains("--open-ai-records")){Navigate("ai-records");await LoadAiRecords();}
            if(args.Contains("--ai-records-ui-probe")&&args.Contains("--offline-preview")){await ProbeAiRecordsUI(args[Array.IndexOf(args,"--ai-records-ui-probe")+1]);Close();return;}
            if(args.Contains("--open-launcher")){Navigate("launcher");await LoadLauncher();}
            if(args.Contains("--open-data")){Navigate("data");await LoadDataCenter();}
            if(args.Contains("--data-ui-probe")&&args.Contains("--offline-preview")){Navigate("data");await LoadDataCenter();await ProbeDataCenter(args[Array.IndexOf(args,"--data-ui-probe")+1]);Close();return;}
            if(args.Contains("--data-timeline-ui-probe")&&args.Contains("--offline-preview")){Navigate("data");await LoadDataCenter();await ProbeDataTimeline(args[Array.IndexOf(args,"--data-timeline-ui-probe")+1]);Close();return;}
            if(args.Contains("--launcher-ui-probe")&&args.Contains("--offline-preview")){Navigate("launcher");await LoadLauncher();await ProbeLauncherUI(args[Array.IndexOf(args,"--launcher-ui-probe")+1]);Close();return;}
            if(args.Contains("--ai-ui-probe")&&args.Contains("--offline-preview")){await ProbeAiUI(args[Array.IndexOf(args,"--ai-ui-probe")+1]);Close();return;}
            if(args.Contains("--jev-ui-probe")&&args.Contains("--offline-preview")){await ProbeJevUI(args[Array.IndexOf(args,"--jev-ui-probe")+1]);Close();return;}
            if(args.Contains("--verification-ui-probe")&&args.Contains("--offline-preview"))
            {await ProbeVerificationUI(args[Array.IndexOf(args,"--verification-ui-probe")+1]);Close();return;}
            if(args.Contains("--chrome-report")){await Task.Delay(500);await ProbeChrome(args[Array.IndexOf(args,"--chrome-report")+1]);Close();return;}
            if(args.Contains("--open-faq"))Navigate("faq");if(args.Contains("--open-settings"))Navigate("settings");
            if(args.Contains("--preview-recognize")){await Rpc("image_add",new{paths=new[]{ExamplePath}});await Rpc("recognize");SetHighlight(await Rpc("highlight",new{name=rows[0].Name}),CardImage,CardImageScroll);}
            if(args.Contains("--preview-test")){testPath=ExamplePath;TestImage.Source=Picture(testPath);await TestRun();}
            if(args.Contains("--battle-preview")&&args.Contains("--offline-preview"))
            {
                Navigate("battles");var fixture=JsonDocument.Parse(File.ReadAllText(args[Array.IndexOf(args,"--battle-preview")+1])).RootElement.Clone();
                battleRendering=true;
                var report=fixture.GetProperty("report");BattleKindChoice.SelectedIndex=report.S("kind")=="onslaught"?1:report.S("kind")=="theater"?2:0;
                BattlePhase.SelectedIndex=report.S("phase")=="previous"?1:0;BattleMode.SelectedIndex=report.S("mode")=="mp"?1:0;
                BattleRoles.ItemsSource=new[]{new BattleRole(report.S("uid"),report.S("nickname")+" · "+report.S("uid"))};BattleRoles.SelectedIndex=0;
                battleRendering=false;RenderBattle(fixture);
            }
            if(args.Contains("--panel-preview")&&args.Contains("--offline-preview"))
            {
                Navigate("panel");var fixture=JsonDocument.Parse(File.ReadAllText(args[Array.IndexOf(args,"--panel-preview")+1])).RootElement.Clone();
                var report=fixture.GetProperty("report");panelRendering=true;
                PanelUid.Text=report.S("uid");panelLoadedUid=report.S("uid");var exampleCharacter=new PanelCharacter(report.S("character_id"),report.S("name"));PanelCharacters.ItemsSource=new[]{exampleCharacter};PanelCharacters.SelectedItem=exampleCharacter;
                panelRendering=false;RenderPanelImage(fixture);
            }
            if(args.Contains("--preview-output"))
            {
                if(args.Contains("--verification-required-preview"))
                {Navigate("battles");battleNeedsVerification=true;BattleMessage.Text="这次电脑端查询需要人工验证。手机 App 能查看战绩，也需要在此完成本次验证。";ShowNotice("本次软件战绩查询需要人工验证（代码 5003）。请点击“验证本次查询”。",InfoBarSeverity.Warning);BattleButtons();}
                if(args.Contains("--preview-dark")){theme="dark";ApplyTheme();}
                int at=Array.IndexOf(args,"--preview-output");await Task.Delay(1200);await Capture(args[at+1]);Close();return;
            }
            if(args.Contains("--smoke")){await Task.Delay(1500);Close();return;}
            themeTimer.Start();
            botTimer.Start();
            if(loggedIn)await Run(async()=>{await Rpc("profile_refresh");await Rpc("roles_refresh");if(page=="battles")await LoadBattle();if(page=="panel")await LoadPanel();});
        }
        catch(Exception ex){ShowNotice("启动未完成："+ex.Message,InfoBarSeverity.Error);}
    }
    void Render(JsonElement value)
    {
        state=value;rendering=true;
        try
        {
            var account=value.GetProperty("account");loggedIn=account.B("logged_in");Nickname.Text=account.S("nickname");Avatar.DisplayName=Nickname.Text;
            string path=account.S("avatar");if(path!=avatarPath){Avatar.ProfilePicture=Picture(path);avatarPath=path;}
            LoginMenu.Text=loggedIn?"重新扫码登录":"扫码登录";
            var roles=value.A("roles");int roleIndex=GameRoles.SelectedIndex;
            ResinAccounts(value);
            BattleAccounts(value);
            PanelAccounts(value);
            GameRoles.ItemsSource=new[]{"全部绑定的原神角色"}.Concat(roles.Select(r=>r.S("label"))).ToArray();GameRoles.SelectedIndex=Math.Clamp(roleIndex,0,roles.Length);
            BookPath.Text=value.B("online")?"腾讯文档 · "+value.S("sheet"):Path.GetFileName(value.S("book"));ToolTipService.SetToolTip(BookPath,value.S("book"));
            SelectStrings(BookSheets,value.A("sheets").Select(v=>v.ToString()),value.S("sheet"));
            SelectStrings(BookRoles,value.A("headers").Select(v=>v.ToString()),value.S("role"));
            if(string.IsNullOrEmpty(TestRole.Text))TestRole.Text=value.S("role");
            var names=value.A("cards").Select(v=>v.ToString()).ToArray();
            string testStart=TestStart.SelectedItem?.ToString()??names.FirstOrDefault()??"";SelectStrings(TestStart,names,testStart);
            int imageIndex=ImageFiles.SelectedIndex;
            var images=value.A("images").Select(v=>new ImageItem(v.S("path"),v.S("start"))).ToArray();
            ImageFiles.ItemsSource=images;ImageFiles.SelectedIndex=images.Length==0?-1:Math.Clamp(imageIndex,0,images.Length-1);
            if(ImageFiles.SelectedItem is ImageItem selected){CardImage.Source=Picture(selected.Path);SelectStrings(ImageStart,names,selected.Start);}else CardImage.Source=null;
            var incoming=value.A("rows");
            if(rows.Count!=incoming.Length){rows.Clear();foreach(var v in incoming){var row=new CardRow();row.Update(v);rows.Add(row);}}
            else for(int i=0;i<rows.Count;i++)rows[i].Update(incoming[i]);
            int owned=incoming.Count(v=>int.TryParse(v.S("new"),out var q)&&q>0);int pending=incoming.Count(v=>v.S("new")=="");
            InventorySummary.Text=$"已识别 {owned} 种已拥有 · {pending} 种未展示或待核对 · 重复数量不增加种类";
            UidText.Text=value.B("uid_conflict")?"UID 冲突，请核对":"UID："+(value.S("uid") is ""?"未识别":value.S("uid"));
            HomeSignResultsCard.Visibility=value.A("results").Length>0?Visibility.Visible:Visibility.Collapsed;
            SignResults.ItemsSource=value.A("results").Select(v=>new SignRecord(v.S("kind"),v.S("target"),v.S("status"),v.S("detail"))).ToArray();
            var qq=value.GetProperty("qq");if(!ready){ClientId.Text=qq.S("client_id");OpenId.Text=qq.S("open_id");TencentLink.Text=qq.S("link");}
            AccessToken.Header=qq.B("saved")?"访问令牌（已保存；留空沿用）":"访问令牌（Access Token）";
            string sheet=TencentSheets.SelectedItem?.ToString()??"";var sheetNames=qq.A("sheets").Select(v=>v.ToString()).ToArray();SelectStrings(TencentSheets,sheetNames,sheetNames.Contains(sheet)?sheet:sheetNames.FirstOrDefault()??"");
            StatusText.Text=value.S("status","准备就绪");
        }
        finally {rendering=false;Buttons();}
    }
    static void SelectStrings(ComboBox box,IEnumerable<string> values,string selected){box.ItemsSource=values.ToArray();box.SelectedItem=selected;if(box.IsEditable)box.Text=selected;}
    void Navigate(string target)
    {
        bool pageChanged=page!=target;
        page=target;
        foreach(var item in new (FrameworkElement control,string name)[]{(HomePage,"home"),(CardsPage,"cards"),(TestPage,"test"),(TencentPage,"tencent"),(GachaPage,"gacha"),(BotPage,"bot"),(BattlesPage,"battles"),(PanelPage,"panel"),(AiPage,"ai"),(AiRecordsPage,"ai-records"),(LauncherPage,"launcher"),(DataCenterPage,"data"),(FaqPage,"faq"),(SettingsPage,"settings")})item.control.Visibility=item.name==target?Visibility.Visible:Visibility.Collapsed;
        var selected=Navigation.MenuItems.Concat(Navigation.FooterMenuItems).OfType<NavigationViewItem>().FirstOrDefault(v=>v.Tag?.ToString()==target);
        WorkspaceSectionName.Text=target=="settings"?"设置":selected?.Content?.ToString()??"首页签到";
        object? nav=target=="settings"?Navigation.SettingsItem:selected;if(nav!=null&&!ReferenceEquals(Navigation.SelectedItem,nav))Navigation.SelectedItem=nav;
        UpdateWorkspaceLayout();
        if(target=="home")QueueResinRefresh();
        if(pageChanged&&ShouldAnimateNavigation())AnimatePageEntrance();
    }
    async void Navigation_SelectionChanged(NavigationView sender,NavigationViewSelectionChangedEventArgs e)
    {
        if(HomePage==null)return;string target=e.IsSettingsSelected?"settings":(e.SelectedItem as NavigationViewItem)?.Tag?.ToString()??"home";Navigate(target);
        if(ready&&target=="data")await LoadDataCenter();
        if(ready&&target=="home"&&busy==0&&DateTime.UtcNow-themeUpdated>TimeSpan.FromMinutes(1))await RefreshTheme();
        if(ready&&target=="gacha"&&busy==0)await Run(async()=>await LoadWishes());
        if(ready&&target=="bot"&&busy==0)await Run(LoadBot);
        if(ready&&target=="battles"&&busy==0)await Run(LoadBattle);
        if(ready&&target=="panel"&&busy==0)await Run(LoadPanel);
        if(ready&&target=="ai")try{await LoadAi();}catch(Exception ex){ShowNotice(ex.Message,InfoBarSeverity.Error);}
        if(ready&&target=="ai-records"&&busy==0)await Run(LoadAiRecords);
        if(ready&&target=="launcher"&&busy==0)await Run(async()=>await LoadLauncher());
    }
    async Task RefreshTheme(bool network=true)
    {
        if(client==null)return;
        try{var result=await Rpc("theme_refresh",new{allow_network=network});string version=result.S("version",result.S("image"));if(version!=wallpaperVersion){WallpaperImage.Source=Picture(result.S("image"));wallpaperVersion=version;}themeUpdated=DateTime.UtcNow;}catch(Exception){}
    }
    void ApplyTheme()
    {
        bool dark=theme=="dark"||(theme!="light"&&windowsSettings.GetColorValue(UIColorType.Background).R<128);
        Root.RequestedTheme=dark?ElementTheme.Dark:ElementTheme.Light;ContentSurface.RequestedTheme=Root.RequestedTheme;
        UpdateWishTheme(dark);ApplyGlassMaterial();
        var bar=AppWindow.TitleBar;bar.ButtonBackgroundColor=Windows.UI.Color.FromArgb(0,0,0,0);bar.ButtonInactiveBackgroundColor=Windows.UI.Color.FromArgb(0,0,0,0);
        bar.ButtonForegroundColor=Windows.UI.Color.FromArgb(255,255,255,255);
    }
    void SizeHome()
    {
        if(HomeDashboard==null)return;
        double available=Math.Max(0,ContentSurface.ActualWidth-ContentSurface.Padding.Left-ContentSurface.Padding.Right-8);
        HomeDashboard.Width=Math.Min(1280,available);
        HomeSceneSpace.Height=Root.ActualHeight<620?56:72;
        SidebarSignature.Visibility=Navigation.IsPaneOpen?Visibility.Visible:Visibility.Collapsed;
        UpdateWorkspaceLayout();
    }
    void ThemeChoice_Changed(object sender,SelectionChangedEventArgs e)
    {
        if(rendering||!ready)return;theme=(ThemeChoice.SelectedItem as ComboBoxItem)?.Tag?.ToString()??"system";ApplyTheme();
        SaveAppearanceSettings();
    }
    async Task Capture(string path)
    {
        var bitmap=new RenderTargetBitmap();await bitmap.RenderAsync(Root);var pixels=await bitmap.GetPixelsAsync();
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);File.WriteAllBytes(path,[]);var file=await StorageFile.GetFileFromPathAsync(Path.GetFullPath(path));using var stream=await file.OpenAsync(FileAccessMode.ReadWrite);
        var encoder=await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId,stream);encoder.SetPixelData(BitmapPixelFormat.Bgra8,BitmapAlphaMode.Premultiplied,(uint)bitmap.PixelWidth,(uint)bitmap.PixelHeight,96,96,pixels.ToArray());await encoder.FlushAsync();
    }
}
