using System.Net;
using System.Text;
using System.Text.Json;

namespace GenshinAssistant;

internal static class DataCenterReport
{
    internal static string Build(IReadOnlyDictionary<string, DataCenterDataset> datasets)
    {
        static string E(string value) => WebUtility.HtmlEncode(value);
        var html = new StringBuilder("<!doctype html><html lang=\"zh-CN\"><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>原神数据中心报告</title><style>body{font:15px/1.65 'Microsoft YaHei',sans-serif;color:#233044;background:#edf1f6;margin:0}main{max-width:1100px;margin:32px auto;background:#fff;padding:36px;border-radius:20px}h1{margin-top:0}h2{border-bottom:2px solid #e8c477;padding:16px 0 8px}p{color:#627085}table{width:100%;border-collapse:collapse;font-size:13px;margin:16px 0}td,th{padding:9px;text-align:left;border-bottom:1px solid #e5eaf0}th{background:#f1f4f8}a{color:#87630e}.tag{padding:8px;background:#fff4d9;border-radius:8px}@media print{body{background:white}main{margin:0;padding:0}tr{break-inside:avoid}thead{display:table-header-group}h2{break-after:avoid}}</style><main><h1>原神 · 数据中心报告</h1><p>全服玩家样本统计 · 数据来源：提瓦特小助手 · 历史间隔不代表未来复刻排期。</p>");
        foreach (var key in DataCenterClient.Endpoints.Keys)
        {
            string title = key switch { "role" => "角色练度", "spiral" => "深境螺旋", "stygian" => "幽境危战", "wish" => "卡池历史", _ => "复刻间隔" };
            html.Append("<h2>").Append(E(title)).Append("</h2>");
            var source = datasets.GetValueOrDefault(key);
            if (source?.Available != true) { html.Append("<p>本次未获取到该栏目。</p>"); continue; }
            var payload = source.Payload;
            html.Append("<p>").Append(E(DcJson.Text(payload, "version"))).Append(" · 来源更新时间：").Append(E(DcJson.Text(payload, "last_update", "未提供")))
                .Append("<br>获取时间：").Append(E(source.FetchedAt.ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd HH:mm:ss"))).Append("（北京时间）")
                .Append(source.Cached ? " · 缓存" : "").Append("</p>");
            if (key == "role")
            {
                Table(["角色", "样本量", "平均等级", "平均命座", "平均天赋", "常用武器 / 套装"], DcJson.Array(payload, "result").Select(row => new[]
                {
                    DcJson.Name(row), DcJson.Format(DcJson.Number(row, "role_sum"), "N0"), DcJson.Format(DcJson.Number(row, "avg_level")),
                    "C" + DcJson.Format(DcJson.Number(row, "avg_class"), "0.##"), string.Join(" / ", new[] { "ability1", "ability2", "ability3" }.Select(field => DcJson.Format(DcJson.Number(row, field)))),
                    string.Join("、", DcJson.Array(row, "weapon").Take(2).Concat(DcJson.Array(row, "artifacts_set").Take(2)).Select(item => DcJson.Name(item) + " " + DcJson.Percent(item, "rate")))
                }));
            }
            else if (key is "spiral" or "stygian")
            {
                html.Append("<p class=\"tag\">").Append(E($"有效样本 {DcJson.Format(DcJson.Number(payload, "top_own"), "N0")} · 满星率 {DcJson.Text(payload, "star36_rate", "—")} · 平均重开 {DcJson.Format(DcJson.Number(payload, "restart_times_avg"))} 次")).Append("</p>");
                Table(["角色", "使用率", "持有率", "平均命座", "环比变化（百分点）"], DcJson.BattleRows(payload, "ranks").OrderByDescending(row => DcJson.Number(row, "use_rate")).Select(row => new[]
                { DcJson.Name(row), DcJson.Percent(row, "use_rate"), DcJson.Percent(row, "own_rate"), "C" + DcJson.Format(DcJson.Number(row, "collection"), "0.##"), DcJson.Format(DcJson.Number(row, "use_rate_change"), "+0.#;-0.#;0") }));
                var names = DcJson.Array(payload, "has_list").GroupBy(row => DcJson.Text(row, "avatar")).ToDictionary(group => group.Key, group => DcJson.Name(group.First()));
                Table(["配队", "使用率", "持有率", "出场率"], DcJson.BattleRows(payload, "teams").Take(30).Select(row => new[]
                { string.Join(" · ", DcJson.Array(row, "role").Select(member => names.GetValueOrDefault(DcJson.Text(member, "avatar"), "未标注角色"))), DcJson.Percent(row, "use_rate"), DcJson.Percent(row, "has_rate"), DcJson.Percent(row, "attend_rate") }));
            }
            else if (key == "wish")
            {
                foreach (var (field, label) in new[] { ("result", "角色卡池"), ("weapon", "武器卡池") })
                {
                    html.Append("<h3>").Append(label).Append("</h3>");
                    Table(["版本", "日期", "五星 UP", "四星 UP"], DcJson.Array(payload, field).Select(row => new[]
                    { DcJson.Text(row, "version"), DcJson.Text(row, "time"), string.Join("、", DcJson.Array(row, "star5_role").Select(item => item.ToString())), string.Join("、", DcJson.Array(row, "star4_role").Select(item => item.ToString())) }));
                }
            }
            else Table(["角色 / 武器", "距上次 UP（天）", "历史平均间隔（天）", "历史 UP 次数", "历史记录"], DcJson.Array(payload, "result").SelectMany(DcJson.Elements).Select(row => new[]
            { DcJson.Name(row), DcJson.Format(DcJson.Number(row, "days"), "0"), DcJson.Format(DcJson.Number(row, "avg_days"), "0"), DcJson.Text(row, "up_times", "—"), string.Join(" · ", DcJson.Array(row, "history").Select(item => item.ToString())) }));
            html.Append("<p>来源：<a href=\"").Append(E(DataCenterClient.Endpoints[key])).Append("\">").Append(E(DataCenterClient.Endpoints[key])).Append("</a></p>");
        }
        html.Append("<h2>活动时间轴</h2><p>查看持续更新的活动与祈愿安排：<a href=\"https://paimon.moe/timeline\">Paimon.moe 时间轴</a></p><p>原神小助手 · 此报告可以在浏览器中打印或另存为 PDF。</p></main></html>");
        return html.ToString();
        void Table(string[] headings, IEnumerable<string[]> rows)
        {
            html.Append("<table><thead><tr>"); foreach (var heading in headings) html.Append("<th>").Append(E(heading)).Append("</th>");
            html.Append("</tr></thead><tbody>"); foreach (var row in rows) { html.Append("<tr>"); foreach (var cell in row) html.Append("<td>").Append(E(cell)).Append("</td>"); html.Append("</tr>"); }
            html.Append("</tbody></table>");
        }
    }
}
