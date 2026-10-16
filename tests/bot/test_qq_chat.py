"""Direct mentions and authenticated heartbeat timing. Simulated QQ traffic only."""
import json,unittest,ssl
from unittest.mock import Mock,patch
import websocket
import tests.ai.test_ai_sessions as sessions_fixture
import tests.bot.test_qq_bot as bot_fixture
from tests.ai.test_llm_api import CONFIG
from genshin_assistant.bot.qq_bot import bot_mentioned
event=bot_fixture.event

class DirectMentionTests(unittest.TestCase):
    def setUp(self):sessions_fixture.GroupSessionTests.setUp(self)
    def tearDown(self):sessions_fixture.GroupSessionTests.tearDown(self)
    def deliver(self,text,identity='hello',member='memberA'):
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event(text,identity=identity,member=member))
        message=self.bot.jobs.get_nowait()
        try:self.bot.handle(message)
        finally:self.bot.jobs.task_done(message)
        return message
    def test_real_direct_mention_routes_ai_and_mentions_original_member(self):
        value=self.deliver('<@!1905742018> 你好')
        self.assertTrue(value['direct_ai']);self.assertEqual(value['kind'],'ai');self.assertFalse(value['quick'])
        self.assertEqual(self.transport.post.call_args.kwargs['json']['messages'],[{'role':'user','content':'你好'}])
        self.assertEqual(self.bot.api.replies[-1][1],'<qqbot-at-user id="memberA" />\n好的')
        self.assertTrue(any('AI 对话' in row for row in self.bot.snapshot()['logs']))
    def test_direct_and_ai_prefix_share_same_private_multiturn_context(self):
        self.deliver('我叫甲','first');self.deliver('AI 我叫什么','second')
        messages=self.transport.post.call_args.kwargs['json']['messages']
        self.assertEqual([row['content'] for row in messages],['我叫甲','好的','我叫什么'])
        self.deliver('我叫乙','other','memberB');self.deliver('继续刚才的问题','third')
        self.assertNotIn('我叫乙',json.dumps(self.transport.post.call_args.kwargs['json'],ensure_ascii=False))
    def test_function_commands_keep_priority_over_direct_ai(self):
        with patch.object(self.bot.features,'run',return_value='查询结果'),patch.object(self.bot.features,'recognize',return_value='圣牌结果'):
            for i,text in enumerate(('帮助','抽卡统计 123456789','游戏签到 123456789','识图 魔法师')):
                value=self.deliver(text,'command'+str(i));self.assertFalse(value['direct_ai'])
        self.transport.post.assert_not_called()
    def test_non_mention_private_chat_or_unapproved_group_never_calls_ai(self):
        for i,text in enumerate(('你好','<@!1905742018> 你好','AI 你好')):
            self.bot.receive('GROUP_MESSAGE_CREATE',event(text,identity='plain'+str(i)))
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event('你好',identity='foreign',group='notAllowed'))
        self.assertTrue(self.bot.jobs.empty());self.transport.post.assert_not_called()
    def test_direct_ai_respects_group_enabled_switch_and_long_questions(self):
        value=self.deliver('问题'*600);self.assertTrue(value['direct_ai'])
        self.client.configure({**CONFIG,'group_enabled':False});self.transport.post.reset_mock()
        value=self.deliver('你好','disabled');self.assertFalse(value['direct_ai']);self.transport.post.assert_not_called()
    def test_non_mentioned_picture_keeps_holy_filter_and_never_becomes_ai(self):
        value=event('看看这张图片');value['attachments']=[{'content_type':'image/png','url':'https://gchat.qpic.cn/example.png'}]
        self.bot.receive('GROUP_MESSAGE_CREATE',value);message=self.bot.jobs.get_nowait()
        self.assertTrue(message['auto_image']);self.assertFalse(message['direct_ai'])
        with patch.object(self.bot.features,'recognize',return_value=None):self.bot.handle(message)
        self.transport.post.assert_not_called();self.assertEqual(self.bot.api.replies,[])

class ModernMentionTests(unittest.TestCase):
    def setUp(self):sessions_fixture.GroupSessionTests.setUp(self)
    def tearDown(self):sessions_fixture.GroupSessionTests.tearDown(self)
    def send(self,text,identity='modern',**fields):
        value=event(text,identity=identity);value.update(fields)
        self.bot.receive('GROUP_MESSAGE_CREATE',value)
        m=self.bot.jobs.get_nowait()
        try:self.bot.handle(m)
        finally:self.bot.jobs.task_done(m)
        return m
    def test_structured_is_you_routes_direct_chat_and_null_optional_fields(self):
        m=self.send('你好',mentions=[{'id':'bot','is_you':True}],msg_elements=None,attachments=None)
        self.assertTrue(m['direct_ai']);self.assertTrue(m['bot_mentioned']);self.assertEqual(m['kind'],'ai')
        self.assertEqual(self.transport.post.call_args.kwargs['json']['messages'],[{'role':'user','content':'你好'}])
        self.assertTrue(self.bot.api.replies[-1][1].startswith('<qqbot-at-user id="memberA" />'))
        self.assertEqual(self.bot.snapshot()['mention_events'],1)
    def test_exact_own_app_and_ready_user_tags_match_before_stripping(self):
        self.bot.bot_user_id='readyBotId'
        for i,text in enumerate(('<@!1234567890> 你好','<@1234567890> 你好','<@!readyBotId> 你好','<qqbot-at-user id="readyBotId" /> 你好')):
            m=self.send(text,identity=str(i));self.assertTrue(m['direct_ai'])
            self.assertEqual(self.transport.post.call_args.kwargs['json']['messages'][-1]['content'],'你好')
    def test_other_mentions_false_flags_and_plain_groups_never_trigger_ai(self):
        for i,fields in enumerate(({}, {'mentions':[{'is_you':False,'bot':True}]}, {'mentions':[{'is_you':'true'}]}, {'mentions':{'is_you':True}})):
            value=event('<@!otherBot> 你好',identity=str(i));value.update(fields);self.bot.receive('GROUP_MESSAGE_CREATE',value)
        self.assertTrue(self.bot.jobs.empty());self.transport.post.assert_not_called()
    def test_modern_prefixed_chat_and_local_session_controls_work(self):
        fields={'mentions':[{'is_you':True}]}
        self.send('AI 我叫甲',**fields);self.send('我叫什么',identity='second',**fields)
        self.assertEqual([r['content'] for r in self.transport.post.call_args.kwargs['json']['messages']],['我叫甲','好的','我叫什么'])
        count=self.transport.post.call_count
        for i,text in enumerate(('AI 会话','AI 新对话','AI清空')):self.send(text,identity='ctl'+str(i),**fields)
        self.assertEqual(self.transport.post.call_count,count)
    def test_functions_and_ordinary_images_keep_original_route(self):
        with patch.object(self.bot.features,'run',return_value='查询结果'),patch.object(self.bot.features,'recognize',return_value=None):
            m=self.send('抽卡统计',mentions=[{'is_you':True}]);self.assertFalse(m['direct_ai'])
            before=len(self.bot.api.replies)
            m=self.send('这张图片',identity='photo',attachments=[{'content_type':'image/png','url':'https://gchat.qpic.cn/f.png'}])
            self.assertTrue(m['auto_image']);self.assertFalse(m['direct_ai']);self.assertEqual(len(self.bot.api.replies),before)
        self.transport.post.assert_not_called()
    def test_mentioned_text_elements_are_accepted_without_forwarding_quoted_payload(self):
        self.send('继续聊天',mentions=[{'is_you':True}],msg_elements=[{'content':'引用内容不要发送'}])
        self.assertNotIn('引用内容',json.dumps(self.transport.post.call_args.kwargs['json'],ensure_ascii=False))
        self.assertEqual(self.transport.post.call_args.kwargs['json']['messages'],[{'role':'user','content':'继续聊天'}])
    def test_mention_helper_only_trusts_own_signals_and_true_boolean(self):
        self.assertTrue(bot_mentioned('GROUP_AT_MESSAGE_CREATE',{},'123'))
        self.assertTrue(bot_mentioned('GROUP_MESSAGE_CREATE',{'mentions':[{'is_you':True}]},'123'))
        self.assertFalse(bot_mentioned('GROUP_MESSAGE_CREATE',{'content':'<@!other>','mentions':[{'bot':True}]},'123'))
        self.assertFalse(bot_mentioned('C2C_MESSAGE_CREATE',{'mentions':[{'is_you':True}]},'123'))
        self.assertFalse(bot_mentioned('GROUP_MESSAGE_CREATE',{'mentions':[{'is_you':1}]},'123'))

class GatewayTimingTests(unittest.TestCase):
    def setUp(self):bot_fixture.BotTests.setUp(self)
    def tearDown(self):bot_fixture.BotTests.tearDown(self)
    def api(self):
        self.bot.api=Mock();self.bot.api.call.return_value={'url':'wss://api.sgroup.qq.com/websocket'};self.bot.api.access_token.return_value='mock-token'
    def socket(self,frames):
        socket=Mock();socket.sent=[];socket.ready=False
        def receive():
            frame=frames.pop(0)
            if isinstance(frame,Exception):raise frame
            if frame.get('t') in ('READY','RESUMED'):socket.ready=True
            return json.dumps(frame)
        def send(raw):
            body=json.loads(raw)
            if body['op']==1:self.assertTrue(socket.ready,'heartbeat must wait for authentication READY')
            socket.sent.append(body)
        socket.recv.side_effect=receive;socket.send.side_effect=send;return socket
    def ready(self):return {'op':0,'s':1,'t':'READY','d':{'session_id':'mock-session'}}
    def hello(self):return {'op':10,'d':{'heartbeat_interval':1000}}
    def stop_on_message(self,*args):self.bot.stop_event.set()
    def test_heartbeat_waits_for_ready_and_online_waits_for_ack(self):
        self.api();states=[]
        frames=[self.hello(),self.ready(),{'op':11},{'op':0,'s':2,'t':'GROUP_AT_MESSAGE_CREATE','d':event()}]
        socket=self.socket(frames);original=socket.recv.side_effect
        def receive():
            states.append(self.bot.online);return original()
        socket.recv.side_effect=receive
        with patch('websocket.create_connection',return_value=socket),patch.object(self.bot,'receive',side_effect=self.stop_on_message):self.bot._connect()
        self.assertEqual(socket.sent[1],{'op':1,'d':1});self.assertEqual(states[:3],[False,False,False]);self.assertTrue(states[-1])
        self.assertEqual(self.bot.snapshot()['heartbeat_acks'],1);socket.close.assert_called()
    def test_gateway_keeps_verified_tls_when_openssl_default_store_is_empty(self):
        self.api()
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.assertEqual(context.cert_store_stats()['x509_ca'],0)
        socket=self.socket([self.hello(),self.ready(),{'op':11},{'op':0,'s':2,'t':'GROUP_AT_MESSAGE_CREATE','d':event()}])
        with patch('genshin_assistant.bot.qq_bot.ssl.create_default_context',return_value=context),patch('websocket.create_connection',return_value=socket) as connect,patch.object(self.bot,'receive',side_effect=self.stop_on_message):
            self.bot._connect()
        actual=connect.call_args.kwargs['sslopt']['context']
        self.assertGreater(actual.cert_store_stats()['x509_ca'],0)
        self.assertEqual(actual.verify_mode,ssl.CERT_REQUIRED)
        self.assertTrue(actual.check_hostname)
        self.assertEqual(self.bot.heartbeat_acks,1)

    def test_missing_ack_recovers_same_session_instead_of_reidentifying(self):
        self.api();clock=[0]
        one=self.socket([self.hello(),self.ready()]);original=one.recv.side_effect
        def first_receive():
            if len(one.sent)>=2:clock[0]+=1.1;raise websocket.WebSocketTimeoutException()
            return original()
        one.recv.side_effect=first_receive
        two=self.socket([self.hello(),{'op':0,'s':3,'t':'RESUMED','d':{}},{'op':11},{'op':0,'s':4,'t':'GROUP_AT_MESSAGE_CREATE','d':event()}])
        with patch("genshin_assistant.bot.qq_bot.time.monotonic",side_effect=lambda:clock[0]),patch('websocket.create_connection',side_effect=[one,two]),patch.object(self.bot.stop_event,'wait',return_value=False),patch.object(self.bot,'receive',side_effect=self.stop_on_message):self.bot._connect()
        self.assertEqual(two.sent[0]['op'],6);self.assertEqual(two.sent[0]['d']['session_id'],'mock-session');self.assertEqual(two.sent[0]['d']['seq'],1)
        self.bot.api.invalidate_token.assert_not_called();self.assertEqual(self.bot.heartbeat_acks,1)
    def test_invalid_resume_falls_back_to_new_authentication(self):
        self.api();one=self.socket([self.hello(),self.ready(),{'op':9,'d':False}])
        two=self.socket([self.hello(),self.ready(),{'op':11},{'op':0,'s':2,'t':'GROUP_AT_MESSAGE_CREATE','d':event()}])
        with patch('websocket.create_connection',side_effect=[one,two]),patch.object(self.bot.stop_event,'wait',return_value=False),patch.object(self.bot,'receive',side_effect=self.stop_on_message):self.bot._connect()
        self.assertEqual(two.sent[0]['op'],2);self.bot.api.invalidate_token.assert_called_once()

class GatewayDiagnosticTests(unittest.TestCase):
    def test_error_hints_classify_without_leaking_exception_payloads(self):
        from genshin_assistant.bot.qq_bot import gateway_error
        import socket
        cases=[(ssl.SSLCertVerificationError('secret-token request headers'),'证书校验'),
               (socket.gaierror('secret-token hostname'),'域名解析'),
               (TimeoutError('secret-token URL'),'超时'),
               (websocket.WebSocketBadStatusException('secret-token response headers',403),'握手被拒绝'),
               (RuntimeError('secret-token'),'连接未完成')]
        for error,hint in cases:
            with self.subTest(error=type(error).__name__):
                text=gateway_error(error);self.assertIn(hint,text);self.assertNotIn('secret-token',text)

if __name__=='__main__':unittest.main()
