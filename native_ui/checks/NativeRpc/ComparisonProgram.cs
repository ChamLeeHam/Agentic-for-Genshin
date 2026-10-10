using System.Text.Json;
using GenshinAssistant;
File.WriteAllText(Path.Combine(AppContext.BaseDirectory,"runtime.json"),JsonSerializer.Serialize(new{python_path=args[0],service_script=args[1],data_dir=Path.GetTempPath()}));
using var client=new NativeClient();await client.Call("state");
var write=client.Call("mutate",new{delay=1.5},true);await Task.Delay(50);
var state=client.Call("state");var stop=client.Call("bot_stop");await Task.Delay(300);
bool responsive=state.IsCompletedSuccessfully&&stop.IsCompletedSuccessfully;
await write;await state;await stop;
Console.WriteLine(JsonSerializer.Serialize(new{controls_responsive_before_write_finishes=responsive,write_count=(await client.Call("state")).GetProperty("result").GetProperty("count").GetInt32()}));
