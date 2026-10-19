"""PostgreSQL/pgvector persistence; bounded corpora and optional HNSW search."""
from contextlib import contextmanager
from pathlib import Path
import hashlib,json,math,os,re,sys
from genshin_assistant.ai.rag.store import GuideStore,space_name,MAX_FACET_SOURCES,MAX_FACET_CHUNKS,MAX_FACET_CHARS


def default_settings_path():
    if sys.platform=='darwin':base=Path.home()/'Library'/'Application Support'/'GenshinAssistant'/'数据'
    else:base=Path(os.environ.get('GENSHIN_DATA_DIR',Path.home()/'GenshinAssistant'/'数据'))
    return base/'知识库'/'postgres.json'


def connection_settings(directory):
    dsn=os.environ.get('GENSHIN_RAG_POSTGRES_DSN')
    if dsn:return {'conninfo':dsn}
    candidates=[Path(directory).parent/'postgres.json',default_settings_path()]
    for path in candidates:
        if path.is_file():
            value=json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(value,dict) or set(value)-{'host','port','dbname','user','password','sslmode'}:raise ValueError('PostgreSQL 连接配置格式无效。')
            return value
    raise ValueError('请先运行 scripts/setup-postgres.py 配置 PostgreSQL 知识库。')


def vector_literal(vector):
    if not isinstance(vector,(list,tuple)) or not 1<=len(vector)<=4096 or any(type(v) not in (int,float) or not math.isfinite(v) for v in vector) or not any(vector):
        raise ValueError('知识库向量无效。')
    return '['+','.join(str(float(v)) for v in vector)+']'


class PostgreSQLGuides(GuideStore):
    def __init__(self,directory,client_factory=None):
        super().__init__(directory,client_factory)
        self.namespace=hashlib.sha256(str(self.directory.resolve()).encode()).hexdigest()

    def _open(self):
        if self.closed:raise RuntimeError('Knowledge store is closed')
        if self.client is None:self.client=PostgresClient(connection_settings(self.directory),self.namespace)

    def collection(self,configuration):
        with self.lock:
            self._open()
            name=space_name(configuration)
            if name not in self.collections:
                self.collections[name]=self.client.get_or_create_collection(name,dimensions=configuration['dimensions'])
                self.collections[name].ensure_index()
                while len(self.collections)>8:self.collections.popitem(last=False)
            self.collections.move_to_end(name)
            return self.collections[name]

    def clear(self):
        with self.lock:
            self._open()
            with self.client.transaction():
                names=self.client.execute('SELECT name FROM ga_rag_spaces WHERE namespace=%s AND starts_with(name, %s)',(self.namespace,'guides_')).fetchall()
                removed=sum(self.client.get_collection(name).count() for (name,) in names)
                for (name,) in names:self.client.delete_collection(name)
            self.collections.clear();self.topic_cache.clear()
            return {'deleted_collections':len(names),'deleted_chunks':removed}

    def upsert(self,configuration,chunks,vectors):
        if len(chunks)!=len(vectors):raise ValueError('Chunk/vector count differs')
        for vector in vectors:
            vector_literal(vector)
            if len(vector)!=configuration['dimensions']:raise ValueError('知识库向量维度不匹配。')
        with self.lock:
            self._open()
            # Refresh, stale-tail deletion and expiry cleanup commit together.
            with self.client.transaction():
                # Serialize the whole refresh and pruning across app processes.
                collection=self.collection(configuration)
                self.client.execute('SELECT 1 FROM ga_rag_spaces WHERE namespace=%s AND name=%s FOR UPDATE',(self.namespace,collection.name))
                super().upsert(configuration,chunks,vectors)
                collection.prune()
            collection.ensure_index()


class PostgresClient:
    def __init__(self,settings,namespace):
        import psycopg
        self.namespace=namespace
        try:
            self.connection=psycopg.connect(**settings,autocommit=True,connect_timeout=5,
                options='-c statement_timeout=10000 -c lock_timeout=3000',application_name='GenshinAssistant RAG')
            with self.transaction():
                self.execute('SELECT NULL::vector')
                self.execute('''CREATE TABLE IF NOT EXISTS ga_rag_spaces (
                    namespace text NOT NULL, name text NOT NULL, dimensions integer,
                    metadata jsonb NOT NULL DEFAULT '{}', PRIMARY KEY(namespace,name))''')
                self.execute('''CREATE TABLE IF NOT EXISTS ga_rag_chunks (
                    namespace text NOT NULL, space text NOT NULL, id text NOT NULL,
                    document text NOT NULL, metadata jsonb NOT NULL, embedding vector NOT NULL,
                    PRIMARY KEY(namespace,space,id), FOREIGN KEY(namespace,space)
                    REFERENCES ga_rag_spaces(namespace,name) ON DELETE CASCADE)''')
                self.execute("CREATE INDEX IF NOT EXISTS ga_rag_topic_idx ON ga_rag_chunks(namespace,space,(metadata->>'topic'))")
                self.execute("CREATE INDEX IF NOT EXISTS ga_rag_age_idx ON ga_rag_chunks(namespace,space,((metadata->>'fetched_at')::bigint))")
        except Exception:
            if hasattr(self,'connection'):self.connection.close()
            raise ValueError('PostgreSQL 知识库连接失败，请检查数据库服务、pgvector 扩展及连接配置。') from None

    def execute(self,sql,parameters=()):
        try:return self.connection.execute(sql,parameters)
        except Exception:raise ValueError('PostgreSQL 知识库操作失败，请检查数据库服务及表结构。') from None

    @contextmanager
    def transaction(self):
        with self.connection.transaction():yield

    def close(self):self.connection.close()

    def get_or_create_collection(self,name,embedding_function=None,configuration=None,dimensions=None):
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_]{1,128}',name):raise ValueError('知识库空间名称无效。')
        self.execute('INSERT INTO ga_rag_spaces(namespace,name,dimensions) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',(self.namespace,name,dimensions))
        return self.get_collection(name,dimensions=dimensions)

    def get_collection(self,name,embedding_function=None,dimensions=None):
        row=self.execute('SELECT dimensions FROM ga_rag_spaces WHERE namespace=%s AND name=%s',(self.namespace,name)).fetchone()
        if row is None:raise ValueError('知识库空间不存在。')
        if dimensions is not None and row[0] not in (None,dimensions):raise ValueError('知识库空间向量维度不匹配。')
        return PostgresCollection(self,name,row[0])

    def list_collections(self):
        return [PostgresCollection(self,name) for (name,) in self.execute('SELECT name FROM ga_rag_spaces WHERE namespace=%s ORDER BY name',(self.namespace,)).fetchall()]

    def delete_collection(self,name):
        from psycopg import sql
        index='ga_hnsw_'+hashlib.sha256((self.namespace+name).encode()).hexdigest()[:32]
        self.execute(sql.SQL('DROP INDEX IF EXISTS {}').format(sql.Identifier(index)))
        self.execute('DELETE FROM ga_rag_spaces WHERE namespace=%s AND name=%s',(self.namespace,name))


class PostgresCollection:
    def __init__(self,client,name,dimensions=None):
        self.client=client;self.name=name;self.dimensions=dimensions
        self.index_name='ga_hnsw_'+hashlib.sha256((client.namespace+name).encode()).hexdigest()[:32]
        self.index_ready=None

    def prune(self):
        # Budgets apply to each topic/facet within one embedding/corpus space.
        # Oversized sources are rejected whole; retain a newest-first prefix
        # within the remaining budget. All existing facets are bounded on the next write.
        self.client.execute('''WITH sources AS (
            SELECT metadata->>'topic' AS topic, metadata->>'section' AS section,
                metadata->>'url' AS url, min((metadata->>'fetched_at')::bigint) AS stamp,
                count(*) AS chunks, sum(length(document)) AS chars
            FROM ga_rag_chunks WHERE namespace=%s AND space=%s
                AND coalesce(metadata->>'review_status','legacy')<>'stable'
                AND metadata->>'url' NOT LIKE 'https://genshin-db-api.vercel.app/api/v5/%%' GROUP BY 1,2,3
        ), ranked AS (
            SELECT *, row_number() OVER w AS position,
                sum(chunks) OVER w AS total_chunks, sum(chars) OVER w AS total_chars
            FROM sources WHERE chunks<=%s AND chars<=%s
            WINDOW w AS (PARTITION BY topic,section ORDER BY stamp DESC,url)
        ), kept AS (
            SELECT topic,section,url FROM ranked
            WHERE position<=%s AND total_chunks<=%s AND total_chars<=%s
        ) DELETE FROM ga_rag_chunks c WHERE c.namespace=%s AND c.space=%s
            AND coalesce(c.metadata->>'review_status','legacy')<>'stable'
            AND NOT EXISTS (SELECT 1 FROM kept k WHERE k.topic=c.metadata->>'topic'
                AND k.section=c.metadata->>'section' AND k.url=c.metadata->>'url')''',
            (self.client.namespace,self.name,MAX_FACET_CHUNKS,MAX_FACET_CHARS,
             MAX_FACET_SOURCES,MAX_FACET_CHUNKS,MAX_FACET_CHARS,self.client.namespace,self.name))

    def ensure_index(self,min_rows=1024):
        if self.index_ready or not self.dimensions or self.dimensions>2000:return
        if self.count()<min_rows:return
        from psycopg import sql
        try:
            # Partial expression indexes isolate tenants and mixed dimensions.
            # Optional DDL has its own transaction; failure preserves ingestion.
            with self.client.transaction():
                version=self.client.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()[0]
                if tuple(int(n) for n in version.split('.')[:3])<(0,8,0):return
                self.client.execute(sql.SQL('CREATE INDEX IF NOT EXISTS {} ON ga_rag_chunks USING hnsw ((embedding::vector({})) vector_cosine_ops) WHERE namespace={} AND space={}').format(
                    sql.Identifier(self.index_name),sql.Literal(self.dimensions),sql.Literal(self.client.namespace),sql.Literal(self.name)))
            self.index_ready=True
        except ValueError:self.index_ready=False

    def has_index(self):
        if self.index_ready is None:
            self.index_ready=bool(self.client.execute('SELECT to_regclass(%s)',(self.index_name,)).fetchone()[0])
        return self.index_ready
    @property
    def metadata(self):
        return self.client.execute('SELECT metadata FROM ga_rag_spaces WHERE namespace=%s AND name=%s',(self.client.namespace,self.name)).fetchone()[0]
    def modify(self,metadata):
        self.client.execute('UPDATE ga_rag_spaces SET metadata=%s::jsonb WHERE namespace=%s AND name=%s',(json.dumps(metadata),self.client.namespace,self.name))

    def _where(self,where):
        if not where:return 'TRUE',[]
        if '$and' in where:
            parts=[self._where(w) for w in where['$and']]
            return '('+' AND '.join(p[0] for p in parts)+')',[v for p in parts for v in p[1]]
        clauses=[];params=[]
        for field,value in where.items():
            if field not in ('fetched_at','topic','url','section','identity_quote','review_status','release_id','applicable_version','entry_id',
                             'source_published_at','source_updated_at','verified_at','game_version_from','game_version_to','release_status','update_policy'):raise ValueError('Unsupported metadata filter')
            column="(metadata->>'"+field+"')"+('::bigint' if field in ('fetched_at','source_published_at','source_updated_at','verified_at') else '')
            if field=='review_status':column="coalesce(metadata->>'review_status','legacy')"
            for op,operand in (value.items() if isinstance(value,dict) else [('$eq',value)]):
                if op=='$in':clauses.append(column+' = ANY(%s)');params.append(list(operand))
                else:
                    operator={'$eq':'=','$ne':'<>','$gte':'>=','$lt':'<'}.get(op)
                    if operator is None:raise ValueError('Unsupported metadata operator')
                    clauses.append(column+' '+operator+' %s');params.append(operand)
        return '('+' AND '.join(clauses)+')',params

    def _scope(self,where=None):
        clause,params=self._where(where)
        return 'namespace=%s AND space=%s AND '+clause,[self.client.namespace,self.name,*params]

    def count(self):
        clause,params=self._scope()
        return self.client.execute('SELECT count(*) FROM ga_rag_chunks WHERE '+clause,params).fetchone()[0]

    def get(self,where=None,limit=None,offset=0,include=None):
        clause,params=self._scope(where)
        include=['documents','metadatas'] if include is None else include
        columns=['id']+[{'documents':'document','metadatas':'metadata','embeddings':'embedding::text'}[k] for k in include]
        rows=self.client.execute('SELECT '+','.join(columns)+' FROM ga_rag_chunks WHERE '+clause+' ORDER BY id LIMIT %s OFFSET %s',params+[limit,offset]).fetchall()
        result={'ids':[r[0] for r in rows]}
        for i,key in enumerate(include,1):result[key]=[json.loads(r[i]) if key=='embeddings' else r[i] for r in rows]
        return result

    def query(self,query_embeddings,n_results,where=None,include=None):
        include=['documents','metadatas','distances'] if include is None else include
        clause,params=self._scope(where)
        result={k:[] for k in ['ids',*include]}
        for vector in query_embeddings:
            literal=vector_literal(vector)
            rows=[]
            if self.dimensions and len(vector)!=self.dimensions:raise ValueError('知识库向量维度不匹配。')
            if self.has_index():
                from psycopg import sql
                filtered,values=self._where(where)
                query=sql.SQL('SELECT id,document,metadata,embedding::vector({}) <=> %s::vector AS distance FROM ga_rag_chunks WHERE namespace={} AND space={} AND '+filtered+' ORDER BY distance LIMIT %s').format(
                    sql.Literal(self.dimensions),sql.Literal(self.client.namespace),sql.Literal(self.name))
                try:
                    with self.client.transaction():
                        self.client.execute("SET LOCAL hnsw.iterative_scan = strict_order")
                        self.client.execute('SET LOCAL hnsw.ef_search = 100')
                        rows=self.client.execute(query,[literal,*values,n_results]).fetchall()
                except ValueError:
                    # Roll back the failed index query/savepoint before exact
                    # search. Optional acceleration must not force a web miss.
                    self.index_ready=False
            if len(rows)<n_results:
                # Materialization deliberately prevents approximate index use on fallback.
                rows=self.client.execute('WITH exact AS MATERIALIZED (SELECT id,document,metadata,embedding <=> %s::vector AS distance FROM ga_rag_chunks WHERE '+clause+') SELECT * FROM exact ORDER BY distance,id LIMIT %s',[literal,*params,n_results]).fetchall()
            for key,index in [('ids',0),('documents',1),('metadatas',2),('distances',3)]:
                if key in result:result[key].append([r[index] for r in rows])
        return result

    def upsert(self,ids,documents,embeddings,metadatas=None):
        if len(ids)!=len(documents) or len(ids)!=len(embeddings) or metadatas is not None and len(ids)!=len(metadatas):raise ValueError('Chunk/vector count differs')
        literals=[vector_literal(v) for v in embeddings]
        if not ids:return
        dimensions=len(embeddings[0])
        if any(len(v)!=dimensions for v in embeddings):raise ValueError('知识库向量维度不匹配。')
        with self.client.transaction():
            row=self.client.execute('SELECT dimensions FROM ga_rag_spaces WHERE namespace=%s AND name=%s FOR UPDATE',(self.client.namespace,self.name)).fetchone()
            if row[0] not in (None,dimensions):raise ValueError('知识库向量维度不匹配。')
            self.client.execute('UPDATE ga_rag_spaces SET dimensions=%s WHERE namespace=%s AND name=%s',(dimensions,self.client.namespace,self.name))
            self.dimensions=dimensions
            with self.client.connection.cursor() as cursor:
                cursor.executemany('''INSERT INTO ga_rag_chunks(namespace,space,id,document,metadata,embedding)
                    VALUES (%s,%s,%s,%s,%s::jsonb,%s::vector) ON CONFLICT(namespace,space,id)
                    DO UPDATE SET document=EXCLUDED.document,metadata=EXCLUDED.metadata,embedding=EXCLUDED.embedding''',
                    [(self.client.namespace,self.name,identity,text,json.dumps(meta),literal) for identity,text,meta,literal in zip(ids,documents,metadatas or [{} for _ in ids],literals)])

    def delete(self,ids=None,where=None):
        clause,params=self._scope(where)
        if ids is not None:clause+=' AND id = ANY(%s)';params.append(list(ids))
        self.client.execute('DELETE FROM ga_rag_chunks WHERE '+clause,params)
