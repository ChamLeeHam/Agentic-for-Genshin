using System.Security.Principal;
using System.Text.Json;

namespace GenshinAssistant;

internal sealed record RuntimePaths(string DataDirectory, string Workbook)
{
    internal static RuntimePaths Resolve(string root, JsonElement config, string? userId = null)
    {
        string Read(string key, string fallback) => config.ValueKind == JsonValueKind.Object &&
            config.TryGetProperty(key, out var value) ? value.GetString() ?? fallback : fallback;
        string data = Path.GetFullPath(Path.Combine(root, Read("data_dir", "数据")));
        if (Read("data_scope", "") != "windows-user")
            return new(data, Path.GetFullPath(Path.Combine(root, Read("workbook", "塔罗牌.xlsx"))));

        userId ??= WindowsIdentity.GetCurrent().User?.Value ?? throw new IOException("无法读取当前 Windows 用户。");
        if (userId.Length == 0 || userId.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || userId is "." or "..")
            throw new IOException("Windows 用户标识无效。");
        data = Path.Combine(data, userId);
        Directory.CreateDirectory(data);
        string workbook = Path.Combine(data, "塔罗牌.xlsx");
        if (!File.Exists(workbook))
        {
            string template = Path.GetFullPath(Path.Combine(root, Read("workbook_template", "模板/塔罗牌.xlsx")));
            // Complete the copy before publishing it; concurrent launches cannot overwrite a user's workbook.
            string temporary = Path.Combine(data, ".template-" + Guid.NewGuid().ToString("N") + ".tmp");
            try
            {
                File.Copy(template, temporary, false);
                try { File.Move(temporary, workbook, false); }
                catch (IOException) when (File.Exists(workbook)) { }
            }
            finally { if (File.Exists(temporary)) File.Delete(temporary); }
        }
        return new(data, workbook);
    }
}
