using Microsoft.UI.Composition;
using Microsoft.UI.Xaml.Hosting;
using System.Numerics;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    bool ShouldAnimateNavigation()
    {
        // Frequent keyboard navigation responds immediately, with no entrance motion.
        Windows.System.VirtualKey[] keys=[Windows.System.VirtualKey.Tab,Windows.System.VirtualKey.Enter,Windows.System.VirtualKey.Space,Windows.System.VirtualKey.Up,Windows.System.VirtualKey.Down,Windows.System.VirtualKey.Left,Windows.System.VirtualKey.Right];
        return keys.All(key=>(Microsoft.UI.Input.InputKeyboardSource.GetKeyStateForCurrentThread(key)&Windows.UI.Core.CoreVirtualKeyStates.Down)==0);
    }
    void AnimatePageEntrance()
    {
        if (PageHost == null) return;

        // Only the content moves; navigation, notifications and status stay in place.
        ElementCompositionPreview.SetIsTranslationEnabled(PageHost, true);
        var visual = ElementCompositionPreview.GetElementVisual(PageHost);
        // Replace any unfinished transition immediately on rapid navigation.
        visual.StopAnimation("Opacity");
        visual.StopAnimation("Translation");
        visual.Opacity = 1;
        visual.Properties.InsertVector3("Translation", Vector3.Zero);
        if (!windowsSettings.AnimationsEnabled) return;

        var compositor = visual.Compositor;
        using var easing = compositor.CreateCubicBezierEasingFunction(
            new Vector2(0.2f, 0), new Vector2(0.2f, 1));
        using var fade = compositor.CreateScalarKeyFrameAnimation();
        fade.Duration = TimeSpan.FromMilliseconds(220);
        fade.StopBehavior = AnimationStopBehavior.SetToFinalValue;
        fade.InsertKeyFrame(0, 0);
        fade.InsertKeyFrame(1, 1, easing);

        using var slide = compositor.CreateVector3KeyFrameAnimation();
        slide.Duration = fade.Duration;
        slide.StopBehavior = AnimationStopBehavior.SetToFinalValue;
        slide.InsertKeyFrame(0, new Vector3(0, 12, 0));
        slide.InsertKeyFrame(1, Vector3.Zero, easing);

        visual.StartAnimation("Opacity", fade);
        visual.StartAnimation("Translation", slide);
    }
}
