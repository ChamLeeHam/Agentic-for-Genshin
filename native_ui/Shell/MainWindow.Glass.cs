using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using System.Text.Json;
using System.Text.Json.Nodes;
using Windows.UI.ViewManagement;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    bool glassEnabled=true;
    double glassOpacity=.58;
    bool glassAppearancePending;
    readonly DispatcherTimer glassSaveTimer=new(){Interval=TimeSpan.FromMilliseconds(300)};
    readonly AccessibilitySettings glassAccessibility=new();
    void InitializeGlassMaterial()
    {
        windowsSettings.AdvancedEffectsEnabledChanged+=GlassEffects_Changed;
        Root.ActualThemeChanged+=GlassTheme_Changed;
        glassSaveTimer.Tick+=(_,_)=>{glassSaveTimer.Stop();glassAppearancePending=false;SaveAppearanceSettings();};
        ApplyGlassMaterial();
    }
    void StopGlassMaterial()
    {
        glassSaveTimer.Stop();if(glassAppearancePending&&ready){glassAppearancePending=false;SaveAppearanceSettings();}
        windowsSettings.AdvancedEffectsEnabledChanged-=GlassEffects_Changed;
        Root.ActualThemeChanged-=GlassTheme_Changed;
    }
    void GlassEffects_Changed(UISettings sender,object args)=>DispatcherQueue.TryEnqueue(ApplyGlassMaterial);
    // AccessibilitySettings.HighContrastChanged needs a UWP CoreWindow. WinUI's
    // theme resources and the existing ColorValuesChanged handler cover contrast changes.
    void GlassTheme_Changed(FrameworkElement sender,object args)=>ApplyGlassMaterial();
    static bool SolidGlassRequired(bool enabled,bool effects,bool contrast)=>!enabled||!effects||contrast;
    IEnumerable<AcrylicBrush> GlassBrushes()
    {
        foreach(var dictionary in Root.Resources.ThemeDictionaries.Values.OfType<ResourceDictionary>())
            foreach(string key in new[]{"GlassPanel","WorkspaceBrush","ComboBoxDropDownBackground"})
                if(dictionary.TryGetValue(key,out var value)&&value is AcrylicBrush brush)yield return brush;
    }
    void SetSolidGlass(bool value)
    {
        foreach(var brush in GlassBrushes())brush.AlwaysUseFallback=value;
        SetControlGlassFallback(value);
        foreach(string themeName in new[]{"Light","Dark"})
            if(Root.Resources.ThemeDictionaries[themeName]is ResourceDictionary dictionary)
                foreach(string key in new[]{"GlassPanel","WorkspaceBrush"})
                    if(dictionary[key]is AcrylicBrush brush)brush.Opacity=value?1:themeName=="Light"?Math.Min(1,glassOpacity+(key=="WorkspaceBrush"?.10:0)):1;
        if(GlassOpacityChoice!=null)GlassOpacityChoice.IsEnabled=!value;
    }
    void ApplyGlassMaterial()=>SetSolidGlass(SolidGlassRequired(glassEnabled,windowsSettings.AdvancedEffectsEnabled,glassAccessibility.HighContrast));
    void ReadAppearanceSettings(string path)
    {
        try
        {
            if(!File.Exists(path))return;
            using var document=JsonDocument.Parse(File.ReadAllText(path));var value=document.RootElement;
            if(value.ValueKind!=JsonValueKind.Object)return;
            theme=value.S("theme","system");
            if(value.TryGetProperty("glass",out var glass)&&glass.ValueKind is JsonValueKind.True or JsonValueKind.False)glassEnabled=glass.GetBoolean();
            if(value.TryGetProperty("glass_opacity",out var opacity)&&opacity.ValueKind==JsonValueKind.Number&&opacity.TryGetDouble(out double saved)&&double.IsFinite(saved))glassOpacity=Math.Clamp(saved,.40,.90);
        }
        catch(Exception ex)when(ex is IOException or UnauthorizedAccessException or JsonException){}
    }
    void SaveAppearanceSettings()
    {
        string path=Path.Combine(DataDir,"WinUI设置.json"),temporary=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        try
        {
            JsonObject value=new();
            if(File.Exists(path))value=JsonNode.Parse(File.ReadAllText(path))as JsonObject??new();
            value["theme"]=theme;value["glass"]=glassEnabled;value["glass_opacity"]=glassOpacity;
            File.WriteAllText(temporary,value.ToJsonString());File.Move(temporary,path,true);
        }
        catch(Exception ex)when(ex is IOException or UnauthorizedAccessException or JsonException){ShowNotice("外观已应用，配置暂时未保存，请稍后重试。",InfoBarSeverity.Warning);}
        finally{try{if(File.Exists(temporary))File.Delete(temporary);}catch(IOException){}catch(UnauthorizedAccessException){}}
    }
    void GlassOpacity_Changed(object sender,Microsoft.UI.Xaml.Controls.Primitives.RangeBaseValueChangedEventArgs e)
    {
        if(GlassOpacityValue!=null)GlassOpacityValue.Text=$"{e.NewValue:0}%";
        if(rendering||!ready)return;
        glassOpacity=Math.Clamp(e.NewValue/100,.40,.90);ApplyGlassMaterial();
        glassAppearancePending=true;glassSaveTimer.Stop();glassSaveTimer.Start();
    }
    void GlassChoice_Toggled(object sender,RoutedEventArgs e)
    {
        if(rendering||!ready)return;
        glassEnabled=GlassChoice.IsOn;ApplyGlassMaterial();SaveAppearanceSettings();
    }
}
