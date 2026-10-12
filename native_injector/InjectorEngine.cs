namespace GenshinAssistant.GameRuntime;

public readonly record struct CreatedGame(nint Process,nint Thread,uint Id);
public interface IInjectionApi
{
    CreatedGame CreateSuspended(string game);
    nint Allocate(nint process,int bytes);
    void Write(nint process,nint address,byte[] data);
    nint LoadLibraryThread(nint process,nint address);
    bool WaitForThread(nint thread,int milliseconds);
    bool LibraryLoaded(nint thread,uint pid,string plugin);
    void Resume(nint thread);
    bool TerminateAndWait(nint process);
    void Release(nint process,nint address);
    void Close(nint handle);
}

/// <summary>Only operates on the process created by this invocation.</summary>
public sealed class InjectorEngine(IInjectionApi api)
{
    public uint Launch(string game,string plugin)
    {
        CreatedGame child=default;nint memory=0,remoteThread=0;
        bool resumed=false,threadDone=false,childStopped=false;Exception? failure=null;
        try
        {
            child=api.CreateSuspended(game);
            byte[] path=System.Text.Encoding.Unicode.GetBytes(plugin+"\0");
            memory=api.Allocate(child.Process,path.Length);
            if(memory==0)throw new IOException("无法分配插件加载参数。");
            api.Write(child.Process,memory,path);
            remoteThread=api.LoadLibraryThread(child.Process,memory);
            if(remoteThread==0)throw new IOException("无法创建插件加载线程。");
            threadDone=api.WaitForThread(remoteThread,30000);
            if(!threadDone)throw new TimeoutException("加载插件超时，已取消本次游戏启动。");
            if(!api.LibraryLoaded(remoteThread,child.Id,plugin))throw new IOException("插件未加载成功，已取消本次游戏启动。");
            api.Resume(child.Thread);resumed=true;
        }
        catch(Exception ex){failure=ex;}
        finally
        {
            if(child.Process!=0&&!resumed)childStopped=api.TerminateAndWait(child.Process);
            // Never free a string still being read by a live remote thread.
            if(memory!=0&&(threadDone||childStopped))api.Release(child.Process,memory);
            if(remoteThread!=0)api.Close(remoteThread);
            if(child.Thread!=0)api.Close(child.Thread);
            if(child.Process!=0)api.Close(child.Process);
            if(child.Process!=0&&!resumed&&!childStopped)
                failure=new IOException($"本次启动失败，无法回收新建的游戏进程（PID {child.Id}），请在任务管理器关闭它。",failure);
        }
        if(failure!=null)System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(failure).Throw();
        return child.Id;
    }
}
