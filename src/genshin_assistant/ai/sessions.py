"""Bounded, in-memory conversations keyed by an opaque group/member identity."""
from collections import OrderedDict
from contextlib import contextmanager
import copy,threading,time,uuid
from genshin_assistant.common.concurrency import KeyedLocks
from genshin_assistant.ai.context import RUN_SCOPE,RunScope,owner_key
from genshin_assistant.ai.vision import image_blocks,messages_cost,MAX_IMAGES,MAX_HISTORY_IMAGE_CHARS,MAX_TOTAL_IMAGE_CHARS

class Conversations:
    def __init__(self,ask,max_sessions=256,ttl=6*3600,clock=time.monotonic):
        self.ask=ask;self.limit=max_sessions;self.ttl=ttl;self.clock=clock
        self.guard=threading.RLock();self.locks=KeyedLocks();self.entries=OrderedDict();self.busy=set()
    def _entry(self,key):
        if not isinstance(key,str) or not key or len(key)>256:raise ValueError('会话标识无效。')
        now=self.clock()
        for old in list(self.entries):
            if old not in self.busy and now-self.entries[old]['touched']>=self.ttl:del self.entries[old]
        if key not in self.entries:
            while len(self.entries)>=self.limit:
                idle=next((old for old in self.entries if old not in self.busy),None)
                if idle is None:raise ValueError('当前 AI 会话较多，请稍后重试。')
                del self.entries[idle]
            self.entries[key]={'id':uuid.uuid4().hex,'messages':[],'touched':now}
        self.entries[key]['touched']=now;self.entries.move_to_end(key)
        return self.entries[key]
    @contextmanager
    def _conversation(self,key):
        # Keep an executing conversation out of TTL/LRU eviction until all
        # success/failure cleanup is complete, including history commit.
        with self.locks.hold(key):
            with self.guard:
                entry=self._entry(key);self.busy.add(key)
            try:yield entry
            finally:
                with self.guard:self.busy.remove(key)
    def info(self,key,reset=False):
        if not isinstance(key,str) or not key or len(key)>256:raise ValueError('会话标识无效。')
        with self.locks.hold(key):
            with self.guard:
                if reset:self.entries.pop(key,None)
                entry=self._entry(key)
                return {'session_id':entry['id'],'turns':len(entry['messages'])//2}
    def clear(self):
        # In-flight requests can finish, but their old entries cannot be committed after this point.
        with self.guard:self.entries.clear()
    def converse(self,key,question,ask=None,images=None):
        if not isinstance(key,str) or not key or len(key)>256:raise ValueError('会话标识无效。')
        if not isinstance(question,str) or not question.strip() or len(question)>5000:raise ValueError('请填写问题，单次不超过 5000 字。')
        question=question.strip()
        incoming={'role':'user','content':question}
        if images is not None:incoming['content']=[{'type':'text','text':question},*image_blocks(images)]
        with self._conversation(key) as entry:
            with self.guard:history=copy.deepcopy(entry['messages'][-10:])
            while history:
                chars,encoded,count=messages_cost(history+[incoming])
                if chars<=24000 and encoded<=MAX_HISTORY_IMAGE_CHARS and count<=MAX_IMAGES:break
                del history[:2]
            messages=history+[incoming]
            scope=RUN_SCOPE.set(RunScope('group',owner_key(key),entry['id']))
            try:result=(ask or self.ask)(messages)
            finally:RUN_SCOPE.reset(scope)
            if result.get('commit_allowed') is False:
                return {**result,'session_id':entry['id'],'turns':len(entry['messages'])//2}
            # Keep only successful complete question/answer pairs. Failures leave prior context intact.
            saved=copy.deepcopy(messages)+[{'role':'assistant','content':result['text']}]
            while len(saved)>10 or messages_cost(saved)[0]>24000:del saved[:2]
            with self.guard:
                if self.entries.get(key) is entry:
                    entry['messages']=saved;entry['touched']=self.clock();self.entries.move_to_end(key)
                    # Cap all cached image payloads as well as sessions. Text-only members are unaffected.
                    total=sum(messages_cost(e['messages'])[1] for e in self.entries.values())
                    for old in list(self.entries):
                        if total<=MAX_TOTAL_IMAGE_CHARS:break
                        size=messages_cost(self.entries[old]['messages'])[1]
                        if old!=key and old not in self.busy and size:del self.entries[old];total-=size
                    # Other executing sessions keep their histories. If they
                    # occupy the image budget, trim our own complete pairs.
                    while saved and total>MAX_TOTAL_IMAGE_CHARS:
                        total-=messages_cost(saved[:2])[1];del saved[:2]
            return {**result,'session_id':entry['id'],'turns':len(saved)//2}
