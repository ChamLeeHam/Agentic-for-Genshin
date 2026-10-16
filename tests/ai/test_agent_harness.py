"""Exercise actual LangGraph middleware with offline transports and concurrent owners."""
from tests.paths import REPO_ROOT
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json, tempfile, threading, unittest
from unittest.mock import Mock, patch
from langchain_core.messages import HumanMessage,AIMessage,ToolMessage
from langchain_core.tools import tool
from genshin_assistant.ai.context import RunScope,owner_key,AgentError,RUN_SCOPE,RUN_AUTH_GUARD,PermissionChanged
from genshin_assistant.ai.harness import RunManager,RunLimits,bounded_context
from genshin_assistant.tools.registry import ToolRegistry
from genshin_assistant.ai.agent import HarnessAgent
from genshin_assistant.ai.client import LLMClient,LLMError
import tests.ai.test_llm_api as fixture
import tests.bot.test_qq_bot as qq
from tests.ai.test_llm_agent import tool_response


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=REPO_ROOT/'tmp');self.root=Path(self.temp.name)
        self.http=Mock();self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.http.post.return_value=fixture.response('answer')
        self.client=LLMClient(self.root,lambda:self.http)
        self.client.configure({**fixture.CONFIG,'group_enabled':True,'web_enabled':True})
        self.search=Mock();self.search.search.return_value={'status':'ok','results':[{'title':'title','url':'https://example.org/source','snippet':'snippet'}]}
        self.client.agent=HarnessAgent(self.search,RunManager(self.root/'journal'))
    def tearDown(self):self.client.close();self.temp.cleanup()

    def test_unique_runs_share_only_the_owners_session_and_never_send_identity(self):
        first=self.client.group_chat('private-member-A','private-question')
        again=self.client.group_chat('private-member-A','followup')
        other=self.client.group_chat('private-member-B','question-B')
        records=self.client.runs()['recent']
        self.assertEqual(len({r['run_id'] for r in records}),3)
        self.assertEqual(records[0]['session_hash'],records[1]['session_hash'])
        self.assertNotEqual(records[0]['owner'],records[2]['owner'])
        sent=json.dumps(self.http.post.call_args.kwargs['json'])
        for item in (first['run_id'],first['session_id'],'private-member-A',owner_key('private-member-A')):self.assertNotIn(item,sent)
        raw=(self.root/'journal'/'运行摘要.json').read_text('utf-8')
        for item in ('private-question','private-member-A',first['session_id'],fixture.KEY,'snippet'):self.assertNotIn(item,raw)
        self.assertTrue(first['harness']);self.assertFalse(first['usage_complete'])
        self.assertIsNone(RUN_SCOPE.get());self.assertFalse(self.client.runs()['active'])

    def test_cancelling_one_member_does_not_cancel_another_or_commit_partial_history(self):
        entered=threading.Barrier(3);release=threading.Event()
        def answer(*args,**kwargs):entered.wait(5);release.wait(5);return fixture.response('ok')
        self.http.post.side_effect=answer
        with ThreadPoolExecutor(2) as pool:
            a=pool.submit(self.client.group_chat,'A','private-A');b=pool.submit(self.client.group_chat,'B','private-B')
            try:
                entered.wait(5)
                self.assertEqual(len(self.client.runs()['active']),2)
                self.assertEqual(self.client.cancel_group('A')['cancelled'],1)
                self.assertEqual(self.client.cancel_group('C')['cancelled'],0)
            finally:release.set()
            with self.assertRaisesRegex(LLMError,'取消'):a.result(5)
            self.assertEqual(b.result(5)['text'],'ok')
        self.assertEqual(self.client.group_session('A')['turns'],0)
        self.assertEqual(self.client.group_session('B')['turns'],1)
        self.assertEqual({r['status'] for r in self.client.runs()['recent']},{'cancelled','succeeded'})

    def test_config_change_during_final_response_prevents_old_answer_commit(self):
        def answer(*args,**kwargs):
            self.client.configure({**fixture.CONFIG,'model':'new','group_enabled':True})
            return fixture.response('old answer')
        self.http.post.side_effect=answer
        with self.assertRaisesRegex(LLMError,'配置已改变'):self.client.group_chat('A','hi')
        self.assertFalse(self.client.sessions.entries)
        self.assertEqual(self.client.runs()['recent'][-1]['status'],'config_changed')
        self.assertFalse(self.client.runs()['active'])

    def test_revoked_group_permission_stops_tool_and_history_commit(self):
        allowed=[True]
        def guard():
            if not allowed[0]:raise PermissionChanged('群权限已改变。')
        def answer(*args,**kwargs):allowed[0]=False;return tool_response()
        self.http.post.side_effect=answer
        token=RUN_AUTH_GUARD.set(guard)
        try:
            with self.assertRaisesRegex(LLMError,'群权限'):self.client.group_chat('A','q')
        finally:RUN_AUTH_GUARD.reset(token)
        self.search.search.assert_not_called();self.assertEqual(self.client.group_session('A')['turns'],0)
        self.assertEqual(self.client.runs()['recent'][-1]['status'],'permission_changed')

    def test_final_call_cannot_execute_hallucinated_tool(self):
        self.client.agent.limits=RunLimits(model_calls=1)
        self.http.post.return_value=tool_response()
        with self.assertRaisesRegex(LLMError,'执行上限'):self.client.group_chat('A','q')
        self.search.search.assert_not_called();self.http.post.assert_called_once()

    def test_duplicate_tool_id_is_reused_without_another_external_request(self):
        self.http.post.side_effect=[tool_response(),tool_response(),fixture.response('done')]
        result=self.client.group_chat('A','q')
        self.search.search.assert_called_once();self.assertEqual(result['web_queries'],1)
        self.assertIn('tool_reused',[e['kind'] for e in self.client.runs()['recent'][-1]['events']])

    def test_reported_usage_is_recorded_and_missing_usage_is_not_guessed(self):
        self.http.post.return_value=qq.Response({'choices':[{'message':{'content':'answer'},'finish_reason':'stop'}],
                                              'usage':{'prompt_tokens':21,'completion_tokens':7,'total_tokens':28}})
        result=self.client.group_chat('A','q')
        self.assertEqual(result['reported_tokens'],28);self.assertTrue(result['usage_complete'])
        self.assertEqual(self.client.runs()['recent'][-1]['reported_tokens'],28)

    def test_input_budget_rejects_request_before_transport(self):
        self.client.agent.limits=RunLimits(total_input_chars=1)
        with self.assertRaisesRegex(LLMError,'预算'):self.client.group_chat('A','q')
        self.http.post.assert_not_called();self.assertEqual(self.client.runs()['recent'][-1]['status'],'budget_exceeded')

    def test_token_budget_stops_next_model_call(self):
        response=tool_response();body=json.loads(response.content)
        body['usage']={'prompt_tokens':20,'completion_tokens':10,'total_tokens':30}
        self.http.post.return_value=qq.Response(body)
        self.client.agent.limits=RunLimits(total_reported_tokens=10)
        with self.assertRaisesRegex(LLMError,'预算'):self.client.group_chat('A','q')
        self.http.post.assert_called_once()

    def test_untrusted_results_are_bounded_and_private_or_secret_sources_removed(self):
        self.search.search.return_value={'status':'ok','results':[
            {'title':'private','url':'file:///D:/private','snippet':'bad'},
            {'title':fixture.KEY,'url':'https://example.org/key','snippet':'bad'},
            {'title':'valid','url':'https://example.org/ok','snippet':'x'*100000}]}
        self.http.post.side_effect=[tool_response(),fixture.response('answer')]
        result=self.client.group_chat('A','q')
        self.assertEqual([r['url'] for r in result['sources']],['https://example.org/ok'])
        tool_msg=next(r for r in self.http.post.call_args.kwargs['json']['messages'] if r['role']=='tool')
        self.assertLess(len(tool_msg['content']),2000);self.assertNotIn(fixture.KEY,tool_msg['content'])

    def test_journal_write_failure_cannot_retry_paid_call(self):
        with patch.object(Path,'write_text',side_effect=OSError('disk full')):
            result=self.client.group_chat('A','q')
        self.assertEqual(result['text'],'answer');self.http.post.assert_called_once()

    def test_record_retention_is_bounded(self):
        self.client.agent.manager=RunManager(retain=2)
        for i in range(4):self.client.group_chat('A',str(i))
        self.assertEqual(len(self.client.runs()['recent']),2)

    def test_invalid_desktop_session_identity_is_rejected_before_model(self):
        with self.assertRaisesRegex(LLMError,'会话标识'):self.client.chat([{'role':'user','content':'q'}],session_id='someone-else')
        self.http.post.assert_not_called()

    def test_context_trimming_preserves_current_complete_tool_chain(self):
        old=[HumanMessage('old'*50),AIMessage('old answer')]
        current=[HumanMessage('q'),AIMessage('',tool_calls=[{'id':'call','name':'web_search','args':{'query':'q'}}]),ToolMessage('result',tool_call_id='call')]
        trimmed,count=bounded_context(old+current,150)
        self.assertEqual(trimmed,current);self.assertEqual(count,1)
        with self.assertRaisesRegex(AgentError,'上下文预算'):bounded_context(current,1)

    def test_write_tool_cannot_be_registered(self):
        @tool
        def write_table()->str:
            """Write private data."""
            raise AssertionError('must not run')
        with self.assertRaisesRegex(AgentError,'只读'):ToolRegistry().register(write_table,readonly=False)


if __name__=='__main__':unittest.main()
