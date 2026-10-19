"""Real pgvector persistence, transactions, corpus isolation and safe query inputs."""
import importlib.util,json,random,tempfile,time,unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from genshin_assistant.ai.rag.postgres import PostgreSQLGuides,vector_literal
from genshin_assistant.ai.rag.store import space_name,MAX_FACET_SOURCES,MAX_FACET_CHUNKS,MAX_FACET_CHARS
from tests.ai.test_rag import RAG,chunk
from tests.fixtures.postgres import POSTGRES_CONFIGURED
from tests.paths import REPO_ROOT


class VectorValidationTests(unittest.TestCase):
    def test_reject_nonfinite_zero_boolean_empty_and_oversized_vectors(self):
        for vector in ([],[0.,0.],[True,1.],[float('nan'),1.],[float('inf')],[1.]*4097):
            with self.subTest(vector_type=type(vector).__name__),self.assertRaises(ValueError):vector_literal(vector)


@unittest.skipUnless(POSTGRES_CONFIGURED,'Configure a local PostgreSQL/pgvector test database first')
class PostgreSQLStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.store=PostgreSQLGuides(self.root/'corpus');self.store.upsert(RAG,[chunk('old-one'),chunk('old-two')],[[1.,0.],[1.,0.]])
    def tearDown(self):
        self.store.clear();self.store.close();self.tmp.cleanup()
    def test_verification_ranks_sources_without_promoting_fresh_irrelevant_seeds(self):
        now=int(time.time());self.store.clear()
        chunks=[replace(chunk('旧但向量更接近',now-90*86400),url='https://example.org/old',verified_at=now-30),
                replace(chunk('最近来源',now-10*86400),url='https://example.org/new',verified_at=now-20),
                replace(chunk('不相关的最新来源',now),url='https://example.org/irrelevant')]
        self.store.upsert(RAG,chunks,[[1.,0.],[.9,.1],[0.,1.]])
        hits=self.store.query(RAG,[1.,0.])
        self.assertEqual(hits[0]['text'],'最近来源')
        self.assertNotIn('不相关的最新来源',[h['text'] for h in hits])
        expanded=self.store.query(RAG,[1.,0.],topic='测试角色',sections=('圣遗物',),expand=True)
        self.assertEqual(expanded[0]['url'],'https://example.org/new')
        self.store.upsert(RAG,[replace(chunks[0],fetched_at=now)],[[1.,0.]])
        refreshed=self.store.query(RAG,[1.,0.],topic='测试角色',sections=('圣遗物',),expand=True)
        self.assertEqual(refreshed[0]['url'],'https://example.org/new')
    def test_facet_source_limit_evicts_oldest_complete_source_and_survives_reopen(self):
        now=int(time.time());self.store.clear()
        for i in range(MAX_FACET_SOURCES+4):
            parts=[replace(chunk('正文',now-i),url=f'https://example.org/{i}'),
                   replace(chunk('末尾限制',now-i),url=f'https://example.org/{i}')]
            self.store.upsert(RAG,parts,[[1.,0.]]*2)
        rows=self.store.collection(RAG).get()
        self.assertEqual(len(rows['ids']),MAX_FACET_SOURCES*2)
        self.assertEqual({m['url'] for m in rows['metadatas']},{f'https://example.org/{i}' for i in range(MAX_FACET_SOURCES)})
        reopened=PostgreSQLGuides(self.root/'corpus')
        try:self.assertEqual(reopened.collection(RAG).count(),MAX_FACET_SOURCES*2)
        finally:reopened.close()
    def test_chunk_and_character_budgets_preserve_whole_sources_and_other_facets(self):
        now=int(time.time());self.store.clear()
        parts=[replace(chunk(str(i),now-1),url='https://example.org/old') for i in range(300)]
        parts += [replace(chunk(str(i),now),url='https://example.org/new') for i in range(300)]
        parts += [replace(chunk('另一维度'),section='武器')]
        self.store.upsert(RAG,parts,[[1.,0.]]*len(parts))
        rows=self.store.collection(RAG).get()
        self.assertEqual(len(rows['ids']),301)
        self.assertNotIn('https://example.org/old',{m['url'] for m in rows['metadatas']})
        # An oversized source is rejected whole, rather than saving a truncated claim.
        oversized=[replace(chunk('完整条件',now),url='https://example.org/huge')]*(MAX_FACET_CHUNKS+1)
        self.store.upsert(RAG,oversized,[[1.,0.]]*len(oversized))
        self.store.upsert(RAG,[replace(chunk('字'*(MAX_FACET_CHARS+1)),url='https://example.org/huge-text')],[[1.,0.]])
        self.assertEqual(self.store.collection(RAG).count(),301)
    def test_hnsw_index_is_usable_scoped_and_falls_back_for_sparse_filters(self):
        from psycopg import sql
        collection=self.store.collection(RAG)
        collection.ensure_index(min_rows=0)
        self.assertTrue(collection.has_index())
        with self.store.client.transaction():
            self.store.client.execute('SET LOCAL enable_seqscan = off')
            plan=self.store.client.execute(sql.SQL('EXPLAIN SELECT id FROM ga_rag_chunks WHERE namespace={} AND space={} ORDER BY embedding::vector(2) <=> %s::vector LIMIT 1').format(
                sql.Literal(self.store.namespace),sql.Literal(collection.name)),('[1,0]',)).fetchall()
        self.assertIn(collection.index_name,' '.join(row[0] for row in plan))
        hits=collection.query([[1.,0.]],1)
        self.assertEqual(len(hits['ids'][0]),1)
        # Only one row matches, so ANN returns fewer than requested and exact
        # fallback must still preserve topic/URL scope.
        self.store.upsert(RAG,[replace(chunk('稀有来源'),url='https://example.org/sparse',topic='角色乙')],[[.9,.1]])
        hits=collection.query([[1.,0.]],10,where={'topic':'角色乙'})
        self.assertEqual(hits['documents'][0],['稀有来源'])
        self.assertEqual(collection.query([[1.,0.]],1,where={'topic':'不存在'})['ids'],[[]])
    def test_optional_index_failure_does_not_rollback_ingestion(self):
        collection=self.store.collection(RAG);original=self.store.client.execute
        def fail_index(statement,parameters=()):
            if 'CREATE INDEX' in str(statement):raise ValueError('fixture DDL failure')
            return original(statement,parameters)
        with patch.object(self.store.client,'execute',side_effect=fail_index):
            collection.ensure_index(min_rows=0)
        self.assertFalse(collection.has_index())
        self.assertEqual(len(collection.query([[1.,0.]],1)['ids'][0]),1)
    def test_index_query_failure_falls_back_to_exact_without_changing_sources(self):
        collection=self.store.collection(RAG);collection.ensure_index(min_rows=0)
        original=self.store.client.execute
        def fail_ann(statement,parameters=()):
            if 'embedding::vector' in str(statement):raise ValueError('fixture ANN query failure')
            return original(statement,parameters)
        with patch.object(self.store.client,'execute',side_effect=fail_ann):
            rows=collection.query([[1.,0.]],2)
        self.assertEqual(set(rows['documents'][0]),{'old-one','old-two'})
        self.assertFalse(collection.index_ready)
    def test_requested_facet_is_filtered_before_semantic_candidate_limit(self):
        self.store.clear()
        parts=[replace(chunk('其他维度 '+str(i)),section='武器') for i in range(40)]
        parts += [replace(chunk('关系维度证据'),section='剧情：关系')]
        self.store.upsert(RAG,parts,[[1.,0.]]*40+[[.9,.1]])
        rows=self.store.query(RAG,[1.,0.],topic='测试角色',sections=('剧情：关系',),expand=False)
        self.assertEqual([r['text'] for r in rows],['关系维度证据'])
    def test_legacy_item_records_cannot_crowd_out_guides_and_are_pruned_on_write(self):
        self.store.clear()
        guide=replace(chunk('真实的角色武器适配攻略'),section='武器')
        self.store.upsert(RAG,[guide],[[.8,.6]])
        collection=self.store.collection(RAG)
        metadata=[{'title':'原神装备数据','url':'https://genshin-db-api.vercel.app/api/v5/weapons?query='+str(i),
                   'topic':guide.topic,'section':'武器','fetched_at':int(time.time()),'chunk_index':0} for i in range(40)]
        collection.upsert(ids=['legacy-ref-'+str(i) for i in range(40)],documents=['只有物品字段']*40,embeddings=[[1.,0.]]*40,metadatas=metadata)
        hits=self.store.query(RAG,[1.,0.],topic=guide.topic,sections=('武器',),expand=True)
        self.assertEqual([h['text'] for h in hits],[guide.text])
        self.store.upsert(RAG,[guide],[[.8,.6]])
        self.assertEqual(collection.count(),1)
    def test_large_space_builds_hnsw_and_retains_exact_neighbours(self):
        configuration={**RAG,'dimensions':16,'model':'synthetic-ann-recall'}
        rng=random.Random(42)
        vectors=[[rng.gauss(0,1) for _ in range(16)] for _ in range(1200)]
        chunks=[replace(chunk('合成公开来源 '+str(i)),topic='合成角色'+str(i//150)) for i in range(len(vectors))]
        self.store.upsert(configuration,chunks,vectors)
        collection=self.store.collection(configuration)
        self.assertTrue(collection.has_index())
        recalled=0
        for vector in vectors[::75]:
            approximate=collection.query([vector],5)['ids'][0]
            exact=self.store.client.execute('WITH candidates AS MATERIALIZED (SELECT id,embedding <=> %s::vector AS distance FROM ga_rag_chunks WHERE namespace=%s AND space=%s) SELECT id FROM candidates ORDER BY distance,id LIMIT 5',
                (vector_literal(vector),self.store.namespace,collection.name)).fetchall()
            recalled+=len(set(approximate)&{r[0] for r in exact})
        self.assertGreaterEqual(recalled/80,.9)
        # Deleting a corpus also removes its partial index, avoiding index growth
        # when users clear the library or embedding configurations are removed.
        self.store.client.delete_collection(collection.name)
        self.assertIsNone(self.store.client.execute('SELECT to_regclass(%s)',(collection.index_name,)).fetchone()[0])
    def test_clear_cannot_touch_another_corpus(self):
        other=PostgreSQLGuides(self.root/'another-corpus')
        try:
            other.upsert(RAG,[chunk('other')],[[1.,0.]])
            self.store.clear()
            self.assertEqual(other.query(RAG,[1.,0.])[0]['text'],'other')
        finally:other.clear();other.close()
    def test_refresh_rolls_back_upsert_and_tail_deletion_on_failure(self):
        original=self.store.client.execute
        def fail_delete(sql,params=()):
            if sql.startswith('DELETE FROM ga_rag_chunks'):raise ValueError('fixture failure after upsert')
            return original(sql,params)
        with patch.object(self.store.client,'execute',side_effect=fail_delete),self.assertRaises(ValueError):
            self.store.upsert(RAG,[chunk('replacement')],[[1.,0.]])
        self.assertEqual(set(self.store.collection(RAG).get()['documents']),{'old-one','old-two'})
    def test_sql_metacharacters_remain_data_and_dimension_mismatch_is_atomic(self):
        from dataclasses import replace
        topic="角色'; DROP TABLE ga_rag_chunks; --"
        self.store.upsert(RAG,[replace(chunk('quoted'),topic=topic)],[[1.,0.]])
        self.assertEqual(self.store.query(RAG,[1.,0.],topic=topic)[0]['text'],'quoted')
        with self.assertRaises(ValueError):self.store.upsert(RAG,[chunk('bad')],[[1.,0.,1.]])
        self.assertEqual(self.store.collection(RAG).count(),3)
    def test_closed_store_does_not_reopen(self):
        self.store.close()
        with self.assertRaises(RuntimeError):self.store.query(RAG,[1.,0.])
        # tearDown can still clear only this disposable namespace.
        self.store=PostgreSQLGuides(self.root/'corpus')
    def test_migration_reuses_ids_vectors_metadata_and_is_idempotent(self):
        spec=importlib.util.spec_from_file_location('pg_migration',REPO_ROOT/'scripts'/'migrate-rag-postgres.py')
        migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
        target=PostgreSQLGuides(self.root/'migration-target')
        try:
            for _ in range(2):self.assertEqual(migration.copy_collections(self.store.client,target),{space_name(RAG):2})
            before=self.store.collection(RAG).get(include=['documents','metadatas','embeddings'])
            after=target.collection(RAG).get(include=['documents','metadatas','embeddings'])
            self.assertEqual(before,after)
        finally:target.clear();target.close()
