using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
namespace GenshinAssistant;
public sealed partial class MainWindow
{
    // The same navigation path as the sidebar; never starts a game, bot or model call.
    void WorkspaceShortcut_Click(object sender,RoutedEventArgs e)
    {
        string? target=(sender as FrameworkElement)?.Tag?.ToString();
        var item=Navigation.MenuItems.OfType<NavigationViewItem>().FirstOrDefault(value=>value.Tag?.ToString()==target);
        if(item!=null)Navigation.SelectedItem=item;
    }
}
