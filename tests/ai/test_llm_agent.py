"""Real create_agent / LangGraph with simulated model HTTP and web search; no paid calls."""
from tests.paths import REPO_ROOT
from pathlib import Path
from unittest.mock import Mock,patch
from io import BytesIO
import base64
import copy,json,tempfile,threading,unittest
from concurrent.futures import ThreadPoolExecutor
from langgraph.graph.state import CompiledStateGraph
from langchain.agents import create_agent
from genshin_assistant.ai.agent import AgentRunner,CompatibleModel,AGENT_DEADLINE
from genshin_assistant.ai.client import LLMClient,LLMError
from genshin_assistant.tools.providers.search import PublicSearch,SearchError,public_link
from genshin_assistant.ai.vision import prepare_image
import tests.ai.test_llm_api as llm_fixture
import tests.bot.test_qq_bot as qq_fixture
import tests.ai.test_llm_vision as vision_fixture

HERE=REPO_ROOT

def tool_response(query='LangChain 官方',identity='call_one',name='web_search'):
    return qq_fixture.Response({'choices':[{'message':{'content':None,'tool_calls':[{'id':identity,'type':'function','function':{'name':name,'arguments':json.dumps({'query':query})}}]},'finish_reason':'tool_calls'}]})

class AgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name)
        self.http=Mock();self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.http.post.return_value=llm_fixture.response('测试回答')
        self.client=LLMClient(self.root,lambda:self.http);self.client.configure({**llm_fixture.CONFIG,'model':'GLM-5.3-Flash','group_enabled':True,'web_enabled':True})
        self.search=Mock();self.search.search.return_value={'status':'ok','results':[{'title':'官方文档','url':'https://docs.langchain.com/oss/python/langchain/agents','snippet':'Agent 文档'}]}
        self.client.agent=AgentRunner(self.search)
    def tearDown(self):self.tmp.cleanup()
    def test_actual_factory_returns_langgraph_and_direct_answer_avoids_search(self):
        compiled=[]
        def factory(*args,**kwargs):
            graph=create_agent(*args,**kwargs);compiled.append(graph);return graph
        with patch("genshin_assistant.ai.agent.create_agent",side_effect=factory):result=self.client.group_chat('A','你好')
        self.assertIsInstance(compiled[0],CompiledStateGraph);self.assertTrue(result['agent']);self.assertEqual(result['model_calls'],1)
        self.search.search.assert_not_called();self.assertIn('tools',self.http.post.call_args.kwargs['json'])
    def test_real_tool_roundtrip_sends_tool_message_then_final_answer_and_sources(self):
        self.http.post.side_effect=[tool_response(),llm_fixture.response('根据官方资料回答。')]
        result=self.client.group_chat('A','公开文档问题')
        self.search.search.assert_called_once();self.assertEqual(result['model_calls'],2);self.assertEqual(result['web_queries'],1)
        self.assertIn('参考来源',result['text']);self.assertIn('https://docs.langchain.com',result['text'])
        messages=self.http.post.call_args.kwargs['json']['messages'];tool=next(m for m in messages if m['role']=='tool')
        self.assertEqual(tool['tool_call_id'],'call_one');self.assertIn('Agent 文档',tool['content'])
        self.assertEqual(self.client.group_session('A')['turns'],1)
    def test_search_failure_is_explicit_and_not_retried(self):
        self.http.post.side_effect=[tool_response(),llm_fixture.response('暂不能核实实时资料。')];self.search.search.side_effect=SearchError('搜索失败')
        result=self.client.group_chat('A','查一下');self.search.search.assert_called_once()
        self.http.post.assert_not_called();self.assertFalse(result['commit_allowed']);self.assertEqual(result['sources'],[])
    def test_empty_search_cannot_silently_be_presented_as_verified_result(self):
        self.http.post.side_effect=[tool_response(),llm_fixture.response('给出一般说明。')];self.search.search.return_value={'status':'empty','results':[]}
        result=self.client.group_chat('A','查一下');self.assertIn('没搜到',result['text']);self.assertEqual(result['sources'],[])
        self.http.post.assert_not_called();self.assertFalse(result['commit_allowed'])
    def test_unknown_tool_is_not_executed_or_forwarded_to_search(self):
        self.http.post.side_effect=[tool_response(name='read_private_file'),llm_fixture.response('不能使用该工具。')]
        result=self.client.group_chat('A','query');self.search.search.assert_not_called();self.assertEqual(result['sources'],[])
    def test_invalid_tool_arguments_fail_without_search_or_retry(self):
        self.http.post.return_value=qq_fixture.Response({'choices':[{'message':{'content':None,'tool_calls':[{'id':'call_one','function':{'name':'web_search','arguments':'not json'}}]}}]})
        with self.assertRaisesRegex(LLMError,'工具调用格式'):self.client.group_chat('A','query')
        self.search.search.assert_not_called();self.http.post.assert_called_once()
    def test_disabling_search_keeps_real_agent_but_omits_tools_and_system_prompt(self):
        self.client.configure({**llm_fixture.CONFIG,'web_enabled':False})
        result=self.client.chat([{'role':'user','content':'hi'}]);body=self.http.post.call_args.kwargs['json']
        self.assertNotIn('tools',body);self.assertEqual(body['messages'],[{'role':'user','content':'hi'}]);self.assertTrue(result['agent'])
    def test_connection_test_never_exposes_tools_or_searches(self):
        self.client.test();self.assertNotIn('tools',self.http.post.call_args.kwargs['json']);self.search.search.assert_not_called();self.http.post.assert_called_once()
    def test_internal_failure_is_not_misreported_as_model_tool_incompatibility(self):
        with patch.object(self.client.agent,'invoke',side_effect=RuntimeError('private implementation details')) as invoke:
            with self.assertRaisesRegex(LLMError,'本机处理未完成') as caught:
                self.client.chat([{'role':'user','content':'你好'}])
        self.assertEqual(caught.exception.code,'backend_error')
        self.assertEqual(caught.exception.failure_category,'service_error')
        self.assertNotIn('工具调用能力',str(caught.exception))
        self.assertNotIn('private implementation details',str(caught.exception))
        invoke.assert_called_once();self.http.post.assert_not_called()
        self.client.chat([{'role':'user','content':'你好'}])
        self.http.post.assert_called_once()
    def test_single_agent_respects_per_request_no_web_without_changing_setting(self):
        result=self.client.group_chat('A','写圣遗物入门指南，不要联网')
        self.assertEqual(result['web_queries'],0);self.assertEqual(result['sources'],[])
        body=self.http.post.call_args.kwargs['json'];self.assertNotIn('tools',body)
        self.search.search.assert_not_called();self.assertTrue(self.client.snapshot()['web_enabled'])
        self.http.post.reset_mock();self.client.group_chat('A','现在可以联网了')
        self.search.search.assert_called_once();self.assertNotIn('tools',self.http.post.call_args.kwargs['json'])
    def test_run_limits_prevent_endless_tool_loop_or_fourth_paid_call(self):
        self.http.post.side_effect=lambda *a,**k:tool_response(identity='call_'+str(self.http.post.call_count))
        with self.assertRaisesRegex(LLMError,'执行上限'):self.client.group_chat('A','无限查询')
        self.assertEqual(self.http.post.call_count,3);self.assertEqual(self.search.search.call_count,2)
        self.assertEqual(self.client.group_session('A')['turns'],0)
    def test_expired_group_budget_cannot_start_any_model_or_search_request(self):
        token=AGENT_DEADLINE.set(1)
        try:
            with self.assertRaisesRegex(LLMError,'执行超时'):self.client.group_chat('A','question')
        finally:AGENT_DEADLINE.reset(token)
        self.http.post.assert_not_called();self.search.search.assert_not_called()
    def test_search_query_cannot_contain_model_api_key(self):
        self.http.post.side_effect=[tool_response(llm_fixture.KEY),llm_fixture.response('拒绝发出该搜索。')]
        result=self.client.group_chat('A','公开问题');self.search.search.assert_not_called();self.assertEqual(result['sources'],[])
        self.assertNotIn(llm_fixture.KEY,result['text'])
    def test_config_change_before_tool_stops_external_search_and_context_commit(self):
        def changed(*a,**k):
            self.client.configure({**llm_fixture.CONFIG,'web_enabled':False});return tool_response()
        self.http.post.side_effect=changed
        with self.assertRaisesRegex(LLMError,'配置已改变'):self.client.group_chat('A','公开问题')
        self.search.search.assert_not_called();self.assertFalse(self.client.sessions.entries)
    def test_images_pass_through_agent_and_followups_keep_only_owner_context(self):
        self.client.capabilities_configure({'model':'GLM-5.3-Flash','modes':{'vision':'enabled'}})
        image=prepare_image(vision_fixture.picture());self.client.group_chat_images('A','看图',[image]);first=copy.deepcopy(self.http.post.call_args.kwargs['json'])
        self.client.group_chat('B','乙的秘密');self.client.group_chat('A','继续刚才的图')
        current=self.http.post.call_args.kwargs['json'];self.assertEqual(next(m for m in first['messages'] if m['role']=='user')['content'][1],image)
        self.assertNotIn('乙的秘密',json.dumps(current,ensure_ascii=False));self.assertIn('image_url',json.dumps(current))
    def test_api_tools_error_has_helpful_hint_no_retry_and_no_server_body(self):
        self.http.post.return_value=qq_fixture.Response({'error':llm_fixture.KEY+' server-body'},status=400)
        with self.assertRaisesRegex(LLMError,'工具调用') as caught:self.client.group_chat('A','公开问题')
        self.assertNotIn(llm_fixture.KEY,str(caught.exception));self.assertNotIn('server-body',str(caught.exception));self.http.post.assert_called_once()
    def test_tracing_is_disabled_even_if_environment_requests_it(self):
        from langsmith.run_helpers import get_tracing_context
        contexts=[]
        def answer(*a,**k):contexts.append(get_tracing_context().get('enabled'));return llm_fixture.response('ok')
        self.http.post.side_effect=answer
        with patch.dict('os.environ',{'LANGSMITH_TRACING':'true','LANGCHAIN_TRACING_V2':'true'}):self.client.group_chat('A','hi')
        self.assertEqual(contexts,[False])
    def test_web_setting_persists_and_changing_it_clears_existing_context(self):
        self.client.group_chat('A','hi');self.client.configure({**llm_fixture.CONFIG,'remember':True,'web_enabled':False})
        self.assertFalse(self.client.sessions.entries);restored=LLMClient(self.root);self.assertFalse(restored.snapshot()['web_enabled']);self.assertTrue(restored.snapshot()['agent_enabled'])

if __name__=='__main__':unittest.main()
