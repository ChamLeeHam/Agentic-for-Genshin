using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;

namespace GenshinAssistant;

public sealed record HomeBannerView(string Link, BitmapImage? Image)
{
    public Visibility PlaceholderVisibility => Image == null ? Visibility.Visible : Visibility.Collapsed;
}
public sealed record HomePostView(string Title, string Link, string Date);

public sealed partial class MainWindow
{
    LauncherNewsClient? homeNewsClient;
    readonly CancellationTokenSource homeNewsCancellation = new();
    readonly DispatcherTimer homeNewsTimer = new() { Interval = TimeSpan.FromSeconds(7) };
    bool homeNewsLoading, homeNewsClosed, homeBannerHover, homeBannerPaused;
    DateTimeOffset homeNewsAttempt = DateTimeOffset.MinValue;

    void InitializeHomeNews()
    {
        try { homeNewsClient = new LauncherNewsClient(Path.Combine(DataDir, "启动器动态")); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        { HomeNewsStatus.Text = "动态缓存目录暂不可用"; return; }
        homeNewsTimer.Tick += (_, _) =>
        {
            if (page != "home" || homeNewsClosed) return;
            if (!homeBannerHover && !homeBannerPaused && !BannerHasFocus() && HomeBannerCarousel.Items.Count > 1)
                HomeBannerCarousel.SelectedIndex = (HomeBannerCarousel.SelectedIndex + 1) % HomeBannerCarousel.Items.Count;
            if (DateTimeOffset.UtcNow - homeNewsAttempt > TimeSpan.FromMinutes(10)) _ = LoadHomeNews(false);
        };
        homeNewsTimer.Start();
        _ = LoadHomeNews(false);
    }

    bool BannerHasFocus()
    {
        if (Root.XamlRoot == null) return true;
        var focused = FocusManager.GetFocusedElement(Root.XamlRoot) as DependencyObject;
        while (focused != null) { if (ReferenceEquals(focused, HomeBannerCarousel)) return true; focused = VisualTreeHelper.GetParent(focused); }
        return false;
    }

    void StopHomeNews()
    {
        homeNewsClosed = true; homeNewsTimer.Stop(); homeNewsCancellation.Cancel(); homeNewsClient?.Dispose();
    }

    async Task LoadHomeNews(bool force)
    {
        if (homeNewsClient == null || homeNewsLoading || homeNewsClosed) return;
        bool offline = Environment.GetCommandLineArgs().Contains("--offline-preview");
        var cached = homeNewsClient.Cached();
        if (cached != null) RenderHomeNews(cached);
        if (offline) { HomeNewsStatus.Text = cached != null ? "本地缓存" : "连接后读取官方动态"; HomeNewsRefreshButton.IsEnabled = false; return; }
        if (!force && cached != null && DateTimeOffset.UtcNow - cached.CheckedAt < TimeSpan.FromMinutes(10)) { homeNewsAttempt = DateTimeOffset.UtcNow; return; }
        homeNewsLoading = true; homeNewsAttempt = DateTimeOffset.UtcNow; HomeNewsRefreshButton.IsEnabled = false;
        HomeNewsStatus.Text = cached != null ? "缓存已显示 · 正在更新" : "正在读取官方动态…";
        try
        {
            var content = await homeNewsClient.Refresh(homeNewsCancellation.Token);
            if (!homeNewsClosed) RenderHomeNews(content);
        }
        catch (Exception ex) when (ex is System.Net.Http.HttpRequestException or IOException or InvalidDataException or System.Text.Json.JsonException or OperationCanceledException or UnauthorizedAccessException or InvalidOperationException)
        {
            if (!homeNewsClosed) HomeNewsStatus.Text = cached != null ? "更新暂不可用 · 保留缓存" : "官方动态暂不可用，稍后可刷新";
        }
        finally { homeNewsLoading = false; if (!homeNewsClosed) HomeNewsRefreshButton.IsEnabled = true; }
    }

    void RenderHomeNews(LauncherContent content)
    {
        int index = Math.Max(0, HomeBannerCarousel.SelectedIndex);
        HomeBannerCarousel.ItemsSource = content.Banners.Select(row => new HomeBannerView(row.Link, Picture(row.ImagePath))).ToArray();
        if (HomeBannerCarousel.Items.Count > 0) HomeBannerCarousel.SelectedIndex = Math.Min(index, HomeBannerCarousel.Items.Count - 1);
        HomeActivities.ItemsSource = Posts("POST_TYPE_ACTIVITY");
        HomeAnnouncements.ItemsSource = Posts("POST_TYPE_ANNOUNCE");
        HomeInformation.ItemsSource = Posts("POST_TYPE_INFO");
        HomeNewsStatus.Text = (content.Cached ? "缓存 · " : "更新于 ") + content.CheckedAt.ToLocalTime().ToString("MM-dd HH:mm");
        HomeBannerEmpty.Visibility = content.Banners.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        HomeNewsEmpty.Visibility = content.Posts.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        UpdateBannerCounter();
        HomePostView[] Posts(string category) => content.Posts.Where(row => row.Category == category).Select(row => new HomePostView(row.Title, row.Link, row.Date)).ToArray();
    }

    void UpdateBannerCounter()
    {
        int count = HomeBannerCarousel.Items.Count;
        HomeBannerCounter.Text = count > 0 ? $"{HomeBannerCarousel.SelectedIndex + 1} / {count}" : "官方轮播";
        HomeCarouselPauseButton.IsEnabled = count > 1;
    }
    void HomeCarousel_SelectionChanged(object sender, SelectionChangedEventArgs e) { if (HomeBannerCounter != null) UpdateBannerCounter(); }
    void HomeCarousel_PointerEntered(object sender, PointerRoutedEventArgs e) => homeBannerHover = true;
    void HomeCarousel_PointerExited(object sender, PointerRoutedEventArgs e) => homeBannerHover = false;
    void HomeCarouselPause_Click(object sender, RoutedEventArgs e)
    {
        homeBannerPaused = !homeBannerPaused; HomeCarouselPauseButton.Content = homeBannerPaused ? "继续轮播" : "暂停轮播";
    }
    async void HomeNewsRefresh_Click(object sender, RoutedEventArgs e) => await LoadHomeNews(true);
    async void HomeBanner_Click(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.DataContext is HomeBannerView item && LauncherNewsClient.IsOfficialLink(item.Link))
            await OpenOfficialNews(item.Link);
    }
    async void HomeNews_ItemClick(object sender, ItemClickEventArgs e)
    {
        if (e.ClickedItem is HomePostView item && LauncherNewsClient.IsOfficialLink(item.Link)) await OpenOfficialNews(item.Link);
    }
    async Task OpenOfficialNews(string link)
    {
        try { await Windows.System.Launcher.LaunchUriAsync(new Uri(link)); }
        catch (Exception) { HomeNewsStatus.Text = "未能打开页面，请检查默认浏览器。"; }
    }
}
