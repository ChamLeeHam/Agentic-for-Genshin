"""Private verification delivery through actual QQ payloads, without network I/O."""
from dataclasses import replace
import time,unittest
from unittest.mock import Mock,patch
import tests.bot.test_community_sign as community
from tests.bot.test_qq_bot import message,AUTH,Response
from genshin_assistant.bot.qq_bot import QQApi,QQApiError,BotError,VerificationDeliveryPending
from genshin_assistant.ai.telemetry import TraceStore,request_context

LINK='https://verify.example.test/mys-community/PRIVATE-TOKEN'

class CommunityDeliveryTests(unittest.TestCase):
    def setUp(self):community.GroupCommunityTests.setUp(self)
    def tearDown(self):community.GroupCommunityTests.tearDown(self)
    def pair(self):
        self.bot._panel_pair(message(),self.key,'community-verify')
        return next(iter(self.bot.pending))
    def user(self,code,member='privateA'):
        m=message('社区验证 '+code,'',member);m['id']='new-'+str(time.monotonic_ns());return m
    def services(self):
        client=patch.object(self.bot.features,'client',return_value=(None,Mock(auth=AUTH),[]))
        verify=patch.object(self.bot.features.community_signs,'verification',return_value=LINK)
        return client,verify
    def test_actual_private_payload_delivers_link_without_media_upload(self):
        code=self.pair();http=Mock();calls=[]
        def respond(method,url,**kw):
            calls.append((url,kw.get('json')))
            if url.endswith('getAppAccessToken'):return Response({'access_token':'fixture','expires_in':7200})
            self.assertTrue(url.endswith('/messages'));return Response({'id':'accepted'})
        http.request.side_effect=respond;self.bot.api=QQApi('1234567890','fixture',http)
        client,verify=self.services()
        with client,verify,patch.object(self.bot,'_verification_qr',side_effect=AssertionError('QR must not be required')):
            self.bot.handle(self.user(code))
        payload=calls[-1][1]
        self.assertEqual(payload['msg_type'],0);self.assertIn(LINK,payload['content']);self.assertEqual(payload['msg_seq'],1)
        self.assertFalse(self.bot.pending);self.assertEqual(len(calls),2)
    def failed_delivery(self,code):
        with patch.object(self.bot.api,'reply',side_effect=QQApiError(400,'40054005','private_send',1)):
            with self.assertRaises(VerificationDeliveryPending) as caught:self.bot.handle(self.user(code))
        return str(caught.exception)
    def test_failed_text_preserves_same_link_and_expiry_for_manual_retry(self):
        code=self.pair();until=self.bot.pending[code]['until'];client,verify=self.services()
        with client,verify as generate,patch.object(self.bot.features.community_signs,'cancel') as cancel:
            hint=self.failed_delivery(code)
            self.assertIn('重新发送',hint);self.assertNotIn(LINK,hint)
            self.assertEqual(self.bot.pending[code]['stage'],'code');self.assertEqual(self.bot.pending[code]['until'],until)
            generate.assert_called_once();cancel.assert_not_called()
            self.bot.handle(self.user(code));generate.assert_called_once();self.assertFalse(self.bot.pending)
    def test_other_private_user_cannot_take_over_a_failed_delivery(self):
        code=self.pair();client,verify=self.services()
        with client,verify as generate:
            self.failed_delivery(code);n=len(self.bot.api.replies)
            with self.assertRaises(BotError):self.bot.handle(self.user(code,'privateB'))
            self.assertEqual(len(self.bot.api.replies),n);generate.assert_called_once();self.assertIn(code,self.bot.pending)
    def test_expired_pair_does_not_regenerate_or_send_cached_link(self):
        code=self.pair();client,verify=self.services()
        with client,verify as generate:
            self.failed_delivery(code);self.bot.pending[code]['until']=time.monotonic()-1
            with self.assertRaisesRegex(BotError,'社区签到'):self.bot.handle(self.user(code))
            generate.assert_called_once()
    def test_binding_change_invalidates_cached_verification(self):
        code=self.pair();client,verify=self.services()
        with client,verify:self.failed_delivery(code)
        changed=replace(AUTH,cookie='changed-cookie');self.bot.features.store.put(self.key,{'auth':changed.__dict__})
        with patch.object(self.bot.features,'client',return_value=(None,Mock(auth=changed),[])),patch.object(self.bot.features.community_signs,'cancel') as cancel:
            with self.assertRaisesRegex(BotError,'绑定账号已变更'):self.bot.handle(self.user(code))
            cancel.assert_called_once_with(self.key);self.assertFalse(self.bot.pending)
    def test_group_revocation_does_not_send_cached_link(self):
        code=self.pair();client,verify=self.services()
        with client,verify:
            self.failed_delivery(code);self.bot.allow_group({'group':'groupA','allowed':False});n=len(self.bot.api.replies)
            with self.assertRaises(BotError):self.bot.handle(self.user(code))
            self.assertEqual(len(self.bot.api.replies),n)
    def test_new_group_pair_retires_previous_delivery_context(self):
        code=self.pair();client,verify=self.services()
        with client,verify:self.failed_delivery(code)
        with patch.object(self.bot.features.community_signs,'cancel') as cancel:
            self.bot._panel_pair(message(),self.key,'community-verify')
            cancel.assert_called_once_with(self.key)
        self.assertNotIn(code,self.bot.pending);self.assertEqual(len(self.bot.pending),1)
    def test_retired_sender_cannot_cancel_a_new_pair(self):
        code=self.pair();client,_=self.services()
        def replace_pair(*args):
            self.bot._panel_pair(message(),self.key,'community-verify');return LINK
        with client,patch.object(self.bot.features.community_signs,'verification',side_effect=replace_pair),patch.object(self.bot.features.community_signs,'cancel') as cancel:
            with self.assertRaises(BotError):self.bot.handle(self.user(code))
            cancel.assert_called_once_with(self.key)
        self.assertNotIn(code,self.bot.pending);self.assertEqual(len(self.bot.pending),1)
    def test_invalid_code_hint_names_the_correct_group_command(self):
        with self.assertRaisesRegex(BotError,'社区签到'):self.bot.handle(self.user('INVALID'))
    def test_link_creation_failure_is_not_retained_as_a_delivery_retry(self):
        code=self.pair();client,_=self.services()
        with client,patch.object(self.bot.features.community_signs,'verification',side_effect=BotError('创建未完成')),patch.object(self.bot.features.community_signs,'cancel') as cancel:
            with self.assertRaisesRegex(BotError,'创建未完成'):self.bot.handle(self.user(code))
            self.assertFalse(self.bot.pending);cancel.assert_called_once_with(self.key)
    def test_http_diagnostics_identify_operation_and_sequence_without_content(self):
        for suffix,expected in (('files','private_upload'),('messages','private_send')):
            http=Mock();http.request.return_value=Response({'code':40054005,'message':'SECRET'},status=400)
            api=QQApi('1234567890','SECRET',http)
            with self.subTest(operation=expected),self.assertRaises(QQApiError) as caught:
                api._request('POST','https://api.sgroup.qq.com/v2/users/PRIVATE/'+suffix,json={'msg_seq':2,'content':LINK})
            e=caught.exception;self.assertEqual(e.operation,expected);self.assertEqual(e.qq_code,'40054005')
            self.assertEqual(e.msg_seq,2 if suffix=='messages' else None)
            self.assertNotIn('PRIVATE',str(e));self.assertNotIn('SECRET',str(e));self.assertNotIn('凭据',str(e))
    def test_persisted_failure_event_contains_no_url_or_platform_identity(self):
        store=TraceStore(self.bot.path.parent/'delivery-diagnostics');trace=store.begin('private','0'*64)
        http=Mock();http.request.return_value=Response({'code':40054005,'message':LINK},status=400)
        with request_context(trace),self.assertRaises(QQApiError):
            QQApi('1234567890','SECRET',http)._request('POST','https://api.sgroup.qq.com/v2/users/PRIVATE/messages',json={'msg_seq':1,'content':LINK})
        trace.fail('send_failed');trace.finish()
        raw=(store.directory/'请求链路.json').read_text('utf-8')
        self.assertIn('qq_private_send_failed',raw);self.assertIn('400',raw)
        for secret in ('PRIVATE','SECRET',LINK):self.assertNotIn(secret,raw)

if __name__=='__main__':unittest.main()
