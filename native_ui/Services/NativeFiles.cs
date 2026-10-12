using System.Runtime.InteropServices;
using System.Text;
namespace GenshinAssistant;
internal static class NativeFiles
{
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
    struct OpenFileName {
        public int Size;public nint Owner,Instance;public string? Filter,CustomFilter;public int MaxCustomFilter,FilterIndex;
        public nint File;public int MaxFile;public string? FileTitle;public int MaxFileTitle;public string? InitialDirectory,Title;
        public int Flags;public short FileOffset,FileExtension;public string? DefaultExtension;public nint CustomData,Hook;public string? Template;
        public nint Reserved;public int ReservedInt,FlagsEx;
    }
    [DllImport("comdlg32.dll",CharSet=CharSet.Unicode,SetLastError=true)]static extern bool GetOpenFileNameW(ref OpenFileName value);
    [DllImport("comdlg32.dll",CharSet=CharSet.Unicode,SetLastError=true)]static extern bool GetSaveFileNameW(ref OpenFileName value);
    public static string[] Pick(nint owner,bool images=false,bool save=false,string suggested="",string kind="")
    {
        nint buffer=Marshal.AllocHGlobal(131072);
        try{
            Marshal.Copy(new byte[131072],0,buffer,131072);var initial=Encoding.Unicode.GetBytes(suggested+"\0");Marshal.Copy(initial,0,buffer,Math.Min(initial.Length,131070));
            string filter=kind=="diagnostic"?"AI 脱敏诊断 JSON\0*.json\0":kind=="launcher"?"芙芙启动器\0FufuLauncher.exe\0":kind is "battle" or "panel"?"PNG 战绩图片\0*.png\0JPEG 图片\0*.jpg;*.jpeg\0":kind=="json"?"祈愿记录 JSON\0*.json\0":kind=="game"?"原神游戏程序\0YuanShen.exe;GenshinImpact.exe\0":images?"截图\0*.png;*.jpg;*.jpeg;*.webp;*.bmp\0所有文件\0*.*\0":"Excel 表格\0*.xlsx\0";
            var spec=new OpenFileName{Size=Marshal.SizeOf<OpenFileName>(),Owner=owner,Filter=filter,File=buffer,MaxFile=65536,
              InitialDirectory=Directory.Exists(@"D:\Downloads")?@"D:\Downloads":AppContext.BaseDirectory,Title=kind=="diagnostic"?"导出 AI 脱敏诊断记录":kind=="launcher"?"选择芙芙启动器":kind is "battle" or "panel"?(kind=="panel"?"保存角色面板图片":"保存战绩图片"):kind=="game"?"选择原神游戏程序":kind=="json"?(save?"导出祈愿记录":"导入祈愿记录"):save?"另存为表格":images?"选择截图":"选择表格",DefaultExtension=kind=="diagnostic"?"json":kind is "battle" or "panel"?"png":kind=="json"?"json":kind is "game" or "launcher"?"exe":images?"png":"xlsx",Flags=0x80000|0x8|(save?0x2:0x1000|0x800)|(images&&!save?0x200:0)};
            if(!(save?GetSaveFileNameW(ref spec):GetOpenFileNameW(ref spec)))return [];
            var parts=(Marshal.PtrToStringUni(buffer,65536)??"").Split('\0',StringSplitOptions.RemoveEmptyEntries);
            return parts.Length<2?parts:parts.Skip(1).Select(v=>Path.Combine(parts[0],v)).ToArray();
        }finally{Marshal.FreeHGlobal(buffer);}
    }
}
