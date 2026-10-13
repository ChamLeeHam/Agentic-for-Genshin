"""Search/account evidence followed by exactly one final organizing model."""
import json,threading,unittest,requests
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from genshin_assistant.ai.client import LLMError
from genshin_assistant.ai.harness import RunLimits
from genshin_assistant.ai.journal import validate
from genshin_assistant.tools.providers.search import SearchError
from tests.ai.test_agent_pipeline import intent
from tests.tools.test_bilibili_accounts import fixture as account_fixture
from tests.bot.test_qq_bot import Response
import tests.ai.test_agent_harness as fixture
import tests.ai.test_llm_api as api


class DirectResearchTests(unittest.TestCase):
    def setUp(self):
        fixture.HarnessTests.setUp(self)
        self.client.configure({**self.client.config,'multi_agent_enabled':True,'intent_model':'unused-intent',
            'review_model':'chosen-organizer','format_model':'unused-layout','review_mode':'all','output_tokens':4096})
        self.client.agent.reader=Mock();self.client.agent.reader.enrich.side_effect=lambda rows,**kw:rows
        self.http.post.return_value=api.response('结论：资料给出的具体方案。[S1]\n\n缺口：资料未提及某项细节。')
    def tearDown(self):fixture.HarnessTests.tearDown(self)
    def record(self,models=1,tools=1):
        row=self.client.runs()['requests']['recent'][-1];validate([row],True,True,True)
        self.assertEqual(row['route']['path'],'research')
        self.assertEqual(row['usage']['model_calls'],models);self.assertEqual(row['usage']['tool_calls'],tools)
        for stage in ('answer','format'):self.assertEqual(row['usage']['stages'][stage]['model_calls'],0)
        self.assertEqual(row['route']['stage_limits']['format'],0)
        self.assertLessEqual(models,row['route']['model_calls']);self.assertLessEqual(tools,row['route']['tool_calls'])
        for value in ('PRIVATE',api.KEY,'chosen-organizer'):self.assertNotIn(value,json.dumps(row))
        return row
    def test_explicit_search_uses_only_organizer_even_with_all_roles_configured(self):
        result=self.client.group_chat('A','联网查一下公开主题')
        self.http.post.assert_called_once();self.search.search.assert_called_once()
        body=self.http.post.call_args.kwargs['json']
        self.assertEqual(body['model'],'chosen-organizer');self.assertEqual(body['max_tokens'],4096);self.assertNotIn('tools',body)
        payload=json.loads(body['messages'][-1]['content'])
        self.assertEqual(payload['draft'],'');self.assertEqual(payload['task'],'search_results');self.assertTrue(payload['evidence'])
        self.assertEqual(result['stage_calls'],{'organize':1});self.assertEqual(result['format_status'],'program')
        self.assertIn('具体方案',result['text']);self.assertIn('参考来源',result['text']);self.record()
    def test_search_and_article_read_finish_before_final_generation(self):
        order=[]
        def search(*a,**kw):order.append('search');return {'status':'ok','results':[{'title':'资料','url':'https://example.org/source','snippet':'固定摘要'}]}
        def read(rows,**kw):order.append('article');return [{**rows[0],'content':'固定正文：武器甲，队伍甲乙丙丁。','content_notice':'文字节选，未读取视频'}]
        def complete(*a,**kw):
            order.append('organize');payload=json.loads(kw['json']['messages'][-1]['content'])
            self.assertIn('队伍甲乙丙丁',payload['evidence'][0]['content']);self.assertIn('未读取视频',payload['evidence'][0]['content_notice'])
            return api.response('结论：武器甲，队伍甲乙丙丁。[S1]\n\n视频细节未读取。')
        self.search.search.side_effect=search;self.client.agent.reader.enrich.side_effect=read;self.http.post.side_effect=complete
        result=self.client.group_chat('A','查一下养成资料')
        self.assertEqual(order,['search','article','organize']);self.assertIn('队伍甲乙丙丁',result['text']);self.record()
    def test_excerpt_only_evidence_is_delivered_with_gap_and_actual_source(self):
        self.http.post.return_value=api.response('现有摘要支持这一点，细节本次结果未提及。[S1]')
        result=self.client.group_chat('A','联网查一下资料')
        payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
        self.assertEqual(payload['evidence'][0]['snippet'],'snippet');self.assertFalse(payload['evidence'][0].get('content'))
        self.assertIn('未提及',result['text']);self.assertEqual(result['sources'][0]['url'],'https://example.org/source');self.record()
    def test_empty_search_calls_no_model_and_commits_no_history(self):
        self.search.search.return_value={'status':'empty','results':[]}
        result=self.client.group_chat('A','联网查一下不存在的资料')
        self.http.post.assert_not_called();self.client.agent.reader.enrich.assert_not_called()
        self.assertFalse(result['commit_allowed']);self.assertEqual(result['turns'],0);self.assertEqual(result['sources'],[])
        self.assertEqual(self.record(0)['failures'][-1]['category'],'tool_insufficient')
    def test_search_timeout_does_not_retry_or_generate_a_guess(self):
        self.search.search.side_effect=SearchError('PRIVATE SEARCH','search_timeout')
        result=self.client.group_chat('A','联网查一下资料')
        self.search.search.assert_called_once();self.http.post.assert_not_called();self.assertFalse(result['commit_allowed'])
        self.assertNotIn('PRIVATE',result['text']);self.assertEqual(self.record(0)['failures'][-1]['category'],'tool_timeout')
    def test_final_model_failure_returns_text_without_second_generation(self):
        self.http.post.return_value=Response({},status=429)
        result=self.client.group_chat('A','联网查一下資料')
        self.http.post.assert_called_once();self.assertFalse(result['commit_allowed']);self.assertEqual(result['turns'],0)
        self.assertEqual(self.record()['failures'][-1]['category'],'rate_limit')
    def test_final_model_timeout_retains_tool_and_one_failed_attempt(self):
        self.http.post.side_effect=requests.ReadTimeout('PRIVATE MODEL')
        result=self.client.group_chat('A','联网查一下資料')
        self.http.post.assert_called_once();self.assertIn('超时',result['text']);self.assertNotIn('PRIVATE',result['text'])
        self.assertEqual(self.record()['failures'][-1]['category'],'read_timeout')
    def test_truncated_final_answer_is_preserved_with_notice_and_sources(self):
        self.http.post.return_value=Response({'choices':[{'message':{'content':'资料支持的部分结论。[S1]'},'finish_reason':'length'}]})
        result=self.client.group_chat('A','联网查一下资料')
        self.assertTrue(result['truncated']);self.assertTrue(result['commit_allowed']);self.assertIn('部分结论',result['text'])
        self.assertIn('输出上限',result['text']);self.assertIn('参考来源',result['text']);self.record()
    def test_ambiguous_classifier_is_counted_separately_from_one_final_answer(self):
        self.http.post.side_effect=[intent('research'),api.response('资料结论[S1]')]
        result=self.client.group_chat('A','那个账号呢')
        self.assertEqual(result['stage_calls'],{'intent':1,'organize':1})
        row=self.record(2);self.assertEqual(row['route']['model_calls'],2)
        self.assertEqual(row['usage']['stages']['organize']['model_calls'],1)
    def bind_account(self,recent='ok'):
        self.client.agent.bilibili=Mock();self.client.agent.bilibili.query.return_value=account_fixture(recent=recent)
    def test_explicit_uid_reads_public_account_without_search_or_planning(self):
        self.bind_account()
        result=self.client.group_chat('A','B站 UID 123 当前直播什么')
        self.client.agent.bilibili.query.assert_called_once();self.search.search.assert_not_called();self.http.post.assert_called_once()
        payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
        self.assertIn('原神',json.dumps(payload['evidence'],ensure_ascii=False));self.assertEqual(result['stage_calls'],{'organize':1});self.record()
    def test_bound_account_followup_supplements_missing_history_within_two_tools(self):
        self.bind_account('unavailable');self.client.group_chat('A','B站 UID 123 当前直播什么')
        self.client.agent.bilibili.query.reset_mock();self.search.search.reset_mock();self.http.post.reset_mock()
        self.client.group_chat('A','他一般直播什么')
        self.assertEqual(self.client.agent.bilibili.query.call_args.args[0],'123')
        self.search.search.assert_called_once();self.assertIn('UID 123',self.search.search.call_args.args[0]);self.http.post.assert_called_once();self.record(tools=2)
    def test_registered_tools_disabled_by_offline_request(self):
        self.http.post.side_effect=[api.response('已有知识说明'),api.response('离线整理'),
            api.response(json.dumps({'blocks':[{'id':'B1','kind':'paragraph'}]}))]
        result=self.client.group_chat('A','不要联网，解释最新养成攻略')
        self.search.search.assert_not_called();self.client.agent.reader.enrich.assert_not_called()
        self.assertEqual(result['route']['path'],'knowledge');self.assertEqual(result['usage']['tool_calls'],0)
    def test_disabled_web_does_not_pay_for_planning_or_organization(self):
        self.client.configure({**self.client.config,'web_enabled':False})
        result=self.client.group_chat('A','联网查一下资料')
        self.assertFalse(result['commit_allowed']);self.http.post.assert_not_called();self.search.search.assert_not_called();self.record(0,0)
    def test_cancellation_after_search_prevents_final_model_and_history(self):
        def search(*a,**kw):self.client.cancel_group('A');return {'status':'ok','results':[]}
        self.search.search.side_effect=search
        with self.assertRaisesRegex(LLMError,'取消'):self.client.group_chat('A','联网查一下资料')
        self.http.post.assert_not_called();self.assertEqual(self.client.group_session('A')['turns'],0);self.record(0)
    def test_config_change_during_final_model_invalidates_result(self):
        def changed(*a,**kw):self.client.configure({**self.client.config,'review_model':'changed'});return api.response('PRIVATE旧配置答案')
        self.http.post.side_effect=changed
        with self.assertRaisesRegex(LLMError,'配置已改变'):self.client.group_chat('A','联网查一下资料')
        self.assertEqual(self.client.group_session('A')['turns'],0);self.http.post.assert_called_once();self.record()
    def test_parallel_queries_keep_evidence_and_one_generation_per_owner(self):
        barrier=threading.Barrier(2);payloads=[]
        def search(query,*a,**kw):return {'status':'ok','results':[{'title':query,'url':'https://example.org/source','snippet':query}]}
        def complete(*a,**kw):
            payload=json.loads(kw['json']['messages'][-1]['content']);payloads.append(payload);barrier.wait(5)
            return api.response(payload['question']+'结论[S1]')
        self.search.search.side_effect=search;self.http.post.side_effect=complete
        with ThreadPoolExecutor(2) as pool:
            a=pool.submit(self.client.group_chat,'A','联网查一下 PRIVATE-A');b=pool.submit(self.client.group_chat,'B','联网查一下 PRIVATE-B')
            a.result(8);b.result(8)
        for payload in payloads:
            foreign='PRIVATE-B' if 'PRIVATE-A' in payload['question'] else 'PRIVATE-A'
            self.assertNotIn(foreign,json.dumps(payload));self.assertEqual(payload['draft'],'')
        self.assertEqual(self.http.post.call_count,2);self.assertEqual(self.search.search.call_count,2)
        rows=self.client.runs()['requests']['recent'];validate(rows,True,True,True)
        self.assertTrue(all(row['usage']['model_calls']==1 for row in rows));self.record()
    def test_custom_one_model_budget_is_enough_even_with_layout_configured(self):
        self.client.agent.pipeline_limits=RunLimits(model_calls=1,tool_calls=1)
        result=self.client.group_chat('A','联网查一下资料')
        self.assertTrue(result['commit_allowed']);self.assertEqual(result['route']['model_calls'],1);self.http.post.assert_called_once();self.record()


if __name__=='__main__':unittest.main()
