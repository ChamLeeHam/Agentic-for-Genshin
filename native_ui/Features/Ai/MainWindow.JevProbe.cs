using Microsoft.UI.Xaml;
using System.Text.Json;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async Task ProbeJevUI(string path)
    {
        // Only isolated --offline-preview data and artificial credentials.
        if((await Rpc("ai_config")).B("configured"))throw new InvalidOperationException("Jev probe needs a clean fixture.");
        Navigate("ai");await LoadAi();AiTabs.SelectedIndex=3;
        bool originalDefault=AiIntentProvider.SelectedIndex==0&&AiJevSettings.Visibility==Visibility.Collapsed;
        AiBaseUrl.Text="http://localhost:1234/v1";AiModel.Text="fixture-main";AiKey.Password="fixture-main-key";AiRemember.IsChecked=true;
        AiMultiAgentEnabled.IsChecked=true;AiIntentModel.Text="fixture-previous-intent";
        AiIntentProvider.SelectedIndex=1;AiJevBaseUrl.Text="https://api.zhizengzeng.com";AiJevModel.Text="jev-latest";AiJevKey.Password="fixture-jev-key";
        await SaveAi();var value=await Rpc("ai_config");
        bool saved=value.S("intent_provider")=="jev"&&value.S("jev_base_url")=="https://api.zhizengzeng.com/v1"&&value.S("jev_model")=="jev-latest"&&value.B("has_jev_key");
        bool masked=AiJevKey.Password.Length==0&&!value.TryGetProperty("jev_api_key",out _);
        bool shown=AiJevSettings.Visibility==Visibility.Visible&&AiIntentModel.Visibility==Visibility.Collapsed;
        await Task.Delay(700);Root.UpdateLayout();await Capture(path+".jev.png");
        AiJevClearButton.StartBringIntoView();await Task.Delay(400);Root.UpdateLayout();await Capture(path+".credentials.png");
        AiIntentProvider.SelectedIndex=0;await SaveAi();value=await Rpc("ai_config");
        bool switched=value.S("intent_provider")=="chat"&&value.S("intent_model")=="fixture-previous-intent"&&value.B("has_jev_key")&&AiJevSettings.Visibility==Visibility.Collapsed&&AiIntentModel.Visibility==Visibility.Visible;
        await Task.Delay(300);Root.UpdateLayout();await Capture(path+".original.png");
        AiIntentProvider.SelectedIndex=1;await SaveAi();value=await Rpc("ai_config");
        bool retained=value.S("intent_provider")=="jev"&&value.B("has_jev_key");
        await ClearJevKey();value=await Rpc("ai_config");
        bool cleared=value.S("intent_provider")=="chat"&&!value.B("has_jev_key")&&value.B("has_key");
        var runs=await Rpc("ai_runs");bool noCalls=runs.A("recent").Length==0;
        bool passed=originalDefault&&saved&&masked&&shown&&switched&&retained&&cleared&&noCalls;
        File.WriteAllText(path,JsonSerializer.Serialize(new{passed,original_default=originalDefault,jev_saved=saved,key_masked=masked,jev_fields_visible=shown,original_switch_preserved=switched,blank_key_retained=retained,clear_key_keeps_main=cleared,no_model_calls=noCalls,real_qq_sends=0}));
        if(!passed)throw new InvalidOperationException("Jev switch UI probe failed.");
    }
}
