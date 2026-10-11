using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System.Text.Json;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    sealed record DataOption(string Label, string Value);
    DataCenterClient? dataClient;
    readonly Dictionary<string, DataCenterDataset> dataSets = new();
    readonly CancellationTokenSource dataLifetime = new();
    CancellationTokenSource? dataFilterCancellation, dataRenderCancellation;
    DataCenterDataset? dataBattleView;
    string dataTab = "overview";
    bool dataLoading, dataClosed, dataFilterRendering;
    int dataShown = 24;
    readonly DispatcherTimer dataTimer = new() { Interval = TimeSpan.FromMinutes(5) };
    bool DataOffline => Environment.GetCommandLineArgs().Contains("--offline-preview");
    JsonElement DataPayload(string key) => dataSets.GetValueOrDefault(key)?.Payload ?? default;
    static DateTime DataToday => DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(8)).Date;

    async Task LoadDataCenter()
    {
        if (dataLoading || dataClosed) return;
        dataLoading = true; DataRefreshButton.IsEnabled = false;
        try
        {
            if (dataClient == null)
            {
                dataClient = new DataCenterClient(Path.Combine(DataDir, "数据中心"));
                foreach (var key in DataCenterClient.Endpoints.Keys) dataSets[key] = dataClient.Cached(key);
                dataTimer.Tick += async (_, _) => { if (page == "data" && !DataOffline) await LoadDataCenter(); };
                dataTimer.Start();
            }
            dataFilterCancellation?.Cancel(); dataBattleView = null;
            RenderDataCenter();
            if (DataOffline) { DataStatus.Text = "离线检查 · 仅显示本地公开数据缓存"; return; }
            DataStatus.Text = dataSets.Values.Any(value => value.Available) ? "已显示缓存 · 正在获取最新公布数据…" : "正在获取全服统计与卡池信息…";
            foreach (var result in await dataClient.Refresh(dataLifetime.Token)) dataSets[result.Key] = result;
            if (dataClosed) return;
            RenderDataCenter();
            int available = dataSets.Values.Count(value => value.Available), cached = dataSets.Values.Count(value => value.Cached && value.Available);
            DataStatus.Text = $"已获取 {available} / 5 项数据 · 本次检查 {DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(8)):MM-dd HH:mm}（北京时间）"
                + (cached > 0 ? $" · {cached} 项暂用缓存" : "") + (available < 5 ? " · 部分来源暂不可用，可稍后刷新" : "");
            await LoadDataBattle();
            try { dataClient.Prune(); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
        catch (OperationCanceledException) { }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.Net.Http.HttpRequestException)
        { if (!dataClosed) DataStatus.Text = "数据中心暂不可用，稍后可重试。"; }
        finally { dataLoading = false; if (!dataClosed) DataRefreshButton.IsEnabled = !DataOffline; }
    }

    void StopDataCenter()
    {
        dataClosed = true; dataTimer.Stop(); dataLifetime.Cancel(); dataFilterCancellation?.Cancel();
        dataRenderCancellation?.Cancel(); dataTimelineBrowser?.Close(); dataClient?.Dispose();
    }
    async void DataRefresh_Click(object sender, RoutedEventArgs e) => await LoadDataCenter();

    void DataTabs_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (DataBody == null || DataTabs.SelectedItem is not RadioButton choice) return;
        dataTab = choice.Tag?.ToString() ?? "overview"; dataShown = 24; dataBattleView = null;
        dataFilterCancellation?.Cancel();
        dataFilterRendering = true;
        try
        {
            DataSearch.Text = "";
            DataPeriod.ItemsSource = DataTeamRole.ItemsSource = null;
            DataSort.ItemsSource = dataTab switch
            {
                "roles" => new[] { "深境使用率", "幽境使用率", "平均等级", "平均命座", "样本数量" },
                "spiral" or "stygian" => new[] { "使用率", "持有率", "使用率变化" },
                "rerun" => new[] { "距上次 UP 天数", "历史平均间隔", "历史 UP 次数" },
                _ => new[] { "最新优先", "最早优先" }
            };
            DataSort.SelectedIndex = 0;
        }
        finally { dataFilterRendering = false; }
        RenderDataCenter();
        if (dataTab == "timeline") _ = EnsureDataTimeline();
    }
    void DataSearch_TextChanged(object sender, TextChangedEventArgs e) { if (!dataFilterRendering && DataBody != null) { dataShown = 24; RenderDataCenter(); } }
    void DataLocalFilter_Changed(object sender, SelectionChangedEventArgs e) { if (!dataFilterRendering && DataBody != null) { dataShown = 24; RenderDataCenter(); } }
    async void DataBattleFilter_Changed(object sender, SelectionChangedEventArgs e)
    { if (!dataFilterRendering && ready && dataTab is ("spiral" or "stygian")) await LoadDataBattle(); }

    async Task LoadDataBattle()
    {
        if (dataClient == null || dataTab is not ("spiral" or "stygian")) return;
        string key = dataTab, version = (DataPeriod.SelectedItem as DataOption)?.Value ?? "", role = (DataTeamRole.SelectedItem as DataOption)?.Value ?? "all";
        dataFilterCancellation?.Cancel(); dataFilterCancellation?.Dispose();
        dataFilterCancellation = CancellationTokenSource.CreateLinkedTokenSource(dataLifetime.Token);
        var token = dataFilterCancellation.Token;
        dataBattleView = null;
        if (version.Length == 0 && role == "all") { RenderDataCenter(); return; }
        DataStatus.Text = "正在获取所选统计期与配队筛选…";
        try
        {
            var result = DataOffline ? dataClient.Cached(key, version, role) : await dataClient.Fetch(key, token, version, role);
            if (token.IsCancellationRequested || dataClosed || dataTab != key) return;
            dataBattleView = result; RenderDataCenter();
            DataStatus.Text = result.Available ? "已获取所选统计数据" + (result.Cached ? " · 缓存" : "") : "所选统计数据暂不可用，请切回当前统计期或稍后刷新。";
        }
        catch (OperationCanceledException) { }
        catch (Exception ex) when (ex is ArgumentException or IOException or InvalidOperationException)
        { if (!dataClosed) DataStatus.Text = "所选筛选暂不可用，请切回当前统计期后重试。"; }
    }

    void UpdateDataFilters()
    {
        bool battle = dataTab is "spiral" or "stygian";
        DataFilters.Visibility = dataTab is "overview" or "timeline" ? Visibility.Collapsed : Visibility.Visible;
        DataStars.Visibility = dataTab is "roles" or "spiral" or "stygian" ? Visibility.Visible : Visibility.Collapsed;
        DataWishType.Visibility = dataTab == "wish" ? Visibility.Visible : Visibility.Collapsed;
        DataRerunGroup.Visibility = dataTab == "rerun" ? Visibility.Visible : Visibility.Collapsed;
        DataPeriod.Visibility = DataTeamRole.Visibility = battle ? Visibility.Visible : Visibility.Collapsed;
        if (!battle) return;
        dataFilterRendering = true;
        try
        {
            var payload = DataPayload(dataTab);
            Fill(DataPeriod, new[] { new DataOption("当前统计期", "") }.Concat(DcJson.Array(payload, "history_list").Select(row => new DataOption(DcJson.Text(row, "title"), DcJson.Text(row, "value")))).ToArray());
            Fill(DataTeamRole, new[] { new DataOption("配队：全部角色", "all") }.Concat(DcJson.Array(payload, "select_list").Where(row => DcJson.Text(row, "value") != "all").Select(row => new DataOption(DcJson.Text(row, "title"), DcJson.Text(row, "value")))).ToArray());
        }
        finally { dataFilterRendering = false; }
        void Fill(ComboBox box, DataOption[] options)
        {
            string selected = (box.SelectedItem as DataOption)?.Value ?? options[0].Value;
            box.ItemsSource = options; box.SelectedItem = options.FirstOrDefault(option => option.Value == selected) ?? options[0];
        }
    }

    void RenderDataCenter()
    {
        if (DataBody == null || dataClosed) return;
        dataRenderCancellation?.Cancel(); dataRenderCancellation?.Dispose();
        dataRenderCancellation = CancellationTokenSource.CreateLinkedTokenSource(dataLifetime.Token);
        DataBody.Children.Clear(); UpdateDataFilters();
        DataScroll.Visibility = dataTab == "timeline" ? Visibility.Collapsed : Visibility.Visible;
        DataTimelineCard.Visibility = dataTab == "timeline" ? Visibility.Visible : Visibility.Collapsed;
        DataExportButton.IsEnabled = dataSets.Values.Any(value => value.Available);
        if (dataTab == "timeline") return;
        switch (dataTab)
        {
            case "roles": RenderDataRoles(); break;
            case "spiral": case "stygian": RenderDataBattle(); break;
            case "wish": RenderDataWish(); break;
            case "rerun": RenderDataRerun(); break;
            default: RenderDataOverview(); break;
        }
    }
}
