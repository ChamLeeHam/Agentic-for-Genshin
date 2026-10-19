"""PostgreSQL/pgvector, provider isolation, bounded ingestion and real chat integration."""
import json,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from genshin_assistant.ai.client import LLMClient,LLMError
from genshin_assistant.ai.rag.config import DEFAULTS
from genshin_assistant.ai.rag.service import KnowledgeBase,clean_guides,eligible,next_source_id
from tests.fixtures.postgres import POSTGRES_CONFIGURED
from genshin_assistant.ai.rag.postgres import PostgreSQLGuides
from genshin_assistant.ai.rag.store import GuideChunk,LazyWriter,space_name
from genshin_assistant.tools.providers.embeddings import APIEmbeddings,EmbeddingError
from genshin_assistant.ai.journal import validate
from langchain_core.messages import AIMessage
from tests.ai.test_llm_api import CONFIG,response
from tests.bot.test_qq_bot import Response

RAG={**DEFAULTS,'provider':'api','enabled':True,'base_url':'https://embedding.example/v1','api_key':'embedding-test-key','model':'embed-test','dimensions':2}
TEXT='原神角色的圣遗物建议优先选择提升元素伤害的套装，主词条采用攻击力、元素伤害和暴击，副词条关注暴击与充能；队伍中需要足够的元素充能以保证循环，具体阈值要按武器和队友调整，不能把单人充能需求直接套用到双同元素队伍。'
SOURCE={'id':'S1','title':'原神测试攻略','url':'https://www.gamersky.com/handbook/202610/123.shtml','snippet':'公开攻略','content':TEXT}
GUIDE={'guides':[{'topic':'测试角色','section':'圣遗物','text':TEXT,'source_ids':['S1']}]}

def chunk(text=TEXT, timestamp=None):
    return GuideChunk(text,'原神测试攻略',SOURCE['url'],int(time.time()) if timestamp is None else timestamp,'测试角色','圣遗物')


def full_hits():
    return [{'text':TEXT,'title':SOURCE['title'],'url':SOURCE['url'],'fetched_at':int(time.time()),'section':section}
            for section in ('武器','圣遗物','配队')]


def indexed(text='依据正文具体回答',topic='原神角色',source='S1'):
    data={'evidence':[{'topic':topic,'section':'圣遗物','source_id':source,'paragraph_ids':[1]}]}
    return text+'\n<rag_evidence>'+json.dumps(data,ensure_ascii=False)+'</rag_evidence>'


@unittest.skipUnless(POSTGRES_CONFIGURED,'Configure PostgreSQL/pgvector for storage tests')
class StoreTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.store=PostgreSQLGuides(self.tmp.name)
    def tearDown(self):self.store.clear();self.store.close();self.tmp.cleanup()
    def test_persistent_cosine_threshold_and_model_spaces(self):
        self.store.upsert(RAG,[chunk()],[[1.,0.]])
        reopened=PostgreSQLGuides(self.tmp.name)
        try:self.assertEqual(len(reopened.query(RAG,[1.,0.])),1)
        finally:reopened.close()
        self.assertEqual(self.store.query(RAG,[0.,1.]),[])
        self.assertEqual(self.store.query({**RAG,'model':'other-model'},[1.,0.]),[])
        self.assertEqual(self.store.query({**RAG,'base_url':'https://other.example/v1'},[1.,0.]),[])
        self.assertEqual(self.store.query({**RAG,'dimensions':3},[1.,0.,0.]),[])
        self.assertEqual(space_name(RAG),space_name({**RAG,'api_key':'rotated-key'}))
    def test_refresh_replaces_obsolete_sections_and_deduplicates(self):
        self.store.upsert(RAG,[chunk('旧攻略'),chunk('额外旧攻略')],[[1.,0.],[1.,0.]])
        self.store.upsert(RAG,[chunk('新攻略')],[[1.,0.]])
        self.store.upsert(RAG,[chunk('新攻略')],[[1.,0.]])
        self.assertEqual(self.store.collection(RAG).count(),1)
        self.assertEqual(self.store.query(RAG,[1.,0.])[0]['text'],'新攻略')
    def test_expired_guides_are_not_hits(self):
        self.store.upsert(RAG,[chunk(timestamp=int(time.time())-181*86400)],[[1.,0.]])
        self.assertEqual(self.store.query(RAG,[1.,0.]),[])
    def test_duplicate_sources_do_not_crowd_out_requested_sections(self):
        chunks=[GuideChunk('同一武器建议','来源',SOURCE['url']+'?s='+str(i),int(time.time()),'角色甲','武器') for i in range(3)]
        chunks += [GuideChunk('圣遗物建议','来源',SOURCE['url'],int(time.time()),'角色甲','圣遗物'),
                   GuideChunk('配队建议','来源',SOURCE['url'],int(time.time()),'角色甲','配队')]
        self.store.upsert(RAG,chunks,[[1.,0.]]*len(chunks))
        hits=self.store.query(RAG,[1.,0.],topic='角色甲',sections=('武器','圣遗物','配队'))
        self.assertEqual([h['section'] for h in hits],['武器','圣遗物','配队'])
        self.assertEqual(len({h['text'] for h in hits}),3)
    def test_sourced_character_paths_bridge_language_collections(self):
        chunks=[GuideChunk('中文武器建议','公开别名甲攻略','https://example.com/cn/character/fictionalone',int(time.time()),'角色甲','武器'),
                GuideChunk('English team guide','English source','https://example.com/en/character/fictionalone',int(time.time()),'FictionalOne','配队')]
        self.store.upsert(RAG,chunks,[[1.,0.],[1.,0.]])
        names=self.store.known_topics(RAG)
        self.assertEqual(names['FictionalOne'],names['角色甲'])
        self.assertIsNone(self.store.resolve_name_hint(RAG,'别名甲'))
        self.assertEqual(self.store.resolve_name_hint(RAG,'fictionalone'),'角色甲')
        hits=self.store.query(RAG,[1.,0.],topic='FictionalOne')
        self.assertEqual({h['section'] for h in hits},{'武器','配队'})
    def test_neighbour_expansion_preserves_conditions_and_six_sections(self):
        sections=('机制','武器','圣遗物','配队','操作','天赋')
        chunks=[GuideChunk('公开内容 '+section,'来源',SOURCE['url'],int(time.time()),'角色甲',section) for section in sections]
        chunks.insert(2,GuideChunk('仅限护盾生效，无盾不获得增益','来源',SOURCE['url'],int(time.time()),'角色甲','武器'))
        self.store.upsert(RAG,chunks,[[1.,0.]]*len(chunks))
        hits=self.store.query(RAG,[1.,0.],topic='角色甲',sections=sections,expand=True)
        self.assertEqual(len(hits),6)
        self.assertIn('无盾不获得增益',next(h['text'] for h in hits if h['section']=='武器'))
    def test_expansion_retains_second_source_with_conflicting_condition(self):
        sections=('机制','武器','圣遗物','配队','操作','天赋')
        chunks=[GuideChunk('公开内容 '+section,'来源甲',SOURCE['url'],int(time.time()),'角色甲',section) for section in sections]
        chunks += [GuideChunk('来源甲称技能期间提供减伤','来源甲',SOURCE['url'],int(time.time()),'角色甲','操作'),
                   GuideChunk('来源乙称技能不提供减伤','来源乙',SOURCE['url']+'?other=1',int(time.time()),'角色甲','操作')]
        self.store.upsert(RAG,chunks,[[1.,0.]]*(len(chunks)-1)+[[0.,1.]])
        for preferred in (sections,('操作',)):
            hits=self.store.query(RAG,[1.,0.],topic='角色甲',sections=preferred,expand=True)
            evidence='\n'.join(h['text'] for h in hits)
            self.assertIn('技能期间提供减伤',evidence)
            self.assertIn('技能不提供减伤',evidence)
    def test_expansion_reads_all_pages_so_tail_conditions_are_not_lost(self):
        chunks=[GuideChunk('第'+str(i)+'块公开说明','来源',SOURCE['url'],int(time.time()),'角色甲','武器') for i in range(300)]
        chunks[-1]=GuideChunk('最后一块：无护盾时增益无效','来源',SOURCE['url'],int(time.time()),'角色甲','武器')
        self.store.upsert(RAG,chunks,[[1.,0.]]*len(chunks))
        hits=self.store.query(RAG,[1.,0.],topic='角色甲',sections=('武器',),expand=True)
        self.assertEqual(len(hits),1)
        self.assertIn('最后一块：无护盾时增益无效',hits[0]['text'])
        self.assertEqual(len(hits[0]['text'].splitlines()),300)
    def test_identical_claims_keep_distinct_sources(self):
        chunks=[GuideChunk('相同公开说明','来源',url,int(time.time()),'角色甲','武器') for url in (SOURCE['url'],SOURCE['url']+'?other=1')]
        self.store.upsert(RAG,chunks,[[1.,0.]]*2)
        hits=self.store.query(RAG,[1.,0.])
        self.assertEqual(len(hits),2)
        self.assertEqual(len({h['url'] for h in hits}),2)
    def test_specific_facet_does_not_send_other_high_scoring_sections(self):
        chunks=[GuideChunk('说明 '+section,'来源',SOURCE['url'],int(time.time()),'角色甲',section)
                for section in ('武器','配队','机制','操作','天赋','圣遗物')]
        self.store.upsert(RAG,chunks,[[1.,0.]]*len(chunks))
        hits=self.store.query(RAG,[1.,0.],topic='角色甲',sections=('武器',),expand=True)
        self.assertEqual([h['section'] for h in hits],['武器'])
    def test_source_token_chunks_rejoin_without_invented_paragraph_breaks(self):
        parts=['角色甲 · 武器\n有护盾','时增益生效。\n无盾时','不能使用此推荐。']
        chunks=[GuideChunk(part,'来源',SOURCE['url'],int(time.time()),'角色甲','武器',content_kind='source') for part in parts]
        self.store.upsert(RAG,chunks,[[1.,0.]]*len(chunks))
        hits=self.store.query(RAG,[1.,0.],topic='角色甲',sections=('武器',),expand=True)
        self.assertEqual(hits[0]['text'],''.join(parts))
    def test_context_budget_counts_same_public_body_once_without_losing_facets(self):
        sections=('机制','武器','圣遗物','配队','操作','天赋');body='公开条件。'*1800
        chunks=[GuideChunk('角色甲 · '+section+'\n'+body,'来源',SOURCE['url'],int(time.time()),'角色甲',section) for section in sections]
        chunks.append(GuideChunk('另一来源的限制条件。'*500,'另一来源',SOURCE['url']+'?other=1',int(time.time()),'角色甲','操作'))
        self.store.upsert(RAG,chunks,[[1.,0.]]*len(chunks))
        hits=self.store.query(RAG,[1.,0.],topic='角色甲',sections=sections,expand=True)
        self.assertEqual({h['section'] for h in hits},set(sections))
        self.assertEqual(len(hits),7)
        self.assertTrue(any('另一来源的限制条件' in h['text'] for h in hits))
    def test_exact_topic_can_expand_without_semantic_seed_but_never_other_topics(self):
        chunks=[GuideChunk('该角色的武器依据','来源',SOURCE['url'],int(time.time()),'角色甲','武器'),
                GuideChunk('另一角色的武器依据','来源',SOURCE['url']+'?other=1',int(time.time()),'角色乙','武器')]
        self.store.upsert(RAG,chunks,[[0.,1.],[1.,0.]])
        self.assertEqual(self.store.query(RAG,[1.,0.],topic='角色甲',sections=('武器',)),[])
        hits=self.store.query(RAG,[1.,0.],topic='角色甲',sections=('武器',),expand=True)
        self.assertEqual([h['topic'] for h in hits],['角色甲'])


class ConfigurationTests(unittest.TestCase):
    def test_filtered_sources_keep_unique_reference_ids(self):
        sources=[{'id':'S1'},{'id':'S3'},{'id':'S5'}]
        self.assertEqual(next_source_id(sources),'S6')
        self.assertEqual(next_source_id([]),'S1')
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.client=LLMClient(self.tmp.name)
    def tearDown(self):self.client.close();self.tmp.cleanup()
    def test_legacy_default_age_migrates_once_but_custom_ages_survive(self):
        from genshin_assistant.ai.rag.config import validated
        normalize=lambda s:s
        migrated=validated({'max_age_days':30},{},normalize,normalize)
        self.assertEqual(migrated['max_age_days'],180)
        self.assertEqual(validated({'max_age_days':30},migrated,normalize,normalize)['max_age_days'],30)
        self.assertEqual(validated({'max_age_days':12},{},normalize,normalize)['max_age_days'],12)
        saved={**migrated,'max_age_days':30}
        self.assertEqual(validated(saved,{},normalize,normalize)['max_age_days'],30)
    def test_latest_prefers_cache_and_explicit_refresh_bypasses_it(self):
        from genshin_assistant.ai.rag.service import requests_online
        self.assertFalse(requests_online('丝柯克最新攻略'))
        self.assertFalse(requests_online('Skirk latest build'))
        for question in ('丝柯克攻略请刷新','请联网搜索丝柯克攻略','丝柯克攻略不要用缓存'):
            self.assertTrue(requests_online(question))
        self.assertFalse(requests_online('不要联网，丝柯克最新攻略'))
    def test_chat_provider_switch_retains_embedding_config_and_masks_key(self):
        self.client.configure({**CONFIG,'rag':RAG})
        name=space_name(self.client.config['rag'])
        result=self.client.configure({**CONFIG,'base_url':'https://glm.example/v1','model':'glm-model','api_key':'glm-test-key'})
        self.assertEqual(space_name(self.client.config['rag']),name)
        self.assertEqual(self.client.config['rag']['api_key'],RAG['api_key'])
        self.assertNotIn(RAG['api_key'],json.dumps(result))
        self.assertEqual(self.client.redact(RAG['api_key']),'[密钥已隐藏]')
    def test_new_embedding_provider_never_reuses_old_key(self):
        self.client.configure({**CONFIG,'rag':RAG})
        with self.assertRaises(LLMError):self.client.configure({**CONFIG,'rag':{'base_url':'https://new.example/v1'}})
        self.assertEqual(self.client.config['rag'],RAG)
    def test_invalid_retrieval_settings_rejected_atomically(self):
        self.client.configure({**CONFIG,'rag':RAG})
        for update in ({'threshold':float('nan')},{'dimensions':True},{'top_k':0},{'max_age_days':366},{'unknown':1}):
            with self.subTest(update=update),self.assertRaises(LLMError):self.client.configure({**CONFIG,'rag':update})
            self.assertEqual(self.client.config['rag'],RAG)
    def test_legacy_default_disabled_and_forget_resets(self):
        self.assertFalse(self.client.configure(CONFIG)['rag']['enabled'])
        self.client.configure({**CONFIG,'rag':RAG})
        self.assertFalse(self.client.forget()['rag']['enabled'])


class EmbeddingTests(unittest.TestCase):
    def setUp(self):
        self.http=Mock();self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.client=APIEmbeddings(RAG,lambda:self.http)
    def test_api_index_order_and_independent_credentials(self):
        self.http.post.return_value=Response({'data':[{'index':1,'embedding':[0.,1.]},{'index':0,'embedding':[1.,0.]}]})
        self.assertEqual(self.client.embed(['a','b'],deadline=time.monotonic()+5),[[1.,0.],[0.,1.]])
        args=self.http.post.call_args
        self.assertEqual(args.args[0],RAG['base_url']+'/embeddings')
        self.assertEqual(args.kwargs['json']['model'],'embed-test')
        self.assertFalse(args.kwargs['allow_redirects'])
        self.assertEqual(args.kwargs['auth'].key,RAG['api_key'])
    def test_error_and_deadline_do_not_retry(self):
        self.http.post.return_value=Response({},status=401)
        with self.assertRaises(EmbeddingError):self.client.embed(['a'],deadline=time.monotonic()+5)
        self.http.post.assert_called_once();self.http.post.reset_mock()
        with self.assertRaises(EmbeddingError):self.client.embed(['a'],deadline=time.monotonic()-1)
        self.http.post.assert_not_called()
    def test_invalid_vectors_are_not_accepted(self):
        for vector in ([1.], [0.,0.], [float('inf'),1.], [True,1.]):
            self.http.post.return_value=Response({'data':[{'index':0,'embedding':vector}]})
            with self.subTest(vector=vector),self.assertRaises(EmbeddingError):self.client.embed(['a'],deadline=time.monotonic()+5)
    def test_duplicate_indexes_rejected(self):
        self.http.post.return_value=Response({'data':[{'index':0,'embedding':[1.,0.]},{'index':0,'embedding':[1.,0.]}]})
        with self.assertRaises(EmbeddingError):self.client.embed(['a','b'],deadline=time.monotonic()+5)


class LazyWriterTests(unittest.TestCase):
    def test_nonblocking_write_and_failure_are_observable(self):
        store=Mock();embedding=Mock();entered=threading.Event();release=threading.Event()
        def embed(*a,**kw):entered.set();release.wait(2);return [[1.,0.]]
        embedding.embed.side_effect=embed;writer=LazyWriter(store)
        try:
            self.assertEqual(writer.submit(RAG,[chunk()],embedding),'queued')
            self.assertTrue(entered.wait(1));store.upsert.assert_not_called()
            release.set();writer.jobs.join();self.assertEqual(writer.snapshot()['saved_chunks'],1)
            embedding.embed.side_effect=EmbeddingError('key should never appear')
            writer.submit(RAG,[chunk('other')],embedding);writer.jobs.join()
            self.assertEqual(writer.snapshot()['failed_updates'],1)
            self.assertNotIn('key should',json.dumps(writer.snapshot()))
        finally:release.set();writer.close()
    def test_invalidated_update_not_written(self):
        writer=LazyWriter(Mock());embedding=Mock()
        def guard():raise ValueError('changed')
        try:
            writer.submit(RAG,[chunk()],embedding,guard);writer.jobs.join()
            embedding.embed.assert_not_called();writer.store.upsert.assert_not_called()
        finally:writer.close()


class RagIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.http=Mock()
        self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.client=LLMClient(self.tmp.name,lambda:self.http)
        self.client.configure({**CONFIG,'rag':RAG,'search_api_key':'search-test-key','multi_agent_enabled':True,
                               'intent_model':'old-intent','review_model':'old-review','group_enabled':True,'web_enabled':True})
        self.store=Mock();self.store.clear.return_value={'deleted_chunks':0,'deleted_collections':0};self.store.query.return_value=[];self.store.learned_profiles.return_value=[];self.embedding=Mock();self.embedding.embed.return_value=[[1.,0.]]
        self.client.knowledge.writer.close()
        self.client.knowledge=KnowledgeBase(self.tmp.name,lambda:self.http,store=self.store,embeddings_factory=lambda c:self.embedding)
        self.client.agent.search=Mock();self.client.agent.search.search.return_value={'status':'ok','results':[SOURCE]}
        self.client.agent.reader=Mock();self.client.agent.reader.enrich.side_effect=lambda rows,**kw:rows
    def tearDown(self):self.client.close();self.tmp.cleanup()
    def journal(self):
        records=self.client.runs()['requests']['recent'];validate(records,True,True,True)
        self.assertNotIn('PRIVATE',json.dumps(records));return records[-1]
    def test_hit_uses_current_chat_model_once_and_no_search(self):
        self.store.query.return_value=[{'text':TEXT,'title':SOURCE['title'],'url':SOURCE['url'],'fetched_at':int(time.time()),'section':'圣遗物'}]
        self.http.post.return_value=response('依据攻略回答')
        result=self.client.chat([{'role':'user','content':'原神角色圣遗物攻略'}])
        self.assertEqual(result['rag']['status'],'hit');self.http.post.assert_called_once();self.client.agent.search.search.assert_not_called()
        body=self.http.post.call_args.kwargs['json']
        self.assertEqual(body['model'],CONFIG['model']);self.assertNotIn('tools',body)
        self.assertIn(TEXT,body['messages'][0]['content'])
        self.assertEqual(self.journal()['usage']['model_calls'],1)
    def test_resolved_facet_followup_cannot_reuse_old_source_ids_or_repeat_old_scope(self):
        self.store.query.return_value=[{**full_hits()[0],'section':'武器'}]
        self.http.post.return_value=response('只回答武器。[S1]')
        messages=[{'role':'user','content':'丝柯克攻略'},
                  {'role':'assistant','content':'旧结论 [S1]\n\n参考来源：\n[S1] 旧来源\nhttps://example.com/old'},
                  {'role':'user','content':'武器呢？'}]
        result=self.client.chat(messages)
        sent=self.http.post.call_args.kwargs['json']['messages']
        self.assertNotIn('https://example.com/old',json.dumps(sent))
        self.assertNotIn('assistant',[row['role'] for row in sent])
        self.assertIn('本轮实际问题：原神 丝柯克 武器呢？',sent[0]['content'])
        self.assertIn('仅回答本轮所问维度：武器',sent[0]['content'])
        self.assertEqual(result['rag']['status'],'hit')
    def test_duplicate_model_source_list_is_replaced_by_current_verified_sources(self):
        self.store.query.return_value=[{**full_hits()[0],'section':'武器'}]
        self.http.post.return_value=response('武器说明 [S1]\n\n参考来源：\n[S1] 旧链接\nhttps://example.org/stale')
        result=self.client.chat([{'role':'user','content':'丝柯克武器怎么选？'}])
        self.assertEqual(result['text'].count('参考来源：'),1)
        self.assertNotIn('https://example.org/stale',result['text'])
        self.assertIn(SOURCE['url'],result['text'])
    def test_missing_named_gameplay_sources_trigger_one_identity_lookup_and_no_lore_ingestion(self):
        source={**SOURCE,'title':'原神 合成甲角色资料','content':'合成甲是剧情人物，目前只有故事背景，没有已实装的角色技能。'*4}
        self.client.agent.search.search.side_effect=[{'status':'ok','results':[SOURCE]}, {'status':'ok','results':[source]}]
        self.http.post.return_value=response('合成甲只有剧情身份，没有已实装玩法，不能提供配队。[S1]\n<rag_evidence>{"gameplay_available":false,"evidence":[]}</rag_evidence>')
        result=self.client.chat([{'role':'user','content':'合成甲怎么养？配队怎么选？'}])
        self.assertEqual(result['web_queries'],2)
        self.assertEqual(result['rag']['entity'],'合成甲')
        self.assertTrue(result['rag']['identity_search_fallback'])
        self.assertEqual(result['rag']['cache_validation'],'no_gameplay')
        self.assertIn('合成甲 角色 身份',self.client.agent.search.search.call_args.args[0])
        self.store.upsert.assert_not_called()
    def test_named_cross_language_hits_reuse_query_vector_not_answers(self):
        self.store.query.return_value=full_hits()
        self.http.post.side_effect=[response('中文回答'),response('第二次中文回答')]
        self.client.chat([{'role':'user','content':'丝柯克攻略'}])
        result=self.client.chat([{'role':'user','content':'Skirk build guide'}])
        self.assertTrue(result['rag']['timings_ms']['query_vector_cached'])
        self.embedding.embed.assert_called_once();self.assertEqual(self.http.post.call_count,2)
        prompt=self.http.post.call_args.kwargs['json']['messages'][0]['content']
        self.assertIn('统一使用简体中文',prompt);self.assertNotIn('Answer in English',prompt)
        self.assertEqual(result['rag']['status'],'hit');self.client.agent.search.search.assert_not_called()
    def test_two_turn_unknown_name_searches_instead_of_reusing_previous_role(self):
        self.store.known_topics.return_value={'丝柯克':'丝柯克'}
        self.store.has_guides.return_value=False
        self.client.agent.search.search.side_effect=lambda query,*args,**kw:{'status':'ok','results':[{**SOURCE,'content':query+'。'+TEXT}]}
        self.http.post.side_effect=[response(indexed('丝柯克的攻略',topic='丝柯克')),
                                    response(indexed('沃亚妮莎的攻略',topic='沃亚妮莎'))]
        first=self.client.chat([{'role':'user','content':'丝柯克攻略'}])
        self.client.knowledge.writer.jobs.join()
        self.store.has_guides.return_value=True
        # Even an unrelated high-similarity vector must not be consulted.
        self.store.query.return_value=[{'text':'其他角色攻略','topic':'丝柯克'}]
        second=self.client.chat([{'role':'user','content':'丝柯克攻略'},
                                 {'role':'assistant','content':first['text']},
                                 {'role':'user','content':'沃亚妮莎呢'}])
        self.client.knowledge.writer.jobs.join()
        self.assertEqual(second['rag']['status'],'miss');self.assertEqual(second['rag']['entity'],'沃亚妮莎')
        self.assertEqual(second['web_queries'],1);self.assertEqual(second['model_calls'],1)
        self.assertIn('沃亚妮莎',self.client.agent.search.search.call_args.args[0])
        self.store.query.assert_not_called();self.assertEqual(self.http.post.call_count,2)
        body=self.http.post.call_args.kwargs['json']
        self.assertNotIn('assistant',[row['role'] for row in body['messages']])
        self.assertIn('本轮目标角色：沃亚妮莎',body['messages'][0]['content'])
    def test_compound_unknown_followup_reaches_search_with_both_targets(self):
        self.store.known_topics.return_value={'丝柯克':'丝柯克'}
        self.store.has_guides.return_value=True
        self.store.query.return_value=full_hits()
        self.client.agent.search.search.side_effect=lambda query,*args,**kw:{'status':'ok','results':[{**SOURCE,'content':query+'。'+TEXT}]}
        self.http.post.return_value=response(indexed('按来源回答两人的兼容性',topic='沃雅妮莎'))
        result=self.client.chat([{'role':'user','content':'丝柯克攻略'},
                                 {'role':'assistant','content':'丝柯克攻略，提到了莫娜'},
                                 {'role':'user','content':'沃雅妮莎呢？能一队吗？'}])
        self.client.knowledge.writer.jobs.join()
        self.assertEqual(result['rag']['entity'],'沃雅妮莎')
        self.assertEqual(result['rag']['status'],'miss');self.assertEqual(result['web_queries'],1)
        self.store.query.assert_not_called()
        query=self.client.agent.search.search.call_args.args[0]
        self.assertIn('沃雅妮莎',query);self.assertIn('丝柯克',query);self.assertIn('配队',query)

    def test_cached_new_role_without_pair_evidence_searches_both_even_if_check_drops_partner(self):
        self.client.agent.search.search.return_value={'status':'ok','results':[{**SOURCE,'content':'沃雅妮莎的公开资料。'+TEXT}]}
        self.store.known_topics.return_value={'丝柯克':'丝柯克','沃雅妮莎':'沃雅妮莎'}
        self.store.query.return_value=[{**h,'text':h['text']+' 丝柯克'} for h in full_hits()]
        self.http.post.side_effect=[response('{"sufficient":false,"query":"原神 沃雅妮莎 配队"}'),
                                    response(indexed('按补充来源回答',topic='沃雅妮莎'))]
        result=self.client.chat([{'role':'user','content':'丝柯克攻略'},
                                 {'role':'assistant','content':'丝柯克攻略'},
                                 {'role':'user','content':'沃雅妮莎呢？能一队吗？'}])
        self.client.knowledge.writer.jobs.join()
        self.assertEqual(result['rag']['status'],'partial_miss');self.assertEqual(result['rag']['cache_check'],'invalid')
        self.assertEqual(result['web_queries'],1)
        query=self.client.agent.search.search.call_args.args[0]
        self.assertIn('沃雅妮莎',query);self.assertIn('丝柯克',query)
        check_body=self.http.post.call_args_list[0].kwargs['json']['messages'][-1]['content']
        self.assertEqual(json.loads(check_body)['partners'],['丝柯克'])

    def test_cached_role_with_no_teammate_evidence_searches_without_trusting_model_memory(self):
        self.client.agent.search.search.return_value={'status':'ok','results':[{**SOURCE,'content':'沃雅妮莎的公开资料。'+TEXT}]}
        self.store.known_topics.return_value={'沃雅妮莎':'沃雅妮莎'}
        self.store.query.return_value=full_hits()
        self.http.post.return_value=response(indexed('按补充来源回答',topic='沃雅妮莎'))
        result=self.client.chat([{'role':'user','content':'丝柯克攻略'},
                                 {'role':'assistant','content':'丝柯克攻略'},
                                 {'role':'user','content':'沃雅妮莎呢？能一队吗？'}])
        self.client.knowledge.writer.jobs.join()
        self.assertEqual(result['rag']['cache_check'],'missing_partner')
        self.assertEqual(result['web_queries'],1);self.assertEqual(result['model_calls'],1)

    def test_two_explicit_roles_without_primary_topic_searches_missing_pair(self):
        self.store.query.return_value=full_hits()
        self.http.post.return_value=response(indexed('依据来源说明配队条件'))
        result=self.client.chat([{'role':'user','content':'刻晴和甘雨能一队吗？'}])
        self.client.knowledge.writer.jobs.join()
        self.assertEqual(result['rag']['cache_check'],'missing_partner')
        self.assertEqual(result['web_queries'],1);self.assertEqual(result['model_calls'],1)
        query=self.client.agent.search.search.call_args.args[0]
        self.assertIn('刻晴',query);self.assertIn('甘雨',query)

    def test_hit_reduces_input_history_with_identical_output(self):
        self.store.query.return_value=full_hits()
        self.http.post.return_value=response('同样长度、同样内容的回答')
        old_answer='上一角色的长攻略。'*800
        messages=[{'role':'user','content':'我只有四星武器'}, {'role':'assistant','content':old_answer},
                  {'role':'user','content':'丝柯克攻略'}]
        result=self.client.chat(messages)
        self.assertEqual(result['text'].split('\n\n参考来源：',1)[0],'同样长度、同样内容的回答')
        self.assertEqual(result['rag']['history_chars_saved'],len(old_answer))
        sent=self.http.post.call_args.kwargs['json']['messages']
        self.assertNotIn(old_answer,json.dumps(sent,ensure_ascii=False))
        self.assertIn('我只有四星武器',json.dumps(sent,ensure_ascii=False))
        self.assertEqual(result['model_calls'],1);self.assertEqual(result['web_queries'],0)
    def test_unknown_name_without_source_confirmation_never_answers_for_other_role(self):
        self.store.known_topics.return_value={'丝柯克':'丝柯克'}
        self.http.post.return_value=response('{"topic":"","source_id":"","quote":"","confidence":0}')
        result=self.client.chat([{'role':'user','content':'丝柯克攻略'},
                                 {'role':'assistant','content':'上一轮攻略'},
                                 {'role':'user','content':'沃亚妮莎呢'}])
        self.assertEqual(result['rag']['status'],'identity_ambiguous')
        self.assertEqual(result['web_queries'],2);self.assertFalse(result['commit_allowed'])
        self.http.post.assert_called_once();self.store.query.assert_not_called()
        self.assertEqual(result['stage_calls'],{'intent':1})
        self.assertIn('沃亚妮莎',result['text']);self.assertIn('未能确认',result['text'])
    def test_identical_public_body_is_sent_once_with_all_facets_but_sources_stay_separate(self):
        def hit(section,text=TEXT,url=SOURCE['url']):
            return {'text':'丝柯克 · '+section+'\n'+text,'title':SOURCE['title'],'url':url,
                    'topic':'丝柯克','section':section,'fetched_at':int(time.time())}
        self.store.query.return_value=[hit('机制'),hit('操作'),hit('圣遗物'),hit('配队',url=SOURCE['url']+'?other=1'),hit('武器',text='另一条有不同条件的公开原文')]
        self.http.post.return_value=response('中文回答')
        result=self.client.chat([{'role':'user','content':'丝柯克攻略'}])
        prompt=self.http.post.call_args.kwargs['json']['messages'][0]['content']
        evidence,_=json.JSONDecoder().raw_decode(prompt.split('本机缓存资料：\n',1)[1])
        self.assertEqual(result['rag']['retrieved_chunks'],5)
        self.assertEqual(result['rag']['chunks'],3)
        self.assertEqual(evidence[0]['text'],TEXT)
        self.assertEqual(evidence[0]['sections'],['机制','操作','圣遗物'])
        self.assertNotEqual(evidence[0]['source_id'],evidence[1]['source_id'])
        self.assertEqual(evidence[2]['text'],'另一条有不同条件的公开原文')
    def test_miss_reuses_foreground_index_without_background_llm(self):
        self.http.post.side_effect=[response('{"query":"原神 攻略"}'),response(indexed('PRIVATE 个性化回答'))]
        result=self.client.chat([{'role':'user','content':'PRIVATE 旧会话'},{'role':'assistant','content':'PRIVATE'},{'role':'user','content':'原神角色圣遗物攻略'}])
        self.client.knowledge.writer.jobs.join()
        self.assertEqual(result['rag']['update'],'queued');self.assertEqual(result['model_calls'],2)
        self.assertEqual(self.http.post.call_count,2)
        chunks=self.store.upsert.call_args.args[1]
        self.assertTrue(all(c.content_kind=='source' and 'PRIVATE' not in c.text for c in chunks))
        self.assertIn(TEXT,chunks[0].text);self.assertNotIn('rag_evidence',result['text'])
        self.assertEqual(self.client.knowledge.writer.snapshot()['model_calls'],0)
        self.assertEqual(self.journal()['usage']['model_calls'],2)
    def test_topic_metadata_and_write_failure_cannot_discard_generated_answer(self):
        self.client.agent.search.search.return_value={'status':'ok','results':[{**SOURCE,'content':'角色甲的公开资料。'+TEXT}]}
        self.client.knowledge.resolver=Mock()
        self.client.knowledge.resolver.resolve.return_value={'status':'resolved','topic':'角色甲','query':'原神 角色甲 攻略','method':'name'}
        self.store.known_topics.side_effect=RuntimeError('metadata unavailable')
        self.store.upsert.side_effect=RuntimeError('storage unavailable')
        self.http.post.return_value=response(indexed('已生成且带出处的回答',topic='角色甲'))
        result=self.client.chat([{'role':'user','content':'角色甲攻略'}])
        self.client.knowledge.writer.jobs.join()
        self.assertIn('已生成且带出处的回答',result['text'])
        self.assertTrue(result['commit_allowed']);self.http.post.assert_called_once()
        self.assertEqual(self.client.knowledge.writer.snapshot()['failed_updates'],1)
    def test_specific_query_conditions_are_not_reused_as_generic_guide_vector(self):
        self.store.query.return_value=[{'text':TEXT,'title':SOURCE['title'],'url':SOURCE['url'],'fetched_at':int(time.time()),'section':'武器'}]
        self.http.post.return_value=response('按公开条件回答')
        self.client.chat([{'role':'user','content':'丝柯克有护盾时武器怎么选'}])
        self.client.chat([{'role':'user','content':'丝柯克没有护盾时武器怎么选'}])
        self.assertEqual(self.embedding.embed.call_count,2)
        queries=[c.args[0][0] for c in self.embedding.embed.call_args_list]
        self.assertIn('有护盾',queries[0]);self.assertIn('没有护盾',queries[1])
        self.client.agent.search.search.assert_not_called()
    def test_chinese_cultivation_request_expands_all_guide_facets(self):
        self.store.query.return_value=full_hits()
        self.http.post.return_value=response('中文培养攻略')
        self.client.chat([{'role':'user','content':'丝柯克养成'}])
        self.assertEqual(self.store.query.call_args.kwargs['sections'],('机制','武器','圣遗物','配队','操作','天赋'))
        self.client.agent.search.search.assert_not_called()
    def test_weapon_ownership_is_a_constraint_not_the_only_requested_facet(self):
        self.store.query.return_value=full_hits();self.http.post.return_value=response('完整攻略')
        result=self.client.chat([{'role':'user','content':'丝柯克怎么玩？只有四星武器。'}])
        self.assertEqual(result['rag']['status'],'hit')
        self.assertEqual(set(self.store.query.call_args.kwargs['sections']),{'机制','武器','圣遗物','配队','操作','天赋'})
        self.client.agent.search.search.assert_not_called()
    def test_old_flow_in_cache_does_not_answer_a_new_mechanic(self):
        self.store.query.return_value=full_hits();self.http.post.return_value=response(indexed('根据新资料回答',topic='刻晴'))
        result=self.client.chat([{'role':'user','content':'刻晴怎么玩？我打激化，只有四星武器。'}])
        self.assertEqual(result['rag']['status'],'partial_miss');self.assertEqual(result['web_queries'],1)
        self.assertIn('激化',self.client.agent.search.search.call_args.args[0])
    def test_search_supported_spelling_repair_never_caches_the_user_typo(self):
        source={**SOURCE,'title':'原神 幻象甲的攻略','content':'幻象甲的公开玩法。'+TEXT}
        self.client.agent.search.search.return_value={'status':'ok','results':[source]}
        self.http.post.side_effect=[response(json.dumps({'topic':'幻象甲','source_id':'S1','quote':'幻象甲的攻略','confidence':.95})),
                                    response(indexed('按幻象甲说明',topic='幻象甲'))]
        result=self.client.chat([{'role':'user','content':'幻像甲攻略'}]);self.client.knowledge.writer.jobs.join()
        self.assertEqual(result['rag']['entity'],'幻象甲');self.assertEqual(result['model_calls'],2)
        self.assertEqual(result['web_queries'],2)
        chunks=self.store.upsert.call_args.args[1]
        self.assertTrue(all(c.topic=='幻象甲' and '幻像甲' not in c.text+c.aliases for c in chunks))
    def test_other_game_sources_cannot_enter_guides_even_if_they_contain_gameplay(self):
        source={**SOURCE,'title':'《合成游戏》幻象甲攻略','url':'https://example.org/other-game',
                'content':'《合成游戏》幻象甲攻略。'+TEXT}
        self.client.agent.search.search.return_value={'status':'ok','results':[source]}
        self.http.post.return_value=response(json.dumps({'game_name':'合成游戏','source_id':'S1','quote':'《合成游戏》幻象甲攻略'}))
        result=self.client.chat([{'role':'user','content':'幻象甲攻略'}])
        self.assertEqual(result['rag']['status'],'outside_game')
        self.assertIn('合成游戏',result['text'])
        self.assertEqual(result['model_calls'],1)
        self.store.upsert.assert_not_called()
    def test_game_scope_uses_exact_spelling_source_instead_of_normalizing_a_quote(self):
        traditional={**SOURCE,'title':'《異遊戲》陳千語攻略','url':'https://example.org/traditional',
                     'content':'《異遊戲》陳千語攻略。'+TEXT}
        exact={**SOURCE,'title':'《其他游戏》陈千语攻略','url':'https://example.org/exact',
               'content':'《其他游戏》陈千语攻略。'+TEXT}
        self.client.agent.search.search.return_value={'status':'ok','results':[traditional,exact]}
        self.http.post.return_value=response(json.dumps({'game_name':'其他游戏','source_id':'S2','quote':'《其他游戏》陈千语攻略'}))
        result=self.client.chat([{'role':'user','content':'陈千语怎么养？'}])
        self.assertEqual(result['rag']['status'],'outside_game')
        scope=self.http.post.call_args.kwargs['json']['messages'][-1]['content']
        self.assertNotIn('陳千語',scope);self.assertIn('陈千语',scope)
        self.store.upsert.assert_not_called()

    def test_comparison_checks_draft_conditions_with_main_model_and_source_text(self):
        source={**SOURCE,'title':'原神 刻晴与甘雨比较','content':'刻晴与甘雨的队友和条件。'+TEXT}
        self.client.agent.search.search.return_value={'status':'ok','results':[source]}
        self.http.post.side_effect=[response('同一条件下既推荐又不推荐。[S1]'),response('按队友条件分别选择，缺少量化对比。[S1]')]
        result=self.client.chat([{'role':'user','content':'刻晴和甘雨二选一怎么选？'}])
        self.assertTrue(result['rag']['comparison_review'])
        self.assertIn('按队友条件分别选择',result['text']);self.assertNotIn('既推荐又不推荐',result['text'])
        self.assertEqual(result['model_calls'],2)
        self.assertTrue(all(call.kwargs['json']['model']==self.client.config['model'] for call in self.http.post.call_args_list))

    def test_equipment_attributes_without_a_reference_source_request_data_verification(self):
        self.store.query.return_value=[{**full_hits()[0],'section':'圣遗物','text':'合成套装4件套提供特定属性，只有社区攻略提供了这项说明。'}]
        self.http.post.return_value=response(indexed('以补查资料为准',topic='刻晴'))
        result=self.client.chat([{'role':'user','content':'刻晴圣遗物怎么选？'}])
        self.assertEqual(result['rag']['cache_check'],'equipment_reference_missing')
        self.assertEqual(result['web_queries'],1)
        query=self.client.agent.search.search.call_args.args[0]
        self.assertIn('刻晴',query);self.assertIn('site:wiki.biligame.com',query)
        self.assertEqual(result['model_calls'],1)
    def test_named_item_question_checks_direct_support_before_using_an_incomplete_facet(self):
        self.store.query.return_value=[{**full_hits()[0],'section':'武器','text':'只有替代武器的公开条件，未提供专武名称。'}]
        self.http.post.side_effect=[response('{"sufficient":false,"query":"原神 刻晴 专武 名称"}'),response(indexed('按补查资料回答',topic='刻晴'))]
        result=self.client.chat([{'role':'user','content':'刻晴的专武叫什么？'}])
        self.assertEqual(result['rag']['cache_check'],'missing');self.assertEqual(result['web_queries'],1)
        self.assertEqual(result['model_calls'],2)
    def test_legacy_other_game_cache_cannot_bypass_scope_check(self):
        self.store.known_topics.return_value={'幻象甲':'幻象甲'}
        self.store.query.return_value=[{**h,'topic':'幻象甲','title':'合成游戏幻象甲','url':'https://example.org/other-game'} for h in full_hits()]
        source={**SOURCE,'title':'《合成游戏》幻象甲攻略','url':'https://example.org/other-game','content':'《合成游戏》幻象甲攻略。'+TEXT}
        self.client.agent.search.search.return_value={'status':'ok','results':[source]}
        self.http.post.return_value=response(json.dumps({'game_name':'合成游戏','source_id':'S1','quote':'《合成游戏》幻象甲攻略'}))
        result=self.client.chat([{'role':'user','content':'幻象甲攻略'}])
        self.assertEqual(result['rag']['status'],'outside_game');self.assertEqual(result['web_queries'],1)
        self.store.upsert.assert_not_called()
    def test_followup_cache_gap_searches_checked_query_before_answering(self):
        self.store.query.return_value=full_hits()
        query='原神 刻晴 草主 替代纳西妲 配队'
        self.http.post.side_effect=[response(json.dumps({'sufficient':False,'query':query})),response(indexed('按补充资料回答',topic='刻晴'))]
        result=self.client.chat([{'role':'user','content':'刻晴攻略'},{'role':'assistant','content':'之前的完整攻略'},
                                 {'role':'user','content':'我没有纳西妲，能用草主吗？'}])
        self.client.knowledge.writer.jobs.join()
        self.assertEqual(result['rag']['status'],'partial_miss');self.assertEqual(result['rag']['cache_check'],'missing')
        self.assertEqual(result['model_calls'],2);self.assertEqual(result['web_queries'],1)
        self.assertEqual(self.client.agent.search.search.call_args.args[0],query)
        self.assertEqual(result['stage_calls'],{'intent':1,'answer':1})
    def test_followup_sufficient_cache_never_searches(self):
        self.store.query.return_value=full_hits()
        self.http.post.side_effect=[response('{"sufficient":true,"query":""}'),response('根据缓存回答当前替代问题')]
        result=self.client.chat([{'role':'user','content':'刻晴攻略'},{'role':'assistant','content':'之前的完整攻略'},
                                 {'role':'user','content':'我没有纳西妲，能用草主吗？'}])
        self.assertEqual(result['rag']['status'],'hit');self.assertEqual(result['rag']['cache_check'],'sufficient')
        self.assertEqual(result['model_calls'],2);self.client.agent.search.search.assert_not_called()
    def test_offline_followup_gap_stops_without_search_or_unsupported_answer(self):
        self.client.configure({**CONFIG,'rag':{'provider':'local','enabled':True}})
        self.store.query.return_value=full_hits()
        self.http.post.return_value=response('{"sufficient":false,"query":"原神 刻晴 草主 替代"}')
        result=self.client.chat([{'role':'user','content':'刻晴攻略'},{'role':'assistant','content':'之前的完整攻略'},
                                 {'role':'user','content':'我没有纳西妲，能用草主吗？'}],web=False)
        self.assertEqual(result['rag']['status'],'local_miss');self.assertFalse(result['commit_allowed'])
        self.assertEqual(result['model_calls'],1);self.client.agent.search.search.assert_not_called()
    def test_specific_miss_tries_confirmed_topic_before_web_search(self):
        self.store.query.side_effect=[[],[{'text':TEXT,'title':SOURCE['title'],'url':SOURCE['url'],'fetched_at':int(time.time()),'section':'武器'}]]
        self.http.post.return_value=response('按条件使用本地资料回答')
        result=self.client.chat([{'role':'user','content':'丝柯克没有护盾时武器怎么选？'}])
        self.assertEqual(result['rag']['status'],'hit')
        self.assertTrue(result['rag']['timings_ms']['query_fallback_used'])
        self.assertEqual(self.embedding.embed.call_count,2)
        queries=[c.args[0][0] for c in self.embedding.embed.call_args_list]
        self.assertIn('没有护盾',queries[0]);self.assertEqual(queries[1],'原神 丝柯克 攻略')
        self.client.agent.search.search.assert_not_called();self.http.post.assert_called_once()

    def test_bad_index_does_not_discard_answer_or_start_another_call(self):
        self.http.post.side_effect=[response('{"query":"原神 攻略"}'),response(indexed('正文回答',source='fake'))]
        result=self.client.chat([{'role':'user','content':'原神攻略'}])
        self.assertTrue(result['commit_allowed']);self.store.upsert.assert_not_called()
        self.assertEqual(self.http.post.call_count,2);self.assertEqual(result['rag']['cache_validation'],'invalid_index')

    def test_slow_local_embedding_does_not_hold_answer(self):
        entered=threading.Event();release=threading.Event()
        def embed(*args,**kwargs):
            if not kwargs.get('query'):entered.set();release.wait(3)
            return [[1.,0.]]
        self.embedding.embed.side_effect=embed
        self.http.post.side_effect=[response('{"query":"原神 攻略"}'),response(indexed('先交付的回答'))]
        try:
            result=self.client.chat([{'role':'user','content':'原神攻略'}])
            self.assertIn('先交付',result['text']);self.assertTrue(entered.wait(1))
            self.store.upsert.assert_not_called();self.assertEqual(self.http.post.call_count,2)
        finally:release.set();self.client.knowledge.writer.jobs.join()
        self.store.upsert.assert_called_once()

    def test_search_without_body_is_not_cached(self):
        self.client.agent.search.search.return_value={'status':'ok','results':[{k:v for k,v in SOURCE.items() if k!='content'}]}
        self.http.post.return_value=response('{"query":"原神 攻略"}')
        result=self.client.chat([{'role':'user','content':'原神攻略'}])
        self.assertFalse(result['commit_allowed']);self.assertIn('正文',result['text']);self.store.upsert.assert_not_called()
    def test_partial_hit_searches_when_requested_dimension_is_missing(self):
        self.store.query.return_value=[{'text':TEXT,'title':SOURCE['title'],'url':SOURCE['url'],'fetched_at':int(time.time()),'section':'配队'}]
        self.http.post.side_effect=[response('{"query":"原神 圣遗物 攻略"}'),response(indexed('补足圣遗物回答'))]
        result=self.client.chat([{'role':'user','content':'原神角色圣遗物攻略'}])
        self.client.knowledge.writer.jobs.join()
        self.assertEqual(result['rag']['status'],'partial_miss');self.assertEqual(result['web_queries'],1)
    def test_offline_and_generic_questions_bypass_rag(self):
        self.http.post.return_value=response('一般回答')
        for question in ['你好','讲个笑话','不要联网，解释原神圣遗物']:
            result=self.client.chat([{'role':'user','content':question}],web=False,pipeline=False)
            self.assertNotIn('rag',result)
        self.embedding.embed.assert_not_called();self.store.query.assert_not_called()
    def test_embedding_failure_uses_search_and_reports_unavailable(self):
        self.embedding.embed.side_effect=EmbeddingError('failed')
        self.http.post.side_effect=[response('{"query":"原神 攻略"}'),response(indexed('具体回答'))]
        result=self.client.chat([{'role':'user','content':'原神攻略'}]);self.client.knowledge.writer.jobs.join()
        self.assertEqual(result['rag']['status'],'unavailable');self.assertEqual(self.client.knowledge.writer.snapshot()['failed_updates'],1)
    def test_cancel_during_lookup_does_not_search_or_answer(self):
        def changed(*args,**kwargs):
            self.client.configure({**self.client.config,'model':'changed-model'})
            return [[1.,0.]]
        self.embedding.embed.side_effect=changed
        with self.assertRaisesRegex(LLMError,'配置已改变'):
            self.client.chat([{'role':'user','content':'原神攻略'}])
        self.http.post.assert_not_called();self.client.agent.search.search.assert_not_called();self.store.upsert.assert_not_called()
    def test_truncated_index_is_not_cached_and_does_not_leak_metadata(self):
        self.http.post.side_effect=[response('{"query":"原神 攻略"}'),Response({'choices':[{'message':{'content':indexed('正文回答')},'finish_reason':'length'}]})]
        result=self.client.chat([{'role':'user','content':'原神攻略'}])
        self.assertTrue(result['commit_allowed']);self.store.upsert.assert_not_called()
        self.assertEqual(self.http.post.call_count,2);self.assertNotIn('rag_evidence',result['text'])

    def test_secrets_never_reach_embedding_or_search(self):
        with self.assertRaisesRegex(LLMError,'密钥'):
            self.client.chat([{'role':'user','content':'原神攻略 '+RAG['api_key']}])
        self.embedding.embed.assert_not_called();self.http.post.assert_not_called();self.client.agent.search.search.assert_not_called()
    def test_group_questions_use_same_shared_corpus(self):
        self.store.query.return_value=[{'text':TEXT,'title':SOURCE['title'],'url':SOURCE['url'],'fetched_at':int(time.time()),'section':'圣遗物'}]
        self.http.post.return_value=response('共同公开攻略')
        first=self.client.group_chat('A','原神圣遗物攻略')
        second=self.client.group_chat('B','原神圣遗物攻略')
        self.assertEqual(first['rag']['status'],'hit');self.assertEqual(second['rag']['status'],'hit')
        self.assertEqual(self.store.query.call_count,2);self.client.agent.search.search.assert_not_called()
        self.journal()
    def test_identity_failure_does_not_guess_character_or_search(self):
        self.client.knowledge.resolver=Mock()
        self.client.knowledge.resolver.resolve.side_effect=EmbeddingError('broken index')
        result=self.client.chat([{'role':'user','content':'穿特殊外套的角色怎么用'}])
        self.assertEqual(result['rag']['status'],'identity_unavailable')
        self.assertFalse(result['commit_allowed']);self.http.post.assert_not_called()
        self.client.agent.search.search.assert_not_called();self.store.upsert.assert_not_called()
    def test_named_miss_rejects_wrong_character_from_index(self):
        self.http.post.return_value=response(indexed('正文回答',topic='另一角色'))
        result=self.client.chat([{'role':'user','content':'丝柯克怎么玩'}])
        self.assertEqual(self.http.post.call_count,1);self.assertEqual(result['rag']['cache_validation'],'invalid_index')
        self.store.upsert.assert_not_called()

    def test_non_corpus_question_cannot_automatically_call_web_tools(self):
        self.http.post.return_value=response('普通知识回答')
        self.client.chat([{'role':'user','content':'解释一下量子纠缠'}],pipeline=False)
        self.assertNotIn('tools',self.http.post.call_args.kwargs['json'])
        self.client.agent.search.search.assert_not_called();self.store.query.assert_not_called()
    def test_unknown_description_does_not_use_unrelated_cached_guide(self):
        self.client.knowledge.resolver=Mock();self.client.knowledge.resolver.resolve.return_value={'status':'missing'}
        self.store.query.return_value=[{'text':TEXT,'title':SOURCE['title'],'url':SOURCE['url'],'fetched_at':int(time.time()),'section':'圣遗物'}]
        self.http.post.side_effect=[response('{"query":"原神 蓝色外套角色"}'),response(json.dumps(GUIDE))]
        result=self.client.chat([{'role':'user','content':'穿蓝色外套的角色怎么用'}])
        self.assertEqual(result['rag']['status'],'identity_ambiguous');self.assertEqual(result['web_queries'],1)
        self.store.upsert.assert_not_called();self.assertFalse(result['commit_allowed'])
    def test_explicit_online_request_searches_even_when_cached(self):
        self.store.query.return_value=[{'text':TEXT,'title':SOURCE['title'],'url':SOURCE['url'],'fetched_at':int(time.time()),'section':'圣遗物'}]
        self.http.post.side_effect=[response('{"query":"原神 最新攻略"}'),response(json.dumps(GUIDE)),response('联网后的回答')]
        result=self.client.chat([{'role':'user','content':'请联网搜索原神最新攻略'}])
        self.store.query.assert_not_called();self.client.agent.search.search.assert_called_once()
        self.assertEqual(result['rag']['status'],'requested_web')
    def test_local_hit_works_with_web_disabled_and_never_searches(self):
        self.client.configure({**CONFIG,'rag':{'provider':'local','enabled':True}})
        self.store.query.return_value=[{'text':TEXT,'title':SOURCE['title'],'url':SOURCE['url'],'fetched_at':int(time.time()),'section':'圣遗物'}]
        self.http.post.return_value=response('依据本地攻略')
        result=self.client.chat([{'role':'user','content':'不要联网，原神圣遗物攻略'}],web=False)
        self.assertEqual(result['rag']['status'],'hit');self.http.post.assert_called_once();self.client.agent.search.search.assert_not_called()
    def test_local_miss_never_searches_when_web_forbidden(self):
        self.client.configure({**CONFIG,'rag':{'provider':'local','enabled':True}})
        result=self.client.chat([{'role':'user','content':'不要联网，原神圣遗物攻略'}],web=False)
        self.assertEqual(result['rag']['status'],'local_miss');self.http.post.assert_not_called();self.client.agent.search.search.assert_not_called()
    def test_identity_selection_uses_only_corpus_candidates_then_retrieves(self):
        self.client.knowledge.resolver=Mock()
        self.client.knowledge.resolver.resolve.return_value={'status':'candidates','candidates':[{'topic':'角色甲','quote':'A synthetic role wears a turquoise cape.','url':SOURCE['url'],'score':.9}]}
        self.store.query.return_value=full_hits()
        self.http.post.side_effect=[response('{"topic":"角色甲","confidence":0.95}'),response('角色甲攻略回答')]
        result=self.client.chat([{'role':'user','content':'穿蓝绿色斗篷的角色怎么用'}])
        self.assertEqual(result['rag']['entity'],'角色甲');self.assertEqual(result['model_calls'],2)
        self.assertEqual(self.store.query.call_args.kwargs['topic'],'角色甲');self.client.agent.search.search.assert_not_called()
        self.journal()
    def test_identity_model_cannot_choose_unretrieved_role(self):
        self.client.knowledge.resolver=Mock()
        self.client.knowledge.resolver.resolve.return_value={'status':'candidates','candidates':[{'topic':'角色甲','quote':'A synthetic role wears a turquoise cape.','url':SOURCE['url'],'score':.9}]}
        self.http.post.return_value=response('{"topic":"不存在于候选的角色","confidence":0.99}')
        result=self.client.chat([{'role':'user','content':'穿蓝绿色斗篷的角色怎么用'}])
        self.assertEqual(result['rag']['status'],'identity_ambiguous');self.store.query.assert_not_called();self.client.agent.search.search.assert_not_called()
    def test_unknown_identity_is_a_miss_and_can_search_description(self):
        self.client.knowledge.resolver=Mock();self.client.knowledge.resolver.resolve.return_value={'status':'missing'}
        guide={'guides':[{**GUIDE['guides'][0],'topic':'角色甲','identity_quote':TEXT[:80]}],'identity_match':{'topic':'角色甲','confidence':.95}}
        self.http.post.side_effect=[response('{"query":"原神 蓝绿色斗篷角色 攻略"}'),response(json.dumps(guide)),response('角色甲的玩法')]
        result=self.client.chat([{'role':'user','content':'穿蓝绿色斗篷的角色怎么用'}])
        self.assertEqual(result['rag']['entity'],'角色甲');self.assertEqual(result['web_queries'],1)
        self.client.knowledge.writer.jobs.join();self.assertEqual(self.client.knowledge.writer.snapshot()['failed_updates'],0)
    def test_identity_miss_defers_local_update_until_foreground_answer_is_ready(self):
        self.client.knowledge.resolver=Mock();self.client.knowledge.resolver.resolve.return_value={'status':'missing'}
        guide={'guides':[{**GUIDE['guides'][0],'topic':'角色甲','identity_quote':TEXT[:80]}],'identity_match':{'topic':'角色甲','confidence':.95}}
        self.http.post.side_effect=[response('{"query":"原神 蓝绿色斗篷角色 攻略"}'),response(json.dumps(guide)),response('角色甲的玩法')]
        original=self.client._chat
        with patch.object(self.client.knowledge.writer,'submit',return_value='queued') as submit:
            def foreground(*args,**kwargs):
                result=original(*args,**kwargs)
                submit.assert_not_called();self.assertIn('_after_answer',result)
                return result
            with patch.object(self.client,'_chat',side_effect=foreground):
                result=self.client.chat([{'role':'user','content':'穿蓝绿色斗篷的角色怎么用'}])
            submit.assert_called_once();self.assertEqual(result['rag']['update'],'queued')
    def test_clear_before_foreground_returns_prevents_late_repopulation(self):
        self.client.knowledge.resolver=Mock();self.client.knowledge.resolver.resolve.return_value={'status':'missing'}
        guide={'guides':[{**GUIDE['guides'][0],'topic':'角色甲','identity_quote':TEXT[:80]}],'identity_match':{'topic':'角色甲','confidence':.95}}
        self.http.post.side_effect=[response('{"query":"原神 蓝绿色斗篷角色 攻略"}'),response(json.dumps(guide)),response('角色甲的玩法')]
        original=self.client._chat
        def foreground(*args,**kwargs):
            result=original(*args,**kwargs)
            self.assertIn('_after_answer',result)
            self.client.knowledge.clear()
            return result
        with patch.object(self.client,'_chat',side_effect=foreground):
            result=self.client.chat([{'role':'user','content':'穿蓝绿色斗篷的角色怎么用'}])
        self.assertEqual(result['rag']['update'],'cancelled')
        self.store.upsert.assert_not_called()

    def test_model_switch_reuses_same_public_hit(self):
        self.store.query.return_value=full_hits()
        self.http.post.return_value=response('攻略回答')
        self.client.chat([{'role':'user','content':'原神攻略'}])
        self.client.configure({**CONFIG,'model':'glm-model','base_url':'https://glm.example/v1','api_key':'glm-key','web_enabled':True})
        result=self.client.chat([{'role':'user','content':'原神攻略'}])
        self.assertEqual(result['rag']['status'],'hit');self.assertEqual(self.http.post.call_args.kwargs['json']['model'],'glm-model')
        self.assertEqual(self.store.query.call_args.args[0],RAG)

if __name__=='__main__':unittest.main()
