using Microsoft.UI.Input;
using Microsoft.UI.Xaml;
using Microsoft.UI.Windowing;
using System.Runtime.InteropServices;
using System.Text.Json;
using Windows.Foundation;
using Windows.Graphics;
namespace GenshinAssistant;

public sealed partial class MainWindow
{
    RectInt32? avatarInputRectangle;
    int captionWidth,captionHeight;
    bool chromeEventsAttached;
    void TitleBar_Loaded(object sender,RoutedEventArgs e)
    {
        if(!chromeEventsAttached&&Root.XamlRoot!=null){Root.XamlRoot.Changed+=(_,_)=>UpdateTitleBarInput();chromeEventsAttached=true;}
        UpdateTitleBarInput();
    }
    void TitleBar_SizeChanged(object sender,SizeChangedEventArgs e)=>UpdateTitleBarInput();
    void UpdateTitleBarInput()
    {
        if(!ExtendsContentIntoTitleBar||Root.XamlRoot==null||AvatarButton==null||AvatarButton.ActualWidth<=0)return;
        double scale=Root.XamlRoot.RasterizationScale;
        var bounds=AvatarButton.TransformToVisual(Root).TransformBounds(new Rect(0,0,AvatarButton.ActualWidth,AvatarButton.ActualHeight));
        int left=(int)Math.Floor(bounds.Left*scale),top=(int)Math.Floor(bounds.Top*scale);
        var rectangle=new RectInt32(left,top,(int)Math.Ceiling(bounds.Right*scale)-left,(int)Math.Ceiling(bounds.Bottom*scale)-top);
        int width=Math.Max(0,(int)Math.Floor(Root.ActualWidth*scale)-AppWindow.TitleBar.RightInset);
        int height=(int)Math.Ceiling(TitleBar.ActualHeight*scale);
        var input=InputNonClientPointerSource.GetForWindowId(AppWindow.Id);
        var drag=new List<RectInt32>();
        // Reserve the account control as a client area; the remainder of the
        // entire header is a native caption, including its blank top/bottom.
        if(left>0)drag.Add(new RectInt32(0,0,Math.Min(left,width),height));
        int right=rectangle.X+rectangle.Width;
        if(right<width)drag.Add(new RectInt32(right,0,width-right,height));
        int columnWidth=Math.Max(0,Math.Min(right,width)-left);
        if(columnWidth>0&&top>0)drag.Add(new RectInt32(left,0,columnWidth,Math.Min(top,height)));
        int bottom=rectangle.Y+rectangle.Height;
        if(columnWidth>0&&bottom<height)drag.Add(new RectInt32(left,bottom,columnWidth,height-bottom));
        var existing=input.GetRegionRects(NonClientRegionKind.Caption);
        if(avatarInputRectangle.HasValue&&avatarInputRectangle.Value.Equals(rectangle)&&captionWidth==width&&captionHeight==height&&existing.SequenceEqual(drag))return;
        input.SetRegionRects(NonClientRegionKind.Caption,drag.ToArray());
        input.SetRegionRects(NonClientRegionKind.Passthrough,[rectangle]);
        avatarInputRectangle=rectangle;
        captionWidth=width;captionHeight=height;
    }

    // Own-window verification only; it sends no mouse input to the user's desktop.
    [StructLayout(LayoutKind.Sequential)]struct ChromePoint{public int X,Y;}
    [DllImport("user32.dll")]static extern bool ClientToScreen(nint window,ref ChromePoint point);
    [DllImport("user32.dll",EntryPoint="SendMessageW")]static extern nint ChromeMessage(nint window,uint message,nint wParam,nint lParam);
    int Hit(double x,double y)
    {
        double scale=Root.XamlRoot.RasterizationScale;var p=new ChromePoint{X=(int)Math.Round(x*scale),Y=(int)Math.Round(y*scale)};ClientToScreen(Handle,ref p);
        return (int)ChromeMessage(Handle,0x84,0,(nint)((p.Y&0xffff)<<16|(p.X&0xffff)));
    }
    object ChromeSnapshot(string phase)
    {
        UpdateTitleBarInput();var bounds=AvatarButton.TransformToVisual(Root).TransformBounds(new Rect(0,0,AvatarButton.ActualWidth,AvatarButton.ActualHeight));
        var hits=new[]{Hit(12,6),Hit(120,TitleBar.ActualHeight/2),Hit(Math.Min(450,bounds.Left-30),6),Hit(Math.Min(450,bounds.Left-30),TitleBar.ActualHeight-6),Hit(bounds.X+bounds.Width/2,5)};
        int avatar=Hit(bounds.X+bounds.Width/2,bounds.Y+bounds.Height/2);
        double inset=AppWindow.TitleBar.RightInset/Root.XamlRoot.RasterizationScale;
        var buttons=new[]{Hit(Root.ActualWidth-inset*5/6,24),Hit(Root.ActualWidth-inset/2,24),Hit(Root.ActualWidth-inset/6,24)};
        return new{phase,scale=Root.XamlRoot.RasterizationScale,caption_hits=hits,avatar_hit=avatar,system_button_hits=buttons,caption_ok=hits.All(v=>v==2),avatar_ok=avatar==1,buttons_ok=buttons.SequenceEqual(new[]{8,9,20})};
    }
    async Task ProbeChrome(string destination)
    {
        var results=new List<object>{ChromeSnapshot("normal")};var original=AppWindow.Size;
        AppWindow.Resize(new SizeInt32(original.Width-160,original.Height-50));await Task.Delay(350);results.Add(ChromeSnapshot("resized"));
        if(AppWindow.Presenter is OverlappedPresenter presenter){presenter.Maximize();await Task.Delay(350);results.Add(ChromeSnapshot("maximized"));presenter.Restore();await Task.Delay(350);results.Add(ChromeSnapshot("restored"));}
        Directory.CreateDirectory(Path.GetDirectoryName(destination)!);File.WriteAllText(destination,JsonSerializer.Serialize(results,new JsonSerializerOptions{WriteIndented=true}));
    }
}
