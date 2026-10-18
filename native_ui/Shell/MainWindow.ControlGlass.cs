using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;
using Windows.UI;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    sealed record ControlGlass(LinearGradientBrush Brush,Color[] Original,Color Solid);
    readonly List<ControlGlass> controlGlass=new();
    static readonly string[] controlGlassKeys=["ButtonBackground","ButtonBackgroundPointerOver","ButtonBackgroundPressed","ComboBoxBackground","ComboBoxBackgroundPointerOver","ComboBoxBackgroundPressed","ComboBoxBackgroundUnfocused","TextControlBackground","TextControlBackgroundPointerOver","TextControlBackgroundFocused","AccentButtonBackground","AccentButtonBackgroundPointerOver","AccentButtonBackgroundPressed"];
    void SetControlGlassFallback(bool solid)
    {
        if(controlGlass.Count==0)
            foreach(string themeName in new[]{"Light","Dark"})
            {
                if(Root.Resources.ThemeDictionaries[themeName]is not ResourceDictionary dictionary)continue;
                bool dark=themeName=="Dark";
                foreach(string key in controlGlassKeys)
                {
                    if(!dictionary.TryGetValue(key,out var value)||value is not LinearGradientBrush brush)continue;
                    bool accent=key.StartsWith("Accent",StringComparison.Ordinal);
                    Color fallback=accent?Color.FromArgb(255,232,196,119):dark?Color.FromArgb(255,42,53,71):Color.FromArgb(255,247,250,255);
                    controlGlass.Add(new(brush,brush.GradientStops.Select(stop=>stop.Color).ToArray(),fallback));
                }
            }
        // Mutating the existing brushes updates every theme-resource consumer immediately.
        foreach(var entry in controlGlass)
            for(int i=0;i<entry.Brush.GradientStops.Count;i++)entry.Brush.GradientStops[i].Color=solid?entry.Solid:entry.Original[i];
    }
    bool ControlGlassIsSolid()=>controlGlass.Count==26&&controlGlass.All(entry=>entry.Brush.GradientStops.All(stop=>stop.Color==entry.Solid));
    bool ControlGlassHasTransparency()=>controlGlass.Count==26&&controlGlass.All(entry=>entry.Brush.GradientStops.Any(stop=>stop.Color.A<255));
}
