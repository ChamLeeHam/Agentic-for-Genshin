using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    static Dictionary<string, JsonElement> DcRankIndex(JsonElement payload) => DcJson.BattleRows(payload, "ranks")
        .GroupBy(DcJson.Name).ToDictionary(group => group.Key, group => group.First(), StringComparer.Ordinal);

    void RenderDataRoles()
    {
        DcSource("role"); var rows = DcStarRows(DcSearchRows(DcJson.Array(DataPayload("role"), "result"), "role"));
        var spiral = DcRankIndex(DataPayload("spiral")); var stygian = DcRankIndex(DataPayload("stygian"));
        rows = DataSort.SelectedIndex switch
        {
            1 => rows.OrderByDescending(row => DcJson.Number(stygian.GetValueOrDefault(DcJson.Name(row)), "use_rate")),
            2 => rows.OrderByDescending(row => DcJson.Number(row, "avg_level")),
            3 => rows.OrderByDescending(row => DcJson.Number(row, "avg_class")),
            4 => rows.OrderByDescending(row => DcJson.Number(row, "role_sum")),
            _ => rows.OrderByDescending(row => DcJson.Number(spiral.GetValueOrDefault(DcJson.Name(row)), "use_rate"))
        };
        var all = rows.ToArray(); var cards = DcWrap(325, 3);
        foreach (var row in all.Take(dataShown))
        {
            string name = DcJson.Name(row); var body = new StackPanel { Spacing = 12 };
            body.Children.Add(DcHeading(name, DcJson.Text(row, "avatar"), $"{DcJson.Text(row, "star")} 星 · 样本 {DcJson.Format(DcJson.Number(row, "role_sum"), "N0")}"));
            body.Children.Add(DcText($"平均等级 {DcJson.Format(DcJson.Number(row, "avg_level"))}   命座 C{DcJson.Format(DcJson.Number(row, "avg_class"), "0.##")}"));
            body.Children.Add(DcText($"平均天赋 {DcJson.Format(DcJson.Number(row, "ability1"))} / {DcJson.Format(DcJson.Number(row, "ability2"))} / {DcJson.Format(DcJson.Number(row, "ability3"))}", 12, opacity: 0.65));
            body.Children.Add(DcText($"深境使用率 {DcJson.Percent(spiral.GetValueOrDefault(name), "use_rate")} · 幽境 {DcJson.Percent(stygian.GetValueOrDefault(name), "use_rate")}", 12));
            body.Children.Add(DcText($"平均圣遗物分 {DcJson.Format(DcJson.Number(row, "artifacts"))}", 12, opacity: 0.65));
            body.Children.Add(DcText("常用武器：" + string.Join("、", DcJson.Array(row, "weapon").Take(2).Select(item => DcJson.Name(item) + " " + DcJson.Percent(item, "rate"))), 12));
            body.Children.Add(DcText("常用套装：" + string.Join("、", DcJson.Array(row, "artifacts_set").Take(2).Select(item => DcJson.Name(item) + " " + DcJson.Percent(item, "rate"))), 12));
            var detail = new Button { Content = "查看练度详情", HorizontalAlignment = HorizontalAlignment.Left };
            detail.Click += async (_, _) => await ShowDataRole(row); body.Children.Add(detail); cards.Children.Add(DcCard(body));
        }
        DcSection("全服角色练度", cards); DcMore(all.Length);
    }
    async Task ShowDataRole(JsonElement row)
    {
        var body = new StackPanel { Spacing = 14 }; body.Children.Add(DcHeading(DcJson.Name(row), DcJson.Text(row, "avatar"), DcJson.Text(row, "ename")));
        body.Children.Add(DcText($"样本量 {DcJson.Format(DcJson.Number(row, "role_sum"), "N0")} · 平均等级 {DcJson.Format(DcJson.Number(row, "avg_level"))}"));
        body.Children.Add(DcText("命座分布", 16, true));
        body.Children.Add(DcText(string.Join(" · ", Enumerable.Range(0, 7).Select(level => $"C{level} {DcJson.Percent(row, "c" + level)}"))));
        body.Children.Add(DcText("武器使用比例", 16, true));
        foreach (var item in DcJson.Array(row, "weapon")) body.Children.Add(DcText(DcJson.Name(item) + "  " + DcJson.Percent(item, "rate")));
        body.Children.Add(DcText("圣遗物套装比例", 16, true));
        foreach (var item in DcJson.Array(row, "artifacts_set")) body.Children.Add(DcText(DcJson.Name(item) + "  " + DcJson.Percent(item, "rate")));
        body.Children.Add(DcText($"样本伤害：{DcJson.Text(row, "damage_name", "—")} · {DcJson.Format(DcJson.Number(row, "damage"), "N0")}", 12, opacity: 0.65));
        await new ContentDialog { XamlRoot = Root.XamlRoot, Title = "角色练度详情", Content = new ScrollViewer { Content = body, MaxHeight = 520 }, CloseButtonText = "关闭" }.ShowAsync();
    }
}
