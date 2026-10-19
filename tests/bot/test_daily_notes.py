"""Resin command routing, member isolation and human-verification delivery."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json,threading,time,unittest
from unittest.mock import Mock,patch
import tests.bot.test_qq_miyoushe_panels as panels_fixture
from tests.bot.test_qq_bot import AUTH,ROLES,message,event
from genshin_assistant.bot.qq_bot import BotError,key_for,private_error,VerificationDeliveryPending
from genshin_assistant.bot.daily_notes import MemberNoteVerificationRequired,format_note
from genshin_assistant.features.daily_note.service import NoteClient,NoteError,NoteVerificationRequired
from genshin_assistant.integrations.miyoushe import Role
from genshin_assistant.ai.business import business_request

RAW={'current_resin':123,'max_resin':200,'resin_recovery_time':36960}

def marked(text='树脂',group='groupA',member='memberA'):
    return {**message(text,group,member),'bot_mentioned':True}

class GroupNotesTests(unittest.TestCase):
    def setUp(self):
        panels_fixture.GroupPanelsTests.setUp(self)
        self.roles=patch('genshin_assistant.bot.qq_bot.MiyousheClient')
        self.client=self.roles.start().return_value;self.client.auth=AUTH;self.client.roles.return_value=ROLES
    def tearDown(self):
        self.roles.stop();panels_fixture.GroupPanelsTests.tearDown(self)
    def deliver(self,text='树脂',**kwargs):self.bot.handle(marked(text,**kwargs))
    def test_queries_real_member_binding_without_ai_or_signing(self):
        with patch.object(NoteClient,'fetch',return_value=RAW) as fetch,patch.object(self.bot.features.llm,'group_chat') as ai,patch.object(self.client,'sign') as sign:
            self.deliver()
        text=self.bot.api.replies[-1][1]
        self.assertIn('123 / 200',text);self.assertIn('预计回满',text);self.assertIn('数据时间',text)
        self.assertIn(ROLES[0].uid,text);self.assertEqual(fetch.call_count,1);ai.assert_not_called();sign.assert_not_called()
        self.assertEqual(next(iter(self.bot.features.member_notes.contexts[self.key].clients.values())).auth,AUTH)
    def test_unbound_and_foreign_uid_cannot_read(self):
        with patch.object(NoteClient,'fetch') as fetch:
            with self.assertRaises(BotError):self.deliver(member='unbound')
            with self.assertRaises(NoteError):self.deliver('树脂 987654321')
            fetch.assert_not_called()
    def test_multiple_roles_require_uid_and_selected_role_is_forwarded(self):
        extra=Role('234567890','cn_qd01','角色乙');self.client.roles.return_value=[*ROLES,extra]
        with patch.object(NoteClient,'fetch',return_value=RAW) as fetch:
            with self.assertRaises(NoteError):self.deliver()
            fetch.assert_not_called();self.deliver('原神便签 '+extra.uid)
            self.assertEqual(fetch.call_args.args[0],extra)
        self.assertIn(extra.uid,self.bot.api.replies[-1][1])
    def test_gateway_aliases_and_natural_requests_are_business_queries(self):
        for i,text in enumerate(('树脂','树脂查询','原神便笺','原神便签','便笺','便签','帮我查一下我的树脂','查一下原神便笺')):
            with self.subTest(text=text):
                self.bot.receive('GROUP_AT_MESSAGE_CREATE',event(text,identity='notes-'+str(i)))
                request=self.bot.jobs.get(timeout=1)
                self.assertFalse(request['direct_ai']);self.assertEqual(request['kind'],'query')
                with patch.object(NoteClient,'fetch',return_value=RAW):self.bot.handle(request)
                self.assertIn('123 / 200',self.bot.api.replies[-1][1])
                self.bot.jobs.task_done(request)
    def test_unmentioned_chatter_and_unapproved_groups_do_not_query(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',event('树脂'))
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event('树脂',identity='other-group',group='groupB'))
        self.assertTrue(self.bot.jobs.empty())
        self.bot.handle(message('树脂'));self.assertFalse(self.bot.api.replies)
    def test_private_query_does_not_use_desktop_binding(self):
        with patch.object(NoteClient,'fetch') as fetch:self.deliver(group='',member='private')
        fetch.assert_not_called();self.assertIn('回原来的群',self.bot.api.replies[-1][1])
    def test_cache_labels_snapshot_and_does_not_repeat_request(self):
        with patch.object(NoteClient,'fetch',return_value=RAW) as fetch:
            self.deliver();self.deliver()
        self.assertEqual(fetch.call_count,1);self.assertIn('快照',self.bot.api.replies[-1][1])
    def test_error_does_not_return_an_old_value(self):
        scope=self.bot.features.member_notes.context(self.key);scope.clock=lambda:100
        with patch.object(NoteClient,'fetch',return_value=RAW):self.deliver()
        scope.clock=lambda:111
        with patch.object(NoteClient,'fetch',side_effect=NoteError('便笺暂时不可用')):
            with self.assertRaises(NoteError):self.deliver()
        self.assertEqual(len(self.bot.api.replies),1)
    def test_verification_without_https_does_not_send_local_links(self):
        with patch.object(NoteClient,'fetch',side_effect=NoteVerificationRequired('manual',code=1034)):
            self.deliver()
        text=self.bot.api.replies[-1][1]
        self.assertIn('1034',text);self.assertIn('尚未部署',text);self.assertNotIn('127.0.0.1',text);self.assertFalse(self.bot.pending)
    def create_pair(self):
        self.bot.features.member_panels.verifier.server=Mock()
        with patch.object(NoteClient,'fetch',side_effect=NoteVerificationRequired('manual',code=1034)):self.deliver()
        return next(iter(self.bot.pending))
    def test_verification_link_only_in_fresh_private_reply_and_no_media_upload(self):
        code=self.create_pair();self.assertIn('便笺验证',self.bot.api.replies[-1][1]);self.assertNotIn('https://',self.bot.api.replies[-1][1])
        with patch.object(self.bot.features.member_notes,'verification',return_value='https://verify.example.test/mys-panel/note') as verify:
            self.deliver('便笺验证 '+code,group='',member='privateA')
        self.assertEqual(verify.call_args.args[:3],(self.key,AUTH,ROLES[0].uid))
        reply=self.bot.api.replies[-1];self.assertEqual(reply[0]['scope'],'c2c');self.assertIn('https://',reply[1]);self.assertIsNone(reply[-1])
        self.assertFalse(self.bot.pending);self.bot.features.member_panels.verifier.server=None
    def test_failed_private_delivery_keeps_same_link_without_creating_second_challenge(self):
        code=self.create_pair();notes=self.bot.features.member_notes
        with patch.object(notes,'verification',return_value='https://verify.example.test/mys-panel/note') as verify:
            with patch.object(self.bot.api,'reply',side_effect=BotError('not accepted')):
                with self.assertRaises(VerificationDeliveryPending):self.deliver('便笺验证 '+code,group='',member='privateA')
            self.assertEqual(self.bot.pending[code]['stage'],'code')
            with self.assertRaises(BotError):self.deliver('便笺验证 '+code,group='',member='privateB')
            self.deliver('便签验证 '+code,group='',member='privateA');self.assertEqual(verify.call_count,1)
        self.assertFalse(self.bot.pending);self.bot.features.member_panels.verifier.server=None
    def test_expired_code_and_other_purpose_cannot_start_verification(self):
        code=self.create_pair();self.bot.pending[code]['until']=0
        with self.assertRaises(BotError):self.deliver('便笺验证 '+code,group='',member='privateA')
        self.bot.pending[code]['until']=time.monotonic()+60
        with self.assertRaises(BotError):self.deliver('社区验证 '+code,group='',member='privateA')
        with self.assertRaises(BotError):self.deliver('便笺验证 '+code)
        self.bot.features.member_panels.verifier.server=None
    def test_guard_rechecks_binding_group_and_stop(self):
        notes=self.bot.features.member_notes
        guard=notes.guard(self.key,AUTH,self.bot._panel_permission('groupA',self.bot.config['app_id']))
        guard();self.bot.features.store.put(self.key,{'auth':replace(AUTH,stoken='changed-stoken').__dict__})
        with self.assertRaises(NoteError):guard()
        self.bot.features.store.put(self.key,{'auth':AUTH.__dict__});self.bot.allow_group({'group':'groupA','allowed':False})
        with self.assertRaises(Exception):guard()
    def test_private_role_lookup_uses_current_group_permission(self):
        code=self.create_pair()
        with patch.object(self.bot.features,'client',side_effect=NoteError('cancel')) as lookup:
            with self.assertRaises(NoteError):self.deliver('便笺验证 '+code,group='',member='privateA')
        self.assertIn('guard',lookup.call_args.kwargs)
        self.bot.features.member_panels.verifier.server=None
    def test_revoke_during_fetch_prevents_reply(self):
        def fetch(_):self.bot.features.store.remove(self.key);return RAW
        with patch.object(NoteClient,'fetch',side_effect=fetch):
            with self.assertRaises(NoteError):self.deliver()
        self.assertFalse(self.bot.api.replies)
    def test_different_members_and_groups_keep_separate_clients_and_snapshots(self):
        service=self.bot.features.member_notes
        keys=[self.key,key_for(self.bot.config['app_id'],'groupA','memberB'),key_for(self.bot.config['app_id'],'groupB','memberA')]
        for key in keys:self.bot.features.store.put(key,{'auth':AUTH.__dict__})
        with patch.object(NoteClient,'fetch',side_effect=[{**RAW,'current_resin':n} for n in (11,22,33)]) as fetch:
            values=[service.query(key,AUTH,ROLES,'',lambda:None) for key in keys]
        self.assertEqual(fetch.call_count,3)
        for n,text in zip((11,22,33),values):self.assertIn(str(n)+' / 200',text)
        self.assertEqual(len({id(service.contexts[key].clients[(ROLES[0].uid,ROLES[0].region)]) for key in keys}),3)
    def test_two_members_can_fetch_concurrently(self):
        service=self.bot.features.member_notes;other=key_for(self.bot.config['app_id'],'groupA','memberB')
        self.bot.features.store.put(other,{'auth':AUTH.__dict__});barrier=threading.Barrier(2)
        def fetch(_):barrier.wait(3);return RAW
        with patch.object(NoteClient,'fetch',side_effect=fetch),ThreadPoolExecutor(2) as pool:
            jobs=[pool.submit(service.query,key,AUTH,ROLES,'',lambda:None) for key in (self.key,other)]
            for job in jobs:self.assertIn('123 / 200',job.result(5))
    def test_verification_resets_deadline_but_keeps_original_member_and_role(self):
        service=self.bot.features.member_notes;scope=service.context(self.key);client=scope.client(AUTH,ROLES[0],lambda:None);client.challenge_path='/genshin/api/dailyNote'
        with patch.object(service.gateway,'register',return_value='https://verify.example.test/mys-panel/note') as register:
            service.verification(self.key,AUTH,ROLES[0].uid,ROLES,lambda:None)
        self.assertEqual(register.call_args.kwargs['purpose'],'notes');adapter=register.call_args.args[1]
        client.guard=lambda:(_ for _ in ()).throw(NoteError('expired request deadline'))
        with patch.object(client,'verification_finish',side_effect=lambda _:client.guard()):adapter.verification_finish({})
        self.bot.features.store.remove(self.key)
        with patch.object(client,'verification_finish') as finish:
            with self.assertRaises(NoteError):adapter.verification_finish({})
            finish.assert_not_called()
    def test_unbind_and_stop_clear_cached_clients(self):
        service=self.bot.features.member_notes
        with patch.object(NoteClient,'fetch',return_value=RAW):self.deliver()
        self.deliver('解除绑定');self.assertNotIn(self.key,service.contexts)
        self.bot.features.store.put(self.key,{'auth':AUTH.__dict__})
        with patch.object(NoteClient,'fetch',return_value=RAW):self.deliver()
        self.bot.stop();self.assertFalse(service.contexts)
    def test_actions_require_current_request_and_exclude_advice_or_other_people(self):
        self.assertEqual(business_request('帮我查一下树脂').command,'树脂')
        self.assertEqual(business_request('原神便笺麻烦查一下',proposed='daily_note',model=True).command,'树脂')
        for text in ('不要查我的树脂','帮我查询别人的树脂','树脂怎么用','帮我分析树脂使用方案'):
            self.assertIsNone(business_request(text))
    def test_full_and_missing_recovery_are_explicit_and_known_errors_are_actionable(self):
        value={'uid':ROLES[0].uid,'nickname':'测试','current':200,'maximum':200,'full':True,'recovery_seconds':0,'recovery_at':100,'checked_at':100}
        self.assertIn('已回满',format_note(value))
        self.assertIn('未返回回满时间',format_note({**value,'current':100,'full':False,'recovery_seconds':None}))
        self.assertIn('重新绑定',private_error(NoteError('登录过期，请重新绑定。')))

class NotesGatewayTests(unittest.TestCase):
    setUp=panels_fixture.GatewayTests.setUp
    tearDown=panels_fixture.GatewayTests.tearDown
    start=panels_fixture.GatewayTests.start
    def test_notes_page_returns_to_resin_command_and_hides_credentials(self):
        self.start();client=Mock();client.pending=None
        client.verification_start.return_value={'nonce':'fixture','config':{'version':3,'gt':'fixture','challenge':'fixture','success':1}}
        url=self.verifier.register(('notes','member-a'),client,'123456789',lambda:None,purpose='notes')
        path=url.split(self.verifier.config['origin'])[1]
        result=self.http.get(self.address+path,headers=self.headers,timeout=5)
        self.assertEqual(result.status_code,200);self.assertIn('便笺',result.text);self.assertIn('树脂',result.text);self.assertNotIn('面板',result.text);self.assertNotIn('123456789',result.text)
        client.verification_finish.side_effect=NoteError('便笺验证未接受（10306），请回群重新查询。')
        response=self.http.post(self.address+path+'/result',headers={**self.headers,'Origin':self.verifier.config['origin'],'Content-Type':'application/json'},json={},timeout=5)
        self.assertFalse(response.json()['ok']);self.assertIn('10306',response.json()['message']);client.verification_finish.assert_called_once()

if __name__=='__main__':unittest.main()
