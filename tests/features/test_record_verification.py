import hashlib,json,time,unittest
from unittest.mock import Mock
from genshin_assistant.integrations.miyoushe import Authorization,SignError
from genshin_assistant.features.battles.verification import RecordVerification,take_headers,invalidate,RECORD_PATHS,SALT
from genshin_assistant.features.battles.records import RecordClient,BattleVerificationRequired
from tests.features.test_battle_records import Response,abyss,AUTH,ROLE

class VerificationTests(unittest.TestCase):
    def setUp(self):
        invalidate(AUTH);self.session=Mock();self.manager=RecordVerification(self.session)
        self.config={'gt':'a'*32,'challenge':'b'*32,'success':1,'new_captcha':1}
    def tearDown(self):invalidate(AUTH)
    def start(self,kind='abyss',phase='current'):
        self.session.request.return_value=Response({'retcode':0,'data':self.config})
        return self.manager.start(AUTH,ROLE.uid,kind,phase,'single')
    def proof(self):return {'geetest_challenge':'b'*32+'01','geetest_validate':'c'*32,'geetest_seccode':'c'*32+'|jordan'}
    def finish(self,start,challenge='server-accepted-token'):
        self.session.request.return_value=Response({'retcode':0,'data':{'challenge':challenge}})
        return self.manager.finish(AUTH,{'nonce':start['nonce'],'proof':self.proof()})
    def headers(self,auth=AUTH,uid=ROLE.uid,kind='abyss',phase='current',mode='single'):
        return take_headers(auth,uid,kind,phase,mode)
    def test_english_error_hint_and_msg_fallback_keep_no_identifiers(self):
        from genshin_assistant.features.battles.verification import server_hint
        self.assertEqual(server_hint('invalid_challenge_path'),'invalid challenge path')
        self.assertEqual(server_hint('no validate cache found secret-token 109699840 https://secret.invalid/'+('c'*32)), 'no validate cache found token')
        diagnostics=[];self.manager.diagnostic=diagnostics.append
        self.session.request.return_value=Response({'retcode':10306,'msg':'invalid_challenge_path','data':None})
        with self.assertRaises(SignError) as exc:self.manager.start(AUTH,ROLE.uid,'abyss','current','single')
        self.assertIn('invalid challenge path',str(exc.exception));self.assertTrue(diagnostics[-1]['server_message_present'])
        self.assertEqual(diagnostics[-1]['server_hint'],'invalid challenge path')
    def test_10306_submission_is_stage_specific_and_redacted(self):
        diagnostics=[];self.manager.diagnostic=diagnostics.append;start=self.start()
        self.session.request.return_value=Response({'retcode':10306,'message':'验证参数不合法 secret-cookie-token 109699840 https://example.test/token','data':{'private':'must-not-persist'}})
        with self.assertRaises(SignError) as exc:self.manager.finish(AUTH,{'nonce':start['nonce'],'proof':self.proof()})
        self.assertEqual(exc.exception.stage,'验证码结果提交');self.assertIn('原因尚未确认',str(exc.exception));self.assertNotIn('过期',str(exc.exception))
        self.assertEqual(diagnostics[-1]['stage'],'提交人工验证结果');self.assertEqual(diagnostics[-1]['code'],10306)
        encoded=json.dumps(diagnostics,ensure_ascii=False)
        for private in ('secret-cookie-token','109699840','must-not-persist',self.proof()['geetest_validate'],AUTH.cookie):self.assertNotIn(private,encoded+str(exc.exception))
        self.assertEqual(self.session.request.call_count,2);self.assertEqual(self.headers(),{})
    def test_10306_creation_is_not_confused_with_submission(self):
        diagnostics=[];self.manager.diagnostic=diagnostics.append
        self.session.request.return_value=Response({'retcode':10306,'message':'验证请求异常','data':None})
        with self.assertRaises(SignError) as exc:self.manager.start(AUTH,ROLE.uid,'abyss','current','single')
        self.assertEqual(exc.exception.stage,'验证码生成');self.assertEqual(diagnostics[-1]['stage'],'生成验证码')
        self.assertFalse(self.manager.pending);self.assertEqual(self.session.request.call_count,1)
    def test_diagnostic_failure_cannot_repeat_or_prevent_legitimate_verification(self):
        def broken(_):raise OSError('diagnostic path unavailable')
        self.manager.diagnostic=broken;start=self.start();self.assertTrue(self.finish(start)['server_accepted'])
        self.assertEqual(self.session.request.call_count,2)
    def test_creation_is_read_only_bound_to_actual_record_path(self):
        start=self.start(phase='previous');call=self.session.request.call_args
        self.assertEqual(self.session.request.call_count,1);self.assertEqual(call.args[0],'GET');self.assertTrue(call.args[1].endswith('/createVerification'))
        self.assertEqual(call.kwargs['params'],{'is_high':'true'})
        self.assertEqual(call.kwargs['headers']['x-rpc-challenge_path'],RECORD_PATHS['abyss'])
        self.assertNotIn(AUTH.cookie,json.dumps(start));self.assertNotIn(AUTH.stoken,json.dumps(start));self.assertNotIn('uid',start['config'])
        self.assertEqual(start['config']['version'],3);self.assertEqual(len(self.manager.pending),1)
    def test_human_proof_submitted_once_to_record_issuer(self):
        start=self.start();result=self.finish(start);call=self.session.request.call_args
        self.assertTrue(result['server_accepted']);self.assertTrue(result['ready']);self.assertNotIn('server-accepted-token',json.dumps(result))
        self.assertEqual(self.session.request.call_count,2);self.assertEqual(call.args[0],'POST')
        self.assertEqual(call.args[1],'https://api-takumi-record.mihoyo.com/game_record/app/card/wapi/verifyVerification')
        self.assertEqual(json.loads(call.kwargs['data']),self.proof());self.assertFalse(call.kwargs['allow_redirects'])
        self.assertEqual(call.kwargs['headers']['x-rpc-challenge_path'],RECORD_PATHS['abyss'])
        stamp,random,digest=call.kwargs['headers']['DS'].split(',')
        self.assertEqual(digest,hashlib.md5(f"salt={SALT}&t={stamp}&r={random}&b={call.kwargs['data']}&q=".encode()).hexdigest())
        self.assertEqual(self.headers(),{'x-rpc-challenge':'server-accepted-token'});self.assertEqual(self.headers(),{})
        with self.assertRaises(SignError):self.manager.finish(AUTH,{'nonce':start['nonce'],'proof':self.proof()})
        self.assertEqual(self.session.request.call_count,2)
    def test_account_change_expiry_and_cancel_never_submit(self):
        for case in ('account','expiry','cancel'):
            start=self.start();auth=AUTH
            if case=='account':auth=Authorization('99999','other-cookie','other-stoken')
            elif case=='expiry':self.manager.pending[start['nonce']]['expires']=0
            else:self.manager.cancel_all()
            before=self.session.request.call_count
            with self.assertRaises(SignError):self.manager.finish(auth,{'nonce':start['nonce'],'proof':self.proof()})
            self.assertEqual(self.session.request.call_count,before)
    def test_invalid_human_result_never_posts(self):
        for mutate in ('challenge','missing','extra'):
            start=self.start();proof=self.proof()
            if mutate=='challenge':proof['geetest_challenge']='wrong-challenge'
            elif mutate=='missing':proof.pop('geetest_validate')
            else:proof['Cookie']='must-never-forward'
            before=self.session.request.call_count
            with self.assertRaises(SignError):self.manager.finish(AUTH,{'nonce':start['nonce'],'proof':proof})
            self.assertEqual(self.session.request.call_count,before)
    def test_server_rejection_never_approves_or_auto_retries(self):
        start=self.start();self.session.request.return_value=Response({'retcode':-3102,'message':'raw-secret','data':{}})
        with self.assertRaises(SignError) as exc:self.manager.finish(AUTH,{'nonce':start['nonce'],'proof':self.proof()})
        self.assertNotIn('raw-secret',str(exc.exception));self.assertEqual(self.headers(),{});self.assertEqual(self.session.request.call_count,2)
    def test_missing_invalid_server_token_not_replaced_by_widget_challenge(self):
        for data in ({},{'challenge':''},{'challenge':'bad\r\nCookie:secret'},{'challenge':True}):
            start=self.start();self.session.request.return_value=Response({'retcode':0,'data':data})
            with self.assertRaises(SignError):self.manager.finish(AUTH,{'nonce':start['nonce'],'proof':self.proof()})
            self.assertEqual(self.headers(),{})
    def test_network_uncertainty_does_not_replay_proof(self):
        start=self.start();self.session.request.side_effect=OSError('private request details')
        with self.assertRaises(SignError) as exc:self.manager.finish(AUTH,{'nonce':start['nonce'],'proof':self.proof()})
        self.assertNotIn('private request',str(exc.exception));self.assertEqual(self.session.request.call_count,2);self.assertEqual(self.headers(),{})
    def test_unsupported_v4_is_not_falsely_approved(self):
        self.config={'gt':'a'*32,'use_v4':True,'risk_type':'slide'}
        with self.assertRaises(SignError):self.start()
        self.assertEqual(self.headers(),{});self.assertEqual(self.session.request.call_count,1)
    def test_invalid_creation_does_not_approve_or_retry(self):
        self.session.request.return_value=Response({'retcode':-3102,'data':{},'message':'raw-secret'})
        with self.assertRaises(SignError) as exc:self.manager.start(AUTH,ROLE.uid,'abyss','current','single')
        self.assertNotIn('raw-secret',str(exc.exception));self.assertEqual(self.headers(),{});self.assertEqual(self.session.request.call_count,1)
    def test_scope_or_account_mismatch_cannot_consume_token(self):
        start=self.start();self.finish(start)
        other=Authorization(AUTH.account_id,AUTH.cookie,AUTH.stoken,device_id='different-device')
        for kwargs in ({'auth':other},{'uid':'987654321'},{'kind':'theater'},{'phase':'previous'},{'mode':'mp'}):self.assertEqual(self.headers(**kwargs),{})
        self.assertEqual(self.headers(),{'x-rpc-challenge':'server-accepted-token'})
    def test_server_token_only_sent_to_selected_query_once(self):
        start=self.start(phase='previous');self.finish(start)
        session=Mock();session.get.return_value=Response({'retcode':0,'data':abyss()});client=RecordClient(AUTH,session)
        client.fetch(ROLE,'abyss',phase='current',verify=False);self.assertNotIn('x-rpc-challenge',session.get.call_args.kwargs['headers'])
        client.fetch(ROLE,'abyss',phase='previous',verify=False);headers=session.get.call_args.kwargs['headers']
        self.assertEqual(headers['x-rpc-challenge'],'server-accepted-token');self.assertNotIn('x-rpc-validate',headers);self.assertNotIn('x-rpc-seccode',headers)
        self.assertEqual(headers['x-rpc-app_version'],'2.114.0')
        client.fetch(ROLE,'abyss',phase='previous',verify=False);self.assertNotIn('x-rpc-challenge',session.get.call_args.kwargs['headers'])
    def test_untrusted_verification_path_never_networks(self):
        with self.assertRaises(SignError):self.manager.request(AUTH,'POST','verifyVerification','https://evil.invalid/',self.proof())
        self.session.request.assert_not_called()
    def test_success_with_informational_aigis_header_not_false_failure(self):
        session=Mock();response=Response({'retcode':0,'data':abyss()});response.headers={'x-rpc-aigis':'informational'};session.get.return_value=response
        result=RecordClient(AUTH,session).fetch(ROLE,'abyss',verify=False);self.assertEqual(result['metrics'][0]['value'],'36 星')
    def test_5003_message_does_not_instruct_phone_verification(self):
        session=Mock();session.get.return_value=Response({'retcode':5003,'data':None})
        with self.assertRaises(BattleVerificationRequired) as exc:RecordClient(AUTH,session).fetch(ROLE,'abyss',verify=False)
        self.assertEqual(exc.exception.code,5003);self.assertIn('验证本次查询',str(exc.exception));self.assertNotIn('先在米游社 App 完成',str(exc.exception));self.assertEqual(session.get.call_count,1)

if __name__=='__main__':unittest.main()
