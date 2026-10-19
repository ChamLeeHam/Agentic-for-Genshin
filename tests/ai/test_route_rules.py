"""Routing examples, budgets and isolation through the real graph; no online calls."""
import copy,json,threading,unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock,patch
from genshin_assistant.ai.routing import rule_intent,normalize_intent,plan,business_command
from genshin_assistant.ai.context import RunScope,owner_key
from genshin_assistant.ai.harness import RunLimits
from genshin_assistant.ai.journal import validate
from genshin_assistant.ai.vision import prepare_image
from tests.ai.test_llm_agent import tool_response
from tests.ai.test_llm_vision import picture
from tests.ai.test_agent_pipeline import intent
import tests.ai.test_agent_harness as fixture
import tests.ai.test_llm_api as api
import tests.bot.test_qq_bot as qq


class PolicyTests(unittest.TestCase):
    def test_business_is_exact_action_not_keyword_discussion(self):
        for text in ('游戏签到','帮我执行游戏签到','面板 123456789','社区签到'):
            self.assertTrue(business_command(text));self.assertEqual(rule_intent(text)[0],'business')
        for text in ('游戏签到是什么','解释游戏签到','讨论面板数值','帮我查一下原神攻略'):
            self.assertFalse(business_command(text))
    def test_offline_rule_overrides_explicit_search_and_account(self):
        self.assertEqual(rule_intent('不要联网，搜索今天公告',account=True),('answer','offline'))
        self.assertEqual(rule_intent('描述图片，不要联网',current_image=True),('answer','offline'))
    def test_current_image_precedes_web_and_business_keywords(self):
        self.assertEqual(rule_intent('查一下图中的签到页面',current_image=True),(None,'image'))
        self.assertEqual(normalize_intent('research','图片',current_image=True),('answer','image'))
    def test_time_word_cannot_force_search_in_casual_chat(self):
        self.assertEqual(rule_intent('今天有点累'),('chat','greeting'))
        self.assertEqual(rule_intent('今天天气如何'),('research','web_request'))
    def test_greeting_and_topic_override_bad_model_labels(self):
        for label in ('research','business','complex','clarify'):
            self.assertEqual(normalize_intent(label,'你好',reason='greeting')[0],'chat')
            self.assertEqual(normalize_intent(label,'丝柯克双暴头',reason='topic')[0],'chat')
    def test_meaningful_short_text_and_followup_are_not_generic_block(self):
        self.assertEqual(normalize_intent('clarify','那个',has_history=True),('chat','followup'))
        self.assertEqual(normalize_intent('clarify','不认识的名词'),('chat','topic'))
        self.assertEqual(normalize_intent('clarify','那个'),('clarify','model'))
    def test_missing_account_context_only_clarifies_without_a_history(self):
        self.assertEqual(rule_intent('他一般直播什么')[0],'clarify')
        self.assertEqual(rule_intent('他一般直播什么',has_history=True,account=True)[0],'research')
        self.assertEqual(rule_intent('他一般直播什么',has_history=True)[0],None)
    def test_named_identity_is_research_without_character_name_whitelists(self):
        from genshin_assistant.ai.routing import identity_subject
        for question,name in (('若娜瓦是谁','若娜瓦'),('莫娜是谁？','莫娜'),('原神里的虚构名字甲是谁','虚构名字甲'),('请问莱茵多特是什么人？','莱茵多特'),('Who is Fictional Name?','Fictional Name')):
            with self.subTest(question=question):
                self.assertEqual(identity_subject(question),name)
                self.assertEqual(rule_intent(question),('research','web_request'))
        for question in ('你是谁','我是谁','她是谁','那个是谁'):
            self.assertIsNone(identity_subject(question))

    def test_current_budget_table_and_optional_layout(self):
        self.assertEqual(plan('chat','model',intent_calls=1).model_calls,2)
        self.assertEqual(plan('answer','model',intent_calls=1).model_calls,3)
        self.assertEqual(plan('answer','image',intent_calls=1,has_images=True).model_calls,2)
        self.assertEqual(plan('research','web_request').model_calls,1)
        self.assertEqual(plan('complex','complex').model_calls,3)
        self.assertEqual(plan('business','business_command').model_calls,0)
        self.assertEqual(plan('research','web_request',format_model=True).model_calls,1)
        self.assertEqual(plan('chat','model',review_all=True,format_model=True).model_calls,1)
    def test_caps_never_exceed_configured_limits_and_no_web_tools(self):
        choice=plan('complex','complex',web_enabled=False,model_limit=1,tool_limit=1)
        self.assertEqual((choice.model_calls,choice.tool_calls),(1,0))
        self.assertEqual(plan('research','web_request',intent_calls=1,web_enabled=False).model_calls,1)
    def test_long_reply_is_not_automatically_complex(self):
        self.assertEqual(rule_intent('不要联网，用约800字介绍原神')[0],'answer')
        self.assertEqual(rule_intent('用约800字解释原理')[0],None)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        fixture.HarnessTests.setUp(self)
        self.client.configure({**self.client.config,'multi_agent_enabled':True,'intent_model':'intent','review_model':'organizer'})
    def tearDown(self):fixture.HarnessTests.tearDown(self)
    def record(self,path):
        row=self.client.runs()['requests']['recent'][-1];validate([row],True,True,True)
        self.assertEqual(row['route']['path'],path)
        self.assertLessEqual(row['usage']['model_calls'],row['route']['model_calls'])
        self.assertLessEqual(row['usage']['tool_calls'],row['route']['tool_calls'])
        self.assertNotIn('PRIVATE',json.dumps(row));self.assertNotIn(api.KEY,json.dumps(row))
        return row
    def test_hello_skips_classifier_and_search(self):
        self.http.post.side_effect=[api.response('你好，有什么想聊的？')]
        result=self.client.group_chat('A','你好');self.assertEqual(result['intent'],'chat')
        self.assertEqual(result['stage_calls'],{'answer':1});self.search.search.assert_not_called()
        self.record('chat')
    def test_gear_term_uses_one_answer_without_classifier_or_search(self):
        self.http.post.side_effect=[api.response('双暴头需要比较暴击率和暴击伤害。')]
        result=self.client.group_chat('A','丝柯克双暴头');self.assertIn('暴击率',result['text'])
        self.assertEqual(result['intent'],'chat');self.search.search.assert_not_called();self.record('chat')
    def test_time_word_in_casual_chat_does_not_call_tools(self):
        self.http.post.side_effect=[api.response('先休息一会儿吧。')]
        self.client.group_chat('A','今天有点累');self.search.search.assert_not_called();self.record('chat')
    def test_image_with_web_keyword_preserves_original_image(self):
        self.client.configure({**self.client.config,'vision_mode':'enabled'})
        self.http.post.side_effect=[intent('research'),api.response('图里是测试图形。')]
        self.client.group_chat_images('A','查一下这张图片有什么',[prepare_image(picture())])
        self.assertIn('data:image',json.dumps(self.http.post.call_args.kwargs['json']))
        self.search.search.assert_not_called();self.record('vision')
    def test_offline_image_uses_only_answering_model(self):
        self.client.configure({**self.client.config,'vision_mode':'enabled'});self.http.post.return_value=api.response('图片描述')
        self.client.group_chat_images('A','描述图片，不要联网',[prepare_image(picture())])
        self.assertEqual(self.http.post.call_count,1);self.search.search.assert_not_called();self.record('vision')
    def test_business_proposal_uses_zero_models_and_has_no_agent_side_effects(self):
        result=self.client.group_chat('A','帮我执行游戏签到')
        self.assertEqual(result['business_action'],'game_sign');self.assertFalse(result['commit_allowed'])
        self.http.post.assert_not_called();self.search.search.assert_not_called()
        self.record('business')
    def test_missing_account_followup_gets_specific_question_without_search(self):
        result=self.client.group_chat('A','他一般直播什么')
        self.assertIn('哪位主播',result['text']);self.assertEqual(result['route']['reason'],'account_context_missing')
        self.http.post.assert_not_called();self.search.search.assert_not_called();self.record('clarify')
    def test_account_followup_uses_only_current_owners_session(self):
        self.http.post.return_value=api.response('同一账号的公开资料。')
        session=self.client.sessions.info('A')['session_id'];scope=RunScope('group',owner_key('A'),session)
        self.client.agent.account_targets.put(scope,'123','星星')
        self.client.agent.bilibili=Mock();self.client.agent.bilibili.query.return_value={'status':'failed','notice':'固定模拟不可用','results':[]}
        self.client.group_chat('A','他一般直播什么');self.record('research')
        self.assertEqual(self.client.agent.bilibili.query.call_args.args[0],'123')
        self.client.agent.bilibili.query.reset_mock();self.http.post.reset_mock();self.search.search.reset_mock()
        self.client.group_chat('B','他一般直播什么');self.client.agent.bilibili.query.assert_not_called()
        self.http.post.assert_not_called();self.search.search.assert_not_called();self.record('clarify')
    def test_natural_followup_keeps_same_conversation(self):
        self.http.post.side_effect=[api.response('先讲第一部分'),api.response('接着上一部分讲')]
        self.client.group_chat('A','PRIVATE背景');result=self.client.group_chat('A','继续')
        sent=self.http.post.call_args.kwargs['json'];self.assertIn('PRIVATE背景',json.dumps(sent,ensure_ascii=False))
        self.assertIn('接着',result['text']);self.record('chat')
    def test_explicit_search_keeps_one_organizing_model(self):
        self.http.post.return_value=api.response('资料中的结论[S1]')
        result=self.client.group_chat('A','联网查一下资料')
        self.assertEqual(result['stage_calls'],{'organize':1});self.assertEqual(result['route']['model_calls'],1)
        self.record('research')
    def test_complex_task_runs_bounded_read_only_loop_and_no_second_organization(self):
        self.http.post.side_effect=[tool_response('公开主题'),api.response('已根据资料比较两个结论。')]
        result=self.client.group_chat('A','先搜索公开主题，再查补充资料进行多来源比较')
        self.assertEqual(result['intent'],'complex');self.assertEqual(result['stage_calls'],{'answer':2})
        self.assertEqual(self.search.search.call_count,1);self.assertEqual(result['route']['model_calls'],3)
        self.record('complex')
    def test_complex_offline_task_cannot_get_web_tool(self):
        self.http.post.return_value=api.response('按现有知识分步分析。')
        result=self.client.group_chat('A','不要联网，多步骤分析这个问题')
        self.assertEqual(result['route']['path'],'complex');self.assertFalse(self.http.post.call_args.kwargs['json'].get('tools'))
        self.search.search.assert_not_called();self.record('complex')
    def test_custom_lower_budget_is_not_raised_by_route(self):
        self.client.agent.pipeline_limits=RunLimits(model_calls=1,tool_calls=0)
        self.http.post.return_value=api.response('一次生成完成复杂任务。')
        result=self.client.group_chat('A','多步骤分析这个问题')
        self.assertEqual(result['route']['model_calls'],1);self.assertEqual(result['route']['tool_calls'],0)
        self.record('complex')
    def test_parallel_owners_have_independent_routes_and_budgets(self):
        barrier=threading.Barrier(2)
        def complete(*a,**kw):
            barrier.wait(5)
            return api.response('固定回复')
        self.http.post.side_effect=complete
        with ThreadPoolExecutor(2) as pool:
            a=pool.submit(self.client.group_chat,'A','你好');b=pool.submit(self.client.group_chat,'B','PRIVATE主题')
            a.result(8);b.result(8)
        rows=self.client.runs()['requests']['recent'];self.assertEqual(len(rows),2)
        self.assertNotEqual(rows[0]['owner'],rows[1]['owner']);validate(rows)
        self.assertTrue(all(r['route']['model_calls']==1 for r in rows))
    def test_route_export_uses_only_fixed_fields(self):
        self.http.post.side_effect=[api.response('固定回复')];result=self.client.group_chat('A','PRIVATE问题')
        record=self.client.diagnostics.get({'request_id':result['request_id']})['request']
        bad=copy.deepcopy(record);bad['route']['reason']='PRIVATE-key'
        with self.assertRaises(ValueError):validate([bad])
        self.assertEqual(set(record['route']),{'path','reason','model_calls','tool_calls','stage_limits'})


class BotPriorityTests(unittest.TestCase):
    def setUp(self):qq.BotTests.setUp(self)
    def tearDown(self):qq.BotTests.tearDown(self)
    def test_original_help_command_keeps_priority_when_group_ai_is_enabled(self):
        self.bot.features.llm.configure({**api.CONFIG,'group_enabled':True,'multi_agent_enabled':True})
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',qq.event(text='帮助'))
        message=self.bot.jobs.get_nowait()
        with patch.object(self.bot.features,'ai') as ai:self.bot.handle(message)
        ai.assert_not_called();record=self.bot.features.llm.runs()['requests']['recent'][-1]
        self.assertEqual(record['route']['path'],'business');self.assertEqual(record['usage']['model_calls'],0)
        validate([record],True,True,True)


if __name__=='__main__':unittest.main()
