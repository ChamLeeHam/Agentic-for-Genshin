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
        bool stackedHome = HomeDashboard.Width < 650;
        HomeCommunityColumn.Width = stackedHome ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
        Grid.SetColumn(HomeCommunityCard, stackedHome ? 0 : 1);
        Grid.SetRow(HomeCommunityCard, stackedHome ? 1 : 0);
        HomeNewsPostsColumn.Width = stackedHome ? new GridLength(0) : new GridLength(1.7, GridUnitType.Star);
        Grid.SetColumn(HomeNewsPosts, stackedHome ? 0 : 1);
        Grid.SetRow(HomeNewsPosts, stackedHome ? 1 : 0);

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
