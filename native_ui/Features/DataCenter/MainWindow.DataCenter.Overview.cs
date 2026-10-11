using Microsoft.UI.Xaml.Controls;
using System.Text.Json;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    void RenderDataOverview()
    {
        var spiral = DataPayload("spiral"); var stygian = DataPayload("stygian"); var role = DataPayload("role"); var wish = DataPayload("wish");
        var kpis = DcWrap(185, 6);
        Kpi("深境统计期", DcJson.Text(spiral, "version", "—"), DcJson.Text(spiral, "update"));
        Kpi("深境有效样本", DcJson.Format(DcJson.Number(spiral, "top_own"), "N0"), "幽境样本 " + DcJson.Format(DcJson.Number(stygian, "top_own"), "N0"));
        Kpi("满星通关率", DcJson.Text(spiral, "star36_rate", "—"), "一次满星 " + DcJson.Text(spiral, "star36_once_rate", "—"));
        Kpi("平均重开次数", DcJson.Format(DcJson.Number(spiral, "restart_times_avg")), "统计样本平均值");
        Kpi("收录角色", role.ValueKind == JsonValueKind.Object ? DcJson.Array(role, "result").Length.ToString() : "—", DcJson.Text(role, "last_update"));
        Kpi("角色卡池", wish.ValueKind == JsonValueKind.Object ? DcJson.Array(wish, "result").Length.ToString() : "—", "武器卡池 " + (wish.ValueKind == JsonValueKind.Object ? DcJson.Array(wish, "weapon").Length.ToString() : "—"));
        DcSection("版本环境", kpis);
        void Kpi(string title, string value, string caption)
        {
            var body = new StackPanel { Spacing = 9 }; body.Children.Add(DcText(title, 12, opacity: 0.65));
            body.Children.Add(DcText(value, 23, true)); body.Children.Add(DcText(caption, 11, opacity: 0.65)); kpis.Children.Add(DcCard(body));
        }
        if (!dataSets.Values.Any(value => value.Available)) { DataBody.Children.Add(DcCard(DcText("首次获取后，这里将展示全服趋势、正在进行的卡池和复刻历史。"))); return; }
        var ranks = DcJson.BattleRows(spiral, "ranks");
        var riser = ranks.Where(row => DcJson.Number(row, "use_rate_change") > 0).OrderByDescending(row => DcJson.Number(row, "use_rate_change")).FirstOrDefault();
        var faller = ranks.Where(row => DcJson.Number(row, "use_rate_change") < 0).OrderBy(row => DcJson.Number(row, "use_rate_change")).FirstOrDefault();
        var insights = new StackPanel { Spacing = 14 };
        Insight("本期环境", $"{DcJson.Text(spiral, "version", "统计期未提供")} · 满星通关率 {DcJson.Text(spiral, "star36_rate", "—")} · 平均重开 {DcJson.Format(DcJson.Number(spiral, "restart_times_avg"))} 次。");
        if (riser.ValueKind == JsonValueKind.Object) Insight("使用率上升", $"{DcJson.Name(riser)}：{DcJson.Percent(riser, "use_rate_old")} → {DcJson.Percent(riser, "use_rate")}。");
        if (faller.ValueKind == JsonValueKind.Object) Insight("使用率下降", $"{DcJson.Name(faller)}：{DcJson.Percent(faller, "use_rate_old")} → {DcJson.Percent(faller, "use_rate")}。");
        var team = DcJson.BattleRows(spiral, "teams").OrderByDescending(row => DcJson.Number(row, "use_rate")).FirstOrDefault();
        if (team.ValueKind == JsonValueKind.Object) Insight("主流配队", $"{DcTeamNames(team, spiral)} · 样本使用率 {DcJson.Percent(team, "use_rate")}。");
        Insight("复刻观察", "下方展示历史 UP 间隔与距上次 UP 的天数，历史间隔不代表未来排期。");
        DcSection("综合结论", DcCard(insights));
        void Insight(string title, string text) { var item = new StackPanel { Spacing = 5 }; item.Children.Add(DcText(title, 14, true)); item.Children.Add(DcText(text, opacity: 0.75)); insights.Children.Add(item); }
        var banners = DcJson.Array(wish, "result").Concat(DcJson.Array(wish, "weapon"))
            .Where(row => DcJson.BannerDates(row).End is DateTime end && end >= DataToday)
            .OrderBy(row => DcJson.BannerDates(row).Start).Take(8).ToArray();
        if (banners.Length > 0) { var cards = DcWrap(330, 3); foreach (var banner in banners) cards.Children.Add(DcBannerCard(banner, wish)); DcSection("正在进行与即将开始", cards); }
        if (ranks.Length > 0)
        {
            DcRankRows("使用率上升", ranks.Where(row => DcJson.Number(row, "use_rate_change") > 0).OrderByDescending(row => DcJson.Number(row, "use_rate_change")), 5, true);
            DcRankRows("使用率下降", ranks.Where(row => DcJson.Number(row, "use_rate_change") < 0).OrderBy(row => DcJson.Number(row, "use_rate_change")), 5, true);
            var tierNames = DcJson.BattleRows(spiral, "tiers").Take(1).SelectMany(row => DcJson.Array(row, "list")).Select(DcJson.Name).ToHashSet(StringComparer.Ordinal);
            DcRankRows("本期第一梯队", ranks.Where(row => tierNames.Contains(DcJson.Name(row))).OrderByDescending(row => DcJson.Number(row, "use_rate")), 12);
            DcRankRows("使用率较高、持有率较低的角色", ranks.Where(row => DcJson.Number(row, "use_rate") >= 50 && DcJson.Number(row, "own_rate") < 65).OrderByDescending(row => DcJson.Number(row, "use_rate")), 6);
        }
        var pastBanners = DcJson.Array(wish, "result").Where(row => DcJson.BannerDates(row).Start is DateTime start && start <= DataToday).ToArray();
        var frequent = pastBanners.SelectMany(row => DcJson.Array(row, "star5_role").Select(name => name.ToString())).GroupBy(name => name).OrderByDescending(group => group.Count()).Take(10);
        var frequentCards = DcWrap(250, 4);
        var avatarMap = wish.ValueKind == JsonValueKind.Object && wish.TryGetProperty("avatar_list", out var avatarList) ? avatarList : default;
        foreach (var group in frequent)
        {
            var body = new StackPanel { Spacing = 8 }; body.Children.Add(DcHeading(group.Key, DcJson.Text(avatarMap, group.Key)));
            body.Children.Add(DcText($"历史 UP {group.Count()} 次", 20, true)); frequentCards.Children.Add(DcCard(body));
        }
        if (frequentCards.Children.Count > 0) DcSection("历史五星角色 UP 次数", frequentCards);
        var reruns = DcJson.Elements(DcJson.Array(DataPayload("rerun"), "result").FirstOrDefault())
            .Where(row => (DcJson.Number(row, "avg_days") ?? 0) > 0 && DcJson.Number(row, "days") >= DcJson.Number(row, "avg_days"))
            .OrderByDescending(row => DcJson.Number(row, "days") / DcJson.Number(row, "avg_days")).Take(6).ToArray();
        if (reruns.Length > 0) { var cards = DcWrap(); foreach (var row in reruns) cards.Children.Add(DcRerunCard(row)); DcSection("久未复刻", cards); }
        foreach (var key in DataCenterClient.Endpoints.Keys) DcSource(key);
    }
}
