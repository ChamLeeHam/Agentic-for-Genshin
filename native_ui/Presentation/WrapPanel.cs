using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Foundation;

namespace GenshinAssistant;

/// <summary>Wraps existing toolbar controls without changing their commands or bindings.</summary>
public sealed class WrapPanel : Panel
{
    public static readonly DependencyProperty ItemSpacingProperty = DependencyProperty.Register(
        nameof(ItemSpacing), typeof(double), typeof(WrapPanel), new PropertyMetadata(8d, SpacingChanged));
    public static readonly DependencyProperty LineSpacingProperty = DependencyProperty.Register(
        nameof(LineSpacing), typeof(double), typeof(WrapPanel), new PropertyMetadata(8d, SpacingChanged));

    public double ItemSpacing { get => (double)GetValue(ItemSpacingProperty); set => SetValue(ItemSpacingProperty, value); }
    public double LineSpacing { get => (double)GetValue(LineSpacingProperty); set => SetValue(LineSpacingProperty, value); }
    static void SpacingChanged(DependencyObject sender, DependencyPropertyChangedEventArgs e) => ((WrapPanel)sender).InvalidateMeasure();

    protected override Size MeasureOverride(Size availableSize)
    {
        double limit = double.IsInfinity(availableSize.Width) ? double.MaxValue : Math.Max(0, availableSize.Width);
        double x = 0, y = 0, lineHeight = 0, width = 0;
        foreach (var child in Children)
        {
            if (child.Visibility == Visibility.Collapsed) continue;
            child.Measure(new Size(availableSize.Width, double.PositiveInfinity));
            double childWidth = Math.Min(limit, child.DesiredSize.Width);
            double gap = x > 0 ? ItemSpacing : 0;
            if (x > 0 && x + gap + childWidth > limit)
            {
                y += lineHeight + LineSpacing; x = 0; lineHeight = 0; gap = 0;
            }
            x += gap + childWidth;
            lineHeight = Math.Max(lineHeight, child.DesiredSize.Height);
            width = Math.Max(width, x);
        }
        return new Size(width, y + lineHeight);
    }

    protected override Size ArrangeOverride(Size finalSize)
    {
        double x = 0, y = 0, lineHeight = 0;
        foreach (var child in Children)
        {
            if (child.Visibility == Visibility.Collapsed) continue;
            double width = Math.Min(finalSize.Width, child.DesiredSize.Width);
            double gap = x > 0 ? ItemSpacing : 0;
            if (x > 0 && x + gap + width > finalSize.Width)
            {
                y += lineHeight + LineSpacing; x = 0; lineHeight = 0; gap = 0;
            }
            x += gap;
            child.Arrange(new Rect(x, y, width, child.DesiredSize.Height));
            x += width;
            lineHeight = Math.Max(lineHeight, child.DesiredSize.Height);
        }
        return finalSize;
    }
}
