"""Offline registration and per-request isolation, including real Agent binding."""
from concurrent.futures import ThreadPoolExecutor
import threading,unittest
from unittest.mock import Mock,patch
from langchain_core.tools import tool
from pydantic import ValidationError
from genshin_assistant.ai.context import AgentError,RunScope,owner_key
from genshin_assistant.ai.harness import RunManager
from genshin_assistant.tools.catalog import DEFAULT_TOOLS,ToolDefinition,build_registry
from genshin_assistant.tools.runtime import ToolRuntime
from genshin_assistant.tools.providers.bilibili import AccountTargets
from tests.ai import test_llm_agent as agent_fixture
from tests.ai import test_llm_api as model_fixture


class CatalogTests(unittest.TestCase):
    def runtime(self,owner='a',search=None):
        scope=RunScope('group',owner_key(owner),owner*32)
        run=RunManager().begin(scope,{'web_search','bilibili_account'})
        runtime=ToolRuntime(get_run=lambda:run,search=search or Mock(),bilibili=Mock(),account_targets=AccountTargets(),
                            scope=scope,question='原始问题',target_question='原始问题',
                            search_api_key='fixture-search-api-key',secrets=('fixture-model-secret',))
        return runtime,run
    def test_registration_is_offline_and_web_toggle_omits_web_factories(self):
        runtime,_=self.runtime();registry=build_registry(runtime,web_enabled=True)
        self.assertEqual(set(registry.tools),{'web_search','bilibili_account'})
        runtime.search.search.assert_not_called();runtime.bilibili.query.assert_not_called()
        self.assertFalse(build_registry(runtime,web_enabled=False).tools)
        factory=Mock(side_effect=AssertionError('disabled factory must not run'))
        self.assertFalse(build_registry(runtime,web_enabled=False,definitions=[ToolDefinition('off',factory)]).tools)
    def test_write_tool_is_rejected_before_factory_and_duplicate_name_is_rejected(self):
        runtime,_=self.runtime();factory=Mock()
        with self.assertRaisesRegex(AgentError,'只读'):build_registry(runtime,web_enabled=True,definitions=[ToolDefinition('write',factory,readonly=False)])
        factory.assert_not_called()
        with self.assertRaisesRegex(AgentError,'注册'):build_registry(runtime,web_enabled=True,definitions=[DEFAULT_TOOLS[0],DEFAULT_TOOLS[0]])
    def test_catalog_name_must_match_actual_tool_name(self):
        runtime,_=self.runtime()
        with self.assertRaisesRegex(AgentError,'名称'):build_registry(runtime,web_enabled=True,definitions=[ToolDefinition('wrong_name',DEFAULT_TOOLS[0].factory)])
    def test_runtime_is_not_a_model_argument_and_does_not_print_secrets(self):
        runtime,_=self.runtime();registry=build_registry(runtime,web_enabled=True)
        properties=registry.tools['web_search'].args_schema.model_json_schema()['properties']
        self.assertEqual(set(properties),{'query','max_results'})
        self.assertNotIn(runtime.search_api_key,repr(runtime));self.assertNotIn(runtime.secrets[0],repr(runtime))
        pending=ToolRuntime(lambda:None,Mock(),Mock(),AccountTargets(),runtime.scope,'q','q')
        with self.assertRaisesRegex(AgentError,'上下文'):pending.run
    def test_invalid_arguments_and_secret_query_do_not_call_provider(self):
        runtime,run=self.runtime();registry=build_registry(runtime,web_enabled=True)
        with self.assertRaises(ValidationError):registry.tools['web_search'].invoke({'query':'q','max_results':6})
        with self.assertRaises(ValidationError):registry.tools['bilibili_account'].invoke({'uid':123})
        result=registry.tools['web_search'].invoke({'query':'查 '+runtime.secrets[0]})
        self.assertEqual(result['status'],'failed');self.assertEqual(run.search_error_code,'search_secret')
        runtime.search.search.assert_not_called();runtime.bilibili.query.assert_not_called()
    def test_parallel_tools_keep_evidence_in_the_correct_request(self):
        barrier=threading.Barrier(2);search=Mock()
        def query(query,*_,**kwargs):
            barrier.wait(timeout=3)
            return {'status':'ok','results':[{'title':query,'url':'https://example.com/'+query,'snippet':query}]}
        search.search.side_effect=query
        contexts=[self.runtime(owner,search) for owner in ('a','b')]
        tools=[build_registry(runtime,web_enabled=True).tools['web_search'] for runtime,_ in contexts]
        with ThreadPoolExecutor(2) as pool:
            jobs=[pool.submit(value.invoke,{'query':owner}) for value,owner in zip(tools,('a','b'))]
            for job in jobs:self.assertEqual(job.result(timeout=5)['status'],'ok')
        self.assertEqual([r.evidence[0]['title'] for _,r in contexts],['a','b'])
        self.assertTrue(all(r.evidence[0]['id']=='S1' for _,r in contexts))
    def test_registered_factory_extends_real_agent_without_an_agent_code_edit(self):
        # Reuse only the setup/cleanup methods; do not import its TestCase into
        # discovery under another name, which would duplicate the old suite.
        fixture=agent_fixture.AgentTests('test_actual_factory_returns_langgraph_and_direct_answer_avoids_search')
        fixture.setUp()
        try:
            def create_echo(runtime):
                @tool('sample_info')
                def sample_info(query:str)->str:
                    """Return a local, read-only sample."""
                    runtime.run.check();return '本地示例：'+query
                return sample_info
            fixture.client.configure({**model_fixture.CONFIG,'group_enabled':True,'web_enabled':False})
            fixture.http.post.side_effect=[agent_fixture.tool_response(query='test',name='sample_info'),model_fixture.response('已使用本地工具。')]
            with patch('genshin_assistant.tools.catalog.DEFAULT_TOOLS',DEFAULT_TOOLS+(ToolDefinition('sample_info',create_echo,requires_web=False),)):
                result=fixture.client.group_chat('A','本地工具测试')
            self.assertEqual(result['model_calls'],2)
            self.assertEqual(fixture.client.runs()['recent'][-1]['tool_calls'],1)
            self.assertEqual(result['text'],'已使用本地工具。');fixture.search.search.assert_not_called()
            sent=fixture.http.post.call_args.kwargs['json']['messages']
            self.assertIn('本地示例：test',next(row['content'] for row in sent if row['role']=='tool'))
        finally:fixture.tearDown()


if __name__=='__main__':unittest.main()
