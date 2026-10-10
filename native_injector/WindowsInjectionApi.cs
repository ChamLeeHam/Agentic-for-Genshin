using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;
namespace GenshinAssistant.GameRuntime;

/// <summary>Documented Win32 APIs, no arbitrary-PID entry point or driver changes.</summary>
public sealed class WindowsInjectionApi:IInjectionApi
{
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
    struct Startup {public uint Size;public string? Reserved,Desktop,Title;public uint X,Y,XSize,YSize,XChars,YChars,Fill,Flags;public ushort Show,ReservedSize;public nint ReservedBytes,Input,Output,Error;}
    [StructLayout(LayoutKind.Sequential)]struct ProcessInfo {public nint Process,Thread;public uint Id,ThreadId;}
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
    struct ModuleEntry
    {
        public uint Size,ModuleId,ProcessId,GlobalUsage,ProcessUsage;public nint Base;public uint BaseSize;public nint Module;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=256)]public string Name;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=260)]public string Path;
    }
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]static extern bool CreateProcessW(string exe,StringBuilder command,nint processSecurity,nint threadSecurity,bool inherit,uint flags,nint environment,string directory,ref Startup startup,out ProcessInfo process);
    [DllImport("kernel32.dll",SetLastError=true)]static extern nint VirtualAllocEx(nint process,nint address,nuint size,uint allocation,uint protection);
    [DllImport("kernel32.dll",SetLastError=true)]static extern bool WriteProcessMemory(nint process,nint address,byte[] bytes,nuint length,out nuint written);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]static extern nint GetModuleHandleW(string name);
    [DllImport("kernel32.dll",CharSet=CharSet.Ansi,ExactSpelling=true,SetLastError=true)]static extern nint GetProcAddress(nint module,string name);
    [DllImport("kernel32.dll",SetLastError=true)]static extern nint CreateRemoteThread(nint process,nint attributes,nuint stack,nint function,nint argument,uint flags,out uint id);
    [DllImport("kernel32.dll",SetLastError=true)]static extern uint WaitForSingleObject(nint handle,uint wait);
    [DllImport("kernel32.dll",SetLastError=true)]static extern bool GetExitCodeThread(nint thread,out uint exitCode);
    [DllImport("kernel32.dll",SetLastError=true)]static extern uint ResumeThread(nint thread);
    [DllImport("kernel32.dll",SetLastError=true)]static extern bool TerminateProcess(nint process,uint code);
    [DllImport("kernel32.dll",SetLastError=true)]static extern bool VirtualFreeEx(nint process,nint address,nuint size,uint free);
    [DllImport("kernel32.dll",SetLastError=true)]static extern bool CloseHandle(nint handle);
    [DllImport("kernel32.dll",SetLastError=true)]static extern nint CreateToolhelp32Snapshot(uint flags,uint id);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]static extern bool Module32FirstW(nint snapshot,ref ModuleEntry entry);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]static extern bool Module32NextW(nint snapshot,ref ModuleEntry entry);
    static Exception Failed(string stage)=>new Win32Exception(Marshal.GetLastWin32Error(),stage);

    public CreatedGame CreateSuspended(string game)
    {
        var startup=new Startup {Size=(uint)Marshal.SizeOf<Startup>()};
        if(!CreateProcessW(game,new StringBuilder("\""+game+"\""),0,0,false,4,0,Path.GetDirectoryName(game)!,ref startup,out var process))throw Failed("无法创建游戏进程");
        return new CreatedGame(process.Process,process.Thread,process.Id);
    }
    public nint Allocate(nint process,int bytes)=>VirtualAllocEx(process,0,(nuint)bytes,0x3000,4);
    public void Write(nint process,nint address,byte[] data)
    {if(!WriteProcessMemory(process,address,data,(nuint)data.Length,out var written)||written!=(nuint)data.Length)throw Failed("无法写入插件路径");}
    public nint LoadLibraryThread(nint process,nint address)
    {
        nint function=GetProcAddress(GetModuleHandleW("kernel32.dll"),"LoadLibraryW");
        if(function==0)throw Failed("找不到系统插件加载入口");
        return CreateRemoteThread(process,0,0,function,address,0,out _);
    }
    public bool WaitForThread(nint thread,int milliseconds)
    {
        uint result=WaitForSingleObject(thread,(uint)milliseconds);
        if(result==0xffffffff)throw Failed("等待插件加载失败");
        return result==0;
    }
    public bool LibraryLoaded(nint thread,uint pid,string plugin)
    {
        if(!GetExitCodeThread(thread,out var exit)||exit==0)return false;
        nint snapshot=0;
        // Windows may return ERROR_BAD_LENGTH during loader changes; retry briefly.
        for(int attempt=0;attempt<5;attempt++)
        {snapshot=CreateToolhelp32Snapshot(0x18,pid);if(snapshot!=(nint)(-1))break;if(Marshal.GetLastWin32Error()!=24)return false;Thread.Sleep(20);}
        if(snapshot==(nint)(-1))return false;
        try
        {
            var entry=new ModuleEntry {Size=(uint)Marshal.SizeOf<ModuleEntry>()};
            if(!Module32FirstW(snapshot,ref entry))return false;
            do {if(string.Equals(Path.GetFullPath(entry.Path),Path.GetFullPath(plugin),StringComparison.OrdinalIgnoreCase))return true;}while(Module32NextW(snapshot,ref entry));
            return false;
        }
        finally {CloseHandle(snapshot);}
    }
    public void Resume(nint thread){if(ResumeThread(thread)==0xffffffff)throw Failed("无法恢复游戏进程");}
    public bool TerminateAndWait(nint process)=>TerminateProcess(process,1)&&WaitForSingleObject(process,5000)==0;
    public void Release(nint process,nint address){VirtualFreeEx(process,address,0,0x8000);}
    public void Close(nint handle){CloseHandle(handle);}
}
