using Microsoft.UI;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using System.Text.Json;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    static TextBlock DcText(string text, double size = 13, bool bold = false, double opacity = 1) => new()
    {
        Text = text, FontSize = size, TextWrapping = TextWrapping.Wrap, Opacity = opacity,
        FontWeight = new Windows.UI.Text.FontWeight { Weight = (ushort)(bold ? 600 : 400) }
    };
    Border DcCard(UIElement content) => new() { Child = content, Style = (Style)Root.Resources["CardStyle"], Padding = new Thickness(18) };
    void DcSection(string title, UIElement content)
    {
        var section = new StackPanel { Spacing = 10 };
        section.Children.Add(DcText(title, 18, true)); section.Children.Add(content); DataBody.Children.Add(section);
    }
    WrapPanel DcWrap(double minimum = 320, int maximumColumns = 3)
    {
        var wrap = new WrapPanel { ItemSpacing = 14, LineSpacing = 14 };
        wrap.SizeChanged += (_, args) =>
        {
            double available = args.NewSize.Width;
            int columns = Math.Clamp((int)((available + 14) / (minimum + 14)), 1, maximumColumns);
            // Leave a pixel for WinUI layout rounding so the last card stays in its row.
            double width = Math.Max(0, Math.Floor((available - 14 * (columns - 1)) / columns) - 1);
            foreach (var child in wrap.Children.OfType<FrameworkElement>()) if (Math.Abs(child.Width - width) > 0.5 || double.IsNaN(child.Width)) child.Width = width;
        };
        return wrap;
    }
    Image DcImage(string url, double width = 46, double height = 46)
    {
        var image = new Image { Width = width, Height = height, Stretch = Stretch.UniformToFill };
        if (dataClient == null || !DataCenterClient.IsImageUrl(url)) return image;
        var token = dataRenderCancellation?.Token ?? dataLifetime.Token;
        image.Loaded += async (_, _) =>
        {
            try
            {
                string path = DataOffline ? dataClient.CachedImage(url) : await dataClient.Image(url, token);
                if (!token.IsCancellationRequested && !dataClosed) image.Source = Picture(path);
            }
            catch (OperationCanceledException) { }
        };
        return image;
    }
    StackPanel DcHeading(string name, string avatar, string subtitle = "")
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 12 };
        if (avatar.Length > 0) row.Children.Add(new Border { Child = DcImage(avatar), CornerRadius = new CornerRadius(12) });
        var text = new StackPanel { Spacing = 4, VerticalAlignment = VerticalAlignment.Center };
        text.Children.Add(DcText(name, 17, true)); if (subtitle.Length > 0) text.Children.Add(DcText(subtitle, 12, opacity: 0.65));
        row.Children.Add(text); return row;
    }
    void DcSource(string key, DataCenterDataset? source = null)
    {
        source ??= dataSets.GetValueOrDefault(key);
        string name = key switch { "role" => "角色练度", "spiral" => "深境螺旋", "stygian" => "幽境危战", "wish" => "卡池历史", _ => "复刻间隔" };
        if (source?.Available != true) { DataBody.Children.Add(DcCard(DcText($"{name}数据暂不可用，稍后可点击刷新。"))); return; }
        string updated = DcJson.Text(source.Payload, "last_update", "来源未标注更新时间");
        DataBody.Children.Add(DcText($"{name} · {DcJson.Text(source.Payload, "version")} · 来源更新：{updated}\n"
            + $"获取时间：{source.FetchedAt.ToOffset(TimeSpan.FromHours(8)):yyyy-MM-dd HH:mm}（北京时间）"
            + (source.Cached ? " · 缓存数据" : "") + (source.Error.Length > 0 ? $" · {source.Error}" : ""), 12, opacity: 0.65));
    }
    IEnumerable<JsonElement> DcSearchRows(IEnumerable<JsonElement> rows, string field = "name")
    {
        string search = DataSearch.Text.Trim();
        return search.Length == 0 ? rows : rows.Where(row => DcJson.Text(row, field).Contains(search, StringComparison.OrdinalIgnoreCase)
            || DcJson.Text(row, "ename").Contains(search, StringComparison.OrdinalIgnoreCase));
    }
    IEnumerable<JsonElement> DcStarRows(IEnumerable<JsonElement> rows) => DataStars.SelectedIndex == 0 ? rows :
        rows.Where(row => DcJson.Number(row, "star") == (DataStars.SelectedIndex == 1 ? 5 : 4));
    void DcMore(int total)
    {
        DataBody.Children.Add(DcText($"已显示 {Math.Min(dataShown, total)} / {total} 项", 12, opacity: 0.65));
        if (total <= dataShown) return;
        var more = new Button { Content = "加载更多", HorizontalAlignment = HorizontalAlignment.Left };
        more.Click += (_, _) => { dataShown += 24; RenderDataCenter(); };
        DataBody.Children.Add(more);
    }
    void DcRankRows(string title, IEnumerable<JsonElement> rows, int maximum = 10, bool changes = false)
    {
        var list = new StackPanel { Spacing = 14 }; int rank = 0;
        foreach (var row in rows.Take(maximum))
        {
            rank++; var entry = new Grid { ColumnSpacing = 12 };
            entry.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(32) });
            entry.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            entry.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            entry.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(170) });
            entry.Children.Add(DcText(rank.ToString(), 14, opacity: 0.55));
            var icon = DcImage(DcJson.Text(row, "avatar"), 38, 38); Grid.SetColumn(icon, 1); entry.Children.Add(icon);
            var main = new StackPanel { Spacing = 6 }; main.Children.Add(DcText(DcJson.Name(row), 14, true));
            main.Children.Add(new ProgressBar { Minimum = 0, Maximum = 100, Value = Math.Clamp(DcJson.Number(row, "use_rate") ?? 0, 0, 100), Height = 5 });
            Grid.SetColumn(main, 2); entry.Children.Add(main);
            var meta = new StackPanel { Spacing = 3 }; meta.Children.Add(DcText($"使用率 {DcJson.Percent(row, "use_rate")}", 13, true));
            meta.Children.Add(DcText($"持有率 {DcJson.Percent(row, "own_rate")} · C{DcJson.Format(DcJson.Number(row, "collection"), "0.##")}", 11, opacity: 0.65));
            if (changes) meta.Children.Add(DcText($"变化 {DcJson.Format(DcJson.Number(row, "use_rate_change"), "+0.#;-0.#;0", " 个百分点")}", 11, opacity: 0.65));
            Grid.SetColumn(meta, 3); entry.Children.Add(meta); list.Children.Add(entry);
        }
        if (rank == 0) list.Children.Add(DcText("当前筛选下暂无样本。", opacity: 0.65));
        DcSection(title, DcCard(list));
    }
}
