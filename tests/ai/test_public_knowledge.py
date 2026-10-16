"""Public evidence must be reusable across chats without persisting user prompts or answers."""
import threading,time,unittest
from unittest.mock import Mock
from genshin_assistant.ai.client import LLMClient
from genshin_assistant.ai.rag.config import DEFAULTS
from tests.fixtures.postgres import POSTGRES_CONFIGURED
import tests.ai.test_agent_harness as fixture
import tests.ai.test_llm_api as api


class EmbeddingFixture:
    runtime={}
    def embed(self,texts,**kwargs):return [[1.]+[0.]*511 for _ in texts]
    def split(self,text):return [text[i:i+180] for i in range(0,len(text),180)]


@unittest.skipUnless(POSTGRES_CONFIGURED,'Configure PostgreSQL/pgvector for storage tests')
class PublicKnowledgeTests(unittest.TestCase):
    def setUp(self):
        fixture.HarnessTests.setUp(self)
        self.embedding=EmbeddingFixture()
        self.client.knowledge.embeddings_factory=lambda c:self.embedding
        self.client.configure({**self.client.config,'rag':{**DEFAULTS,'enabled':True}})
        self.client.agent.reader=Mock();self.client.agent.reader.enrich.side_effect=lambda rows,**kw:rows
        self.public='若娜瓦是合成离线测试角色。此处仅为公开来源测试正文，不包含真实游戏设定。其身份和事迹仅以本段合成来源为准。'*4
        self.search.search.return_value={'status':'ok','results':[{'title':'若娜瓦身份来源','url':'https://example.org/person','snippet':self.public[:120],'content':self.public}]}
        self.http.post.return_value=api.response('本次来源中的身份说明。[S1]')
    def tearDown(self):
        self.client.knowledge.writer.jobs.join();self.client.knowledge.clear();self.client.close()
        fixture.HarnessTests.tearDown(self)
    def test_second_dialogue_reuses_persisted_public_sources_with_reworded_identity(self):
        first=self.client.group_chat('first','若娜瓦是谁')
        self.client.knowledge.writer.jobs.join()
        self.assertEqual(first['rag']['update'],'queued')
        reopened=LLMClient(self.root,lambda:self.http)
        try:
            reopened.configure(self.client.config);reopened.knowledge.embeddings_factory=lambda c:self.embedding
            reopened.agent.search=self.search;reopened.agent.reader=self.client.agent.reader
            self.search.search.reset_mock();self.http.post.reset_mock()
            second=reopened.group_chat('another','请问若娜瓦是什么人？')
            self.search.search.assert_not_called();self.http.post.assert_called_once()
            self.assertEqual(second['rag']['status'],'hit');self.assertEqual(second['web_queries'],0)
            self.assertEqual(second['sources'][0]['url'],'https://example.org/person')
            import json
            payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
            self.assertEqual(payload['task'],'cached_search_results')
            self.assertNotIn('本次来源中的身份说明',payload['evidence'][0]['content'])
        finally:reopened.close()
    def test_identity_introduction_and_background_paraphrases_share_public_evidence(self):
        self.client.group_chat('first','若娜瓦是谁');self.client.knowledge.writer.jobs.join()
        for index,question in enumerate(('请介绍一下若娜瓦的身份背景','若娜瓦的身份是什么？')):
            with self.subTest(question=question):
                self.search.search.reset_mock()
                result=self.client.group_chat('paraphrase-'+str(index),question)
                self.search.search.assert_not_called();self.assertEqual(result['rag']['status'],'hit')
    def test_public_source_length_cap_preserves_exact_first_12000_characters(self):
        from unittest.mock import patch
        context=self.client.knowledge.public_cache.context(self.client.config['rag'],'若娜瓦是谁',Mock(),(),None,True)
        body=('若娜瓦合成公开资料。'*1400)+'不应保存的末尾'
        outcome=context.decorate({'text':'依据来源。[S1]','commit_allowed':True},[
            {'id':'S1','title':'若娜瓦合成来源','url':'https://example.org/person','content':body}])
        with patch.object(self.client.knowledge.writer,'submit',return_value='queued') as submit:
            outcome['_after_answer']()
        saved=submit.call_args.args[1]
        self.assertEqual(''.join(chunk.text for chunk in saved),body[:12000])
        self.assertTrue(all(len(chunk.text)<=3200 for chunk in saved))
    def test_plot_cache_never_satisfies_a_different_explicit_version(self):
        body=self.public.replace('若娜瓦','莱茵多特')+'合成来源对应6.2版本剧情，仅描述该版本作用。'
        self.search.search.return_value={'status':'ok','results':[{'title':'莱茵多特剧情来源','url':'https://example.org/plot','snippet':body[:100],'content':body}]}
        self.client.group_chat('first','莱茵多特在6.2版本最新剧情中的作用是什么');self.client.knowledge.writer.jobs.join()
        self.search.search.reset_mock()
        self.client.group_chat('next','莱茵多特在6.3版本最新剧情中的作用是什么')
        self.search.search.assert_called_once()

    def test_immediate_next_chat_reuses_verified_sources_while_embedding_is_pending(self):
        entered=threading.Event();release=threading.Event()
        original=self.embedding.embed
        def slow(texts,**kwargs):entered.set();release.wait(5);return original(texts,**kwargs)
        self.embedding.embed=slow
        try:
            self.client.group_chat('first','若娜瓦是谁');self.assertTrue(entered.wait(2))
            self.search.search.reset_mock()
            result=self.client.group_chat('next','若娜瓦是什么人')
            self.search.search.assert_not_called();self.assertEqual(result['rag']['status'],'hit')
            self.assertEqual(result['rag']['storage'],'pending_write')
        finally:release.set();self.client.knowledge.writer.jobs.join()
    def test_explicit_refresh_searches_again_even_when_cached(self):
        self.client.group_chat('first','若娜瓦是谁');self.client.knowledge.writer.jobs.join()
        self.search.search.reset_mock()
        result=self.client.group_chat('next','若娜瓦是谁？请重新搜索核实')
        self.search.search.assert_called_once();self.assertEqual(result['rag']['status'],'requested_web')
    def test_local_cached_identity_works_when_network_is_disabled(self):
        self.client.group_chat('first','若娜瓦是谁');self.client.knowledge.writer.jobs.join()
        self.client.configure({**self.client.config,'web_enabled':False})
        self.search.search.reset_mock()
        result=self.client.group_chat('next','若娜瓦是谁')
        self.search.search.assert_not_called();self.assertEqual(result['rag']['status'],'hit')
    def test_expired_identity_and_different_person_never_reuse_old_sources(self):
        self.client.group_chat('first','若娜瓦是谁');self.client.knowledge.writer.jobs.join()
        self.client.knowledge.public_cache.clock=lambda:time.time()+30*86400
        self.search.search.reset_mock()
        self.assertEqual(self.client.group_chat('month-old','若娜瓦是谁')['rag']['status'],'hit')
        self.search.search.assert_not_called()
        self.client.knowledge.public_cache.clock=lambda:time.time()+181*86400
        self.search.search.reset_mock();self.client.group_chat('expired','若娜瓦是谁')
        self.search.search.assert_called_once()
        self.search.search.reset_mock();self.client.group_chat('other','莫娜是谁')
        self.search.search.assert_called_once()
    def test_clear_invalidates_pending_read_your_writes_and_durable_facts(self):
        self.client.group_chat('first','若娜瓦是谁');self.client.knowledge.writer.jobs.join()
        removed=self.client.rag_clear();self.assertGreater(removed['deleted_chunks'],0)
        self.search.search.reset_mock();self.client.group_chat('next','若娜瓦是谁')
        self.search.search.assert_called_once()
    def test_same_persons_different_plot_facet_searches_instead_of_reusing_a_role_answer(self):
        body=self.public.replace('若娜瓦','莱茵多特')
        self.search.search.return_value={'status':'ok','results':[{'title':'莱茵多特剧情来源','url':'https://example.org/plot','snippet':body[:100],'content':body}]}
        self.client.group_chat('first','莱茵多特最新剧情有什么作用');self.client.knowledge.writer.jobs.join()
        self.search.search.reset_mock()
        self.client.group_chat('next','莱茵多特最新剧情中的人物关系是什么')
        self.search.search.assert_called_once()
    def test_failed_background_write_is_not_reported_as_pending_or_persisted_hit(self):
        from unittest.mock import patch
        with patch.object(self.client.knowledge.store,'upsert',side_effect=ValueError('fixture storage failure')):
            self.client.group_chat('first','若娜瓦是谁');self.client.knowledge.writer.jobs.join()
        self.assertEqual(self.client.rag_status()['writer']['failed_updates'],1)
        self.search.search.reset_mock()
        result=self.client.group_chat('next','若娜瓦是谁')
        self.search.search.assert_called_once();self.assertNotEqual(result['rag']['status'],'hit')

    def test_fresh_latest_plot_is_reused_but_forced_refresh_is_not(self):
        body=self.public.replace('若娜瓦','莱茵多特')+'仅描述合成剧情中的角色作用，不包含真实游戏情报。'
        self.search.search.return_value={'status':'ok','results':[{'title':'莱茵多特剧情来源','url':'https://example.org/plot','snippet':body[:100],'content':body}]}
        self.client.group_chat('first','莱茵多特在最新剧情中的作用是什么');self.client.knowledge.writer.jobs.join()
        self.search.search.reset_mock()
        hit=self.client.group_chat('next','莱茵多特最新剧情有什么作用？')
        self.search.search.assert_not_called();self.assertEqual(hit['rag']['status'],'hit')
        offline=self.client.group_chat('offline','不要联网，莱茵多特最新剧情有什么作用？')
        self.search.search.assert_not_called();self.assertEqual(offline['rag']['status'],'hit')
        self.client.knowledge.public_cache.clock=lambda:time.time()+41*86400
        self.assertEqual(self.client.group_chat('five-weeks','莱茵多特最新剧情有什么作用？')['rag']['status'],'hit')
        self.search.search.assert_not_called()
        self.client.knowledge.public_cache.clock=lambda:time.time()+43*86400
        self.client.group_chat('expired','莱茵多特最新剧情有什么作用？')
        self.search.search.assert_called_once()

if __name__=='__main__':unittest.main()
