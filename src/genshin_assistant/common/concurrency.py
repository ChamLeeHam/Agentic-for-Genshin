"""Bounded fair command scheduling and short-lived, keyed resource locks."""
from collections import OrderedDict,deque
from contextlib import contextmanager,ExitStack
import queue,threading,time

class KeyedLocks:
    def __init__(self):self.guard=threading.Lock();self.entries={}
    @contextmanager
    def hold(self,key):
        with self.guard:
            entry=self.entries.setdefault(key,[threading.RLock(),0]);entry[1]+=1
        try:
            with entry[0]:yield
        finally:
            with self.guard:
                entry[1]-=1
                if entry[1]==0:del self.entries[key]
    @contextmanager
    def hold_many(self,keys):
        with ExitStack() as stack:
            for key in sorted(set(keys),key=repr):stack.enter_context(self.hold(key))
            yield

RESOURCE_LOCKS=KeyedLocks()

class ResizableSlots:
    """Resize in place so old requests cannot release into a new semaphore."""
    def __init__(self,limit=2):self.condition=threading.Condition();self.limit=limit;self.used=0
    def configure(self,limit):
        with self.condition:self.limit=limit;self.condition.notify_all()
    def acquire(self,blocking=True,timeout=None):
        end=time.monotonic()+timeout if timeout is not None else None
        with self.condition:
            while self.used>=self.limit:
                remaining=None if end is None else end-time.monotonic()
                if not blocking or remaining is not None and remaining<=0:return False
                self.condition.wait(remaining)
            self.used+=1;return True
    def release(self):
        with self.condition:
            if self.used<=0:raise ValueError('No occupied request slot')
            self.used-=1;self.condition.notify_all()
    def running(self):
        with self.condition:return self.used

class CapacityTimeout(TimeoutError):pass

class ModelSlots:
    """Count actual model interfaces by provider and model, including streamed reads."""
    def __init__(self):self.condition=threading.Condition();self.counts={}
    @contextmanager
    def hold(self,key,limit,deadline,guard):
        while True:
            guard()
            with self.condition:
                if time.monotonic()>=deadline:raise CapacityTimeout()
                if self.counts.get(key,0)<limit:
                    self.counts[key]=self.counts.get(key,0)+1;break
                self.condition.wait(min(.05,max(0,deadline-time.monotonic())))
        try:guard();yield
        finally:
            with self.condition:
                self.counts[key]-=1
                if self.counts[key]==0:del self.counts[key]
                self.condition.notify_all()

class CommandQueue:
    """One active command per sender; ready senders rotate fairly, never block workers.

    Two workers may request only quick jobs. Other workers prefer ready quick
    jobs but can handle slow queries. Commands from one sender always keep FIFO.
    """
    def __init__(self,maxsize=256,per_member=16,ai_limit=2):
        self.maxsize=maxsize;self.per_member=per_member;self.condition=threading.Condition()
        self.ai_limit=ai_limit
        self.lanes=OrderedDict();self.active={};self.count=0
    def configure(self,maxsize,per_member,ai_limit):
        # Shrinking never discards accepted commands or resets occupied lanes.
        with self.condition:
            self.maxsize=maxsize;self.per_member=per_member;self.ai_limit=ai_limit;self.condition.notify_all()
    @staticmethod
    def key(message):
        key=(message['group'],message['member'])
        return (*key,'control') if message.get('interrupt') else key
    def put_nowait(self,message):
        key=self.key(message)
        with self.condition:
            lane=self.lanes.get(key)
            if self.count>=self.maxsize or len(lane or ())+(key in self.active)>=self.per_member:raise queue.Full
            self.lanes.setdefault(key,deque()).append(message);self.count+=1;self.condition.notify_all()
    def get(self,block=True,timeout=None,quick_only=False):
        end=time.monotonic()+timeout if timeout is not None else None
        with self.condition:
            while True:
                ocr_active=sum(v=='ocr' for v in self.active.values())
                ai_active=sum(v=='ai' for v in self.active.values())
                ready=[k for k,v in self.lanes.items() if v and k not in self.active and (not quick_only or v[0].get('quick')) and (v[0].get('kind')!='ocr' or ocr_active<2) and (v[0].get('kind')!='ai' or ai_active<self.ai_limit)]
                if ready:
                    key=next((k for k in ready if self.lanes[k][0].get('quick')),ready[0])
                    lane=self.lanes[key];message=lane.popleft();self.count-=1;self.active[key]=message.get('kind','query')
                    if not lane:del self.lanes[key]
                    else:self.lanes.move_to_end(key)
                    return message
                remaining=None if end is None else end-time.monotonic()
                if not block or remaining is not None and remaining<=0:raise queue.Empty
                self.condition.wait(remaining)
    def get_nowait(self):return self.get(block=False)
    def task_done(self,message):
        with self.condition:self.active.pop(self.key(message),None);self.condition.notify_all()
    def defer(self,message):
        with self.condition:
            key=self.key(message);self.active.pop(key,None)
            self.lanes.setdefault(key,deque()).appendleft(message);self.count+=1;self.condition.notify_all()
    def qsize(self):
        with self.condition:return self.count
    def empty(self):return self.qsize()==0
    def running(self):
        with self.condition:return len(self.active)
    def clear(self):
        with self.condition:
            count=self.count;self.lanes.clear();self.count=0;self.condition.notify_all();return count
