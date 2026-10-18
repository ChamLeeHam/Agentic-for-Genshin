using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace GenshinAssistant;

public sealed partial class MainWindow
{
    // Presentation only: no service calls, user settings, account changes or commands.
    void UpdateWorkspaceLayout()
    {
        if (WorkspaceBackdrop == null || HomeDashboard == null) return;
        WorkspaceBackdrop.Visibility = page == "home" ? Visibility.Collapsed : Visibility.Visible;
        double available = Math.Max(0, ContentSurface.ActualWidth - ContentSurface.Padding.Left - ContentSurface.Padding.Right);
        DataTabs.MaxColumns = available >= 950 ? 7 : available >= 650 ? 4 : 3;
        bool resinSide = HomeDashboard.Width >= 900;
        HomeResinColumn.Width = new GridLength(resinSide ? 304 : 0);
        HomeBodyGrid.ColumnSpacing = resinSide ? 20 : 0;
        Grid.SetColumn(HomeSidebar, resinSide ? 1 : 0);
        Grid.SetRow(HomeSidebar, resinSide ? 0 : 1);
        Grid.SetRowSpan(HomeSidebar, resinSide ? 3 : 1);
        Grid.SetRow(HomeCardsGrid, 0);
        Grid.SetRow(HomeNewsCard, resinSide ? 1 : 2);
        Grid.SetRow(HomeSignResultsCard, resinSide ? 2 : 3);
        double mainWidth=HomeDashboard.Width-(resinSide?324:0);
        bool stackedActions=mainWidth<580;
        HomeCommunityColumn.Width=stackedActions?new GridLength(0):new GridLength(1,GridUnitType.Star);
        Grid.SetColumn(HomeCommunityCard,stackedActions?0:1);
        Grid.SetRow(HomeCommunityCard,stackedActions?1:0);
        bool stackedNews=mainWidth<560;
        HomeNewsPostsColumn.Width=stackedNews?new GridLength(0):new GridLength(1.8,GridUnitType.Star);
        Grid.SetColumn(HomeNewsPosts,stackedNews?0:1);
        Grid.SetRow(HomeNewsPosts,stackedNews?1:0);
        HomeBannerHeight.Height=new GridLength(stackedNews?156:144);
        bool sidebarInline=!resinSide&&HomeDashboard.Width>=640;
        HomeShortcutsColumn.Width=sidebarInline?new GridLength(1,GridUnitType.Star):new GridLength(0);
        Grid.SetColumn(HomeShortcuts,sidebarInline?1:0);
        Grid.SetRow(HomeShortcuts,sidebarInline?0:1);

        bool twoRowFilters = available > 0 && available < 950;
        var filters = PanelFiltersGrid.ColumnDefinitions;
        filters[0].Width = new GridLength(2, GridUnitType.Star);
        filters[1].Width = new GridLength(1, GridUnitType.Star);
        filters[2].Width = twoRowFilters ? new GridLength(0) : new GridLength(1.4, GridUnitType.Star);
        filters[3].Width = twoRowFilters ? new GridLength(0) : new GridLength(1.1, GridUnitType.Star);
        Grid.SetRow(PanelCharacters, twoRowFilters ? 1 : 0);
        Grid.SetColumn(PanelCharacters, twoRowFilters ? 0 : 2);
        Grid.SetRow(PanelStrategy, twoRowFilters ? 1 : 0);
        Grid.SetColumn(PanelStrategy, twoRowFilters ? 1 : 3);

        bool stackedAi = available > 0 && available < 640;
        AiConfigColumn.Width = stackedAi ? new GridLength(1, GridUnitType.Star)
            : new GridLength(Math.Clamp(available * 0.34, 280, 370));
        AiChatColumn.Width = stackedAi ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
        AiBodyGrid.RowDefinitions[0].Height = stackedAi ? new GridLength(240) : new GridLength(1, GridUnitType.Star);
        AiBodyGrid.RowDefinitions[1].Height = stackedAi ? new GridLength(1, GridUnitType.Star) : new GridLength(0);
        Grid.SetRow(AiChatCard, stackedAi ? 1 : 0);
        Grid.SetColumn(AiChatCard, stackedAi ? 0 : 1);
        Grid.SetColumnSpan(AiConfigCard, stackedAi ? 2 : 1);
        Grid.SetColumnSpan(AiChatCard, stackedAi ? 2 : 1);
        if(AiRecordsBody!=null)
        {
            bool stackedRecords=available>0&&available<700;
            AiRecordsListColumn.Width=stackedRecords?new GridLength(1,GridUnitType.Star):new GridLength(Math.Clamp(available*.33,260,350));
            AiRecordsDetailColumn.Width=stackedRecords?new GridLength(0):new GridLength(1,GridUnitType.Star);
            AiRecordsBody.RowDefinitions[0].Height=stackedRecords?new GridLength(150):new GridLength(1,GridUnitType.Star);
            AiRecordsBody.RowDefinitions[1].Height=stackedRecords?new GridLength(1,GridUnitType.Star):new GridLength(0);
            Grid.SetRow(AiRecordsDetailCard,stackedRecords?1:0);Grid.SetColumn(AiRecordsDetailCard,stackedRecords?0:1);
        }
    }

    void Workspace_SizeChanged(object sender, SizeChangedEventArgs e) => SizeHome();

    void PanelPreview_SizeChanged(object sender, SizeChangedEventArgs e)
    {
        bool compact = e.NewSize.Height < 180;
        PanelEmptyIcon.FontSize = compact ? 24 : 42;
        PanelEmpty.Spacing = compact ? 8 : 14;
        PanelEmptyDescription.Visibility = e.NewSize.Height < 160 ? Visibility.Collapsed : Visibility.Visible;
    }
}
