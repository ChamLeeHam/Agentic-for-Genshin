"""Reusable sourced identity/story evidence, isolated from gameplay and private chats."""
from collections import OrderedDict
from datetime import datetime,timezone,timedelta
import re,threading,time
from genshin_assistant.ai.routing import identity_subject
from genshin_assistant.ai.rag.temporal import source_metadata,evidence_metadata
from genshin_assistant.ai.rag.store import GuideChunk,space_name
from genshin_assistant.tools.providers.search import public_link

CORPORA={'身份':'public-identity-v1','剧情':'public-story-v1'}
FRESHNESS={'身份':180*86400,'剧情':42*86400}


def fact_request(question):
    text=re.sub(r'^(?:不要联网|不用联网|离线回答)[，,：:\s]*','',question.strip())
    topic=identity_subject(text);section='身份'
    if not topic:
        text=re.sub(r'^(?:(?:请|帮我|联网|搜索|查一下|查找|介绍|说明|解释|总结)\s*)+','',text)
        found=re.match(r'([^，,。！？?;；\n]{1,40}?)(?:在|的)?(?:\d{1,2}\.\d{1,2}(?:版本)?(?:的)?)?(?:最新|目前|当前|现在)?(?:主线)?剧情',text)
        if not found:return None
        topic=found[1].strip();section='剧情'
    if not topic or len(topic)>80:return None
    refresh=bool(re.search(r'重新(?:搜索|查|检索|联网)|刷新|不(?:要)?用缓存|不使用缓存|强制联网|实时核实',question))
    facet=section
    if section=='剧情':
        facet+='：'+next((label for label,pattern in (('关系',r'关系'),('动机',r'目的|动机|为什么'),('作用',r'作用|扮演'),('时间',r'何时|什么时候|时间')) if re.search(pattern,question)),'概况')
    return {'topic':topic,'section':section,'facet':facet,'refresh':refresh}


def fact_question(messages):
    """Carry a public-fact subject through user followups, never AI claims."""
    subject=None;section=None;current=messages[-1]['content']
    for row in messages:
        if row['role']!='user':continue
        text=row['content']
        if not isinstance(text,str):return current
        if subject and re.match(r'^(?:她|他|它)(?:为什么|为何|的(?:目的|动机|身份|背景)|在剧情)',text):
            facet='剧情动机' if re.search(r'为什么|为何|目的|动机',text) else '剧情'
            text=subject+'的'+facet+'：'+text
        elif subject:
            switch=re.match(r'^([\u4e00-\u9fff]{2,12})呢[？?，,]?(.*)$',text)
            if switch and (not switch[2] or re.search(r'身份|背景|剧情|目的|动机',switch[2])):
                suffix='的剧情' if section=='剧情' or switch[2] else '的身份背景'
                text=switch[1]+suffix+('：'+switch[2] if switch[2] else '')
        request=fact_request(text)
        if request:subject=request['topic'];section=request['section']
        else:subject=None;section=None
        if row is messages[-1] and request:current=text
    return current


def fact_configuration(configuration,section):
    return {**configuration,'_corpus':CORPORA[section],
            'max_age_days':min(configuration['max_age_days'],FRESHNESS[section]/86400)}


class PublicEvidenceCache:
    def __init__(self,knowledge):
        self.knowledge=knowledge;self.lock=threading.RLock();self.staged=OrderedDict();self.clock=time.time

    def context(self,configuration,question,run,secrets,guard,web_enabled,emit=None):
        request=fact_request(question)
        if not request or not configuration.get('enabled') or not web_enabled and configuration.get('provider')!='local':return None
        if any(s and s in question for s in secrets):return None
        return PublicEvidenceRequest(self,configuration,question,request,run,secrets,guard,emit)

    def clear(self):
        with self.lock:self.staged.clear()


class PublicEvidenceRequest:
    def __init__(self,cache,configuration,question,request,run,secrets,guard,emit):
        self.cache=cache;self.knowledge=cache.knowledge;self.configuration=fact_configuration(configuration,request['section'])
        self.question=question;self.request=request;self.run=run;self.secrets=secrets;self.guard=guard or (lambda:None);self.emit=emit
        self.generation=self.knowledge.writer.revision();self.embedding=None
        self.key=(space_name(self.configuration),request['topic'],request['facet'])
        self.report={'status':'requested_web' if request['refresh'] else 'miss','corpus':'public_facts',
                     'entity':request['topic'],'sections':[request['facet']],'chunks':0,'update':'none'}

    def fresh(self,stamp):
        return 0<=self.cache.clock()-int(stamp)<=self.configuration['max_age_days']*86400

    def rows(self,chunks):
        groups=OrderedDict()
        for chunk in chunks:
            if not self.fresh(chunk['fetched_at']) or not public_link(chunk['url']):continue
            groups.setdefault(chunk['url'],[]).append(chunk)
        result=[]
        for url,pieces in groups.items():
            pieces.sort(key=lambda p:p.get('chunk_index',0))
            body=''.join(p['text'] for p in pieces)
            if any(s and s in body for s in self.secrets):continue
            stamp=min(int(p['fetched_at']) for p in pieces)
            fetched=datetime.fromtimestamp(stamp,timezone(timedelta(hours=8))).isoformat()
            result.append({'id':'S'+str(len(result)+1),'title':pieces[0]['title'],'url':url,'snippet':body[:600],
                           'content':body,'fetched_at':fetched,**evidence_metadata(pieces[0]),
                           'content_notice':'本机保存的公开来源文字；抓取于 '+fetched+'，不是本轮联网搜索；来源日期和适用版本未核实，不能由抓取时间推断。'})
        return result

    def adequate(self,rows):
        text=' '.join(row['title']+' '+row['content'] for row in rows)
        return all(version in text for version in re.findall(r'(?<!\d)\d{1,2}\.\d{1,2}(?!\d)',self.question))

    def lookup(self):
        self.run.check()
        if self.emit:self.emit('正在检索本机公开资料知识库…')
        if self.request['refresh']:return []
        # Read-your-writes uses only already cited public sources. It bridges a
        # short embedding job, never stores an answer or a user's question.
        with self.cache.lock:
            entry=self.cache.staged.get(self.key)
            if entry and entry[0]==self.knowledge.writer.revision() and time.monotonic()<entry[1] and self.knowledge.writer.pending_for(self.configuration,entry[3],self.generation):
                rows=self.rows(entry[2])
                if rows and self.adequate(rows):
                    self.report.update(status='hit',chunks=len(rows),storage='pending_write');return rows
        try:
            if not self.knowledge.store.has_guides(self.configuration,self.request['topic']):return []
            self.embedding=self.knowledge.embeddings_factory(self.configuration)
            vector=self.embedding.embed([self.question[:400]],deadline=self.run.tool_deadline(30),guard=self.run.check,query=True)[0]
            self.knowledge.last_embedding=self.embedding
            if self.request['section']=='剧情':
                seeds=self.knowledge.store.query(self.configuration,vector,topic=self.request['topic'],sections=(self.request['facet'],),expand=False)
                if not seeds:return []
            hits=self.knowledge.store.query(self.configuration,vector,topic=self.request['topic'],sections=(self.request['facet'],),expand=True)
            # query(expand=True) has already restored each complete source.
            rows=self.rows([{**h,'chunk_index':0} for h in hits])
            if rows and self.adequate(rows):
                self.report.update(status='hit',chunks=len(rows),storage='postgres');return rows
            return []
        except Exception:
            self.run.check();self.report.update(status='unavailable',storage_error='公开资料知识库检索未完成，请检查 PostgreSQL 和 Embedding 状态。')
            return []

    def decorate(self,outcome,evidence):
        outcome['rag']=self.report
        if self.report['status']=='hit' or not outcome.get('commit_allowed') or outcome.get('finish_reason')=='length':return outcome
        cited=set(re.findall(r'\[(S\d+)\]',outcome.get('text','')))
        now=int(self.cache.clock());chunks=[]
        for row in evidence:
            body=row.get('content') or row.get('snippet','')
            if row.get('id') not in cited or not public_link(row.get('url')) or not isinstance(body,str) or len(body.strip())<40:continue
            if self.request['topic'].casefold() not in (row.get('title','')+' '+body).casefold():continue
            if any(s and s in (row.get('title','')+' '+body) for s in self.secrets):continue
            # API requests have a separate 4,000-character transport cap. Local
            # token splitting remains in LazyWriter; preserve exact boundaries.
            body=body[:12000]
            for start in range(0,len(body),3200):
                chunks.append(GuideChunk(body[start:start+3200],row['title'],row['url'],now,self.request['topic'],self.request['facet'],content_kind='source',**source_metadata(row)))
        if not chunks:
            self.report['update']='no_reusable_source';return outcome
        self.report.update(update='scheduled',chunks=len(chunks))
        def enqueue():
            self.guard()
            if self.generation!=self.knowledge.writer.revision():return 'cancelled'
            embedding=self.embedding or self.knowledge.embeddings_factory(self.configuration)
            status=self.knowledge.writer.submit(self.configuration,chunks,embedding,self.guard,generation=self.generation)
            if status in ('queued','pending'):
                staged=[{**c.__dict__,'chunk_index':i} for i,c in enumerate(chunks)]
                with self.cache.lock:
                    self.cache.staged[self.key]=(self.generation,time.monotonic()+60,staged,tuple(chunks))
                    self.cache.staged.move_to_end(self.key)
                    while len(self.cache.staged)>16:self.cache.staged.popitem(last=False)
            return status
        outcome['_after_answer']=enqueue
        return outcome
