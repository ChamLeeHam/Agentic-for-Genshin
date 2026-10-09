using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Collections.ObjectModel;
using System.Text.Json;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    sealed record AiLine(string Label,string Text);
    sealed record AiMessage(string role,string content);
    readonly ObservableCollection<AiLine> aiLines=new();
    readonly List<AiMessage> aiHistory=new();
    bool aiLoaded,aiLoading,aiConfigured;
    string aiSessionId=Guid.NewGuid().ToString("N");
    void AiButtons()
    {
        if(AiSaveButton==null)return;
        bool idle=ready&&busy==0&&!qrOpen;
        AiSaveButton.IsEnabled=AiForgetButton.IsEnabled=AiNewButton.IsEnabled=AiModelsButton.IsEnabled=idle&&aiLoaded;
        AiTestButton.IsEnabled=AiSendButton.IsEnabled=idle&&aiLoaded;
        AiKey.IsEnabled=AiBaseUrl.IsEnabled=AiModel.IsEnabled=AiOutputTokens.IsEnabled=AiVisionMode.IsEnabled=AiWebEnabled.IsEnabled=AiRemember.IsEnabled=AiGroupEnabled.IsEnabled=idle;
        AiInput.IsEnabled=idle;
        AiMultiAgentEnabled.IsEnabled=AiIntentModel.IsEnabled=AiReviewModel.IsEnabled=AiFormatModel.IsEnabled=AiReviewMode.IsEnabled=idle;
    }
    async Task LoadAi()
    {
        if(aiLoaded||aiLoading)return;aiLoading=true;
        try{AiMessages.ItemsSource=aiLines;RenderAi(await Rpc("ai_config"));aiLoaded=true;}
        finally{aiLoading=false;AiButtons();}
    }
    void RenderAi(JsonElement value)
    {
        aiConfigured=value.B("configured");AiBaseUrl.Text=value.S("base_url");AiModel.Text=value.S("model");
        AiOutputTokens.Value=value.TryGetProperty("output_tokens",out var tokens)&&tokens.TryGetInt32(out int budget)?budget:8192;
        AiVisionMode.SelectedIndex=value.S("vision_mode")=="enabled"?1:value.S("vision_mode")=="disabled"?2:0;AiVisionStatus.Text=value.S("vision_description");
        AiWebEnabled.IsChecked=value.B("web_enabled");
        AiMultiAgentEnabled.IsChecked=value.B("multi_agent_enabled");AiIntentModel.Text=value.S("intent_model");AiReviewModel.Text=value.S("review_model");AiFormatModel.Text=value.S("format_model");AiReviewMode.SelectedIndex=value.S("review_mode")=="all"?1:0;
        AiRemember.IsChecked=value.B("remember");AiGroupEnabled.IsChecked=value.B("group_enabled");
        AiKey.Header=value.B("has_key")?"API Key（已配置；留空沿用）":"API Key";
        string error=value.S("restore_error");
        AiConfigStatus.Text=error.Length>0?error:aiConfigured?(value.B("saved")?"配置已加密保存。":"配置仅在本次运行使用。")+(value.B("group_enabled")?"群 AI 已开启。":"群 AI 未开启。"):"读取并选择模型后保存；测试和发送使用当前填写的配置。";
        AiButtons();
    }
    async Task SaveAi()
    {
        double budget=AiOutputTokens.Value;
        if(!double.IsFinite(budget)||budget!=Math.Truncate(budget)||budget<256||budget>32768)throw new InvalidOperationException("输出上限请填写 256 到 32768 之间的整数。");
        RenderAi(await Rpc("ai_configure",new{api_key=AiKey.Password,base_url=AiBaseUrl.Text,model=AiModel.Text,output_tokens=(int)budget,vision_mode=AiVisionMode.SelectedIndex==1?"enabled":AiVisionMode.SelectedIndex==2?"disabled":"auto",web_enabled=AiWebEnabled.IsChecked==true,remember=AiRemember.IsChecked==true,group_enabled=AiGroupEnabled.IsChecked==true,
            multi_agent_enabled=AiMultiAgentEnabled.IsChecked==true,intent_model=AiIntentModel.Text,review_model=AiReviewModel.Text,format_model=AiFormatModel.Text,review_mode=AiReviewMode.SelectedIndex==1?"all":"auto"},true));
        AiKey.Password="";StatusText.Text="AI 配置已更新。";
    }
    async void AiSave_Click(object sender,RoutedEventArgs e)=>await Run(SaveAi);
    void RenderAiModels(JsonElement value)
    {
        string draft=AiModel.Text;string[] models=value.A("models").Select(v=>v.GetString()??"").ToArray();
        AiModel.ItemsSource=models;AiModel.SelectedItem=models.FirstOrDefault(v=>v==draft);AiModel.Text=draft;
        foreach(var selector in new[]{AiIntentModel,AiReviewModel,AiFormatModel}){string selected=selector.Text;selector.ItemsSource=models;selector.SelectedItem=models.FirstOrDefault(v=>v==selected);selector.Text=selected;}
        AiConfigStatus.Text="已读取 "+models.Length+" 个模型，请选择对话模型后保存。";
        if(draft.Length>0&&!models.Contains(draft))AiConfigStatus.Text+="当前填写的模型不在清单中。";
    }
    async void AiModels_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        AiConfigStatus.Text="正在读取模型清单…";
        try{RenderAiModels(await Rpc("ai_models",new{base_url=AiBaseUrl.Text,api_key=AiKey.Password}));}
        catch{AiConfigStatus.Text="读取未完成，可按服务商给出的准确模型 ID 手动填写。";throw;}
    });
    async void AiTest_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        await SaveAi();
        AiConfigStatus.Text="正在测试已保存的接口配置…";
        try{var result=await Rpc("ai_test");AiConfigStatus.Text="连接成功 · "+result.S("model")+" · "+result.S("elapsed_ms")+" ms\n"+result.S("text");}
        catch{AiConfigStatus.Text="测试未完成，请查看上方提示；没有自动重复调用。";throw;}
    });
    async void AiForget_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        var confirm=new ContentDialog{XamlRoot=Root.XamlRoot,Title="清除 API 配置？",Content="删除本机保存的 API Key、地址和模型，并关闭群 AI。",PrimaryButtonText="清除",CloseButtonText="取消"};
        if(await confirm.ShowAsync()!=ContentDialogResult.Primary)return;
        RenderAi(await Rpc("ai_forget",mutation:true));AiKey.Password="";NewAiConversation();
    });
    void NewAiConversation(){aiSessionId=Guid.NewGuid().ToString("N");aiHistory.Clear();aiLines.Clear();AiEmpty.Visibility=Visibility.Visible;AiChatStatus.Text="对话仅在本次窗口保留。";}
    void AiNew_Click(object sender,RoutedEventArgs e){if(busy==0)NewAiConversation();}
    async void AiSend_Click(object sender,RoutedEventArgs e)=>await Run(async()=>
    {
        string question=AiInput.Text.Trim();if(question.Length==0)return;
        await SaveAi();
        var outgoing=aiHistory.TakeLast(8).Append(new AiMessage("user",question)).ToList();
        // Limit context without writing chat contents to disk.
        while(outgoing.Count>2&&outgoing.Sum(v=>v.content.Length)>24000)outgoing.RemoveRange(0,2);
        AiChatStatus.Text="正在等待 AI 回复…";
        try
        {
            var result=await Rpc("ai_chat",new{messages=outgoing,session_id=aiSessionId});
            bool commit=!result.TryGetProperty("commit_allowed",out _)||result.B("commit_allowed");
            if(commit){aiHistory.Clear();aiHistory.AddRange(outgoing);aiHistory.Add(new AiMessage("assistant",result.S("text")));}
            aiLines.Add(new AiLine("你",question));aiLines.Add(new AiLine("AI · "+result.S("model"),result.S("text")));
            while(aiLines.Count>100)aiLines.RemoveAt(0);
            AiEmpty.Visibility=Visibility.Collapsed;if(commit)AiInput.Text="";AiMessages.ScrollIntoView(aiLines.Last());
            AiChatStatus.Text=(result.B("truncated")?"回复未完成，可发送“继续”或提高输出上限。":"回复完成。")+(result.A("sources").Length>0?"已联网查询并附来源。":"")+" · "+result.S("elapsed_ms")+" ms · 对话仅在本次窗口保留。";
            if(result.B("pipeline"))AiChatStatus.Text=(commit?"回复完成":"本次未确认，已给出提示，草稿未加入会话")+" · 审核："+(result.S("review_status")=="approved"?"通过":result.S("review_status")=="skipped"?"短流程跳过":"未确认")+" · "+result.S("elapsed_ms")+" ms";
        }
        catch{AiChatStatus.Text="发送未完成，问题已保留；没有自动重复调用。";throw;}
    });
    async Task ProbeAiUI(string path)
    {
        // Offline fixture only: exercise busy-page navigation and actual native save serialization, with no API call.
        var initial=await Rpc("ai_config");if(initial.B("configured"))throw new InvalidOperationException("AI preview requires a clean fixture.");
        aiLoaded=false;busy++;
        try{Navigate("home");Navigate("ai");for(int i=0;i<30&&!aiLoaded;i++)await Task.Delay(100);}
        finally{busy--;Buttons();}
        if(!aiLoaded)throw new InvalidOperationException("AI configuration did not load during background activity.");
        // Simulated list only: ensure dropdown refresh preserves a typed draft and permits selection/manual IDs.
        AiModel.Text="draft-model";
        RenderAiModels(JsonDocument.Parse("{\"models\":[\"first-model\",\"second-model\"]}").RootElement);
        bool draftPreserved=AiModel.Text=="draft-model";AiModel.SelectedItem="second-model";bool selectable=AiModel.Text=="second-model";
        AiModel.Text="manual-model";bool editable=AiModel.Text=="manual-model";
        AiBaseUrl.Text="http://localhost:1234/v1";AiModel.Text="simulated-model";AiKey.Password="simulated-preview-key";AiOutputTokens.Value=16384;AiVisionMode.SelectedIndex=1;AiWebEnabled.IsChecked=false;AiRemember.IsChecked=true;AiGroupEnabled.IsChecked=false;
        AiMultiAgentEnabled.IsChecked=true;AiIntentModel.Text="simulated-intent";AiReviewModel.Text="simulated-review";AiFormatModel.Text="simulated-format";AiReviewMode.SelectedIndex=1;
        await SaveAi();bool configured=aiConfigured,keyCleared=AiKey.Password.Length==0,canTest=AiTestButton.IsEnabled,canSend=AiSendButton.IsEnabled;
        var value=await Rpc("ai_config");bool masked=!value.TryGetProperty("api_key",out _),groupOff=!value.B("group_enabled"),budgetSaved=value.GetProperty("output_tokens").GetInt32()==16384,visionSaved=value.S("vision_mode")=="enabled"&&value.S("vision_state")=="supported",webSaved=!value.B("web_enabled")&&value.B("agent_enabled");
        bool pipelineSaved=value.B("multi_agent_enabled")&&value.S("intent_model")=="simulated-intent"&&value.S("review_model")=="simulated-review"&&value.S("format_model")=="simulated-format"&&value.S("review_mode")=="all";
        RenderAi(await Rpc("ai_forget",mutation:true));
        bool pipelineReset=AiMultiAgentEnabled.IsChecked==false&&AiIntentModel.Text==""&&AiReviewModel.Text==""&&AiFormatModel.Text==""&&AiReviewMode.SelectedIndex==0;
        if(!pipelineSaved||!pipelineReset)throw new InvalidOperationException("Multi-agent configuration probe failed.");
        if(!(configured&&keyCleared&&canTest&&canSend&&masked&&groupOff&&!aiConfigured&&draftPreserved&&selectable&&editable&&budgetSaved&&AiOutputTokens.Value==8192&&visionSaved&&AiVisionMode.SelectedIndex==0&&webSaved&&AiWebEnabled.IsChecked==true))throw new InvalidOperationException("AI UI probe failed.");
        File.WriteAllText(path,JsonSerializer.Serialize(new{busy_navigation_loaded=true,configuration_save_verified=configured,key_input_cleared=keyCleared,test_enabled=canTest,send_enabled=canSend,key_not_returned=masked,group_ai_default_off=groupOff,configuration_clear_verified=!aiConfigured,model_draft_preserved=draftPreserved,model_selection_verified=selectable,manual_model_entry_verified=editable,output_budget_save_verified=budgetSaved,output_budget_reset_verified=AiOutputTokens.Value==8192,vision_save_verified=visionSaved,vision_reset_verified=AiVisionMode.SelectedIndex==0,agent_web_save_verified=webSaved,agent_web_reset_verified=AiWebEnabled.IsChecked==true,multi_agent_save_verified=pipelineSaved,multi_agent_reset_verified=pipelineReset,real_ai_calls_sent=false}));
    }
}
