using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    sealed record LauncherPreset(string Id,string Name);
    readonly Dictionary<string,Control> launcherFields=new();
    JsonElement launcherView;
    string launcherHash="",launcherPresetId="default";
    bool launcherRendering,launcherLoaded,launcherStarting;

    void LauncherButtons()
    {
        if(LauncherSaveButton==null)return;
        bool idle=ready&&busy==0&&!qrOpen&&!launcherStarting;
        LauncherReadButton.IsEnabled=idle;
        LauncherSaveButton.IsEnabled=LauncherNewButton.IsEnabled=LauncherInject.IsEnabled=idle&&launcherLoaded;
        LauncherDeleteButton.IsEnabled=idle&&launcherLoaded&&launcherView.A("presets").Length>1;
        LauncherApplyButton.IsEnabled=idle&&launcherLoaded&&launcherView.B("plugin_ready");
        LauncherStartButton.IsEnabled=idle&&launcherLoaded&&(!LauncherInject.IsOn||(launcherView.B("plugin_ready")&&launcherView.B("injector_ready")));
        LauncherStartButton.Content=LauncherInject.IsOn?"应用预设并注入启动":"正常启动游戏";
        LauncherPresets.IsEnabled=LauncherPresetName.IsEnabled=LauncherUid.IsEnabled=LauncherGame.IsEnabled=idle;
        foreach(var field in launcherView.A("fields"))
            if(launcherFields.TryGetValue(field.S("key"),out var control))
            {
                string dependency=field.S("depends_on");
                control.IsEnabled=idle&&field.B("supported")&&(dependency.Length==0||(launcherFields.GetValueOrDefault(dependency) is ToggleSwitch toggle&&toggle.IsOn));
            }
    }

    async Task LoadLauncher(object? parameters=null)
    {
        RenderLauncher(await Rpc("launcher_view",parameters));launcherLoaded=true;LauncherButtons();
    }

    void RenderLauncher(JsonElement value,bool preserveHash=false)
    {
        launcherRendering=true;
        try
        {
            launcherView=value.Clone();if(!preserveHash)launcherHash=value.S("config_hash");
            launcherPresetId=value.S("preset_id");LauncherUid.Text=value.S("game_uid");if(LauncherUid.Text.Length==0)LauncherUid.Text=state.A("roles").FirstOrDefault().S("uid");LauncherGame.Text=value.S("game_path");
            LauncherInject.IsOn=value.B("inject_enabled");
            var presets=value.A("presets").Select(p=>new LauncherPreset(p.S("id"),p.S("name"))).ToArray();
            LauncherPresets.ItemsSource=presets;LauncherPresets.SelectedItem=presets.FirstOrDefault(p=>p.Id==launcherPresetId);
            LauncherPresetName.Text=value.S("preset_name");
            var plugin=value.GetProperty("plugin");LauncherPlugin.Text=value.B("plugin_ready")?$"插件版本 · {plugin.S("Version")}":"主插件暂不可用";
            LauncherMessage.Text=value.S("message").Replace("独立运行，不需要芙芙启动器。","").Trim();
            launcherFields.Clear();LauncherVisualFields.Children.Clear();LauncherRewardFields.Children.Clear();
            var values=value.GetProperty("values");
            foreach(var field in value.A("fields"))
            {
                string key=field.S("key");Control input;
                if(field.S("kind")=="bool")
                {
                    var toggle=new ToggleSwitch {Header=field.S("label"),IsOn=values.B(key),OnContent="开",OffContent="关",MaxWidth=266};
                    toggle.Toggled+=(_,_)=>{if(!launcherRendering)LauncherButtons();};input=toggle;
                }
                else
                {
                    var number=new NumberBox {Header=field.S("label"),Minimum=field.GetProperty("minimum").GetDouble(),Maximum=field.GetProperty("maximum").GetDouble(),Value=values.GetProperty(key).GetDouble(),SpinButtonPlacementMode=NumberBoxSpinButtonPlacementMode.Compact,SmallChange=key=="RenderScaleValue"?.05:1,MaxWidth=266,HorizontalAlignment=HorizontalAlignment.Stretch};
                    input=number;
                }
                string hint=field.B("supported")?field.S("description"):"当前插件未提供此选项。";
                if(hint.Length>0)ToolTipService.SetToolTip(input,hint);
                launcherFields[key]=input;
                var tile=new StackPanel {Margin=new Thickness(0,0,20,12),Spacing=6};tile.Children.Add(input);
                if(!field.B("supported"))tile.Children.Add(new TextBlock {Text="当前插件不支持",FontSize=11,Opacity=.6});
                (field.S("group")=="奖励领取选项"?LauncherRewardFields:LauncherVisualFields).Children.Add(tile);
            }
            foreach(var grid in new[]{LauncherVisualFields,LauncherRewardFields})
                grid.SizeChanged-=LauncherGrid_SizeChanged;
            foreach(var grid in new[]{LauncherVisualFields,LauncherRewardFields})
                grid.SizeChanged+=LauncherGrid_SizeChanged;
        }
        finally {launcherRendering=false;LauncherButtons();}
    }

    void LauncherGrid_SizeChanged(object sender,SizeChangedEventArgs e)
    {
        if(sender is VariableSizedWrapGrid grid)grid.MaximumRowsOrColumns=Math.Max(1,Math.Min(4,(int)(e.NewSize.Width/grid.ItemWidth)));
    }

    Dictionary<string,object> LauncherValues()
    {
        var values=new Dictionary<string,object>();
        foreach(var (key,input) in launcherFields)
        {
            if(input is ToggleSwitch toggle)values[key]=toggle.IsOn;
            else if(input is NumberBox number)
            {
                if(double.IsNaN(number.Value)||double.IsInfinity(number.Value))throw new InvalidOperationException("请补全插件设置中的数字。");
                values[key]=number.Value;
            }
        }
        return values;
    }

    async Task SaveLauncher(bool newPreset=false)
    {
        RenderLauncher(await Rpc("launcher_save",new {game_uid=LauncherUid.Text,game_path=LauncherGame.Text,inject_enabled=LauncherInject.IsOn,preset_id=launcherPresetId,preset_name=LauncherPresetName.Text,values=LauncherValues(),new_preset=newPreset},true),preserveHash:true);
    }

    async void LauncherPick_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        string kind=(sender as Button)?.Tag?.ToString()??"game";var paths=NativeFiles.Pick(Handle,kind:kind);if(paths.Length==0)return;
        LauncherGame.Text=paths[0];
        await Rpc("launcher_save",new {game_uid=LauncherUid.Text,game_path=LauncherGame.Text},true);
        await LoadLauncher(new {plugin_values=true});
    });
    async void LauncherPreset_Changed(object sender,SelectionChangedEventArgs e)
    {
        if(launcherRendering||!ready||busy>0||LauncherPresets.SelectedItem is not LauncherPreset preset)return;
        await Run(async()=>await LoadLauncher(new {preset_id=preset.Id}));
    }
    void LauncherInject_Toggled(object sender,RoutedEventArgs e){if(!launcherRendering)LauncherButtons();}
    async void LauncherRead_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        await Rpc("launcher_save",new {game_uid=LauncherUid.Text,game_path=LauncherGame.Text},true);
        await LoadLauncher(new {preset_id=launcherPresetId,plugin_values=true});
    });
    async void LauncherSave_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await SaveLauncher();LauncherMessage.Text="预设已保存；插件文件尚未应用。";});
    void LauncherLicense_Click(object sender,RoutedEventArgs e)
    {
        string folder=Path.Combine(AppContext.BaseDirectory,"Plugins","FuFuPlugin");
        if(!Directory.Exists(folder)){ShowNotice("完整运行包中尚未包含插件许可证与源码。",InfoBarSeverity.Warning);return;}
        var info=new System.Diagnostics.ProcessStartInfo {FileName="explorer.exe",UseShellExecute=true};info.ArgumentList.Add(folder);System.Diagnostics.Process.Start(info);
    }
    async void LauncherNew_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await SaveLauncher(true);LauncherMessage.Text="已保存为新预设。";});
    async void LauncherDelete_Click(object sender,RoutedEventArgs e)=>await Run(async()=>RenderLauncher(await Rpc("launcher_delete",new {preset_id=launcherPresetId},true)));
    async void LauncherApply_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        await SaveLauncher();RenderLauncher(await Rpc("launcher_apply",new {config_hash=launcherHash},true));
    });
    async void LauncherStart_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        GameProcess.EnsureGameStopped();
        await SaveLauncher();
        if(LauncherInject.IsOn)
        {
            string dll=launcherView.S("plugin_path");
            if(!await Task.Run(()=>GameProcess.HasValidSignature(dll)))throw new InvalidOperationException("随包插件签名校验未通过，请重新安装完整插件包。");
        }
        var plan=await Rpc("launcher_plan",new {config_hash=launcherHash},true);
        launcherStarting=true;writes++;Buttons();
        string message="";
        try {LauncherMessage.Text=plan.B("inject")?"正在独立启动游戏，请完成 Windows 管理员授权。":"正在启动游戏。";message=await GameProcess.Launch(plan);}
        finally {launcherStarting=false;writes--;Buttons();await LoadLauncher();if(message.Length>0)LauncherMessage.Text=message;}
    });

    async Task ProbeLauncherUI(string output)
    {
        await Task.Delay(400);
        var fields=launcherFields;
        bool dependency=true;
        if(fields.GetValueOrDefault("FpsUnlock") is ToggleSwitch unlock&&fields.GetValueOrDefault("TargetFps") is NumberBox target)
        {bool before=unlock.IsOn;unlock.IsOn=false;dependency=!target.IsEnabled;unlock.IsOn=true;dependency=dependency&&target.IsEnabled;unlock.IsOn=before;}
        double firstY=fields["FpsUnlock"].TransformToVisual(Root).TransformPoint(new Windows.Foundation.Point()).Y;
        double scrollTop=LauncherFieldsScroll.TransformToVisual(Root).TransformPoint(new Windows.Foundation.Point()).Y;
        var result=new {page_visible=LauncherPage.Visibility==Visibility.Visible,field_count=fields.Count,independent_switches=fields.Values.OfType<ToggleSwitch>().Count()==18,numeric_fields=fields.Values.OfType<NumberBox>().Count()==3,character_fade_switch_available=fields.GetValueOrDefault("DisableCharFade") is ToggleSwitch fade&&fade.IsEnabled&&fade.Header?.ToString()=="反角色虚化",dependency_controls_verified=dependency,master_default_off=!LauncherInject.IsOn,preset_present=LauncherPresets.Items.Count>0,first_setting_visible=firstY>=scrollTop&&firstY<scrollTop+LauncherFieldsScroll.ActualHeight,launch_button_visible=LauncherStartButton.TransformToVisual(Root).TransformPoint(new Windows.Foundation.Point()).Y<Root.ActualHeight,game_launch_performed=false,plugin_file_modified=false};
        Directory.CreateDirectory(Path.GetDirectoryName(output)!);File.WriteAllText(output,JsonSerializer.Serialize(result,new JsonSerializerOptions{WriteIndented=true}));
        await Capture(output+".png");LauncherFieldsScroll.ChangeView(null,LauncherFieldsScroll.ScrollableHeight,null,true);await Task.Delay(200);await Capture(output+".rewards.png");
    }
}
