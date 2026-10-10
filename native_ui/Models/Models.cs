using System.ComponentModel;
using System.Text.Json;
namespace GenshinAssistant;
public sealed class CardRow : INotifyPropertyChanged
{
    public event PropertyChangedEventHandler? PropertyChanged;
    public string Name {get;private set;}="";
    public string Old {get;private set;}="";
    public string NewText {get;private set;}="";
    public string Note {get;private set;}="";
    public bool Apply {get;private set;}
    public bool CanApply {get;private set;}
    public void Update(JsonElement value)
    {
        Name=value.S("name");Old=Display(value,"old");NewText=Display(value,"new");Note=value.S("note");Apply=value.B("apply");
        CanApply=value.TryGetProperty("new",out var n)&&n.ValueKind!=JsonValueKind.Null;
        PropertyChanged?.Invoke(this,new PropertyChangedEventArgs(null));
    }
    static string Display(JsonElement e,string key)=>e.S(key) is "0" or "None"?"":e.S(key);
}
public sealed record ImageItem(string Path,string Start){public string Name=>System.IO.Path.GetFileName(Path);}
public sealed record SignRecord(string Kind,string Target,string Status,string Detail);
public sealed record TestRecord(string Name,string Status,string Quantity,string Note);
public sealed record WishAccount(string Uid,string Label,bool CanFetch){public override string ToString()=>Label;}
public sealed record WishSummary(string Name,string Total,string Five,string Four,string Since,string Average,string Rate);
public sealed class WishRecord : INotifyPropertyChanged
{
    public event PropertyChangedEventHandler? PropertyChanged;
    public string Time {get;}
    public string Name {get;}
    public string Star {get;}
    public string Pool {get;}
    public string Kind {get;}
    public string Interval {get;}
    public string Rank {get;}
    public WeaponIcon? Icon {get;}
    public bool HasWeapon=>Icon!=null||Kind is "武器" or "Weapon" or "weapon";
    public Microsoft.UI.Xaml.Visibility IconVisibility=>HasWeapon?Microsoft.UI.Xaml.Visibility.Visible:Microsoft.UI.Xaml.Visibility.Collapsed;
    public Windows.UI.Text.FontWeight RarityWeight=>Rank is "5" or "4"?Microsoft.UI.Text.FontWeights.Bold:Microsoft.UI.Text.FontWeights.Normal;
    public Microsoft.UI.Xaml.Media.Brush RarityBrush {get;private set;}=null!;
    public WishRecord(string time,string name,string star,string pool,string kind,string interval,string rank,WeaponIcon? icon,bool dark)
    {
        Time=time;Name=name;Star=star;Pool=pool;Kind=kind;Interval=interval;Rank=rank;Icon=icon;UpdateTheme(dark);
    }
    public void UpdateTheme(bool dark)
    {
        var color=Rank switch
        {
            "5"=>dark?Windows.UI.Color.FromArgb(255,255,177,74):Windows.UI.Color.FromArgb(255,196,100,8),
            "4"=>dark?Windows.UI.Color.FromArgb(255,217,184,255):Windows.UI.Color.FromArgb(255,145,105,191),
            _=>dark?Windows.UI.Color.FromArgb(255,255,255,255):Windows.UI.Color.FromArgb(255,25,30,36)
        };
        RarityBrush=new Microsoft.UI.Xaml.Media.SolidColorBrush(color);PropertyChanged?.Invoke(this,new PropertyChangedEventArgs(nameof(RarityBrush)));
    }
}
