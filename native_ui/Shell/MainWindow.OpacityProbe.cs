using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;
using System.Text.Json;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async Task ProbeGlassOpacity(string path)
    {
        if(loggedIn)throw new InvalidOperationException("Opacity probe needs isolated offline data.");
        theme="light";ApplyTheme();
        AcrylicBrush Panel()=>(AcrylicBrush)((ResourceDictionary)Root.Resources.ThemeDictionaries["Light"])["GlassPanel"];
        bool initial=Math.Abs(glassOpacity-.58)<.001&&Math.Abs(Panel().Opacity-.58)<.001;
        GlassOpacityChoice.Value=45;bool changed=Math.Abs(Panel().Opacity-.45)<.001;
        await Task.Delay(420);
        var saved=JsonDocument.Parse(File.ReadAllText(Path.Combine(DataDir,"WinUI设置.json"))).RootElement;
        bool persisted=saved.GetProperty("glass_opacity").GetDouble()==.45&&saved.S("fixture")=="preserve";
        GlassChoice.IsOn=false;bool fallback=Panel().AlwaysUseFallback&&Panel().Opacity==1&&!GlassOpacityChoice.IsEnabled;
        GlassChoice.IsOn=true;bool restored=Math.Abs(Panel().Opacity-.45)<.001;
        GlassOpacityChoice.Value=58;await Task.Delay(420);
        Navigate("settings");await Task.Delay(180);await Capture(path+".settings.png");
        bool passed=initial&&changed&&persisted&&fallback&&restored;
        File.WriteAllText(path,JsonSerializer.Serialize(new{passed,initial,changed,persisted,fallback,restored,real_model_calls=0,real_sign_requests=0,real_qq_sends=0}));
        if(!passed)throw new InvalidOperationException("Opacity probe failed.");
    }
}
