using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    sealed record PanelCharacter(string Id,string Name){public override string ToString()=>Name;}
    bool panelRendering;
    string panelImage="",panelLoadedUid="",panelOwner="",panelRenderedKey="";
    string PanelStrategyValue=>(PanelStrategy.SelectedItem as ComboBoxItem)?.Content?.ToString()??"自动";
    string PanelSourceValue=>PanelSource?.SelectedIndex==1?"miyoushe":"enka";
    bool panelNeedsVerification;
    string PanelSelectedKey=>PanelSourceValue+"/"+PanelUid.Text.Trim()+"/"+(PanelCharacters.SelectedItem as PanelCharacter)?.Id+"/"+PanelStrategyValue;
    void PanelButtons()
    {
        if(PanelFetchButton==null)return;
        bool idle=ready&&busy==0&&!qrOpen;
        PanelFetchButton.IsEnabled=idle&&PanelUid.Text.Trim()!="";
        PanelGenerateButton.IsEnabled=idle&&PanelCharacters.SelectedItem is PanelCharacter&&panelLoadedUid==PanelUid.Text.Trim();
        PanelSaveButton.IsEnabled=idle&&panelImage!="";
        PanelMetadataButton.IsEnabled=idle;
        PanelWeightsButton.IsEnabled=idle&&PanelCharacters.SelectedItem is PanelCharacter&&panelLoadedUid==PanelUid.Text.Trim();
        PanelOwnRoles.IsEnabled=idle&&loggedIn;
        PanelSource.IsEnabled=idle;
        PanelOwnedFetchButton.IsEnabled=idle&&loggedIn&&PanelOwnRoles.SelectedItem is BattleRole;
        PanelOwnedLoginButton.IsEnabled=PanelOwnedFetchButton.IsEnabled;
        PanelOwnedVerifyButton.IsEnabled=idle&&loggedIn&&panelNeedsVerification;
        PanelOwnedVerifyButton.Visibility=panelNeedsVerification?Visibility.Visible:Visibility.Collapsed;
        PanelUid.IsEnabled=PanelCharacters.IsEnabled=PanelStrategy.IsEnabled=idle;
    }
    void PanelAccounts(JsonElement value)
    {
        if(PanelOwnRoles==null)return;panelRendering=true;
        try
        {
            string owner=value.GetProperty("account").S("account_id");
            if(owner!=panelOwner){ClearPanel();PanelCharacters.ItemsSource=null;PanelUid.Text="";panelLoadedUid="";panelOwner=owner;panelNeedsVerification=false;}
            string selected=(PanelOwnRoles.SelectedItem as BattleRole)?.Uid??"";
            var roles=value.A("roles").Select(r=>new BattleRole(r.S("uid"),r.S("label"))).ToArray();
            PanelOwnRoles.ItemsSource=roles;PanelOwnRoles.SelectedItem=roles.FirstOrDefault(r=>r.Uid==selected)??roles.FirstOrDefault();
            if(PanelUid.Text==""&&PanelOwnRoles.SelectedItem is BattleRole first)PanelUid.Text=first.Uid;
        }
        finally{panelRendering=false;PanelButtons();}
    }
    void ClearPanel()
    {
        panelImage="";panelRenderedKey="";PanelPicture.Source=null;PanelEmpty.Visibility=Visibility.Visible;
        PanelMessage.Text=PanelSourceValue=="miyoushe"?"点击“米游社全部角色”读取已登录账号，选择角色后生成评分图片。":"在游戏角色展柜展示角色并开启详情，再点击更新展柜。";
    }
    object PanelParameters(bool network=false)=>new{uid=PanelUid.Text.Trim(),character=(PanelCharacters.SelectedItem as PanelCharacter)?.Id??"",strategy=PanelStrategyValue,source=PanelSourceValue,network};
    void RenderPanelList(JsonElement value)
    {
        panelRendering=true;
        try
        {
            panelLoadedUid=value.S("uid");string selected=(PanelCharacters.SelectedItem as PanelCharacter)?.Id??"";
            var characters=value.A("characters").Select(c=>new PanelCharacter(c.S("id"),c.S("name"))).ToArray();
            PanelCharacters.ItemsSource=characters;PanelCharacters.SelectedItem=characters.FirstOrDefault(c=>c.Id==selected)??characters.FirstOrDefault();
            PanelMessage.Text=PanelSourceValue=="miyoushe"?value.S("nickname")+" · "+characters.Length+" 个角色 · 米游社\n"+value.S("message")+"\n数据时间："+value.S("fetched_at").Replace("T"," "):characters.Length==0?"此 UID 尚未保存角色详情，请更新展柜。":value.S("nickname")+" · "+characters.Length+" 个公开角色 · "+value.S("fetched_at").Replace("T"," ")+"\n数据来自 Enka.Network；服务缓存时间内不会重复查询。";
        }
        finally{panelRendering=false;PanelButtons();}
    }
    void RenderPanelImage(JsonElement value)
    {
        var report=value.GetProperty("report");
        if(report.S("uid")!=PanelUid.Text.Trim()||report.S("character_id")!=(PanelCharacters.SelectedItem as PanelCharacter)?.Id||report.S("strategy")!=PanelStrategyValue)return;
        panelRenderedKey=PanelSourceValue+"/"+report.S("uid")+"/"+report.S("character_id")+"/"+report.S("strategy");
        panelImage=value.S("image");PanelPicture.Source=Picture(panelImage);PanelEmpty.Visibility=panelImage==""?Visibility.Visible:Visibility.Collapsed;
        PanelMessage.Text=report.S("name")+" · UID "+report.S("uid")+" · "+report.S("rule")+"\n"+report.S("weight_text")+"\n"+report.S("notice")+"\n"+report.S("source")+" · 数据时间："+report.S("fetched_at").Replace("T"," ");PanelButtons();
    }
    async Task LoadPanel()
    {
        ClearPanel();if(PanelUid.Text.Trim()=="")return;
        if(PanelSourceValue=="miyoushe"&&!loggedIn)return;
        RenderPanelList(await Rpc("panel_view",new{uid=PanelUid.Text.Trim(),source=PanelSourceValue}));
        if(PanelCharacters.SelectedItem is PanelCharacter)RenderPanelImage(await Rpc("panel_render",PanelParameters()));
    }
    async void PanelOwnRole_Changed(object sender,SelectionChangedEventArgs e)
    {
        if(panelRendering||!ready)return;
        if(PanelOwnRoles.SelectedItem is BattleRole role)PanelUid.Text=role.Uid;
        if(page=="panel"&&busy==0)await Run(LoadPanel);
    }
    void PanelUid_Changed(object sender,TextChangedEventArgs e)
    {
        if(panelRendering||PanelCharacters==null||PanelUid.Text.Trim()==panelLoadedUid)return;ClearPanel();PanelCharacters.ItemsSource=null;panelLoadedUid="";panelNeedsVerification=false;PanelButtons();
    }
    async void PanelChoice_Changed(object sender,SelectionChangedEventArgs e)
    {
        if(panelRendering||!ready||panelRenderedKey==PanelSelectedKey)return;ClearPanel();PanelButtons();
        if(page=="panel"&&busy==0&&PanelCharacters.SelectedItem is PanelCharacter)await Run(async()=>RenderPanelImage(await Rpc("panel_render",PanelParameters())));
    }
    async void PanelFetch_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        panelRendering=true;PanelSource.SelectedIndex=0;panelRendering=false;panelNeedsVerification=false;
        ClearPanel();PanelCharacters.ItemsSource=null;panelLoadedUid="";
        RenderPanelList(await Rpc("panel_fetch",new{uid=PanelUid.Text.Trim()}));
        if(PanelCharacters.SelectedItem is PanelCharacter)RenderPanelImage(await Rpc("panel_render",PanelParameters(true)));
    });
    async void PanelSource_Changed(object sender,SelectionChangedEventArgs e)
    {
        if(panelRendering||!ready)return;
        ClearPanel();PanelCharacters.ItemsSource=null;panelLoadedUid="";panelNeedsVerification=false;
        if(PanelSourceValue=="miyoushe"&&PanelOwnRoles.SelectedItem is BattleRole role){panelRendering=true;PanelUid.Text=role.Uid;panelRendering=false;}
        if(page=="panel"&&busy==0)await Run(LoadPanel);
    }
    async Task FetchOwnedPanel(string uid)
    {
        ClearPanel();PanelCharacters.ItemsSource=null;panelLoadedUid="";
        PanelMessage.Text="正在分批获取米游社角色面板……";
        try
        {
            var result=await Rpc("panel_owned_fetch",new{uid},true);RenderPanelList(result);panelNeedsVerification=false;
            if(!result.B("complete"))ShowNotice(result.S("message"),InfoBarSeverity.Warning);
            if(PanelCharacters.SelectedItem is PanelCharacter)RenderPanelImage(await Rpc("panel_render",PanelParameters(true)));
        }
        catch(NativeRequestException ex) when(ex.Status=="需验证")
        {panelNeedsVerification=true;PanelMessage.Text="请先点击“授权完整角色查询”确认当前账号，再按提示完成本次查询验证。";ShowNotice(ex.Message,InfoBarSeverity.Warning);}
        finally{PanelButtons();}
    }
    async void PanelOwnedFetch_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        if(PanelOwnRoles.SelectedItem is not BattleRole role)return;
        panelRendering=true;PanelSource.SelectedIndex=1;PanelUid.Text=role.Uid;panelRendering=false;
        await FetchOwnedPanel(role.Uid);
    });
    async void PanelGenerate_Click(object sender,RoutedEventArgs e)=>await Run(async()=>RenderPanelImage(await Rpc("panel_render",PanelParameters(true))));
    async void PanelMetadata_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        var result=await Rpc("panel_metadata_refresh");await LoadPanel();
        ShowNotice(result.S("message"));
    });
    async void PanelWeights_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        if(PanelCharacters.SelectedItem is not PanelCharacter character)return;
        string uid=PanelUid.Text.Trim();
        var value=await Rpc("panel_weights_view",new{uid,character=character.Id,source=PanelSourceValue});
        var source=new ComboBox{Header="权重来源",HorizontalAlignment=HorizontalAlignment.Stretch,ItemsSource=new[]{"提瓦特小助手","养成参考","自定义"},SelectedIndex=value.S("rule").StartsWith("提瓦特小助手（手动录入）")?0:value.S("rule").StartsWith("养成参考")?1:2};
        var fields=new Dictionary<string,NumberBox>();
        var grid=new Grid{ColumnSpacing=16,RowSpacing=10};grid.ColumnDefinitions.Add(new ColumnDefinition());grid.ColumnDefinitions.Add(new ColumnDefinition());
        var names=new[]{("hp","生命"),("atk","攻击"),("def","防御"),("cpct","暴击"),("cdmg","暴伤"),("mastery","精通"),("recharge","充能")};
        var weights=value.GetProperty("weights");
        for(int i=0;i<names.Length;i++)
        {
            if(i%2==0)grid.RowDefinitions.Add(new RowDefinition{Height=GridLength.Auto});
            var (key,label)=names[i];var field=new NumberBox{Header=label+"权重（%）",Minimum=0,Maximum=200,SmallChange=5,SpinButtonPlacementMode=NumberBoxSpinButtonPlacementMode.Compact,Value=weights.GetProperty(key).GetDouble()};
            fields[key]=field;Grid.SetRow(field,i/2);Grid.SetColumn(field,i%2);grid.Children.Add(field);
        }
        var error=new TextBlock{TextWrapping=TextWrapping.Wrap,Foreground=new Microsoft.UI.Xaml.Media.SolidColorBrush(Microsoft.UI.Colors.IndianRed)};
        var content=new StackPanel{Width=440,Spacing=12,Children={new TextBlock{Text=value.S("rule"),TextWrapping=TextWrapping.Wrap},new TextBlock{Text="可按微信小程序的“有效词条及收益比例”填入实际百分比。养成参考是推定方案。保存后自动方案会使用这些数值，桌面与群机器人共用。",TextWrapping=TextWrapping.Wrap},source,grid,error}};
        var dialog=new ContentDialog{XamlRoot=Root.XamlRoot,Title=character.Name+" · 角色权重",Content=new ScrollViewer{MaxHeight=580,Content=content},PrimaryButtonText="保存权重",SecondaryButtonText="恢复默认",CloseButtonText="取消",DefaultButton=ContentDialogButton.Close};
        dialog.PrimaryButtonClick+=(_,args)=>{if(fields.Values.Any(f=>!double.IsFinite(f.Value)||f.Value<0||f.Value>200)){args.Cancel=true;error.Text="请填写0至200之间的数字；无效属性填0。";}};
        var result=await dialog.ShowAsync();if(result==ContentDialogResult.None)return;
        if(result==ContentDialogResult.Secondary)await Rpc("panel_weights_save",new{uid,character=character.Id,panel_source=PanelSourceValue,reset=true},true);
        else await Rpc("panel_weights_save",new{uid,character=character.Id,panel_source=PanelSourceValue,weights=fields.ToDictionary(p=>p.Key,p=>p.Value.Value),source=source.SelectedItem?.ToString()??"自定义"},true);
        panelRendering=true;PanelStrategy.SelectedIndex=0;panelRendering=false;
        panelRenderedKey="";RenderPanelImage(await Rpc("panel_render",PanelParameters()));
        ShowNotice(result==ContentDialogResult.Secondary?"已恢复该角色的默认权重。":"已保存权重，自动方案与群机器人同步生效。",InfoBarSeverity.Success);
    });
    async void PanelSave_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        if(PanelCharacters.SelectedItem is not PanelCharacter character)return;
        var files=NativeFiles.Pick(Handle,save:true,suggested:$"原神角色面板_{character.Name}_{PanelUid.Text.Trim()}.png",kind:"panel");if(files.Length==0)return;
        var result=await Rpc("panel_export",new{uid=PanelUid.Text.Trim(),character=character.Id,strategy=PanelStrategyValue,source=PanelSourceValue,path=files[0]},true);
        ShowNotice("已保存图片："+result.S("path"),InfoBarSeverity.Success);
    });
    async Task ProbeOwnedPanelUI(string destination)
    {
        // Uses local cached owned data only. No login, fetch, CAPTCHA or model call.
        Navigate("panel");
        var fixture=JsonDocument.Parse(File.ReadAllText(Path.ChangeExtension(destination,"fixture.json"))).RootElement;
        loggedIn=true;
        PanelAccounts(JsonSerializer.SerializeToElement(new{account=new{account_id="local-fixture"},roles=new[]{new{uid="123456789",label="本地面板校验 · 123456789"}}}));
        panelRendering=true;PanelSource.SelectedIndex=1;
        if(PanelOwnRoles.SelectedItem is BattleRole role)PanelUid.Text=role.Uid;
        panelRendering=false;
        RenderPanelList(fixture.GetProperty("list"));RenderPanelImage(fixture.GetProperty("image"));
        bool ownedButton=PanelOwnedFetchButton.IsEnabled;
        bool authorizationButton=PanelOwnedLoginButton.IsEnabled;
        bool privateSource=PanelSourceValue=="miyoushe";
        int total=PanelCharacters.Items.Count;
        bool imageLoaded=PanelPicture.Source!=null;
        panelNeedsVerification=true;PanelButtons();bool verifyVisible=PanelOwnedVerifyButton.Visibility==Visibility.Visible&&PanelOwnedVerifyButton.IsEnabled;
        panelNeedsVerification=false;PanelButtons();
        loggedIn=false;PanelButtons();bool loggedOutCannotFetch=!PanelOwnedFetchButton.IsEnabled&&!PanelOwnedLoginButton.IsEnabled;
        File.WriteAllText(destination,JsonSerializer.Serialize(new{ownedButton,authorizationButton,loggedOutCannotFetch,privateSource,total,imageLoaded,verifyVisible,sourceChoiceCount=PanelSource.Items.Count,no_model_calls=true,no_role_fetch=true}));
        await Task.CompletedTask;
    }
}
