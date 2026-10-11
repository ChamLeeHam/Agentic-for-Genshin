using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    Border DcBannerCard(JsonElement row, JsonElement wish)
    {
        var body = new StackPanel { Spacing = 12 };
        string url = DcJson.Text(row, "avatar");
        if (url.Length > 0) { var banner = DcImage(url, 390, 175); banner.HorizontalAlignment = HorizontalAlignment.Stretch; banner.Width = double.NaN; body.Children.Add(banner); }
        body.Children.Add(DcText(DcJson.Text(row, "version"), 19, true));
        body.Children.Add(DcText(DcJson.Text(row, "time"), 12, opacity: 0.65));
        body.Children.Add(DcText(DcJson.BannerState(row, DataToday), 12, true));
        var characters = new WrapPanel { ItemSpacing = 12, LineSpacing = 10 };
        var avatars = wish.ValueKind == JsonValueKind.Object && wish.TryGetProperty("avatar_list", out var map) ? map : default;
        foreach (var (key, label) in new[] { ("star5_role", "★5"), ("star4_role", "★4") })
            foreach (var name in DcJson.Array(row, key).Where(item => item.ValueKind == JsonValueKind.String).Select(item => item.GetString()!))
            {
                var item = new StackPanel { Spacing = 5, Width = 75 }; item.Children.Add(DcImage(DcJson.Text(avatars, name), 46, 46));
                item.Children.Add(DcText(name + " " + label, 11)); characters.Children.Add(item);
            }
        body.Children.Add(characters); return DcCard(body);
    }
    void RenderDataWish()
    {
        DcSource("wish"); var wish = DataPayload("wish");
        var rows = DcJson.Array(wish, DataWishType.SelectedIndex == 1 ? "weapon" : "result")
            .Where(row => DataSearch.Text.Trim().Length == 0 || string.Join(" ", DcJson.Array(row, "star5_role").Concat(DcJson.Array(row, "star4_role")).Select(item => item.ToString()).Append(DcJson.Text(row, "version"))).Contains(DataSearch.Text.Trim(), StringComparison.OrdinalIgnoreCase));
        rows = DataSort.SelectedIndex == 1 ? rows.OrderBy(row => DcJson.BannerDates(row).Start) : rows.OrderByDescending(row => DcJson.BannerDates(row).Start);
        var all = rows.ToArray(); var cards = DcWrap(340, 3);
        foreach (var row in all.Take(dataShown)) cards.Children.Add(DcBannerCard(row, wish));
        DcSection(DataWishType.SelectedIndex == 1 ? "武器卡池历史" : "角色卡池历史", cards); DcMore(all.Length);
    }
    Border DcRerunCard(JsonElement row)
    {
        var body = new StackPanel { Spacing = 12 }; body.Children.Add(DcHeading(DcJson.Name(row), DcJson.Text(row, "avatar"), "历史 UP " + DcJson.Text(row, "up_times", "—") + " 次"));
        double? days = DcJson.Number(row, "days"), average = DcJson.Number(row, "avg_days");
        body.Children.Add(DcText(DcJson.Format(days, "0", " 天未 UP"), 26, true));
        if (average > 0 && days.HasValue)
        {
            body.Children.Add(new ProgressBar { Minimum = 0, Maximum = 100, Value = Math.Clamp(days.Value / average.Value * 100, 0, 100), Height = 5 });
            body.Children.Add(DcText(days >= average ? $"已超过历史平均间隔 {DcJson.Format(days - average, "0")} 天" : "尚未达到历史平均间隔", 12, opacity: 0.65));
        }
        body.Children.Add(DcText($"平均间隔 {DcJson.Format(average, "0", " 天")}", 12));
        body.Children.Add(DcText($"最长间隔 {DcJson.Format(DcJson.Number(row, "max_gap_days"), "0", " 天")} · {DcJson.Text(row, "max_gap_pool", "—")}", 12, opacity: 0.65));
        body.Children.Add(DcText($"最短间隔 {DcJson.Format(DcJson.Number(row, "min_gap_days"), "0", " 天")} · {DcJson.Text(row, "min_gap_pool", "—")}", 12, opacity: 0.65));
        body.Children.Add(DcText("历史 UP：" + string.Join(" · ", DcJson.Array(row, "history").Select(item => item.ToString())), 12));
        return DcCard(body);
    }
    void RenderDataRerun()
    {
        DcSource("rerun"); DataBody.Children.Add(DcText("历史间隔仅用于观察，不代表官方未来复刻排期。", 12, opacity: 0.65));
        var groups = DcJson.Array(DataPayload("rerun"), "result");
        var rows = DataRerunGroup.SelectedIndex == 0 ? groups.SelectMany(DcJson.Elements) : DcJson.Elements(groups.ElementAtOrDefault(DataRerunGroup.SelectedIndex - 1)).AsEnumerable();
        rows = DcSearchRows(rows, "role");
        rows = DataSort.SelectedIndex switch { 1 => rows.OrderBy(row => DcJson.Number(row, "avg_days")), 2 => rows.OrderByDescending(row => DcJson.Number(row, "up_times")), _ => rows.OrderByDescending(row => DcJson.Number(row, "days")) };
        var all = rows.ToArray(); var cards = DcWrap(); foreach (var row in all.Take(dataShown)) cards.Children.Add(DcRerunCard(row));
        DcSection("复刻间隔与 UP 历史", cards); DcMore(all.Length);
    }
}
