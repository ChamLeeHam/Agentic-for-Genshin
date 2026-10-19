"""Shared guide retrieval policy and bounded lazy writer. Public documents only."""
from dataclasses import dataclass,replace
from pathlib import Path
import hashlib,json,queue,threading,time,re
from urllib.parse import unquote,urlsplit
from collections import OrderedDict
from genshin_assistant.ai.rag.identity import equipment_data_source
from genshin_assistant.ai.rag.temporal import review_reason,source_rank,version,FIELDS

# Whole sources are evicted, never individual tails containing qualifications.
MAX_FACET_SOURCES=8
MAX_FACET_CHUNKS=512
MAX_FACET_CHARS=96000


def source_name_aliases(url,candidates=()):
    """Only named character resource paths, never arbitrary blog keywords."""
    path=unquote(urlsplit(url).path)
    found=re.search(r'/(?:character|characters)/([a-z][a-z0-9-]{1,60})/?$',path,re.I)
    if found:return [found[1].replace('-',' ')]
    matches={name.casefold():name for name in candidates if re.fullmatch(r'[A-Za-z][A-Za-z -]{1,60}',name)
             and re.search(r'(?<![A-Za-z])'+re.escape(name).replace(r'\ ',r'[-_ ]')+r'(?![A-Za-z])',path,re.I)}
    # A multi-role comparison URL cannot establish a unique identity mapping.
    return list(matches.values()) if len(matches)==1 else []


@dataclass(frozen=True)
class GuideChunk:
    text: str
    title: str
    url: str
    fetched_at: int
    topic: str
    section: str
    identity_quote: str = ""
    aliases: str = "[]"
    content_kind: str = "summary"
    review_status: str = "legacy"
    release_id: str = ""
    applicable_version: str = ""
    source_sha256: str = ""
    entry_id: str = ""
    coverage_points: str = "[]"
    source_published_at: int = 0
    source_updated_at: int = 0
    verified_at: int = 0
    game_version_from: str = ""
    game_version_to: str = ""
    release_status: str = "unknown"
    update_policy: str = "version_environment"
    dependencies: str = "[]"


def space_name(configuration):
    # Key and chat model are intentionally absent. Never mix same-dimensional
    # embeddings from different providers or models.
    identity = [configuration.get('_corpus','guides-v4-zh'), configuration.get('provider','api'), configuration['base_url'], configuration['model'], configuration['dimensions']]
    if configuration.get('provider')=='local':
        from genshin_assistant.tools.providers.local_embeddings import VECTOR_VERSION
        identity.append(VECTOR_VERSION)
    return 'guides_' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:32]


class GuideStore:
    def __init__(self, directory, client_factory=None):
        self.directory = Path(directory); self.client_factory = client_factory
        self.lock = threading.RLock(); self.client = None; self.closed = False
        self.collections=OrderedDict();self.topic_cache=OrderedDict()

    def close(self):
        with self.lock:
            self.closed=True
            self.collections.clear();self.topic_cache.clear()
            if self.client is not None:self.client.close();self.client=None

    def collection(self, configuration):
        raise NotImplementedError

    def clear(self):
        raise NotImplementedError

    def _topic_filter(self, configuration, topic):
        names=self.known_topics(configuration)
        canonical=names.get(topic,topic)
        return {'topic':{'$in':list({canonical,topic,*[n for n,c in names.items() if c==canonical]})}}

    def _read_filter(self, configuration):
        metadata=self.collection(configuration).metadata or {}
        baseline=metadata.get('baseline',{}) if isinstance(metadata,dict) else {}
        active=baseline.get('release_id')
        requested=configuration.get('_requested_versions',())
        releases=[r['release_id'] for r in metadata.get('releases',{}).values()]
        if requested and releases:status={'$and':[{'review_status':'stable'},{'release_id':{'$in':releases}}]}
        else:status={'$and':[{'review_status':'stable'},{'release_id':active}]} if active else {'review_status':'legacy'}
        if requested and releases:return status
        return {'$and':[{'fetched_at':{'$gte':int(time.time())-configuration['max_age_days']*86400}},status]}

    def query(self, configuration, vector, *, topic=None, sections=(), expand=False):
        with self.lock:
            collection = self.collection(configuration)
            count=collection.count()
            if not count: return []
            where=self._read_filter(configuration)
            if topic:where={'$and':[where,self._topic_filter(configuration,topic)]}
            if sections:where={'$and':[where,{'section':{'$in':list(sections)}}]}
            rows = collection.query(query_embeddings=[vector], n_results=min(count,configuration['top_k']*8),
                                    where=where,include=['documents','metadatas','distances'])
        policy_metadata=collection.metadata or {}
        targets=configuration.get('_requested_versions') or [policy_metadata.get('current_game_version') or policy_metadata.get('baseline',{}).get('game_version','')]
        gameplay=configuration.get('_corpus','guides-v4-zh')=='guides-v4-zh'
        def usable(row):
            return not gameplay or any(not review_reason(row,policy_metadata,target,int(time.time()),configuration['max_age_days'],historical=bool(configuration.get('_requested_versions'))) for target in targets)
        hits = [];seen=set()
        for text, metadata, distance in zip(rows['documents'][0], rows['metadatas'][0], rows['distances'][0]):
            if equipment_data_source(metadata) or not usable(metadata):continue
            score = 1 - distance
            identity=(metadata.get('url'),metadata.get('section'),metadata.get('release_id'),text)
            if score >= configuration['threshold'] and identity not in seen:
                seen.add(identity)
                hits.append({'text':text, 'score':score, **metadata})
        if expand and topic:
            # An exact sourced topic filter already anchors identity. Fetch
            # its facets even when a short name-only vector scores poorly.
            # Fetch neighbouring pieces of
            # the same sourced section so token splitting cannot lose an
            # exception/condition, and overview answers can cover all sections.
            groups={}
            def group_key(meta):
                return (meta['topic'],meta['section'],meta['url'],meta.get('release_id',''),tuple(meta.get(k) for k in FIELDS))
            with self.lock:
                offset=0
                while True:
                    related=collection.get(where=where,limit=256,offset=offset,include=['documents','metadatas'])
                    for text,meta in zip(related['documents'],related['metadatas']):
                        if equipment_data_source(meta) or not usable(meta):continue
                        groups.setdefault(group_key(meta),[]).append((text,meta))
                    if len(related['documents'])<256:break
                    offset+=256
            expanded=[];used=set()
            def joined(pieces):
                # Tokenizer chunks of indexed source text are contiguous, not
                # separate paragraphs. Restore exact boundaries before factoring.
                separator='' if all(p[1].get('content_kind') in ('source','source_unindexed') for p in pieces) else '\n'
                return separator.join(p[0] for p in pieces)
            for anchor in hits:
                key=group_key(anchor)
                if key in used:continue
                pieces=sorted(groups.get(key,[]),key=lambda p:p[1].get('chunk_index',0))
                expanded.append({**anchor,'text':joined(pieces) or anchor['text']});used.add(key)
            for key,pieces in groups.items():
                if key in used or key[1] not in sections:continue
                pieces.sort(key=lambda p:p[1].get('chunk_index',0))
                expanded.append({'text':joined(pieces),'score':None,**pieces[0][1]})
            hits=expanded
        if sections:
            hits=[h for h in hits if h.get('section') in sections]
        # Similarity gates relevance; verification and source dates rank survivors.
        # A fetch timestamp is not a publication date or a game version.
        hits.sort(key=source_rank)
        selected=[]
        # Cover the requested facets first, then retain a second public source
        # per facet. A single high-scoring source can hide a contradictory
        # condition that is present in another cached source.
        for _ in range(2 if expand else 1):
            for section in sections:
                urls={(h.get('url'),h.get('release_id')) for h in selected if h.get('section')==section}
                match=next((h for h in hits if h.get('section')==section and (h.get('url'),h.get('release_id')) not in urls and h not in selected),None)
                if match:selected.append(match)
        limit=max(configuration['top_k'],len(sections)*2) if expand else configuration['top_k']
        result=[];size=0;seen=set();bodies=set()
        for hit in (selected+[h for h in hits if h not in selected]):
            identity=(hit.get('url'),hit.get('section'),hit.get('release_id'),hit['text'])
            if identity in seen or len(result)>=limit:continue
            body=hit['text'].removeprefix(f"{hit.get('topic',topic)} · {hit.get('section')}\n")
            content=(hit.get('url'),body)
            additional=0 if content in bodies else len(body)
            if size+additional>16000:continue
            result.append(hit);seen.add(identity);bodies.add(content);size+=additional
        return result

    def record_version_event(self, configuration, *, game_version, kind, entities):
        if not version(game_version) or kind not in ('equipment_added','teammate_added','mechanics_changed'):
            raise ValueError('版本变更事件无效。')
        if not isinstance(entities,list) or not 1<=len(entities)<=100 or any(not isinstance(n,str) or not 1<=len(n)<=80 for n in entities):
            raise ValueError('须明确列出受影响的角色、装备或关系依赖。')
        with self.lock:
            collection=self.collection(configuration)
            with self.client.transaction():
                self.client.execute('SELECT 1 FROM ga_rag_spaces WHERE namespace=%s AND name=%s FOR UPDATE',(self.namespace,collection.name))
                metadata=dict(collection.metadata or {});events=list(metadata.get('version_events',[]))
                current=metadata.get('current_game_version') or metadata.get('baseline',{}).get('game_version')
                if current and version(game_version)<version(current):raise ValueError('变更事件不能倒退当前版本。')
                event={'game_version':game_version,'kind':kind,'entities':sorted(set(entities)),'recorded_at':int(time.time())}
                previous=next((e for e in events if all(e[k]==event[k] for k in ('game_version','kind','entities'))),None)
                if previous:return previous
                if len(events)>=128:raise ValueError('版本事件已满；请先维护知识库，不能丢弃复核记录。')
                collection.modify({**metadata,'current_game_version':game_version,'version_events':[*events,event]})
            self.topic_cache.clear()
        return event

    def has_guides(self, configuration, topic=None):
        with self.lock:
            where=self._read_filter(configuration)
            if topic:where={'$and':[where,self._topic_filter(configuration,topic)]}
            return bool(self.collection(configuration).get(where=where,limit=1,include=[])['ids'])

    def learned_profiles(self, configuration):
        by_name={};offset=0
        with self.lock:
            collection=self.collection(configuration)
            visible=self._read_filter(configuration)
            while True:
                rows=collection.get(where={'$and':[{'identity_quote':{'$ne':''}},visible]},
                                    limit=256,offset=offset,include=['metadatas'])
                for row in rows['metadatas']:
                    name=row['topic'];previous=by_name.get(name)
                    if previous is None or row['fetched_at']>previous['fetched_at']:
                        by_name[name]={'name':name,'aliases':[],'anchors':[], 'description':name+'：'+row['identity_quote'],
                                       'source':'public_quote','url':row['url'],'quote':row['identity_quote'],'fetched_at':row['fetched_at']}
                if len(rows['ids'])<256:break
                offset+=256
        return sorted(by_name.values(),key=lambda p:p['fetched_at'],reverse=True)[:256]

    def _topic_rows(self, configuration):
        result=[];offset=0
        with self.lock:
            metadata=self.collection(configuration).metadata or {}
            active=metadata.get('baseline',{}).get('release_id') if isinstance(metadata,dict) else None
            identity=(space_name(configuration),configuration['max_age_days'],active,tuple(configuration.get('_requested_versions',())))
            cached=self.topic_cache.get(identity)
            if cached and time.monotonic()-cached[0]<5:return cached[1]
            collection=self.collection(configuration)
            where=self._read_filter(configuration)
            while True:
                rows=collection.get(where=where,limit=256,offset=offset,include=['metadatas'])
                result.extend(rows['metadatas'])
                if len(rows['ids'])<256:break
                offset+=256
            self.topic_cache[identity]=(time.monotonic(),result)
            while len(self.topic_cache)>8:self.topic_cache.popitem(last=False)
        return result

    def known_topics(self, configuration):
        parents={};spellings={};topics=set()
        def root(value):
            value=value.casefold();parents.setdefault(value,value)
            while parents[value]!=value:value=parents[value]
            return value
        for row in self._topic_rows(configuration):
            topic=row['topic'];topics.add(topic);spellings[topic]=topic.casefold()
            try:aliases=json.loads(row.get('aliases','[]'))
            except (TypeError,ValueError):aliases=[]
            for alias in [*aliases,*source_name_aliases(row['url'])]:
                if isinstance(alias,str) and alias.strip():
                    spellings[alias]=alias.casefold();parents[root(alias)]=root(topic)
        preferred={}
        for topic in sorted(topics,key=lambda n:(not bool(re.search(r'[\u4e00-\u9fff]',n)),n)):
            preferred.setdefault(root(topic),topic)
        return {name:preferred[root(key)] for name,key in spellings.items()}

    def resolve_name_hint(self, configuration, hint):
        names=self.known_topics(configuration)
        # A title can mention teammates or comparison targets. Only a sourced
        # alias/name establishes identity, never an incidental title substring.
        candidates={topic for alias,topic in names.items() if alias.casefold()==hint.casefold()}
        return next(iter(candidates)) if len(candidates)==1 else None

    def upsert(self, configuration, chunks, vectors):
        if len(chunks) != len(vectors): raise ValueError('Chunk/vector count differs')
        # One ID per public source/topic/section/chunk index: refresh replaces old
        # claims instead of accumulating conflicting historical variants.
        ids=[];groups={};indices=[]
        for c in chunks:
            group=(c.url,c.topic,c.section,c.review_status,c.release_id)
            index=groups.get(group,0);groups[group]=index+1;indices.append(index)
            identity=[*group[:3],index] if c.review_status=='legacy' else [*group,index]
            ids.append(hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest())
        metadata=[{**{k:v for k,v in c.__dict__.items() if k!='text'},'chunk_index':i} for c,i in zip(chunks,indices)]
        with self.lock:
            self.topic_cache.clear();collection=self.collection(configuration)
            collection.upsert(ids=ids,documents=[c.text for c in chunks],embeddings=vectors,metadatas=metadata)
            keep=set(ids)
            for url,topic,section,status,release in groups:
                where={'$and':[{'url':url},{'topic':topic},{'section':section},{'review_status':status}]}
                if release:where['$and'].append({'release_id':release})
                previous=collection.get(where=where,include=[])
                obsolete=[identity for identity in previous['ids'] if identity not in keep]
                if obsolete:collection.delete(ids=obsolete)
            collection.delete(where={'$and':[{'review_status':{'$ne':'stable'}},
                {'fetched_at':{'$lt':int(time.time())-configuration['max_age_days']*86400}}]})



class LazyWriter:
    def __init__(self, store):
        self.store = store; self.jobs = queue.Queue(maxsize=8); self.lock = threading.RLock()
        self.thread = None; self.pending = set(); self.closed = False
        self.saved = self.failed = 0; self.last_status = 'idle'
        self.completed=0;self.last_job={}
        self.generation=0

    def revision(self):
        with self.lock:return self.generation

    def clear(self):
        # Share the commit lock: a write either finishes before deletion or is
        # invalidated. Network/embedding work never holds this lock.
        with self.lock:
            self.generation+=1
            while True:
                try:self.jobs.get_nowait();self.jobs.task_done()
                except queue.Empty:break
            self.pending.clear();self.last_status='cleared';self.last_job={}
            return self.store.clear()

    def _fingerprint(self,configuration,chunks,generation):
        return hashlib.sha256(json.dumps([generation,space_name(configuration),[c.__dict__ for c in chunks]],sort_keys=True).encode()).hexdigest()

    def pending_for(self,configuration,chunks,generation):
        with self.lock:return self._fingerprint(configuration,chunks,generation) in self.pending

    def submit(self, configuration, chunks, embeddings, guard=lambda:None, *, generation=None):
        with self.lock:
            if self.closed:return 'closed'
            if generation is None:generation=self.generation
            if generation!=self.generation:return 'cancelled'
            # Runtime gameplay evidence is a candidate, never an approved base.
            # Public identity/story corpora retain their independent cache policy.
            if configuration.get('_corpus','guides-v4-zh')=='guides-v4-zh':
                chunks=tuple(replace(c,review_status='pending',release_id='',applicable_version='',source_sha256='',entry_id='',coverage_points='[]') for c in chunks)
            fingerprint=self._fingerprint(configuration,chunks,generation)
            if fingerprint in self.pending:return 'pending'
            try:self.jobs.put_nowait((fingerprint,dict(configuration),tuple(chunks),embeddings,guard,generation))
            except queue.Full:self.last_status='queue_full';return 'queue_full'
            self.pending.add(fingerprint);self.last_status='queued'
            if self.thread is None or not self.thread.is_alive():
                self.thread=threading.Thread(target=self._work,name='rag-lazy-update',daemon=True);self.thread.start()
        return 'queued'

    def _work(self):
        while True:
            try: job = self.jobs.get(timeout=.2)
            except queue.Empty:
                with self.lock:
                    if self.closed: return
                continue
            fingerprint, configuration, chunks, embeddings, original_guard, generation = job
            started=time.perf_counter();timings={}
            def guard():
                with self.lock:
                    if self.closed:raise RuntimeError('Lazy writer is closed')
                    if generation!=self.generation:raise RuntimeError('Knowledge cleared')
                original_guard()
            try:
                guard()
                if not chunks:raise ValueError('No reusable guides')
                vectors=[]
                deadline=time.monotonic()+(180 if configuration.get('provider')=='local' else 90)
                split_started=time.perf_counter()
                if configuration.get('provider')=='local':
                    from dataclasses import replace
                    chunks=tuple(replace(c,text=part) for c in chunks for part in embeddings.split(c.text))
                timings['split_ms']=round((time.perf_counter()-split_started)*1000,2)
                embed_started=time.perf_counter()
                for start in range(0,len(chunks),32):
                    vectors.extend(embeddings.embed([c.text for c in chunks[start:start+32]],deadline=deadline,guard=guard))
                timings['embedding_ms']=round((time.perf_counter()-embed_started)*1000,2)
                with self.lock:
                    guard();write_started=time.perf_counter();self.store.upsert(configuration,chunks,vectors)
                    timings['storage_ms']=round((time.perf_counter()-write_started)*1000,2)
                    self.saved += len(chunks); self.last_status = 'saved'
            except Exception:
                # No provider message, keys, user input or retry in status/logs.
                with self.lock:
                    if generation==self.generation:self.failed += 1; self.last_status = 'failed'
            finally:
                with self.lock:
                    self.completed+=1
                    if generation==self.generation:
                        self.last_job={**timings,'total_ms':round((time.perf_counter()-started)*1000,2),'chunks':len(chunks)}
                        if configuration.get('provider')=='local':self.last_job['device']=getattr(embeddings,'runtime',{}).get('preferred_device','unknown')
                    self.pending.discard(fingerprint)
                self.jobs.task_done()

    def snapshot(self):
        with self.lock: return {'pending':len(self.pending),'saved_chunks':self.saved,'failed_updates':self.failed,'status':self.last_status,
                               'model_calls':0,'known_tokens':0,'usage_complete':True,'completed_jobs':self.completed,'last_job':dict(self.last_job)}

    def close(self, timeout=2):
        with self.lock: self.closed = True; thread = self.thread
        if thread: thread.join(timeout)
