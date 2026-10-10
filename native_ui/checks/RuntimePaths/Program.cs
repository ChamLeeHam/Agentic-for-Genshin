using System.Text.Json;
using GenshinAssistant;

string root = Path.GetFullPath(args[0]);
Directory.CreateDirectory(Path.Combine(root, "模板"));
string template = Path.Combine(root, "模板", "塔罗牌.xlsx");
File.WriteAllText(template, "blank-template-v1");
var config = JsonSerializer.SerializeToElement(new {data_scope="windows-user", data_dir="用户数据"});
var first = RuntimePaths.Resolve(root, config, "S-1-5-21-1001");
var second = RuntimePaths.Resolve(root, config, "S-1-5-21-1002");
Assert(first.DataDirectory != second.DataDirectory && first.Workbook != second.Workbook, "Separate Windows users");
Assert(File.ReadAllText(first.Workbook) == "blank-template-v1", "Fresh workbook seeded");
File.WriteAllText(first.Workbook, "user-inventory");
File.WriteAllText(template, "blank-template-v2");
Assert(File.ReadAllText(RuntimePaths.Resolve(root, config, "S-1-5-21-1001").Workbook) == "user-inventory", "Existing workbook preserved on upgrade");
Assert(File.ReadAllText(second.Workbook) == "blank-template-v1", "Another account preserved");
var legacy = RuntimePaths.Resolve(root, JsonSerializer.SerializeToElement(new {data_dir="legacy", workbook="old.xlsx"}));
Assert(legacy.DataDirectory == Path.Combine(root, "legacy") && legacy.Workbook == Path.Combine(root, "old.xlsx"), "Legacy local paths unchanged");
try { RuntimePaths.Resolve(root, config, ".."); throw new Exception("Invalid identity accepted"); }
catch (IOException) { }
Console.WriteLine("PASS: account isolation, first launch, upgrade preservation, legacy compatibility, invalid identity");
static void Assert(bool condition, string message) { if (!condition) throw new Exception(message); }
