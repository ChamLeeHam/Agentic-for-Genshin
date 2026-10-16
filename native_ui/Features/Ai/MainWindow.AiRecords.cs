using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text;
using System.Text.Json;
namespace GenshinAssistant;

public sealed partial class MainWindow
{
    sealed record AiRecordRow(string RequestId,string Heading,string Summary);
    sealed record AiCaseChoice(string? Id,string Label){public override string ToString()=>Label;}
    bool aiRecordLoading,aiRecordsRendering;
    Task? aiRecordsLoadTask;
    string aiRecordSelected="";
    static string RecordState(string value)=>value switch{"completed"=>"已完成","active" or "running"=>"处理中","fallback"=>"已给出备用提示","failed"=>"未完成",_=>"未记录"};
    static string RecordStage(string value)=>value switch{"receive"=>"接收","queue"=>"排队","route"=>"指令分流","intent"=>"意图判断","answer"=>"回答生成","research"=>"联网检索","organize"=>"内容整理","format"=>"模板排版","presentation"=>"阅读排版","send"=>"回复发送","queue_wait"=>"排队等待","execution"=>"实际执行","model"=>"模型调用","tools"=>"工具调用",_=>"其他阶段"};
    static string RecordTime(JsonElement value)
    {
        if(!value.TryGetProperty("recorded_at",out var stamp)||stamp.ValueKind!=JsonValueKind.Number||!stamp.TryGetInt64(out long seconds)||seconds<0||seconds>253402300799)return "时间未记录";
        return DateTimeOffset.FromUnixTimeSeconds(seconds).ToLocalTime().ToString("MM-dd HH:mm:ss");
    }
    static string RecordSeconds(JsonElement value,string name)=>value.TryGetProperty(name,out var number)&&number.ValueKind==JsonValueKind.Number&&number.TryGetInt64(out long ms)?$"{ms/1000d:0.00} 秒":"未记录";
    static string RecordNumber(JsonElement value,string name)=>value.S(name,"未知");
    static string FailureLabel(string value)=>value switch
    {
        "queue_timeout"=>"排队超时","queue_rejected"=>"等待队列已满","connect_timeout"=>"连接服务超时","connection_failed"=>"无法连接服务",
        "read_timeout"=>"等待回复数据超时","model_timeout"=>"等待模型回复超时","total_budget"=>"整次任务时间用完","stage_timeout"=>"处理阶段超时","call_budget"=>"调用次数用完",
        "context_budget"=>"问题或资料过长","token_budget"=>"用量预算用完","output_limit"=>"输出额度用完，尚未生成正文","rate_limit"=>"AI 服务限流或额度不足",
        "model_not_found"=>"接口地址或模型不存在","authentication"=>"AI 服务鉴权或权限不足","invalid_response"=>"返回数据格式无效","http_error"=>"服务未接受请求",
        "tool_timeout"=>"搜索服务等待超时","tool_connection"=>"无法连接搜索服务","tool_rate_limit"=>"搜索限流或额度不足","tool_authentication"=>"搜索服务鉴权失败",
        "tool_configuration"=>"搜索服务配置不完整","tool_insufficient"=>"没有足够的可用资料","cancelled"=>"任务已取消","config_changed"=>"配置已改变",
        "permission_changed"=>"使用权限已改变","send_failed"=>"回复发送失败",_=>"任务暂时未完成"
    };
    void AiRecordButtons()
    {
        if(AiRecordRefreshButton==null)return;
        bool idle=ready&&busy==0&&!qrOpen;
        AiRecordSearchButton.IsEnabled=AiRecordRefreshButton.IsEnabled=AiRecordQuery.IsEnabled=AiRecordRetentionButton.IsEnabled=AiRecordRetention.IsEnabled=idle;
        AiRecordList.IsEnabled=idle;AiRecordCase.IsEnabled=AiRecordLinkButton.IsEnabled=AiRecordExportButton.IsEnabled=idle&&aiRecordSelected.Length>0;
    }
    Task LoadAiRecords()=>aiRecordsLoadTask is {IsCompleted:false}?aiRecordsLoadTask:aiRecordsLoadTask=LoadAiRecordsCore();
    async Task LoadAiRecordsCore()
    {
        if(aiRecordLoading)return;aiRecordLoading=true;
        try
        {
            var value=await Rpc("ai_records",new{query=AiRecordQuery.Text.Trim().ToLowerInvariant()});
            aiRecordsRendering=true;
            try
            {
                var items=value.A("records").Select(r=>new AiRecordRow(r.S("request_id"),
                    (r.S("origin")=="group"?"群聊":r.S("origin")=="private"?"私聊":"软件内")+" · "+RecordState(r.S("status"))+" · "+RecordTime(r),
                    "模型 "+RecordNumber(r,"model_calls")+" 次 · 工具 "+RecordNumber(r,"tool_calls")+" 次 · "+RecordNumber(r,"total_tokens")+" token")).ToArray();
                string previous=aiRecordSelected;AiRecordList.ItemsSource=items;AiRecordList.SelectedItem=items.FirstOrDefault(r=>r.RequestId==previous)??items.FirstOrDefault();
                AiRecordCase.ItemsSource=new[]{new AiCaseChoice(null,"不关联评测案例")}.Concat(value.A("cases").Select(c=>new AiCaseChoice(c.S("case_id"),c.S("case_id")+" · "+c.S("title")))).ToArray();
                AiRecordRetention.Value=value.GetProperty("retention_days").GetInt32();
                AiRecordListStatus.Text=items.Length==0?"没有符合条件的记录。新提问后刷新，或清空编号查看全部。":"显示 "+items.Length+" 条记录；选中一条查看详情。";
                AiRecordRetentionStatus.Text="保留 "+value.S("retention_days")+" 天，最多 "+value.S("max_records")+" 条已结束记录；到期自动清理。"+(value.B("warning")?"部分旧记录未能读取或保存，请检查数据目录。":"");
            }
            finally{aiRecordsRendering=false;}
            if(AiRecordList.SelectedItem is AiRecordRow row)await ReadAiRecord(row.RequestId);
            else{aiRecordSelected="";AiRecordId.Text=AiRecordDetails.Text="";AiRecordDetailStatus.Text="请选择一条运行记录。";AiRecordCase.SelectedIndex=0;}
        }
        finally{aiRecordLoading=false;AiRecordButtons();}
    }
    async Task ReadAiRecord(string id)
    {
        aiRecordSelected="";AiRecordButtons();
        var value=await Rpc("ai_record",new{request_id=id});var record=value.GetProperty("request");
        AiRecordId.Text=record.S("request_id");AiRecordDetailStatus.Text=RecordState(record.S("status"))+" · "+RecordTime(record);
        var text=new StringBuilder();text.AppendLine("总用时："+RecordSeconds(record,"elapsed_ms"));
        if(record.TryGetProperty("route",out var route)&&route.ValueKind==JsonValueKind.Object)
        {
            string path=route.S("path") switch{"chat"=>"普通聊天","knowledge"=>"知识与分析","vision"=>"看图及图片追问","research"=>"联网资料整理","business"=>"原有业务指令","clarify"=>"必要追问","complex"=>"复杂任务","agent"=>"手动 Agent 模式",_=>"未记录"};
            text.AppendLine("处理路径："+path);text.AppendLine("本次调用上限：模型 "+route.S("model_calls")+" 次 · 工具 "+route.S("tool_calls")+" 次");
            text.AppendLine("上限包含意图识别和可选排版，不表示实际次数，也不估算用量。");
        }
        if(record.S("recorded_at_source")=="file_time")text.AppendLine("旧版时间取自记录文件，不能代表准确的提问时间。");
        if(record.TryGetProperty("timings",out var timings))
        {
            text.AppendLine("首条回复："+RecordSeconds(timings,"first_reply_ms")+"　完整回复："+RecordSeconds(timings,"complete_reply_ms"));
            text.AppendLine("\n阶段耗时");
            foreach(var metric in timings.GetProperty("metrics").EnumerateObject())
                text.AppendLine(RecordStage(metric.Name)+"："+RecordSeconds(metric.Value,"duration_ms")+(metric.Value.S("status")=="interrupted"?"（中断，部分耗时）":""));
            text.AppendLine("模型、工具与阶段耗时有重叠，不能全部相加。");
        }
        else text.AppendLine("旧版未记录阶段耗时。");
        if(record.TryGetProperty("usage",out var usage))
        {
            text.AppendLine("\n调用与用量");text.AppendLine("模型 "+usage.S("model_calls")+" 次，工具 "+usage.S("tool_calls")+" 次");
            text.AppendLine("输入 "+RecordNumber(usage,"input_tokens")+" · 输出 "+RecordNumber(usage,"output_tokens")+" · 合计 "+RecordNumber(usage,"total_tokens")+" token");
            text.AppendLine("思考 "+RecordNumber(usage,"reasoning_tokens")+" token（已包含在输出中）");
            if(!usage.B("usage_complete"))text.AppendLine("部分调用没有完整用量；未知字段不作为零或估算值。");
            foreach(var stage in usage.GetProperty("stages").EnumerateObject())text.AppendLine(RecordStage(stage.Name)+"：模型 "+stage.Value.S("model_calls")+" 次 · 工具 "+stage.Value.S("tool_calls")+" 次 · "+RecordNumber(stage.Value,"total_tokens")+" token");
            text.AppendLine("\n逐次模型调用");
            foreach(var call in usage.A("calls"))text.AppendLine(RecordStage(call.S("stage"))+" · "+RecordState(call.S("status"))+" · "+(call.S("transport")=="sse"?"流式":call.S("transport")=="json"?"一次返回":"返回方式未记录")+" · "+RecordNumber(call,"total_tokens")+" token · "+(call.S("finish_reason")=="stop"?"正常结束":call.S("finish_reason")=="length"?"输出上限":call.S("finish_reason")=="tool_calls"?"转工具调用":"结束原因未记录"));
        }
        else text.AppendLine("旧版未记录调用用量。");
        text.AppendLine("\n失败归因");var failures=record.A("failures");
        if(failures.Length==0)text.AppendLine(record.S("trace_version")=="1.3"?"本次没有失败记录。":"旧版没有失败明细。");
        foreach(var failure in failures)
        {
            text.AppendLine(RecordStage(failure.S("stage"))+" · "+FailureLabel(failure.S("category"))+(failure.S("http_status").Length>0?" · HTTP "+failure.S("http_status"):""));
            var budget=failure.GetProperty("remaining_budget");text.AppendLine("重试 "+failure.S("retry_count")+" 次；当时剩余时间 "+RecordSeconds(budget,"time_ms"));
            text.AppendLine("剩余模型次数 "+RecordNumber(budget,"model_calls")+" · 工具次数 "+RecordNumber(budget,"tool_calls")+" · 输入字符 "+RecordNumber(budget,"input_chars")+" · 用量额度 "+RecordNumber(budget,"reported_tokens"));
        }
        if(failures.Length>0)text.AppendLine("失败明细保留发生过的问题；请结合最终状态判断是否已恢复。");
        if(record.A("events").Any(e=>e.S("kind")=="jev_intent"))text.AppendLine("\n意图识别调用了 TypeSafe Jev。"+(record.A("events").Any(e=>e.S("kind")=="jev_intent_fallback")?"未得到可靠分类，已使用兜底流程。":""));
        text.AppendLine("\n事件记录："+record.A("events").Length+" 条，丢弃 "+record.S("dropped_events")+" 条。完整关联明细包含在诊断导出中。");
        AiRecordDetails.Text=text.ToString();
        AiRecordCase.SelectedItem=AiRecordCase.Items.OfType<AiCaseChoice>().FirstOrDefault(c=>c.Id==value.S("case_id",null!))??AiRecordCase.Items[0];
        aiRecordSelected=id;AiRecordButtons();
    }
    async void AiRecord_SelectionChanged(object sender,SelectionChangedEventArgs e)
    {
        if(aiRecordsRendering||aiRecordLoading||busy>0)return;
        if(AiRecordList.SelectedItem is AiRecordRow row)await Run(async()=>await ReadAiRecord(row.RequestId));
    }
    async void AiRecordSearch_Click(object sender,RoutedEventArgs e)=>await Run(LoadAiRecords);
    async void AiRecordRefresh_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{AiRecordQuery.Text="";await LoadAiRecords();});
    async void AiRecordLink_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await SaveAiRecordLink();ShowNotice("已保存评测案例关联。",InfoBarSeverity.Success);});
    async Task SaveAiRecordLink()=>await Rpc("ai_record_link",new{request_id=aiRecordSelected,case_id=(AiRecordCase.SelectedItem as AiCaseChoice)?.Id},true);
    async Task ExportAiRecord(string path)=>await Rpc("ai_record_export",new{request_id=aiRecordSelected,path},true);
    async void AiRecordExport_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        string? path=NativeFiles.Pick(Handle,save:true,suggested:"AI诊断_"+aiRecordSelected+".json",kind:"diagnostic").FirstOrDefault();
        if(path==null)return;await ExportAiRecord(path);ShowNotice("诊断记录已导出："+path,InfoBarSeverity.Success);
    });
    async Task SaveAiRecordRetention()
    {
        double days=AiRecordRetention.Value;
        if(!double.IsFinite(days)||days!=Math.Truncate(days)||days<1||days>90)throw new InvalidOperationException("保留天数请填写 1 到 90 的整数。");
        await Rpc("ai_record_settings",new{retention_days=(int)days},true);await LoadAiRecords();
    }
    async void AiRecordRetention_Click(object sender,RoutedEventArgs e)=>await Run(async()=>{await SaveAiRecordRetention();ShowNotice("已保存保留设置，到期记录已清理。",InfoBarSeverity.Success);});
    async Task ProbeAiRecordsUI(string path)
    {
        Navigate("ai-records");await LoadAiRecords();if(aiRecordSelected.Length==0)throw new InvalidOperationException("Offline journal fixture is required.");
        string id=aiRecordSelected;bool populated=AiRecordDetails.Text.Contains("阶段耗时")&&AiRecordDetails.Text.Contains("失败归因");
        var initial=await Rpc("ai_record",new{request_id=id});var initialRecord=initial.GetProperty("request");
        bool routePresent=initialRecord.TryGetProperty("route",out var initialRoute)&&initialRoute.ValueKind==JsonValueKind.Object;
        bool routeRendered=!routePresent||(AiRecordDetails.Text.Contains("处理路径：")&&AiRecordDetails.Text.Contains("本次调用上限："));
        AiRecordQuery.Text=id[..8];await LoadAiRecords();bool filtered=AiRecordList.Items.Count==1&&aiRecordSelected==id;
        AiRecordCase.SelectedIndex=1;await SaveAiRecordLink();string caseId=((AiCaseChoice)AiRecordCase.SelectedItem).Id!;
        await ReadAiRecord(id);bool linked=((AiCaseChoice)AiRecordCase.SelectedItem).Id==caseId;
        string export=path+".diagnostic.json";await ExportAiRecord(export);var document=JsonDocument.Parse(File.ReadAllText(export)).RootElement;
        bool exported=document.GetProperty("request").S("request_id")==id&&document.S("case_id")==caseId&&!File.ReadAllText(export).Contains("PRIVATE");
        AiRecordRetention.Value=30;await SaveAiRecordRetention();bool saved=AiRecordRetention.Value==30;
        await Task.Delay(700);Root.UpdateLayout();
        bool HasHeading(DependencyObject node)
        {
            if(node is TextBlock block&&block.Text==(AiRecordList.SelectedItem as AiRecordRow)?.Heading)return true;
            for(int i=0;i<Microsoft.UI.Xaml.Media.VisualTreeHelper.GetChildrenCount(node);i++)
                if(HasHeading(Microsoft.UI.Xaml.Media.VisualTreeHelper.GetChild(node,i)))return true;
            return false;
        }
        bool rendered=AiRecordList.ContainerFromItem(AiRecordList.SelectedItem) is DependencyObject container&&HasHeading(container);
        await Capture(path+".png");
        File.WriteAllText(path,JsonSerializer.Serialize(new{populated,filtered,linked,exported,retention_saved=saved,row_rendered=rendered,route_present=routePresent,route_budget_rendered=routeRendered,real_ai_calls=0,real_qq_sends=0}));
        if(!(populated&&filtered&&linked&&exported&&saved&&rendered&&routeRendered))throw new InvalidOperationException("AI records UI probe failed.");
    }
}
