"""Jev must classify routes, never RAG's incompatible structured subtasks."""
import json,unittest
from genshin_assistant.ai.rag.service import eligible
import tests.ai.test_rag as rag_fixture
from tests.ai.test_llm_api import response
from tests.ai.test_jev_intent import jev

class JevRagTaskTests(unittest.TestCase):
    def setUp(self):
        rag_fixture.RagIntegrationTests.setUp(self)
        self.client.configure({**self.client.config,'intent_provider':'jev','jev_api_key':'fixture-jev-key'})
    def tearDown(self):rag_fixture.RagIntegrationTests.tearDown(self)
    def journal(self):return rag_fixture.RagIntegrationTests.journal(self)
    def assert_main_endpoint(self):
        self.assertTrue(self.http.post.call_args_list)
        for call in self.http.post.call_args_list:
            self.assertTrue(call.args[0].endswith('/chat/completions'))
            self.assertEqual(call.kwargs['json']['model'],self.client.config['model'])
    def test_rag_miss_keyword_generation_uses_main_model(self):
        self.store.has_guides.return_value=False;self.store.known_topics.return_value={}
        self.http.post.side_effect=[response('{"query":"原神 元素反应 机制"}'),response('根据资料回答。[S1]')]
        result=self.client.chat([{'role':'user','content':'怎么理解原神的元素反应？'}])
        self.assertEqual(result['model_calls'],2);self.assertEqual(result['web_queries'],1)
        self.assertNotIn('未能提取',result['text']);self.assert_main_endpoint()
    def test_rag_followup_sufficiency_check_uses_main_model(self):
        rag_fixture.RagIntegrationTests.test_followup_sufficient_cache_never_searches(self);self.assert_main_endpoint()
    def test_rag_gap_check_and_answer_use_main_model(self):
        rag_fixture.RagIntegrationTests.test_followup_cache_gap_searches_checked_query_before_answering(self);self.assert_main_endpoint()
    def test_rag_identity_resolution_uses_main_model(self):
        rag_fixture.RagIntegrationTests.test_identity_selection_uses_only_corpus_candidates_then_retrieves(self);self.assert_main_endpoint()
    def test_rag_hit_does_not_use_jev(self):
        rag_fixture.RagIntegrationTests.test_hit_uses_current_chat_model_once_and_no_search(self);self.assert_main_endpoint()
    def test_panel_analysis_is_not_public_guide_retrieval(self):
        self.assertFalse(eligible([{'role':'user','content':'帮我分析胡桃面板，给配装建议'}]))
        self.assertTrue(eligible([{'role':'user','content':'胡桃攻略'}]))
    def test_rag_enabled_does_not_steal_natural_business_classification(self):
        self.http.post.return_value=jev('game_sign')
        result=self.client.group_chat('member','原神今日的打卡麻烦替我完成')
        self.assertEqual(result['business_action'],'game_sign');self.assertEqual(result['model_calls'],1)
        self.assertTrue(self.http.post.call_args.args[0].endswith('/systemone'))
        self.client.agent.search.search.assert_not_called();self.store.query.assert_not_called()

if __name__=='__main__':unittest.main()
