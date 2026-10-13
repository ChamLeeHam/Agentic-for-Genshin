"""Single-generation chat, history ownership, limits and failure behavior."""
import json,threading,unittest,requests
from concurrent.futures import ThreadPoolExecutor
from genshin_assistant.ai.client import LLMError
from genshin_assistant.ai.harness import RunLimits
from genshin_assistant.ai.journal import validate
import tests.ai.test_agent_harness as fixture
import tests.ai.test_llm_api as api
from tests.bot.test_qq_bot import Response


class SingleChatTests(unittest.TestCase):
    def setUp(self):
        fixture.HarnessTests.setUp(self)
        self.client.configure({**self.client.config,'multi_agent_enabled':True,'model':'chosen-main',
            'intent_model':'unused-intent','review_model':'unused-organizer','format_model':'unused-layout','review_mode':'all','output_tokens':4096})
    def tearDown(self):fixture.HarnessTests.tearDown(self)
    def check(self):
        record=self.client.runs()['requests']['recent'][-1];validate([record],True,True,True)
        self.assertEqual(record['route']['path'],'chat');self.assertEqual(record['route']['model_calls'],1)
        self.assertEqual(record['usage']['model_calls'],1);self.assertEqual(record['usage']['tool_calls'],0)
        self.assertEqual(record['usage']['stages']['intent']['model_calls'],0)
        self.assertEqual(record['usage']['stages']['organize']['model_calls'],0)
        self.assertEqual(record['usage']['stages']['format']['model_calls'],0)
        self.search.search.assert_not_called()
        for private in ('PRIVATE',api.KEY,'chosen-main'):self.assertNotIn(private,json.dumps(record))
        return record
    def test_main_model_and_output_limit_used_even_with_all_optional_roles(self):
        self.http.post.return_value=api.response('你好！')
        result=self.client.group_chat('A','你好')
        self.http.post.assert_called_once();body=self.http.post.call_args.kwargs['json']
        self.assertEqual(body['model'],'chosen-main');self.assertEqual(body['max_tokens'],4096);self.assertNotIn('tools',body)
        self.assertEqual(result['text'],'你好！');self.assertEqual(result['stage_calls'],{'answer':1})
        self.assertEqual(result['review_status'],'skipped');self.assertEqual(result['format_status'],'program');self.check()
    def test_unfamiliar_topics_reach_main_model_without_generic_block(self):
        for question in ('丝柯克双暴头','不认识的游戏梗XYZ','讲个笑话','写一首诗','今天有点累','继续聊我们的测试配队','我的测试主播是星星，记住它'):
            with self.subTest(question=question):
                self.http.post.reset_mock();self.http.post.return_value=api.response('具体回答或自然询问含义')
                result=self.client.group_chat(question,question)
                self.assertIn('自然询问',result['text']);self.http.post.assert_called_once();self.check()
    def test_same_owner_followup_contains_exact_question_and_answer(self):
        self.http.post.side_effect=[api.response('PRIVATE第一部分'),api.response('接着讲第二部分')]
        self.client.group_chat('A','PRIVATE背景');result=self.client.group_chat('A','继续')
        body=self.http.post.call_args.kwargs['json'];rows=body['messages']
        self.assertIn({'role':'user','content':'PRIVATE背景'},rows)
        self.assertIn({'role':'assistant','content':'PRIVATE第一部分'},rows)
        self.assertEqual(rows[-1]['content'],'继续');self.assertEqual(result['turns'],2);self.check()
    def test_other_owner_and_reset_do_not_reuse_private_history(self):
        self.client.group_chat('A','PRIVATE背景')
        self.client.group_chat('B','你好');self.assertNotIn('PRIVATE背景',json.dumps(self.http.post.call_args.kwargs['json']))
        self.client.group_session('A',reset=True)
        self.client.group_chat('A','你好');self.assertNotIn('PRIVATE背景',json.dumps(self.http.post.call_args.kwargs['json']));self.check()
    def test_concurrent_owners_have_one_independent_main_call(self):
        barrier=threading.Barrier(2);bodies=[]
        def answer(*a,**kw):
            bodies.append(kw['json']);barrier.wait(5);return api.response('各自回答')
        self.http.post.side_effect=answer
        with ThreadPoolExecutor(2) as pool:
            a=pool.submit(self.client.group_chat,'A','PRIVATE-A');b=pool.submit(self.client.group_chat,'B','PRIVATE-B')
            a.result(8);b.result(8)
        self.assertEqual(self.http.post.call_count,2)
        for body in bodies:self.assertFalse('PRIVATE-A' in json.dumps(body) and 'PRIVATE-B' in json.dumps(body))
        records=self.client.runs()['requests']['recent'];validate(records,True,True,True)
        self.assertEqual(len({record['owner'] for record in records}),2)
        self.assertTrue(all(record['usage']['model_calls']==1 for record in records));self.check()
    def test_model_not_found_returns_text_without_retry_or_history(self):
        self.http.post.return_value=Response({},status=404)
        result=self.client.group_chat('A','你好')
        self.assertFalse(result['commit_allowed']);self.assertEqual(result['turns'],0)
        self.assertIn('模型',result['text']);self.http.post.assert_called_once()
        self.assertEqual(self.check()['failures'][-1]['category'],'model_not_found')
    def test_read_timeout_returns_text_without_retry(self):
        self.http.post.side_effect=requests.ReadTimeout('PRIVATE ERROR')
        result=self.client.group_chat('A','今天有点累')
        self.assertFalse(result['commit_allowed']);self.assertIn('超时',result['text']);self.assertNotIn('PRIVATE',result['text'])
        self.http.post.assert_called_once();self.assertEqual(self.check()['failures'][-1]['category'],'read_timeout')
    def test_partial_output_preserved_with_output_limit_notice(self):
        self.http.post.return_value=Response({'choices':[{'message':{'content':'已经生成的部分内容'},'finish_reason':'length'}]})
        result=self.client.group_chat('A','讲个故事')
        self.assertTrue(result['truncated']);self.assertIn('已经生成',result['text']);self.assertIn('输出上限',result['text'])
        self.assertTrue(result['commit_allowed']);self.http.post.assert_called_once();self.check()
    def test_cancellation_during_answer_does_not_commit_and_releases_slot(self):
        def cancel(*a,**kw):self.client.cancel_group('A');return api.response('PRIVATE取消后的内容')
        self.http.post.side_effect=cancel
        with self.assertRaisesRegex(LLMError,'取消'):self.client.group_chat('A','你好')
        self.assertEqual(self.client.group_session('A')['turns'],0);self.check()
        self.http.post.side_effect=None;self.http.post.return_value=api.response('正常回答')
        self.assertEqual(self.client.group_chat('B','你好')['text'],'正常回答')
    def test_configuration_change_invalidates_answer_before_commit(self):
        def changed(*a,**kw):self.client.configure({**self.client.config,'model':'changed-model'});return api.response('旧配置回答')
        self.http.post.side_effect=changed
        with self.assertRaisesRegex(LLMError,'配置已改变'):self.client.group_chat('A','你好')
        self.assertEqual(self.client.group_session('A')['turns'],0);self.http.post.assert_called_once();self.check()
    def test_offline_casual_chat_still_has_only_one_main_call(self):
        self.http.post.return_value=api.response('离线讲个笑话')
        result=self.client.group_chat('A','不要联网，讲个笑话')
        self.assertEqual(result['route']['reason'],'offline');self.http.post.assert_called_once();self.check()
    def test_code_and_table_text_unchanged_by_program_layout(self):
        text='标题\n\n```python\nx = 42\n```\n\n|列|值|\n|---|---|\n|a|42|'
        self.http.post.return_value=api.response(text)
        self.assertEqual(self.client.group_chat('A','聊聊这些内容')['text'],text);self.http.post.assert_called_once();self.check()
    def test_lower_zero_budget_stops_before_transport(self):
        self.client.agent.pipeline_limits=RunLimits(model_calls=0)
        with self.assertRaisesRegex(LLMError,'执行上限'):self.client.group_chat('A','你好')
        self.http.post.assert_not_called();record=self.client.runs()['requests']['recent'][-1]
        self.assertEqual(record['route']['model_calls'],0);self.assertEqual(record['usage']['model_calls'],0)
    def test_fresh_vague_prompt_asks_without_model_and_followup_uses_one(self):
        result=self.client.group_chat('A','那个');self.http.post.assert_not_called();self.assertEqual(result['route']['path'],'clarify')
        self.client.group_session('A',reset=True);self.http.post.return_value=api.response('具体回答')
        self.client.group_chat('A','聊聊原神');self.http.post.reset_mock()
        self.client.group_chat('A','那个呢');self.http.post.assert_called_once();self.check()


if __name__=='__main__':unittest.main()
