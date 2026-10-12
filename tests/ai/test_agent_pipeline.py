"""Actual outer LangGraph/create_agent; offline model and search transports only."""
import json,threading,unittest,requests
from concurrent.futures import ThreadPoolExecutor
from langchain_core.messages import AIMessage
from genshin_assistant.ai.harness import RunLimits
from genshin_assistant.ai.pipeline import IntentDecision,LayoutPlan,StageOutputError,parse_stage,split_blocks,apply_layout
from genshin_assistant.ai.client import LLMClient,LLMError
import tests.ai.test_agent_harness as harness_fixture
import tests.ai.test_llm_api as fixture
from tests.ai.test_llm_agent import tool_response
from tests.bot.test_qq_bot import Response

def structured(value):return fixture.response(json.dumps(value,ensure_ascii=False))
def intent(name='answer'):return structured({'intent':name,'confidence':.9})

class PipelineTests(unittest.TestCase):
    def setUp(self):
        harness_fixture.HarnessTests.setUp(self)
        self.client.configure({**fixture.CONFIG,'group_enabled':True,'web_enabled':True,'multi_agent_enabled':True,
                               'intent_model':'small-intent','review_model':'organizer','format_model':''})
    def tearDown(self):harness_fixture.HarnessTests.tearDown(self)

    def test_chat_short_path(self):
        self.http.post.side_effect=[intent('chat'),fixture.response('你好')]
        result=self.client.group_chat('A','你好')
        self.assertEqual(result['stage_calls'],{'intent':1,'answer':1});self.assertEqual(result['text'],'你好')
        self.assertEqual(result['review_status'],'skipped');self.search.search.assert_not_called()

    def test_knowledge_organizer_outputs_plain_text(self):
        self.http.post.side_effect=[intent(),fixture.response('草稿'),fixture.response('整理后的说明')]
        result=self.client.group_chat('A','解释原理')
        self.assertEqual(result['text'],'整理后的说明');self.assertEqual(result['review_status'],'organized')
        self.assertEqual(self.http.post.call_args.kwargs['json']['model'],'organizer')
        payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
        self.assertEqual(payload['draft'],'草稿');self.assertEqual(payload['task'],'answer')
        self.assertTrue(result['commit_allowed']);self.assertEqual(result['turns'],1)
    def test_previous_image_does_not_override_current_business_request(self):
        from tests.ai.test_llm_vision import picture
        from genshin_assistant.ai.vision import prepare_image
        self.client.configure({**self.client.config,'vision_mode':'enabled'})
        self.http.post.side_effect=[intent('answer'),fixture.response('图片描述')]
        self.client.group_chat_images('A','描述图片',[prepare_image(picture())])
        self.http.post.reset_mock();self.http.post.side_effect=[intent('business')]
        result=self.client.group_chat('A','帮我执行游戏签到')
        self.assertEqual(result['intent'],'business');self.assertIn('明确群指令',result['text'])
        self.assertEqual(result['stage_calls'],{'intent':1})
        payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
        self.assertFalse(payload['has_images']);self.search.search.assert_not_called()
    def bind_bilibili_fixture(self,recent='ok'):
        from unittest.mock import Mock
        from tests.tools.test_bilibili_accounts import fixture as account_fixture
        self.client.agent.bilibili=Mock()
        self.client.agent.bilibili.query.return_value=account_fixture(recent=recent)
        self.search.search.return_value={'status':'ok','results':[{'title':'星星个人主页','url':'https://space.bilibili.com/123','snippet':'哔哩哔哩星星的个人空间'}]}
        self.http.post.return_value=fixture.response('当前分区是原神；不能把当前分区当作长期习惯[S2]。')
    def test_bilibili_lookup_then_followup_uses_bound_uid_without_planning_model(self):
        self.bind_bilibili_fixture()
        first=self.client.group_chat('A','b站的星星')
        self.assertEqual(first['stage_calls'],{'organize':1});self.assertEqual(first['web_queries'],1)
        self.assertEqual(self.client.runs()['recent'][-1]['stage_tool_calls'],{'research':2})
        self.search.reset_mock();self.http.post.reset_mock();self.client.agent.bilibili.query.reset_mock()
        result=self.client.group_chat('A','他一般直播什么')
        self.search.search.assert_not_called();self.client.agent.bilibili.query.assert_called_once()
        self.assertEqual(self.client.agent.bilibili.query.call_args.args[0],'123')
        self.assertEqual(result['stage_calls'],{'organize':1});self.assertEqual(result['web_queries'],0)
        payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
        self.assertIn('原神',json.dumps(payload['evidence'],ensure_ascii=False));self.assertTrue(result['commit_allowed'])
    def test_bilibili_target_does_not_cross_members_or_override_new_account_name(self):
        self.bind_bilibili_fixture();self.client.group_chat('A','b站的星星')
        self.client.agent.bilibili.query.reset_mock();self.search.reset_mock()
        self.http.post.side_effect=[intent('clarify'),fixture.response('你指哪位主播？')]
        self.client.group_chat('B','他一般直播什么');self.client.agent.bilibili.query.assert_not_called()
        self.http.post.side_effect=None;self.search.search.return_value={'status':'empty','results':[]}
        self.client.group_chat('A','b站的月亮');self.client.agent.bilibili.query.assert_not_called()
    def test_public_uid_live_query_needs_no_search_key(self):
        self.bind_bilibili_fixture();self.client.configure({**self.client.config,'search_api_key':'','search_clear_key':True})
        result=self.client.group_chat('A','B站 UID 123 当前直播什么')
        self.search.search.assert_not_called();self.assertEqual(result['stage_calls'],{'organize':1})
        self.assertTrue(result['commit_allowed']);self.assertEqual(result['web_queries'],0)
    def test_unavailable_recent_posts_get_one_topic_specific_supplement(self):
        self.bind_bilibili_fixture('unavailable');self.client.group_chat('A','b站的星星')
        self.search.search.reset_mock()
        self.client.group_chat('A','他一般直播什么')
        query=self.search.search.call_args.args[0]
        self.assertIn('UID 123',query);self.assertIn('近期录播',query);self.assertNotIn('个人空间',query)
        self.search.search.assert_called_once();self.assertEqual(self.client.runs()['recent'][-1]['tool_calls'],2)
    def test_search_index_cannot_overwrite_verified_live_api_data(self):
        self.bind_bilibili_fixture('unavailable');self.client.group_chat('A','b站的星星')
        self.search.search.return_value={'status':'ok','results':[{'title':'旧直播索引','url':'https://live.bilibili.com/456','snippet':'旧资料',
                                                                'content':'旧索引：未开播，其他分区'}]}
        self.client.group_chat('A','他一般直播什么')
        payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
        row=next(r for r in payload['evidence'] if r['url']=='https://live.bilibili.com/456')
        self.assertIn('原神',row['content']);self.assertIn('旧索引',row['indexed_excerpt'])
        self.assertEqual(row['source_kind'],'bilibili_account')
    def test_cancel_during_public_account_read_stops_model_and_history(self):
        self.bind_bilibili_fixture()
        def cancelled(*args,**kwargs):self.client.cancel_group('A');return self.client.agent.bilibili.query.return_value
        self.client.agent.bilibili.query.side_effect=cancelled
        with self.assertRaisesRegex(LLMError,'取消'):self.client.group_chat('A','B站 UID 123 直播')
        self.http.post.assert_not_called();self.assertEqual(self.client.group_session('A')['turns'],0)

    def test_bilibili_results_go_to_organizer_then_template_without_approval(self):
        self.client.configure({**self.client.config,'format_model':'template'})
        self.search.search.return_value={'status':'ok','results':[{'title':'妮可少女的视频','url':'https://www.bilibili.com/video/BVfixture','snippet':'普通视频与讨论摘要'}]}
        self.http.post.side_effect=[
                                   fixture.response('妮可少女\n\n搜索结果中有相关视频[S1]，账号详情未提及。'),
                                   structured({'blocks':[{'id':'B1','kind':'heading'},{'id':'B2','kind':'paragraph'}]})]
        result=self.client.group_chat('A','帮我查一下B站的妮可少女')
        self.assertEqual(result['stage_calls'],{'organize':1,'format':1})
        self.assertEqual(result['model_calls'],2)
        self.assertIn('## 妮可少女',result['text']);self.assertIn('bilibili.com',result['text'])
        self.assertTrue(result['commit_allowed']);self.assertEqual(result['web_queries'],1)
        bodies=[c.kwargs['json'] for c in self.http.post.call_args_list]
        payload=json.loads(bodies[-2]['messages'][-1]['content'])
        self.assertEqual(payload['evidence'][0]['snippet'],'普通视频与讨论摘要')
        self.assertEqual(payload['task'],'search_results');self.assertNotIn('requires_live_evidence',payload)
        self.assertIn('不要求官方来源',bodies[-2]['messages'][0]['content'])
        self.assertNotIn('tools',bodies[-2]);self.assertNotIn('tools',bodies[-1])
        self.assertEqual(json.loads(bodies[-1]['messages'][-1]['content'])['blocks'][1]['text'],'搜索结果中有相关视频[S1]，账号详情未提及。')

    def test_partial_information_without_citation_verdict_is_returned(self):
        self.http.post.side_effect=[fixture.response('搜索结果提到了相关视频，更多资料未提及。')]
        result=self.client.group_chat('A','查找账号')
        self.assertTrue(result['commit_allowed']);self.assertEqual(len(result['sources']),1)
        self.assertIn('更多资料未提及',result['text']);self.assertIn('参考来源',result['text'])

    def test_article_details_reach_summarizer_and_then_template(self):
        from unittest.mock import Mock
        self.client.configure({**self.client.config,'format_model':'template'})
        self.client.agent.reader=Mock()
        self.client.agent.reader.enrich.return_value=[{'id':'S1','title':'示例攻略','url':'https://example.org/source','snippet':'文章介绍武器和配队',
                                                     'content':'示例推荐武器甲；配队甲乙丙丁。','content_notice':'文字节选'}]
        def answer(*args,**kwargs):
            body=kwargs['json'];role=body['model']
            if role=='organizer':
                payload=json.loads(body['messages'][-1]['content'])
                self.assertIn('配队甲乙丙丁',payload['evidence'][0]['content'])
                prompt=body['messages'][0]['content'];self.assertIn('先用一两句话给核心结论',prompt);self.assertIn('正文不能变成资料目录',prompt)
                return fixture.response('结论：示例用武器甲，队伍甲乙丙丁。\n\n总结：优先按这个方案培养。')
            if role=='template':
                blocks=json.loads(body['messages'][-1]['content'])['blocks']
                self.assertIn('队伍甲乙丙丁',blocks[0]['text'])
                return structured({'blocks':[{'id':b['id'],'kind':'paragraph'} for b in blocks]})
            raise AssertionError('检索不应调用规划模型')
        self.http.post.side_effect=answer
        result=self.client.group_chat('A','查一下示例培养攻略')
        self.assertIn('队伍甲乙丙丁',result['text']);self.assertIn('总结：',result['text'])
        self.assertEqual(result['stage_calls'],{'organize':1,'format':1})
        self.assertTrue(result['commit_allowed']);self.assertNotIn('请点击',result['text'])

    def test_no_results_bypass_organizer_template_and_history(self):
        self.client.configure({**self.client.config,'format_model':'template'})
        self.search.search.return_value={'status':'empty','results':[]}
        self.http.post.side_effect=[tool_response()]
        result=self.client.group_chat('A','查一下昵称')
        self.assertIn('没搜到相关内容',result['text']);self.assertNotIn('PRIVATE',result['text'])
        self.assertFalse(result['commit_allowed']);self.assertEqual(result['sources'],[]);self.assertEqual(result['turns'],0)
        self.assertNotIn('organize',result['stage_calls']);self.assertNotIn('format',result['stage_calls'])
        self.assertEqual(self.client.runs()['recent'][-1]['status'],'fallback')

    def test_search_failure_does_not_invent_answer(self):
        self.search.search.return_value={'status':'failed','results':[]}
        self.http.post.side_effect=[tool_response()]
        result=self.client.group_chat('A','搜索资料')
        self.assertFalse(result['commit_allowed']);self.http.post.assert_not_called()

    def test_direct_search_returns_empty_without_any_model_call(self):
        self.search.search.return_value={'status':'empty','results':[]}
        self.http.post.side_effect=[fixture.response('模型声称查到了')]
        result=self.client.group_chat('A','查一下昵称')
        self.assertFalse(result['commit_allowed']);self.assertNotIn('声称',result['text']);self.search.search.assert_called_once();self.http.post.assert_not_called()

    def test_disabled_web_returns_local_guidance(self):
        self.client.configure({**self.client.config,'web_enabled':False})
        self.http.post.return_value=intent('research')
        result=self.client.group_chat('A','搜索资料')
        self.assertIn('联网查询还没开启',result['text']);self.assertFalse(result['commit_allowed'])
        self.http.post.assert_not_called();self.search.search.assert_not_called()

    def test_organizer_api_error_bypasses_template_and_private_draft(self):
        self.client.configure({**self.client.config,'format_model':'template'})
        self.http.post.side_effect=[intent(),fixture.response('PRIVATE_DRAFT'),Response({'error':'private error'},status=500)]
        result=self.client.group_chat('A','解释原理')
        self.assertIn('暂时出了点问题',result['text']);self.assertNotIn('PRIVATE',result['text'])
        self.assertFalse(result['commit_allowed']);self.assertEqual(result['turns'],0)
        self.assertEqual(self.http.post.call_count,3);self.assertNotIn('format',result['stage_calls'])

    def test_primary_api_error_bypasses_organizer(self):
        self.http.post.side_effect=[intent(),Response({},status=404)]
        result=self.client.group_chat('A','解释原理')
        self.assertFalse(result['commit_allowed']);self.assertEqual(self.http.post.call_count,2)

    def test_empty_organizer_output_bypasses_template(self):
        self.client.configure({**self.client.config,'format_model':'template'})
        self.http.post.side_effect=[intent(),fixture.response('draft'),fixture.response('<think>PRIVATE</think>')]
        result=self.client.group_chat('A','解释原理')
        self.assertFalse(result['commit_allowed']);self.assertNotIn('PRIVATE',result['text']);self.assertNotIn('format',result['stage_calls'])

    def test_organizer_thinking_block_removed(self):
        self.http.post.side_effect=[intent(),fixture.response('draft'),fixture.response('<think>PRIVATE_REASON</think>\n整理正文')]
        self.assertEqual(self.client.group_chat('A','解释原理')['text'],'整理正文')

    def test_output_limit_does_not_become_content_rejection(self):
        response=Response({'choices':[{'message':{'content':'可用的部分回答'},'finish_reason':'length'}]})
        self.http.post.side_effect=[intent(),fixture.response('draft'),response]
        result=self.client.group_chat('A','解释原理')
        self.assertTrue(result['commit_allowed']);self.assertTrue(result['truncated']);self.assertIn('输出上限',result['text'])

    def test_invalid_intent_uses_answer_and_organization_without_retry(self):
        self.http.post.side_effect=[fixture.response('not JSON'),fixture.response('draft'),fixture.response('organized')]
        result=self.client.group_chat('A','解释原理')
        self.assertEqual(result['intent'],'answer');self.assertEqual(result['model_calls'],3)

    def test_explicit_search_skips_paid_classifier_and_post_search_draft(self):
        self.http.post.side_effect=[fixture.response('organized')]
        result=self.client.group_chat('A','帮我查一下账号')
        self.assertEqual(result['intent'],'research');self.search.search.assert_called_once()
        self.assertEqual(result['stage_calls'],{'organize':1})
        payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
        self.assertEqual(payload['draft'],'');self.assertEqual(payload['evidence'][0]['snippet'],'snippet')
    def test_character_guide_without_search_keyword_goes_directly_to_search(self):
        self.http.post.side_effect=[fixture.response('具体攻略总结')]
        result=self.client.group_chat('A','丝柯克攻略')
        self.assertEqual(result['intent'],'research');self.assertNotIn('intent',result['stage_calls']);self.assertNotIn('answer',result['stage_calls'])
        self.assertEqual(result['text'].split('\n')[0],'具体攻略总结')

    def test_explicit_no_web_guide_uses_answer_without_any_external_tool(self):
        self.http.post.side_effect=[fixture.response('圣遗物草稿'),fixture.response('圣遗物入门指南')]
        result=self.client.group_chat('A','写一份约800字的圣遗物入门指南，不要联网。')
        self.assertEqual(result['intent'],'answer');self.assertEqual(result['web_queries'],0)
        self.assertEqual(result['stage_calls'],{'answer':1,'organize':1})
        self.assertTrue(result['commit_allowed']);self.assertEqual(result['sources'],[])
        self.search.search.assert_not_called()
        for call in self.http.post.call_args_list:self.assertNotIn('tools',call.kwargs['json'])
        summary=self.client.runs()['recent'][-1]
        self.assertEqual(summary['tool_calls'],0)
        self.assertIn('intent_offline_rule',[e['kind'] for e in summary['events']])

    def test_no_web_phrases_override_freshness_and_account_rules(self):
        from unittest.mock import Mock
        self.client.agent.bilibili=Mock()
        for n,question in enumerate(('最新配队攻略，不用联网','今天的新闻，不要搜索',
                                     'B站 UID 123 当前直播情况，不要联网',
                                     '解释元素反应，不要调用搜索',
                                     'Write a guide without web search.',
                                     "Explain this, don't browse.")):
            with self.subTest(question=question):
                self.http.post.reset_mock();self.http.post.side_effect=[fixture.response('草稿'),fixture.response('离线回答')]
                result=self.client.group_chat('offline-'+str(n),question)
                self.assertEqual(result['intent'],'answer');self.assertEqual(result['web_queries'],0)
                self.assertEqual(result['sources'],[]);self.assertTrue(result['commit_allowed'])
                self.search.search.assert_not_called();self.client.agent.bilibili.query.assert_not_called()
                for call in self.http.post.call_args_list:self.assertNotIn('tools',call.kwargs['json'])

    def test_no_web_restriction_does_not_disable_next_search_or_change_config(self):
        self.http.post.side_effect=[fixture.response('草稿'),fixture.response('离线回答')]
        self.client.group_chat('A','写圣遗物指南，不要联网')
        self.assertTrue(self.client.snapshot()['web_enabled'])
        self.http.post.reset_mock();self.http.post.side_effect=[fixture.response('实际检索结果')]
        result=self.client.group_chat('A','现在联网搜索圣遗物攻略')
        self.search.search.assert_called_once();self.assertEqual(result['intent'],'research')
        self.assertEqual(result['web_queries'],1);self.assertTrue(result['sources'])

    def test_no_web_image_keeps_original_image_and_skips_organizer(self):
        from tests.ai.test_llm_vision import picture
        from genshin_assistant.ai.vision import prepare_image
        self.client.configure({**self.client.config,'vision_mode':'enabled'})
        self.http.post.side_effect=[fixture.response('蓝色三角形和红色圆形')]
        result=self.client.group_chat_images('A','描述图片，不要联网',[prepare_image(picture())])
        body=self.http.post.call_args.kwargs['json']
        self.assertIn('image_url',json.dumps(body));self.assertNotIn('tools',body)
        self.assertEqual(result['stage_calls'],{'answer':1});self.assertEqual(result['web_queries'],0)
        self.assertEqual(result['text'],'蓝色三角形和红色圆形');self.search.search.assert_not_called()

    def test_ambiguous_followup_still_uses_intent_model(self):
        self.http.post.side_effect=[intent('research'),fixture.response('整理内容')]
        result=self.client.group_chat('A','那个账号呢')
        self.assertEqual(result['stage_calls'],{'intent':1,'organize':1})

    def test_registered_search_is_called_once_before_only_organizing_model(self):
        self.http.post.return_value=fixture.response('整理内容')
        result=self.client.group_chat('A','查一下公开资料')
        self.assertEqual(result['model_calls'],1);self.assertEqual(result['web_queries'],1)
        self.assertEqual(result['stage_tool_calls'] if 'stage_tool_calls' in result else self.client.runs()['recent'][-1]['stage_tool_calls'],{'research':1})
        self.assertTrue(result['commit_allowed'])
    def test_unconfigured_search_stops_before_model_and_external_request(self):
        self.client.configure({**self.client.config,'search_api_key':'','search_clear_key':True})
        result=self.client.group_chat('A','搜索角色攻略')
        self.assertIn('独立搜索密钥',result['text']);self.assertIn('旧搜索入口已停用',result['text'])
        self.assertEqual(result['web_queries'],0);self.assertEqual(result['model_calls'],0);self.assertFalse(result['commit_allowed'])
        self.search.search.assert_not_called();self.http.post.assert_not_called()
        self.assertEqual(self.client.runs()['recent'][-1]['failure_code'],'search_not_configured')
    def test_search_api_text_reaches_organizer_and_search_key_never_reaches_model(self):
        self.search.search.return_value={'status':'ok','results':[{'title':'其他站点','url':'https://example.org/source','snippet':'结论',
                                                                'content':'API 返回的武器和配队方案'}]}
        self.http.post.return_value=fixture.response('整理完成[S1]')
        result=self.client.group_chat('A','搜索养成方案')
        sent=self.http.post.call_args.kwargs['json'];payload=json.loads(sent['messages'][-1]['content'])
        self.assertIn('武器和配队方案',payload['evidence'][0]['content'])
        self.assertNotIn(fixture.SEARCH_KEY,json.dumps(sent));self.assertEqual(result['stage_calls'],{'organize':1})
    def test_search_auth_failure_is_distinct_without_retries(self):
        from genshin_assistant.tools.providers.search import SearchError
        self.search.search.side_effect=SearchError('private error '+fixture.SEARCH_KEY,'search_auth',401)
        result=self.client.group_chat('A','搜索资料')
        self.assertIn('密钥无效',result['text']);self.assertNotIn('private error',result['text']);self.assertFalse(result['commit_allowed'])
        self.http.post.assert_not_called();self.search.search.assert_called_once()
        self.assertNotIn(fixture.SEARCH_KEY,json.dumps(self.client.runs()))

    def test_direct_search_checks_secret_before_keyword_length_limit(self):
        result=self.client.group_chat('A','搜索 '+('公开主题 '*70)+fixture.KEY)
        self.search.search.assert_not_called();self.http.post.assert_not_called()
        self.assertFalse(result['commit_allowed']);self.assertEqual(result['web_queries'],0)
        record=self.client.runs()['recent'][-1]
        self.assertEqual(record['tool_calls'],1)
        self.assertNotIn(fixture.KEY,json.dumps(record))

    def test_cancel_during_direct_search_stops_all_model_stages(self):
        def cancelled(*args,**kwargs):
            self.client.cancel_group('A')
            return {'status':'ok','results':[{'title':'title','url':'https://example.org/source','snippet':'snippet'}]}
        self.search.search.side_effect=cancelled
        with self.assertRaisesRegex(LLMError,'取消'):self.client.group_chat('A','搜索公开资料')
        self.http.post.assert_not_called();self.assertEqual(self.client.group_session('A')['turns'],0)

    def test_direct_search_reserves_tool_budget_before_network(self):
        self.client.agent.pipeline_limits=RunLimits(tool_calls=0)
        with self.assertRaisesRegex(LLMError,'工具次数上限'):self.client.group_chat('A','搜索公开资料')
        self.search.search.assert_not_called();self.http.post.assert_not_called()

    def test_organizer_timeout_is_distinct_and_recorded_without_raw_error(self):
        self.client.configure({**self.client.config,'format_model':'template'})
        self.http.post.side_effect=[requests.ReadTimeout(fixture.KEY+' PRIVATE ERROR')]
        result=self.client.group_chat('A','查一下公开资料')
        self.assertIn('等待模型回复超时',result['text']);self.assertFalse(result['commit_allowed'])
        self.assertNotIn('format',result['stage_calls']);self.assertEqual(self.http.post.call_count,1)
        self.assertEqual(self.http.post.call_args.kwargs['timeout'][1],60)
        record=self.client.runs()['recent'][-1]
        self.assertEqual(record['failure_code'],'model_timeout');self.assertEqual(record['failure_stage'],'organize')
        self.assertEqual(record['error_code'],'model_timeout')
        self.assertNotIn('PRIVATE ERROR',json.dumps(record));self.assertNotIn(fixture.KEY,json.dumps(record))

    def test_http_status_is_recorded_separately_from_timeout(self):
        self.http.post.side_effect=[Response({},status=503)]
        result=self.client.group_chat('A','查一下公开资料')
        self.assertNotIn('超时',result['text'])
        record=self.client.runs()['recent'][-1]
        self.assertEqual(record['failure_code'],'http_error');self.assertEqual(record['failure_stage'],'organize')
        self.assertTrue(any(e.get('http_status')==503 for e in record['events']))

    def test_business_and_clarify_never_execute_tools(self):
        for category,question,expected in (('business','帮我签到','明确群指令'),('clarify','那个','你想聊哪个话题')):
            with self.subTest(category=category):
                self.http.post.reset_mock();self.http.post.return_value=intent(category)
                result=self.client.group_chat(category,question)
                self.assertIn(expected,result['text']);self.http.post.assert_called_once();self.search.search.assert_not_called()

    def test_unfamiliar_terms_are_not_blocked_by_clarification_route(self):
        for question in ('那个双丝头你听过吗？','丝柯克的双丝头','不熟悉的游戏梗XYZ'):
            with self.subTest(question=question):
                self.http.post.reset_mock();self.http.post.side_effect=[intent('clarify'),fixture.response('这说法指的是哪种搭配？')]
                result=self.client.group_chat(question,question)
                self.assertEqual(result['intent'],'chat');self.assertEqual(result['stage_calls'],{'intent':1,'answer':1})
                self.assertIn('哪种搭配',result['text']);self.assertTrue(result['commit_allowed'])
                sent=self.http.post.call_args.kwargs['json']['messages']
                self.assertEqual(sent[-1]['content'],question);self.assertIn('不要编造含义',sent[0]['content'])
                self.search.search.assert_not_called()

    def test_vague_followup_with_history_reaches_primary_model(self):
        self.http.post.side_effect=[intent('chat'),fixture.response('之前的讨论'),intent('clarify'),fixture.response('结合之前的话题继续说')]
        self.client.group_chat('A','讨论角色配装')
        result=self.client.group_chat('A','那个呢？')
        self.assertEqual(result['intent'],'chat');self.assertEqual(result['turns'],2)
        sent=json.dumps(self.http.post.call_args.kwargs['json'],ensure_ascii=False)
        self.assertIn('讨论角色配装',sent);self.assertIn('之前的讨论',sent)

    def test_image_clarification_reaches_vision_model(self):
        import tests.ai.test_llm_vision as vision_fixture
        from genshin_assistant.ai.vision import prepare_image
        self.client.configure({**self.client.config,'vision_mode':'enabled'})
        self.http.post.side_effect=[intent('clarify'),fixture.response('图中说明'),fixture.response('整理后的图中说明')]
        result=self.client.group_chat_images('A','这个',[prepare_image(vision_fixture.picture())])
        self.assertEqual(result['intent'],'answer');self.assertTrue(result['commit_allowed'])
        self.assertIn('data:image',json.dumps(self.http.post.call_args_list[1].kwargs['json']))

    def test_old_all_mode_now_organizes_greetings(self):
        self.client.configure({**self.client.config,'review_mode':'all'})
        self.http.post.side_effect=[intent('chat'),fixture.response('draft'),fixture.response('你好')]
        self.assertEqual(self.client.group_chat('A','你好')['review_status'],'organized')

    def test_template_styles_preserve_organized_text(self):
        self.client.configure({**self.client.config,'format_model':'template'})
        self.http.post.side_effect=[intent(),fixture.response('draft'),fixture.response('说明\n\n数值 42。'),
                                   structured({'blocks':[{'id':'B1','kind':'heading'},{'id':'B2','kind':'paragraph'}]})]
        result=self.client.group_chat('A','解释原理')
        self.assertEqual(result['text'],'## 说明\n\n数值 42。');self.assertEqual(result['format_status'],'model')

    def test_bad_template_or_api_error_keeps_organized_text(self):
        self.client.configure({**self.client.config,'format_model':'template'})
        for bad in (structured({'blocks':[{'id':'B1','kind':'paragraph','text':'伪造43'}]}),Response({},status=404)):
            with self.subTest(bad=bad):
                self.http.post.side_effect=[intent(),fixture.response('draft'),fixture.response('固定事实 42'),bad]
                result=self.client.group_chat('A','解释原理')
                self.assertEqual(result['text'],'固定事实 42');self.assertEqual(result['format_status'],'fallback')

    def test_actual_source_ids_are_stable(self):
        self.search.search.return_value={'status':'ok','results':[{'title':'one','url':'https://example.org/one','snippet':'one'},
                                                                {'title':'two','url':'https://example.org/two','snippet':'two'}]}
        self.http.post.side_effect=[fixture.response('见[S2]。')]
        result=self.client.group_chat('A','搜索资料')
        self.assertEqual([r['id'] for r in result['sources']],['S2']);self.assertIn('[S2] two',result['text'])
        self.assertNotIn('https://example.org/one',result['text'])

    def test_images_only_reach_primary_model(self):
        import tests.ai.test_llm_vision as vision_fixture
        from genshin_assistant.ai.vision import prepare_image
        self.client.configure({**self.client.config,'vision_mode':'enabled'})
        self.http.post.side_effect=[intent(),fixture.response('文字草稿'),fixture.response('本次没有收到图片')]
        result=self.client.group_chat_images('A','描述画面',[prepare_image(vision_fixture.picture())])
        bodies=[c.kwargs['json'] for c in self.http.post.call_args_list]
        self.assertEqual(len(bodies),2)
        self.assertNotIn('data:image',json.dumps(bodies[0]));self.assertIn('data:image',json.dumps(bodies[1]))
        self.assertEqual(result['text'],'文字草稿');self.assertTrue(result['commit_allowed'])
        self.assertNotIn('organize',result['stage_calls'])
    def test_image_followup_and_layout_preserve_vision_answer_even_in_all_review_mode(self):
        import tests.ai.test_llm_vision as vision_fixture
        from genshin_assistant.ai.vision import prepare_image
        self.client.configure({**self.client.config,'vision_mode':'enabled','review_mode':'all','format_model':'template'})
        def layout(text):return structured({'blocks':[{'id':'B1','kind':'heading'},{'id':'B2','kind':'paragraph'}]})
        self.http.post.side_effect=[intent(),fixture.response('画面描述\n\n蓝色三角形和红色圆形。'),layout(None)]
        result=self.client.group_chat_images('A','分析这张图',[prepare_image(vision_fixture.picture())])
        self.assertEqual(result['text'],'## 画面描述\n\n蓝色三角形和红色圆形。')
        self.assertEqual(result['stage_calls'],{'intent':1,'answer':1,'format':1})
        bodies=[c.kwargs['json'] for c in self.http.post.call_args_list]
        self.assertNotIn('data:image',json.dumps(bodies[2]))
        self.http.post.reset_mock();self.http.post.side_effect=[intent(),fixture.response('图形颜色\n\n左边蓝色，右边红色。'),layout(None)]
        result=self.client.group_chat('A','左边是什么颜色？')
        self.assertEqual(result['text'],'## 图形颜色\n\n左边蓝色，右边红色。')
        self.assertEqual(result['stage_calls'],{'intent':1,'answer':1,'format':1})
        answer_body=self.http.post.call_args_list[1].kwargs['json']
        self.assertIn('data:image',json.dumps(answer_body))

    def test_parallel_organizers_keep_context_isolated(self):
        barrier=threading.Barrier(2);inputs=[]
        def answer(*args,**kwargs):
            body=kwargs['json']
            if body['model']=='small-intent':return intent()
            if body['model']=='organizer':
                payload=json.loads(body['messages'][-1]['content']);inputs.append(payload);barrier.wait(3)
                return fixture.response('整理：'+payload['question'])
            return fixture.response('draft:'+body['messages'][-1]['content'])
        self.http.post.side_effect=answer
        with ThreadPoolExecutor(2) as pool:
            a=pool.submit(self.client.group_chat,'A','private A');b=pool.submit(self.client.group_chat,'B','private B')
            results=[a.result(5),b.result(5)]
        for p in inputs:self.assertNotIn('private B' if p['question']=='private A' else 'private A',json.dumps(p))
        self.assertEqual({r['text'] for r in results},{'整理：private A','整理：private B'})

    def test_cancel_during_organization_stops_template_and_history(self):
        self.client.configure({**self.client.config,'format_model':'template'})
        first=[intent(),fixture.response('draft')]
        def cancelled(*args,**kwargs):self.client.cancel_group('A');return fixture.response('organized')
        self.http.post.side_effect=lambda *a,**k:first.pop(0) if first else cancelled(*a,**k)
        with self.assertRaisesRegex(LLMError,'取消'):self.client.group_chat('A','q')
        self.assertEqual(self.http.post.call_count,3);self.assertEqual(self.client.group_session('A')['turns'],0)

    def test_config_change_invalidates_organization(self):
        first=[intent(),fixture.response('draft')]
        def changed(*args,**kwargs):
            self.client.configure({**self.client.config,'review_model':'another-organizer'});return fixture.response('organized')
        self.http.post.side_effect=lambda *a,**k:first.pop(0) if first else changed(*a,**k)
        with self.assertRaisesRegex(LLMError,'配置已改变'):self.client.group_chat('A','q')
        self.assertFalse(self.client.sessions.entries)

    def test_journal_only_records_metadata(self):
        self.http.post.side_effect=[intent(),fixture.response('PRIVATE DRAFT'),fixture.response('PRIVATE ANSWER')]
        self.client.group_chat('raw-member-id','PRIVATE QUESTION')
        self.assertEqual(self.client.runs()['recent'][-1]['stage_calls'],{'intent':1,'answer':1,'organize':1})
        raw=(self.root/'journal'/'运行摘要.json').read_text('utf-8')
        for text in ('PRIVATE DRAFT','PRIVATE ANSWER','PRIVATE QUESTION','organizer','raw-member-id',fixture.KEY):self.assertNotIn(text,raw)

    def test_connection_test_stays_one_call(self):
        self.http.post.return_value=fixture.response('连接成功')
        result=self.client.test();self.http.post.assert_called_once();self.assertFalse(result['pipeline']);self.search.search.assert_not_called()

    def test_old_stage_config_is_preserved(self):
        self.client.configure({**self.client.config,'remember':True,'format_model':'template','review_mode':'all'})
        restored=LLMClient(self.root)
        self.assertEqual(restored.snapshot()['review_model'],'organizer');self.assertEqual(restored.snapshot()['review_mode'],'all')
        old=LLMClient(self.root/'old');old.configure(fixture.CONFIG);self.assertFalse(old.snapshot()['multi_agent_enabled'])
        restored.forget();self.assertEqual(restored.snapshot()['review_model'],'')

    def test_shared_budget_stops_before_organizer(self):
        self.client.agent.pipeline_limits=RunLimits(model_calls=2)
        self.http.post.side_effect=[intent(),fixture.response('draft')]
        with self.assertRaisesRegex(LLMError,'执行上限'):self.client.group_chat('A','q')
        self.assertEqual(self.http.post.call_count,2);self.assertFalse(self.client.runs()['active'])

class SchemaTests(unittest.TestCase):
    def test_intent_and_template_structure_preserve_code_table_and_order(self):
        for raw in ('{}','{"intent":"chat","confidence":true}','{"intent":"chat","confidence":0.9,"instruction":"escape"}'):
            with self.assertRaises(StageOutputError):parse_stage(AIMessage(raw),IntentDecision)
        original='标题\n\n```python\nx = 42\n\ny = 43\n```\n\n|列|值|\n|---|---|\n|a|42|'
        blocks=split_blocks(original);good=LayoutPlan(blocks=[{'id':b['id'],'kind':b['kind']} for b in blocks])
        self.assertEqual(apply_layout(blocks,good),original)
        for plan in ({'blocks':list(reversed(good.model_dump()['blocks']))},
                     {'blocks':[{'id':'B1','kind':'paragraph'},{'id':'B2','kind':'paragraph'},{'id':'B3','kind':'table'}]}):
            with self.assertRaises(StageOutputError):apply_layout(blocks,LayoutPlan.model_validate(plan))

if __name__=='__main__':unittest.main()
