import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from genshin_assistant.features.daily_note.service import normalize,DailyNotes,NoteClient,NoteError,NoteVerificationRequired
from genshin_assistant.application.native_service import AssistantService
from genshin_assistant.integrations.miyoushe import Authorization,Role,SignError
from tests.bot.test_qq_bot import Response

AUTH=Authorization('12345','cookie_token=fixture','fixture-stoken');ROLE=Role('123456789','cn_gf01','测试角色')
DATA={'current_resin':76,'max_resin':200,'resin_recovery_time':'30000'}

class DailyNoteTests(unittest.TestCase):
    def test_actual_snapshot_and_recovery_use_server_maximum(self):
        value=normalize(DATA,ROLE,1000)
        self.assertEqual((value['current'],value['maximum'],value['recovery_at']),(76,200,31000));self.assertFalse(value['full'])
    def test_full_and_overflow_keep_real_values_without_negative_recovery(self):
        for current in (200,240):
            value=normalize({**DATA,'current_resin':current},ROLE,1000)
            self.assertEqual(value['current'],current);self.assertTrue(value['full']);self.assertEqual(value['recovery_seconds'],0)
    def test_missing_or_malformed_numbers_are_never_presented_as_zero(self):
        for value in ({},None,{**DATA,'current_resin':True},{**DATA,'max_resin':0},{**DATA,'current_resin':-1}):
            with self.subTest(value=value),self.assertRaises(NoteError):normalize(value,ROLE,1000)
        self.assertIsNone(normalize({**DATA,'resin_recovery_time':'unknown'},ROLE,1000)['recovery_at'])
    def test_non_full_zero_recovery_is_unknown_not_fabricated(self):
        self.assertIsNone(normalize({**DATA,'resin_recovery_time':'0'},ROLE,1000)['recovery_seconds'])
    def test_cache_is_isolated_by_account_and_role_and_manual_refresh_is_bounded(self):
        clock=[1000];notes=DailyNotes(clock=lambda:clock[0]);second=Authorization('98765','another-cookie','another-stoken')
        with patch('genshin_assistant.features.daily_note.service.NoteClient')as factory:
            factory.return_value.fetch.return_value=DATA
            notes.fetch(AUTH,ROLE);self.assertTrue(notes.fetch(AUTH,ROLE,force=True)['cached']);self.assertEqual(factory.call_count,1)
            notes.fetch(AUTH,Role('234567890','cn_gf01','角色乙'));notes.fetch(second,ROLE);self.assertEqual(factory.call_count,3)
            clock[0]+=11;notes.fetch(AUTH,ROLE,force=True);self.assertEqual(factory.call_count,4)
            notes.clear();notes.fetch(AUTH,ROLE);self.assertEqual(factory.call_count,5)
    def client(self,body,status=200):
        session=Mock();session.get.return_value=Response(body,status=status)
        client=NoteClient(AUTH,session=session);client.record_cookie='ltoken=fixture';client.device_fp='fixture-fp'
        return client,session
    def test_read_is_signed_get_to_fixed_endpoint_and_never_modifies_visibility(self):
        client,session=self.client({'retcode':0,'data':DATA})
        self.assertEqual(client.fetch(ROLE),DATA);session.get.assert_called_once()
        args=session.get.call_args
        self.assertIn('/dailyNote?role_id=123456789&server=cn_gf01',args.args[0]);self.assertIn('DS',args.kwargs['headers'])
        self.assertFalse(args.kwargs['allow_redirects']);session.post.assert_not_called()
    def test_permission_risk_and_login_failures_do_not_use_server_message(self):
        for code,error in ((10102,'开启'),(1034,'人工验证'),(10001,'过期'),(10101,'无法读取')):
            client,session=self.client({'retcode':code,'message':'PRIVATE_TOKEN','data':{}})
            with self.subTest(code=code),self.assertRaisesRegex((NoteError,SignError),error)as caught:client.fetch(ROLE)
            self.assertNotIn('PRIVATE_TOKEN',str(caught.exception));session.get.assert_called_once()
    def test_http_errors_and_oversized_data_are_bounded(self):
        client,session=self.client({},status=403)
        with self.assertRaisesRegex(NoteError,'403'):client.fetch(ROLE)
        client,session=self.client({'retcode':0,'data':DATA});session.get.return_value.content=b'x'*500001
        with self.assertRaisesRegex(NoteError,'过大'):client.fetch(ROLE)
    def test_guard_before_read_prevents_request(self):
        client,session=self.client({'retcode':0,'data':DATA});client.guard=Mock(side_effect=NoteError('登录已改变'))
        with self.assertRaises(NoteError):client.fetch(ROLE)
        session.get.assert_not_called()
    def test_verification_uses_official_relative_path_and_original_trace(self):
        client,session=self.client({'retcode':1034,'data':{}})
        session.get.return_value.headers={'x-trace-id':'trace:fixture:1'}
        with self.assertRaises(NoteVerificationRequired):client.fetch(ROLE)
        session.request.side_effect=[Response({'retcode':0,'data':{'gt':'fixturegt','challenge':'fixturechallenge','success':1}}),Response({'retcode':0,'data':{'challenge':'approved-proof'}})]
        start=client.verification_start(ROLE.uid)
        proof={'geetest_challenge':'fixturechallenge_tail','geetest_validate':'v','geetest_seccode':'s'}
        client.verification_finish({'uid':ROLE.uid,'nonce':start['nonce'],'proof':proof})
        for call in session.request.call_args_list:
            headers=call.kwargs['headers']
            self.assertEqual(headers['x-rpc-challenge_path'],'/genshin/api/dailyNote')
            self.assertEqual(headers['x-rpc-challenge_trace'],'trace:fixture:1')
            self.assertEqual(headers['x-rpc-challenge_game'],'2')
        self.assertEqual(json.loads(session.request.call_args.kwargs['data']),proof)
        session.get.return_value=Response({'retcode':0,'data':DATA})
        client.fetch(ROLE)
        self.assertEqual(session.get.call_args.kwargs['headers']['x-rpc-challenge'],'approved-proof')
    def test_failed_submission_retains_code_and_requires_fresh_human_attempt(self):
        import requests
        client,session=self.client({'retcode':1034,'data':{}});notes=DailyNotes()
        config={'gt':'fixturegt','challenge':'fixturechallenge','success':1}
        session.request.side_effect=[Response({'retcode':0,'data':config}),Response({'retcode':10306,'message':'PRIVATE_TOKEN','data':{}}),Response({'retcode':0,'data':config})]
        try:
            with patch('genshin_assistant.features.daily_note.service.NoteClient',return_value=client):
                with self.assertRaises(NoteVerificationRequired):notes.fetch(AUTH,ROLE)
                first=notes.verify_start(AUTH,ROLE,lambda:None);browser=notes.browser
                proof={'geetest_challenge':'fixturechallenge_tail','geetest_validate':'v','geetest_seccode':'s'}
                response=requests.post(first['url']+'/result',json=proof,headers={'Origin':browser.origin},timeout=3)
                self.assertFalse(response.json()['ok'])
                value=notes.verify_status(ROLE.uid,first['nonce'])
                self.assertEqual((value['status'],value['code']),('failed',10306))
                self.assertIn('10306',value['message']);self.assertNotIn('PRIVATE_TOKEN',value['message'])
                self.assertFalse(client.challenge);self.assertIsNone(client.challenge_scope)
                duplicate=requests.post(first['url']+'/result',json=proof,headers={'Origin':browser.origin},timeout=3)
                self.assertEqual(duplicate.status_code,409);self.assertEqual(session.request.call_count,2)
                second=notes.verify_start(AUTH,ROLE,lambda:None)
                self.assertNotEqual(first['nonce'],second['nonce']);self.assertTrue(browser.stop.is_set())
                with self.assertRaises(NoteError):notes.verify_status(ROLE.uid,first['nonce'])
                self.assertEqual(notes.verify_status(ROLE.uid,second['nonce'])['status'],'waiting')
                self.assertEqual(session.request.call_count,3)
        finally:notes.clear()
    def test_human_verification_is_scoped_to_note_role_and_keeps_secrets_off_page(self):
        import requests
        session=Mock();notes=DailyNotes()
        def response(method,url,**kwargs):
            if url.endswith('createVerification?is_high=true'):return Response({'retcode':0,'data':{'gt':'fixturegt','challenge':'fixturechallenge','success':1}})
            if url.endswith('verifyVerification'):return Response({'retcode':0,'data':{'challenge':'approved-proof'}})
            raise AssertionError('Unexpected verification endpoint')
        session.request.side_effect=response
        session.get.side_effect=lambda *a,**kw:Response({'retcode':0,'data':DATA}) if kw['headers'].get('x-rpc-challenge')=='approved-proof' else Response({'retcode':1034,'data':{}})
        def create(*args,**kwargs):
            client=NoteClient(*args,session=session,**kwargs);client.record_cookie='ltoken=PRIVATE_RECORD_TOKEN';client.device_fp='fixture-fp';return client
        try:
            with patch('genshin_assistant.features.daily_note.service.NoteClient',side_effect=create):
                with self.assertRaises(NoteVerificationRequired):notes.fetch(AUTH,ROLE)
                start=notes.verify_start(AUTH,ROLE,lambda:None);browser=notes.browser
                page=requests.get(start['url'],timeout=3).text
                self.assertIn('原神便笺',page)
                for secret in ('PRIVATE_RECORD_TOKEN','fixture-stoken','cookie_token=fixture'):self.assertNotIn(secret,page)
                with self.assertRaises(NoteError):notes.verify_status('another-role',start['nonce'])
                proof={'geetest_challenge':'fixturechallenge_tail','geetest_validate':'v','geetest_seccode':'s'}
                denied=requests.post(start['url']+'/result',json=proof,headers={'Origin':'https://other.test'},timeout=3);self.assertEqual(denied.status_code,403)
                accepted=requests.post(start['url']+'/result',json=proof,headers={'Origin':browser.origin},timeout=3);self.assertTrue(accepted.json()['ok'])
                self.assertEqual(notes.verify_status(ROLE.uid,start['nonce'])['status'],'accepted')
                notes.close_browser(True);self.assertTrue(notes.fetch(AUTH,ROLE,force=True)['available'])
                with self.assertRaises(NoteVerificationRequired):notes.fetch(AUTH,Role('234567890','cn_gf01','角色乙'))
        finally:notes.clear()
    def test_cancelled_note_verification_does_not_keep_approval(self):
        notes=DailyNotes();client=Mock();client.challenge='accepted';client.challenge_scope=(ROLE.uid,999999)
        browser=Mock();browser.client=client;notes.browser=browser
        notes.close_browser(False);browser.close.assert_called_once();self.assertEqual(client.challenge,'');self.assertIsNone(client.challenge_scope)
    def test_5003_reads_native_account_note_for_only_bound_role(self):
        client,session=self.client({'retcode':5003,'data':{}});events=[];client.diagnostic=events.append
        session.get.side_effect=[Response({'retcode':5003,'data':{}}),Response({'retcode':0,'data':DATA})]
        with patch('genshin_assistant.features.daily_note.service.MiyousheClient')as mys:
            mys.return_value.roles.return_value=[ROLE]
            self.assertEqual(client.fetch(ROLE),DATA)
        call=session.get.call_args;self.assertEqual(call.args[0],'https://api-takumi-record.mihoyo.com/game_record/genshin/aapi/widget/v2')
        headers=call.kwargs['headers'];self.assertIn('stoken=fixture-stoken',headers['Cookie']);self.assertNotIn('cookie_token',headers['Cookie'])
        self.assertEqual(headers['x-rpc-client_type'],'1');self.assertFalse(call.kwargs['allow_redirects']);session.request.assert_not_called()
        import hashlib
        stamp,random,signature=headers['DS'].split(',')
        self.assertEqual(signature,hashlib.md5(f'salt=t0qEgfub6cvueAPgR5m9aQWWVciEer7v&t={stamp}&r={random}'.encode()).hexdigest())
        self.assertEqual([(e['endpoint'],e['code'])for e in events],[('dailyNote',5003),('widget/v2',0)])
    def test_native_note_never_assumes_role_for_multi_role_or_missing_binding(self):
        for roles in ([],[Role('234567890','cn_gf01','角色乙')],[ROLE,Role('234567890','cn_gf01','角色乙')],[Role(ROLE.uid,'cn_qd01','同UID其他服')]):
            client,session=self.client({'retcode':5003,'data':{}})
            with self.subTest(roles=roles),patch('genshin_assistant.features.daily_note.service.MiyousheClient')as mys:
                mys.return_value.roles.return_value=roles
                with self.assertRaisesRegex(NoteError,'唯一确认'):client.fetch(ROLE)
                session.get.assert_called_once();session.request.assert_not_called()
    def test_native_note_rejects_explicit_other_role_and_server(self):
        for fields in ({'role':{'game_uid':'234567890'}},{'region':'cn_qd01'},{'game_role':{'uid':ROLE.uid,'server':'cn_qd01'}}):
            client,session=self.client({'retcode':5003,'data':{}})
            session.get.side_effect=[Response({'retcode':5003,'data':{}}),Response({'retcode':0,'data':{**DATA,**fields}})]
            with self.subTest(fields=fields),patch('genshin_assistant.features.daily_note.service.MiyousheClient')as mys:
                mys.return_value.roles.return_value=[ROLE]
                with self.assertRaisesRegex(NoteError,'其他角色|其他区服'):client.fetch(ROLE)
    def test_native_note_failure_does_not_start_or_repeat_captcha(self):
        for code in (1034,5003,-10001,10001):
            client,session=self.client({'retcode':5003,'data':{}})
            session.get.side_effect=[Response({'retcode':5003,'data':{}}),Response({'retcode':code,'message':'PRIVATE_TOKEN','data':{}})]
            with self.subTest(code=code),patch('genshin_assistant.features.daily_note.service.MiyousheClient')as mys:
                mys.return_value.roles.return_value=[ROLE]
                with self.assertRaises((NoteError,SignError))as caught:client.fetch(ROLE)
                self.assertNotIn('PRIVATE_TOKEN',str(caught.exception));self.assertNotIsInstance(caught.exception,NoteVerificationRequired)
                self.assertEqual(session.get.call_count,2);session.request.assert_not_called()
    def test_guard_after_binding_check_stops_native_read(self):
        client,session=self.client({'retcode':5003,'data':{}})
        with patch('genshin_assistant.features.daily_note.service.MiyousheClient')as mys:
            def changed():client.guard=Mock(side_effect=NoteError('账号已切换'));return [ROLE]
            mys.return_value.roles.side_effect=changed
            with self.assertRaisesRegex(NoteError,'切换'):client.fetch(ROLE)
            session.get.assert_called_once()
    def test_other_errors_do_not_use_native_widget(self):
        for code in (1034,10102,10001,-10001):
            client,session=self.client({'retcode':code,'data':{}})
            with self.subTest(code=code),patch('genshin_assistant.features.daily_note.service.MiyousheClient')as mys:
                with self.assertRaises((NoteError,SignError)):client.fetch(ROLE)
                mys.assert_not_called();session.get.assert_called_once()

class DailyNoteServiceTests(unittest.TestCase):
    def service(self):
        service=AssistantService.__new__(AssistantService);service.auth=AUTH;service.roles=[ROLE];service.daily_notes=Mock()
        service.daily_notes.fetch.return_value=normalize(DATA,ROLE,1000);return service
    def test_no_login_returns_unavailable_and_other_uid_does_not_fetch(self):
        service=self.service();service.auth=None;self.assertFalse(service.daily_note({'uid':ROLE.uid})['available'])
        service.auth=AUTH
        with self.assertRaises(NoteError):service.daily_note({'uid':'987654321'})
        service.daily_notes.fetch.assert_not_called()
    def test_rpc_whitelist_reaches_only_current_bound_role(self):
        service=self.service();result=service.dispatch('daily_note',{'uid':ROLE.uid,'region':ROLE.region})
        self.assertEqual(result['current'],76);self.assertEqual(service.daily_notes.fetch.call_args.args,(AUTH,ROLE))
    def test_failure_does_not_reuse_other_account_data(self):
        service=self.service();service.daily_notes.fetch.side_effect=NoteError('请开启便笺')
        value=service.daily_note({'uid':ROLE.uid});self.assertFalse(value['available']);self.assertNotIn('current',value)
    def test_auth_change_during_fetch_discards_result(self):
        service=self.service()
        def fetch(*args,**kwargs):service.auth=None;kwargs['guard']()
        service.daily_notes.fetch.side_effect=fetch
        self.assertFalse(service.daily_note({'uid':ROLE.uid})['available'])
    def test_expired_auth_renews_once_and_rechecks_same_role(self):
        service=self.service();renewed=Authorization('12345','new-cookie','new-stoken')
        service.daily_notes.fetch.side_effect=[SignError('过期','登录过期'),normalize(DATA,ROLE,1000)]
        def renew():service.auth=renewed
        service._renew=Mock(side_effect=renew)
        self.assertTrue(service.daily_note({'uid':ROLE.uid})['available']);service._renew.assert_called_once()
        self.assertEqual(service.daily_notes.fetch.call_count,2)
    def test_note_diagnostics_are_bounded_and_exclude_private_fields(self):
        with tempfile.TemporaryDirectory()as folder:
            service=self.service();service.data=Path(folder)
            for i in range(15):service._daily_note_diagnostic({'endpoint':'verifyVerification','code':10306,'cookie':'PRIVATE_COOKIE','proof':'PRIVATE_PROOF','uid':'PRIVATE_UID'})
            value=json.loads((service.data/'便笺查询诊断.json').read_text('utf8'))
            self.assertEqual(len(value),12);self.assertEqual(value[-1]['code'],10306)
            self.assertNotIn('PRIVATE',json.dumps(value));self.assertNotIn('uid',value[-1]);self.assertIn('time',value[-1])

if __name__=='__main__':unittest.main()
