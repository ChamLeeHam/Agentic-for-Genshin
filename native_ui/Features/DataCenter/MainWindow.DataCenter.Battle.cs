using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    static string DcTeamNames(JsonElement team, JsonElement battle)
    {
        var names = DcJson.Array(battle, "has_list").Where(row => DcJson.Text(row, "avatar").Length > 0)
            .GroupBy(row => DcJson.Text(row, "avatar")).ToDictionary(group => group.Key, group => DcJson.Name(group.First()));
        return string.Join(" · ", DcJson.Array(team, "role").Select(member => DcJson.Text(member, "name", names.GetValueOrDefault(DcJson.Text(member, "avatar"), "未标注角色"))));
    }
    void RenderDataBattle()
    {
        var source = dataBattleView ?? dataSets.GetValueOrDefault(dataTab); DcSource(dataTab, source);
        if (source?.Available != true) return;
        var payload = source.Payload;
        var stats = new StackPanel { Spacing = 8 };
        stats.Children.Add(DcText(DcJson.Text(payload, "title"), 18, true));
        stats.Children.Add(DcText($"有效样本 {DcJson.Format(DcJson.Number(payload, "top_own"), "N0")} · 满星 {DcJson.Text(payload, "star36_rate", "—")} · 平均重开 {DcJson.Format(DcJson.Number(payload, "restart_times_avg"))} 次"));
        stats.Children.Add(DcText(DcJson.Text(payload, "update"), 12, opacity: 0.65));
        var restarts = DcJson.Array(payload, "restart_info");
        if (restarts.Length > 0) stats.Children.Add(DcText("重开分布：" + string.Join(" · ", restarts.Select(row => DcJson.Text(row, "intro") + " " + DcJson.Percent(row, "rate"))), 12, opacity: 0.65));
        DataBody.Children.Add(DcCard(stats));
        var ranked = DcStarRows(DcSearchRows(DcJson.BattleRows(payload, "ranks")));
        ranked = DataSort.SelectedIndex switch { 1 => ranked.OrderByDescending(row => DcJson.Number(row, "own_rate")), 2 => ranked.OrderByDescending(row => DcJson.Number(row, "use_rate_change")), _ => ranked.OrderByDescending(row => DcJson.Number(row, "use_rate")) };
        var all = ranked.ToArray(); DcRankRows("角色使用率与持有率", all, dataShown, true); DcMore(all.Length);
        var tiers = new StackPanel { Spacing = 12 };
        foreach (var tier in DcJson.BattleRows(payload, "tiers"))
        {
            var members = DcStarRows(DcSearchRows(DcJson.Array(tier, "list"))).ToArray(); if (members.Length == 0) continue;
            var row = new StackPanel { Spacing = 7 }; row.Children.Add(DcText(DcJson.Text(tier, "rank_name"), 16, true));
            row.Children.Add(DcText(string.Join(" · ", members.Select(member => DcJson.Name(member) + " " + DcJson.Percent(member, "use_rate")))));
            tiers.Children.Add(row);
        }
        if (tiers.Children.Count > 0) DcSection("来源梯队排行", DcCard(tiers));
        var teams = DcJson.BattleRows(payload, "teams").Where(row => DataSearch.Text.Trim().Length == 0 ||
            DcTeamNames(row, payload).Contains(DataSearch.Text.Trim(), StringComparison.OrdinalIgnoreCase))
            .OrderByDescending(row => DcJson.Number(row, "use_rate")).ToArray();
        var teamCards = DcWrap(350, 2);
        foreach (var team in teams.Take(dataShown))
        {
            var body = new StackPanel { Spacing = 10 }; var icons = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
            foreach (var member in DcJson.Array(team, "role")) icons.Children.Add(DcImage(DcJson.Text(member, "avatar"), 46, 46));
            body.Children.Add(icons); body.Children.Add(DcText(DcTeamNames(team, payload), 15, true));
            body.Children.Add(DcText($"使用率 {DcJson.Percent(team, "use_rate")} · 持有率 {DcJson.Percent(team, "has_rate")} · 出场率 {DcJson.Percent(team, "attend_rate")}"));
            body.Children.Add(DcText($"样本使用次数 {DcJson.Format(DcJson.Number(team, "use"), "N0")}", 12, opacity: 0.65));
            if (dataTab == "spiral") body.Children.Add(DcText($"上半 {DcJson.Percent(team, "up_use")} · 下半 {DcJson.Percent(team, "down_use")}", 12, opacity: 0.65));
            else body.Children.Add(DcText($"平均时间 {DcJson.Format(DcJson.Number(team, "time"), "0.#", " 秒")}", 12, opacity: 0.65));
            teamCards.Children.Add(DcCard(body));
        }
        DcSection($"配队排行 · {teams.Length} 组", teamCards);
    }
}
