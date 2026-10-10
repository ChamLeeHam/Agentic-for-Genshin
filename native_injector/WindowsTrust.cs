using System.Runtime.InteropServices;
namespace GenshinAssistant.GameRuntime;

public static class WindowsTrust
{
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
    struct TrustFile { public uint Size; [MarshalAs(UnmanagedType.LPWStr)] public string Path; public nint File, Subject; }
    [StructLayout(LayoutKind.Sequential)]
    struct TrustData
    {
        public uint Size; public nint Policy, Sip; public uint Ui, Revocation, UnionChoice;
        public nint File; public uint StateAction; public nint State, Url;
        public uint Flags, UiContext; public nint SignatureSettings;
    }
    [DllImport("wintrust.dll", ExactSpelling=true, PreserveSig=true)]
    static extern int WinVerifyTrust(nint window, ref Guid action, ref TrustData data);
    public static bool Valid(string path)
    {
        if(!File.Exists(path))return false;
        var file=new TrustFile {Size=(uint)Marshal.SizeOf<TrustFile>(),Path=Path.GetFullPath(path)};
        nint memory=Marshal.AllocHGlobal(Marshal.SizeOf<TrustFile>());
        try
        {
            Marshal.StructureToPtr(file,memory,false);
            var data=new TrustData {Size=(uint)Marshal.SizeOf<TrustData>(),Ui=2,UnionChoice=1,File=memory,Flags=0x1010};
            var action=new Guid("00AAC56B-CD44-11d0-8CC2-00C04FC295EE");
            return WinVerifyTrust((nint)(-1),ref action,ref data)==0;
        }
        finally {Marshal.DestroyStructure<TrustFile>(memory);Marshal.FreeHGlobal(memory);}
    }
}
