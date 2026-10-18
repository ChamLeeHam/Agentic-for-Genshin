"""Requests transport limits, including an absolute deadline while streaming."""
import socket,threading,time
import requests
from urllib3.util import Timeout


def request_timeout(deadline,connect,read):
    remaining=max(.001,deadline-time.monotonic())
    return Timeout(total=remaining,connect=min(connect,remaining),read=min(read,remaining))


def iter_content_until(response,size,deadline,guard=None):
    # Requests' read timeout measures idle time, so a dribbling stream needs an
    # absolute cutoff too. urllib3 retains the socket in either its connection
    # or the stdlib HTTPResponse reader (including Connection: close replies).
    transport=None
    if isinstance(response,requests.Response):
        connection=getattr(response.raw,'_connection',None)
        transport=getattr(connection,'sock',None)
        if transport is None:
            reader=getattr(getattr(response.raw,'_fp',None),'fp',None)
            transport=getattr(getattr(reader,'raw',None),'_sock',None)
    lock=threading.Lock();active=True;stop=threading.Event();interrupted=[]
    def interrupt():
        with lock:
            if active and transport is not None:
                try:transport.shutdown(socket.SHUT_RDWR)
                except OSError:pass
    watcher=None
    if transport is not None:
        def watch():
            while not stop.is_set():
                remaining=deadline-time.monotonic()
                if remaining<=0:break
                if stop.wait(min(.1,remaining)):return
                if guard:
                    try:guard()
                    except Exception as exc:interrupted.append(exc);break
            interrupt()
        watcher=threading.Thread(target=watch,daemon=True);watcher.start()
    try:
        try:yield from response.iter_content(size)
        except requests.RequestException:
            if interrupted:raise interrupted[0]
            raise
        if interrupted:raise interrupted[0]
        if guard:guard()
        if time.monotonic()>=deadline:raise requests.ReadTimeout('Response deadline elapsed')
    finally:
        stop.set()
        with lock:active=False
