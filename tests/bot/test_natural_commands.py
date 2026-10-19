"""Real gateway/dispatcher with fake QQ/model/account services only."""
import time,unittest
from unittest.mock import patch
from genshin_assistant.ai.business import business_request,panel_analysis_request
from genshin_assistant.ai.client import LLMError
from genshin_assistant.bot.qq_bot import BotError,key_for
import tests.ai.test_ai_sessions as fixture
from tests.bot.test_qq_bot import event,AUTH,ROLES
from tests.ai.test_jev_intent import jev
from tests.ai.test_llm_api import response

class NaturalCommandTests(unittest.TestCase):
    def setUp(self):fixture.GroupSessionTests.setUp(self)
    def tearDown(self):fixture.GroupSessionTests.tearDown(self)
    def deliver(self,text,*,identity='natural',member='memberA',attachments=None):
        value=event(text,identity=identity,member=member)
        if attachments:value['attachments']=attachments
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',value)
        message=self.bot.jobs.get_nowait()
        try:self.bot.handle(message)
        finally:self.bot.jobs.task_done(message)
        return message
    def test_polite_commands_reach_original_account_handler_without_model(self):
        cases={'帮我游戏签到':'游戏签到','请替我进行原神签到':'游戏签到','麻烦帮我社区打卡一下':'社区签到',
               '帮我看看我的账号':'我的账号','帮我看看绑定账号':'我的账号','帮我看看抽卡统计':'抽卡统计','我想看最近的祈愿历史':'抽卡记录',
               '请同步我的抽卡记录':'更新抽卡'}
        with patch.object(self.bot.features,'run',return_value='原处理器结果') as run:
            for i,(text,command) in enumerate(cases.items()):
                with self.subTest(text=text):
                    self.deliver(text,identity=str(i));self.assertEqual(run.call_args.args,(key_for('1234567890','groupA','memberA'),command,''))
        self.transport.post.assert_not_called()
    def test_uid_belongs_to_original_member_and_is_not_invented(self):
        with patch.object(self.bot.features,'run',return_value='结果') as run:
            self.deliver('请帮我给原神123456789签到',member='memberB')
            self.assertEqual(run.call_args.args,(key_for('1234567890','groupA','memberB'),'游戏签到','123456789'))
    def test_natural_sign_still_requires_this_members_binding(self):
        with self.assertRaisesRegex(BotError,'绑定'):self.deliver('帮我游戏签到')
        self.transport.post.assert_not_called()
    def test_natural_sign_checks_uid_against_bound_roles(self):
        key=key_for('1234567890','groupA','memberA');self.bot.features.store.put(key,{'auth':AUTH.__dict__})
        with patch('genshin_assistant.bot.qq_bot.MiyousheClient') as client:
            client.return_value.roles.return_value=ROLES
            with self.assertRaises(BotError):self.deliver('帮我游戏签到 999999999')
            client.return_value.game_sign.assert_not_called()
    def test_panel_view_and_battle_keep_existing_typed_arguments(self):
        with patch.object(self.bot.features,'panel',return_value=('面板结果',None)) as panel:
            self.deliver('帮我看胡桃的面板 123456789');self.assertEqual(panel.call_args.args[1:],('面板','胡桃 123456789'))
        with patch.object(self.bot.features,'battle',return_value=('战绩',b'image')) as battle:
            self.deliver('给我看看上期联机幽境危战战绩',identity='battle')
            self.assertEqual(battle.call_args.args[1:],('onslaught','上期 联机'))
        self.transport.post.assert_not_called()
    def test_ordinary_unmentioned_messages_cannot_trigger_natural_commands(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',event('帮我游戏签到'))
        self.assertTrue(self.bot.jobs.empty());self.transport.post.assert_not_called()
    def test_explanation_negative_quoted_and_ambiguous_requests_never_dispatch(self):
        with patch.object(self.bot.features,'run') as run:
            for i,text in enumerate(('游戏签到是什么','不要帮我游戏签到','解释“帮我游戏签到”','帮我签到')):
                self.transport.post.return_value=response('说明')
                self.deliver(text,identity='safe'+str(i))
            run.assert_not_called()
    def test_jev_understands_unmatched_word_order_and_dispatches_once(self):
        self.bot.features.llm.configure({**self.bot.features.llm.config,'multi_agent_enabled':True,'intent_provider':'jev','jev_api_key':'fixture-jev-key'})
        self.transport.post.return_value=jev('game_sign')
        with patch.object(self.bot.features,'run',return_value='签到成功') as run:
            message=self.deliver('原神今日的打卡麻烦替我完成')
            self.assertTrue(message['direct_ai']);run.assert_called_once()
            self.assertEqual(run.call_args.args[1:],('游戏签到',''))
        self.transport.post.assert_called_once();self.assertTrue(self.transport.post.call_args.args[0].endswith('/systemone'))
        self.assertIn('签到成功',self.bot.api.replies[-1][1])
        self.assertNotIn('明确群指令',self.bot.api.replies[-1][1])
    def test_original_intent_model_can_return_same_business_action(self):
        self.bot.features.llm.configure({**self.bot.features.llm.config,'multi_agent_enabled':True})
        self.transport.post.return_value=response('{"intent":"business","confidence":0.97,"business_action":"game_sign"}')
        with patch.object(self.bot.features,'run',return_value='成功') as run:
            self.deliver('原神今日的打卡麻烦替我完成');run.assert_called_once()
    def test_wrong_model_action_cannot_change_requested_sign_target(self):
        self.bot.features.llm.configure({**self.bot.features.llm.config,'multi_agent_enabled':True,'intent_provider':'jev','jev_api_key':'fixture-jev-key'})
        self.transport.post.return_value=jev('community_sign')
        with patch.object(self.bot.features,'run') as run:
            self.deliver('原神今日的打卡麻烦替我完成');run.assert_not_called()
    def test_panel_analysis_stays_ai_even_if_classifier_proposes_panel_view(self):
        self.bot.features.llm.configure({**self.bot.features.llm.config,'multi_agent_enabled':True,'intent_provider':'jev','jev_api_key':'fixture-jev-key'})
        self.transport.post.side_effect=[jev('panel_view'),response('请发你的面板截图。'),response('请补充真实面板数据。')]
        with patch.object(self.bot.features,'panel') as panel:
            self.deliver('帮我分析胡桃的面板并给培养建议');panel.assert_not_called()
        self.assertEqual(self.transport.post.call_count,3)
        self.assertIn('真实面板数据',self.bot.api.replies[-1][1])
    def test_parameter_ambiguity_is_not_silently_dropped(self):
        for text in ('帮我游戏签到 123456789 987654321','帮我看看上期本期危战','帮我游戏签到并社区签到',
                     '帮我看看胡桃和雷电将军的面板','帮我解除绑定','帮我授权完整角色查询'):
            with self.subTest(text=text):self.assertIsNone(business_request(text))
    def test_panel_and_battle_advice_never_become_business_actions(self):
        for text in ('帮我看看胡桃面板哪里需要提升','分析我的圣遗物词条','帮我写危战配队攻略',
                     '我想了解游戏签到奖励','我想知道游戏签到','帮我解释抽卡概率','帮我生成群聊报告的模板'):
            with self.subTest(text=text):self.assertIsNone(business_request(text))
        self.assertTrue(panel_analysis_request('帮我分析胡桃面板'))
    def test_help_binding_and_report_date_are_specific(self):
        self.assertEqual(business_request('你都有哪些功能？').command,'帮助')
        self.assertEqual(business_request('帮我绑定账号').command,'绑定')
        self.assertEqual(business_request('帮我生成昨天的群聊报告').argument,'昨天')
        self.assertEqual(business_request('我想看群聊报告').argument,'')
    def test_revocation_during_model_classification_prevents_dispatch(self):
        self.bot.features.llm.configure({**self.bot.features.llm.config,'multi_agent_enabled':True,'intent_provider':'jev','jev_api_key':'fixture-jev-key'})
        def classify(*args,**kwargs):
            self.bot.allow_group({'group':'groupA','allowed':False});return jev('game_sign')
        self.transport.post.side_effect=classify
        with patch.object(self.bot.features,'run') as run:
            with self.assertRaises(LLMError):self.deliver('原神今日的打卡麻烦替我完成')
            run.assert_not_called()
    def test_config_change_during_model_classification_prevents_dispatch(self):
        self.bot.features.llm.configure({**self.bot.features.llm.config,'multi_agent_enabled':True,'intent_provider':'jev','jev_api_key':'fixture-jev-key'})
        def classify(*args,**kwargs):
            self.bot.features.llm.configure({**self.bot.features.llm.config,'intent_provider':'chat'});return jev('game_sign')
        self.transport.post.side_effect=classify
        with patch.object(self.bot.features,'run') as run:
            with self.assertRaises(LLMError):self.deliver('原神今日的打卡麻烦替我完成')
            run.assert_not_called()

if __name__=='__main__':unittest.main()
