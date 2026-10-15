"""Embedded Chroma persistence and bounded daemon lazy writer. Public documents only."""
from dataclasses import dataclass
from pathlib import Path
import hashlib,json,queue,threading,time


@dataclass(frozen=True)
class GuideChunk:
    text: str
    title: str
    url: str
    fetched_at: int
    topic: str
    section: str
    identity_quote: str = ""


def space_name(configuration):
    # Key and chat model are intentionally absent. Never mix same-dimensional
    # embeddings from different providers or models.
    identity = ['guides-v3', configuration.get('provider','api'), configuration['base_url'], configuration['model'], configuration['dimensions']]
    if configuration.get('provider')=='local':
        from genshin_assistant.tools.providers.local_embeddings import VECTOR_VERSION
        identity.append(VECTOR_VERSION)
    return 'guides_' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:32]


class ChromaGuides:
    def __init__(self, directory, client_factory=None):
        self.directory = Path(directory); self.client_factory = client_factory
        self.lock = threading.RLock(); self.client = None; self.closed = False

    def close(self):
        with self.lock:
            self.closed = True
            if self.client is not None:
                self.client.close();self.client = None

    def collection(self, configuration):
        with self.lock:
            if self.closed:raise RuntimeError('Knowledge store is closed')
            if self.client is None:
                if self.client_factory: self.client = self.client_factory(self.directory)
                else:
                    import chromadb
                    from chromadb.config import Settings
                    self.directory.mkdir(parents=True, exist_ok=True)
                    self.client = chromadb.PersistentClient(path=str(self.directory), settings=Settings(anonymized_telemetry=False))
            return self.client.get_or_create_collection(name=space_name(configuration), embedding_function=None,
                                                       configuration={'hnsw':{'space':'cosine'}})

    def query(self, configuration, vector, *, topic=None):
        with self.lock:
            collection = self.collection(configuration)
            if not collection.count(): return []
            cutoff = int(time.time()) - configuration['max_age_days'] * 86400
            rows = collection.query(query_embeddings=[vector], n_results=configuration['top_k'],
                                    where=({'$and':[{'fetched_at':{'$gte':cutoff}},{'topic':topic}]} if topic else {'fetched_at':{'$gte':cutoff}}), include=['documents','metadatas','distances'])
        hits = []
        for text, metadata, distance in zip(rows['documents'][0], rows['metadatas'][0], rows['distances'][0]):
            score = 1 - distance
            if score >= configuration['threshold']:
                hits.append({'text':text, 'score':score, **metadata})
        return hits

    def learned_profiles(self, configuration):
        by_name={};offset=0
        with self.lock:
            cutoff=int(time.time())-configuration['max_age_days']*86400
            collection=self.collection(configuration)
            while True:
                rows=collection.get(where={'$and':[{'identity_quote':{'$ne':''}},{'fetched_at':{'$gte':cutoff}}]},
                                    limit=256,offset=offset,include=['metadatas'])
                for row in rows['metadatas']:
                    name=row['topic'];previous=by_name.get(name)
                    if previous is None or row['fetched_at']>previous['fetched_at']:
                        by_name[name]={'name':name,'aliases':[],'anchors':[], 'description':name+'：'+row['identity_quote'],
                                       'source':'public_quote','url':row['url'],'quote':row['identity_quote'],'fetched_at':row['fetched_at']}
                if len(rows['ids'])<256:break
                offset+=256
        return sorted(by_name.values(),key=lambda p:p['fetched_at'],reverse=True)[:256]

    def upsert(self, configuration, chunks, vectors):
        if len(chunks) != len(vectors): raise ValueError('Chunk/vector count differs')
        # One ID per public source/topic/section/chunk index: refresh replaces old
        # claims instead of accumulating conflicting historical variants.
        ids=[]; groups={}
        for c in chunks:
            group=(c.url,c.topic,c.section); index=groups.get(group,0); groups[group]=index+1
            ids.append(hashlib.sha256(json.dumps([*group,index],ensure_ascii=False).encode()).hexdigest())
        metadata = [{'title':c.title,'url':c.url,'fetched_at':c.fetched_at,'topic':c.topic,'section':c.section,'identity_quote':c.identity_quote} for c in chunks]
        with self.lock:
            collection=self.collection(configuration)
            collection.upsert(ids=ids, documents=[c.text for c in chunks], embeddings=vectors, metadatas=metadata)
            keep=set(ids)
            for url,topic,section in groups:
                previous=collection.get(where={'$and':[{'url':url},{'topic':topic},{'section':section}]},include=[])
                obsolete=[identity for identity in previous['ids'] if identity not in keep]
                if obsolete:collection.delete(ids=obsolete)
            collection.delete(where={'fetched_at':{'$lt':int(time.time())-configuration['max_age_days']*86400}})


class LazyWriter:
    def __init__(self, store):
        self.store = store; self.jobs = queue.Queue(maxsize=8); self.lock = threading.RLock()
        self.thread = None; self.pending = set(); self.closed = False
        self.saved = self.failed = 0; self.last_status = 'idle'

    def submit(self, configuration, chunks, embeddings, guard=lambda:None):
        fingerprint = hashlib.sha256(json.dumps([space_name(configuration),[c.__dict__ for c in chunks]],sort_keys=True).encode()).hexdigest()
        with self.lock:
            if self.closed: return 'closed'
            if fingerprint in self.pending: return 'pending'
            try: self.jobs.put_nowait((fingerprint,dict(configuration),tuple(chunks),embeddings,guard))
            except queue.Full: self.last_status = 'queue_full'; return 'queue_full'
            self.pending.add(fingerprint); self.last_status = 'queued'
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._work,name='rag-lazy-update',daemon=True); self.thread.start()
        return 'queued'

    def _work(self):
        while True:
            try: job = self.jobs.get(timeout=.2)
            except queue.Empty:
                with self.lock:
                    if self.closed: return
                continue
            fingerprint, configuration, chunks, embeddings, guard = job
            try:
                guard()
                vectors=[]
                if configuration.get('provider')=='local':
                    from dataclasses import replace
                    chunks=tuple(replace(c,text=part) for c in chunks for part in embeddings.split(c.text))
                deadline=time.monotonic()+(180 if configuration.get('provider')=='local' else 90)
                for start in range(0,len(chunks),32):
                    vectors.extend(embeddings.embed([c.text for c in chunks[start:start+32]],deadline=deadline,guard=guard))
                guard(); self.store.upsert(configuration,chunks,vectors)
                with self.lock: self.saved += len(chunks); self.last_status = 'saved'
            except Exception:
                # No provider message, keys, user input or retry in status/logs.
                with self.lock: self.failed += 1; self.last_status = 'failed'
            finally:
                with self.lock: self.pending.discard(fingerprint)
                self.jobs.task_done()

    def snapshot(self):
        with self.lock: return {'pending':len(self.pending),'saved_chunks':self.saved,'failed_updates':self.failed,'status':self.last_status}

    def close(self, timeout=2):
        with self.lock: self.closed = True; thread = self.thread
        if thread: thread.join(timeout)
