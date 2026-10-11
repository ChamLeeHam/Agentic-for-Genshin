using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.Web.WebView2.Core;
using System.Text;
using System.Text.Json;
using System.Runtime.InteropServices.WindowsRuntime;
using Windows.Storage.Pickers;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    WebView2? dataTimelineBrowser;
    bool dataTimelineLoading;
    string dataTimelineDiagnostic = "";
    async Task EnsureDataTimeline()
    {
        if (dataTimelineLoading || dataClosed || dataTimelineBrowser?.CoreWebView2 != null) return;
        if (DataOffline && !Environment.GetCommandLineArgs().Contains("--data-timeline-ui-probe")) { DataTimelineStatus.Text = "离线检查不访问时间轴；正常使用时加载 Paimon.moe。"; return; }
        dataTimelineLoading = true;
        try
        {
            DataTimelineStatus.Text = "正在加载 Paimon.moe 活动时间轴…";
            dataTimelineBrowser ??= new WebView2();
            if (!DataTimelineHost.Children.Contains(dataTimelineBrowser)) DataTimelineHost.Children.Add(dataTimelineBrowser);
            var environment = await CoreWebView2Environment.CreateWithOptionsAsync("", Path.Combine(DataDir, "数据中心", "时间轴浏览器"), new CoreWebView2EnvironmentOptions());
            if (dataClosed) return;
            await dataTimelineBrowser.EnsureCoreWebView2Async(environment);
            if (dataClosed) return;
            var core = dataTimelineBrowser.CoreWebView2;
            core.Settings.IsPasswordAutosaveEnabled = false; core.Settings.IsGeneralAutofillEnabled = false;
            core.NavigationCompleted += (_, args) => { dataTimelineDiagnostic = args.WebErrorStatus + " · HTTP " + args.HttpStatusCode; if (!dataClosed) DataTimelineStatus.Text = args.IsSuccess ? "Paimon.moe · 活动与祈愿时间轴" : "时间轴加载失败，可点击刷新或在浏览器打开。"; };
            core.NewWindowRequested += async (_, args) =>
            {
                args.Handled = true;
                if (Uri.TryCreate(args.Uri, UriKind.Absolute, out var uri) && uri.Scheme == "https" && uri.UserInfo.Length == 0) await Windows.System.Launcher.LaunchUriAsync(uri);
            };
            core.Navigate(DataCenterClient.TimelineUrl);
        }
        catch (Exception ex) when (ex is InvalidOperationException or System.Runtime.InteropServices.COMException or IOException or UnauthorizedAccessException)
        { if (!dataClosed) { dataTimelineBrowser?.Close(); dataTimelineBrowser = null; DataTimelineHost.Children.Clear(); DataTimelineStatus.Text = "内嵌时间轴未能启动，可用浏览器打开；请检查 WebView2 Runtime。"; } }
        finally { dataTimelineLoading = false; }
    }
    async void DataTimelineRefresh_Click(object sender, RoutedEventArgs e)
    {
        if (dataTimelineBrowser?.CoreWebView2 != null) { DataTimelineStatus.Text = "正在刷新时间轴…"; dataTimelineBrowser.CoreWebView2.Reload(); }
        else await EnsureDataTimeline();
    }
    async void DataTimelineOpen_Click(object sender, RoutedEventArgs e) => await Windows.System.Launcher.LaunchUriAsync(new Uri(DataCenterClient.TimelineUrl));

    async void DataExport_Click(object sender, RoutedEventArgs e)
    {
        if (!dataSets.Values.Any(value => value.Available)) return;
        try
        {
            var picker = new FileSavePicker { SuggestedFileName = $"原神数据中心_{DataToday:yyyyMMdd}" };
            picker.FileTypeChoices.Add("网页报告", new List<string> { ".html" });
            WinRT.Interop.InitializeWithWindow.Initialize(picker, Handle);
            var file = await picker.PickSaveFileAsync(); if (file == null) return;
            await File.WriteAllTextAsync(file.Path, DataCenterReport.Build(dataSets), new UTF8Encoding(false));
            ShowNotice("报告已保存，可用浏览器打开并打印为 PDF。", InfoBarSeverity.Success);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.Runtime.InteropServices.COMException)
        { ShowNotice("报告未能保存，请选择可写入的位置后重试。", InfoBarSeverity.Error); }
    }

    async Task ProbeDataCenter(string output)
    {
        var sections = new Dictionary<string, bool>();
        for (int index = 0; index < 7; index++)
        {
            DataTabs.SelectedIndex = index; await Task.Delay(450);
            sections[dataTab] = dataTab == "timeline" ? DataTimelineCard.Visibility == Visibility.Visible : DataBody.Children.Count > 0;
            await Capture(output + "." + dataTab + ".png");
        }
        DataTabs.SelectedIndex = 1; DataSearch.Text = "丝柯克"; await Task.Delay(80);
        bool roleSearch = DataVisibleText().Contains("丝柯克") && !DataVisibleText().Contains("胡桃");
        DataTabs.SelectedIndex = 4; DataSearch.Text = "丝柯克"; await Task.Delay(80);
        bool wishSearch = DataVisibleText().Contains("丝柯克");
        DataWishType.SelectedIndex = 1; DataSearch.Text = "苍耀"; await Task.Delay(80);
        bool weaponSearch = DataVisibleText().Contains("苍耀");
        DataTabs.SelectedIndex = 5; DataRerunGroup.SelectedIndex = 3; await Task.Delay(80);
        bool weaponReruns = DataVisibleText().Contains("护摩之杖");
        DataTabs.SelectedIndex = 2; await Task.Delay(80);
        bool periodChoices = DataPeriod.Items.Count > 1, teamChoices = DataTeamRole.Items.Count > 1;
        string report = DataCenterReport.Build(dataSets); await File.WriteAllTextAsync(output + ".report.html", report);
        DataTabs.SelectedIndex = 0; await Task.Delay(280);
        var result = new { sections, loaded_datasets = dataSets.Values.Count(value => value.Available), role_search = roleSearch, wish_search = wishSearch,
            weapon_search = weaponSearch, weapon_rerun_category = weaponReruns, historical_periods_available = periodChoices, team_filter_available = teamChoices,
            report_created = report.Contains("角色练度") && report.Contains("复刻间隔"), real_model_calls = 0, real_account_requests = 0 };
        await File.WriteAllTextAsync(output, JsonSerializer.Serialize(result, new JsonSerializerOptions { WriteIndented = true }));
        string DataVisibleText()
        {
            var parts = new List<string>(); Walk(DataBody); return string.Join(" ", parts);
            void Walk(DependencyObject node)
            {
                if (node is TextBlock text) parts.Add(text.Text);
                for (int child = 0; child < VisualTreeHelper.GetChildrenCount(node); child++) Walk(VisualTreeHelper.GetChild(node, child));
            }
        }
    }

    async Task ProbeDataTimeline(string output)
    {
        DataTabs.SelectedIndex = 6;
        for (int attempt = 0; attempt < 40 && !DataTimelineStatus.Text.StartsWith("Paimon.moe") && !DataTimelineStatus.Text.Contains("失败") && !DataTimelineStatus.Text.Contains("未能"); attempt++) await Task.Delay(500);
        bool loaded = DataTimelineStatus.Text.StartsWith("Paimon.moe");
        if (loaded && dataTimelineBrowser?.CoreWebView2 != null)
        {
            await Task.Delay(1500);
            using var preview = File.Open(output + ".png", FileMode.Create, FileAccess.ReadWrite);
            await dataTimelineBrowser.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, preview.AsRandomAccessStream());
        }
        await File.WriteAllTextAsync(output, JsonSerializer.Serialize(new { loaded, status = DataTimelineStatus.Text, diagnostic = dataTimelineDiagnostic, public_page_only = true, real_account_requests = 0 }));
    }
}
