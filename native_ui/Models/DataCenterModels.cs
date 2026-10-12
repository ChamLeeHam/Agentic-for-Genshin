using System.Globalization;
using System.Text.Json;

namespace GenshinAssistant;

internal sealed record DataCenterDataset(string Key, JsonElement Payload, DateTimeOffset FetchedAt, bool Cached, string Error = "")
{
    internal bool Available => Payload.ValueKind == JsonValueKind.Object;
}

internal static class DcJson
{
    internal static string Text(JsonElement node, string key, string fallback = "") =>
        node.ValueKind == JsonValueKind.Object && node.TryGetProperty(key, out var value) &&
        value.ValueKind is JsonValueKind.String or JsonValueKind.Number ? value.ToString() : fallback;
    internal static JsonElement[] Array(JsonElement node, string key) =>
        node.ValueKind == JsonValueKind.Object && node.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.Array
            ? value.EnumerateArray().ToArray() : [];
    internal static JsonElement[] Elements(JsonElement node) => node.ValueKind == JsonValueKind.Array ? node.EnumerateArray().ToArray() : [];
    internal static double? Number(JsonElement node, string key) => double.TryParse(Text(node, key).Trim().TrimEnd('%'),
        NumberStyles.Float, CultureInfo.InvariantCulture, out double value) && double.IsFinite(value) ? value : null;
    internal static string Format(double? value, string format = "0.#", string suffix = "") =>
        value.HasValue ? value.Value.ToString(format, CultureInfo.InvariantCulture) + suffix : "—";
    internal static string Percent(JsonElement node, string key) => Format(Number(node, key), "0.#", "%");
    internal static string Name(JsonElement node) => Text(node, "name", Text(node, "role", "未命名"));
    internal static JsonElement[] BattleRows(JsonElement node, string kind)
    {
        foreach (var group in Array(node, "result"))
        {
            var rows = Elements(group); if (rows.Length == 0 || rows[0].ValueKind != JsonValueKind.Object) continue;
            if (kind == "tiers" && Text(rows[0], "rank_name").Length > 0) return rows;
            if (kind == "ranks" && rows[0].TryGetProperty("use_rate_change", out _)) return rows;
            if (kind == "teams" && Array(rows[0], "role").Length > 0) return rows;
        }
        return kind == "ranks" ? Array(node, "has_list") : [];
    }
    internal static (DateTime? Start, DateTime? End) BannerDates(JsonElement node)
    {
        var parts = Text(node, "time").Split(" - ", StringSplitOptions.TrimEntries);
        DateTime? Parse(string text) => DateTime.TryParseExact(text, ["yyyy/MM/dd", "yyyy-MM-dd"], CultureInfo.InvariantCulture,
            DateTimeStyles.None, out var date) ? date : null;
        return parts.Length == 2 ? (Parse(parts[0]), Parse(parts[1])) : (null, null);
    }
    internal static string BannerState(JsonElement node, DateTime today)
    {
        var (start, end) = BannerDates(node);
        if (start == null || end == null) return "时间待确认";
        if (today < start) return $"即将开始 · {(start.Value.Date - today.Date).Days} 天后";
        if (today.Date <= end.Value.Date) return $"进行中 · {Math.Max(0, (end.Value.Date - today.Date).Days)} 天后结束";
        return "已结束";
    }
}
