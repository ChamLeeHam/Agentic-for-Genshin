using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;
using System.Text.Json;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    async Task ProbeGlassUI(string path,bool expectOff)
    {
        if(loggedIn)throw new InvalidOperationException("Glass probe requires isolated offline data.");
        bool restored=glassEnabled==!expectOff&&GlassChoice.IsOn==!expectOff;
        bool native=GlassBrushes().Count()==6&&HomeGameCard.Background is AcrylicBrush&&HomeResinCard.Background is AcrylicBrush;
        bool policies=!SolidGlassRequired(true,true,false)&&SolidGlassRequired(false,true,false)&&SolidGlassRequired(true,false,false)&&SolidGlassRequired(true,true,true);
        bool highContrast=Root.Resources.ThemeDictionaries.TryGetValue("HighContrast",out var dictionary)&&dictionary is ResourceDictionary contrast&&contrast["GlassPanel"]is SolidColorBrush;
        if(expectOff)
        {
            bool off=GlassBrushes().All(brush=>brush.AlwaysUseFallback)&&Math.Abs(glassOpacity-.67)<.001;
            GlassChoice.IsOn=true;
            var saved=JsonDocument.Parse(File.ReadAllText(Path.Combine(DataDir,"WinUI设置.json"))).RootElement;
            bool retained=saved.B("glass")&&saved.S("fixture")=="preserve";
            bool passed=restored&&native&&policies&&highContrast&&off&&retained;
            File.WriteAllText(path,JsonSerializer.Serialize(new{passed,restored,native,policies,highContrast,off,retained}));
            if(!passed)throw new InvalidOperationException("Glass restart probe failed.");return;
        }
        await ProbeDesktopLayout(path+".layout.json");
        await ProbeGlassOpacity(path+".opacity.json");
        await ProbeControlGlass(path+".controls.json");
        Navigate("settings");await Task.Delay(250);GlassChoice.IsOn=false;
        bool fallback=GlassBrushes().All(brush=>brush.AlwaysUseFallback);
        var file=JsonDocument.Parse(File.ReadAllText(Path.Combine(DataDir,"WinUI设置.json"))).RootElement;
        bool persisted=!file.B("glass")&&file.S("fixture")=="preserve";
        await Task.Delay(250);await Capture(path+".solid.png");
        GlassChoice.IsOn=true;SetSolidGlass(true);bool systemFallback=GlassBrushes().All(brush=>brush.AlwaysUseFallback);ApplyGlassMaterial();
        GlassOpacityChoice.Value=67;await Task.Delay(420);GlassChoice.IsOn=false; // Restart must restore a nondefault opacity and the off state.
        bool ok=restored&&native&&policies&&highContrast&&fallback&&persisted&&systemFallback;
        File.WriteAllText(path,JsonSerializer.Serialize(new{passed=ok,restored,native,policies,highContrast,fallback,persisted,systemFallback,effects_enabled=windowsSettings.AdvancedEffectsEnabled,real_model_calls=0,real_qq_sends=0,real_sign_requests=0},new JsonSerializerOptions{WriteIndented=true}));
        if(!ok)throw new InvalidOperationException("Glass material probe failed.");
    }
}
