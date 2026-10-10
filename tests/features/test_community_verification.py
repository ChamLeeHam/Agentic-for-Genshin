import json,time,unittest,threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from genshin_assistant.features.signin.verification import CommunityVerification
from genshin_assistant.integrations.miyoushe import Authorization,MiyousheClient,SignError

AUTH=Authorization('12345','private-fixture-cookie','private-fixture-stoken','fixture-mid','fixture-device')
CONFIG={'retcode':0,'data':{'gt':'fixture-gt','challenge':'fixture-challenge','success':1,'new_captcha':True}}
PROOF={'geetest_challenge':'fixture-challenge-suffix','geetest_validate':'fixture-validate','geetest_seccode':'fixture-validate|jordan'}
class Response:
    def __init__(self,body,status=200):self.body=body;self.status_code=status;self.headers={}
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def iter_content(self,*_):yield json.dumps(self.body).encode()

class CommunityVerificationTests(unittest.TestCase):
    def setUp(self):
        self.http=Mock();self.http.request.side_effect=[Response(CONFIG),Response({'retcode':0,'data':{'challenge':'server-authorization'}})]
        self.guard=Mock();self.reports=[]
        self.verifier=CommunityVerification(MiyousheClient(AUTH,self.http),self.guard,self.reports.append)
    def start(self):return self.verifier.verification_start(AUTH.account_id)
    def finish(self,start):return self.verifier.verification_finish({'uid':AUTH.account_id,'nonce':start['nonce'],'proof':PROOF})
    def test_bbs_challenge_is_not_treated_as_sign_risk_and_only_server_token_is_used(self):
        start=self.start();self.assertEqual(start['config']['version'],3);self.assertFalse(start['config']['offline'])
        self.assertNotIn(AUTH.cookie,json.dumps(start));self.assertNotIn(AUTH.stoken,json.dumps(start))
        self.assertTrue(self.finish(start)['server_accepted'])
        self.assertEqual(self.http.request.call_count,2)
        get,post=self.http.request.call_args_list
        self.assertEqual(get.args[:2],('GET','https://bbs-api.miyoushe.com/misc/api/createVerification'))
        self.assertEqual(get.kwargs['params'],{'is_high':'true'})
        self.assertEqual(post.args[:2],('POST','https://bbs-api.miyoushe.com/misc/api/verifyVerification'))
        self.assertEqual(json.loads(post.kwargs['data']),PROOF);self.assertFalse(post.kwargs['allow_redirects'])
        self.assertEqual(self.verifier.take_headers(AUTH),{'x-rpc-challenge':'server-authorization'})
        self.assertEqual(self.verifier.take_headers(AUTH),{})
        for private in (AUTH.cookie,AUTH.stoken,PROOF['geetest_validate'],'server-authorization'):
            self.assertNotIn(private,json.dumps(self.reports))
    def test_invalid_scope_nonce_proof_expiry_and_cancel_never_submit(self):
        for case in ('scope','nonce','proof','expiry','cancel','guard'):
            with self.subTest(case=case):
                self.setUp();start=self.start();p={'uid':AUTH.account_id,'nonce':start['nonce'],'proof':dict(PROOF)}
                if case=='scope':p['uid']='67890'
                if case=='nonce':p['nonce']='other-nonce'
                if case=='proof':p['proof']['geetest_challenge']='other-challenge'
                if case=='expiry':self.verifier.pending=(*self.verifier.pending[:3],0,self.verifier.pending[4])
                if case=='cancel':self.verifier.cancel()
                if case=='guard':self.guard.side_effect=SignError('账号已切换')
                with self.assertRaises(SignError):self.verifier.verification_finish(p)
                self.assertEqual(self.http.request.call_count,1)
    def test_rejected_verification_does_not_authorize_or_retry(self):
        self.http.request.side_effect=[Response(CONFIG),Response({'retcode':10306,'data':None,'message':'private-response'})]
        start=self.start()
        with self.assertRaises(SignError) as caught:self.finish(start)
        self.assertEqual(caught.exception.code,10306);self.assertNotIn('private-response',str(caught.exception))
        self.assertEqual(self.verifier.take_headers(AUTH),{})
        with self.assertRaises(SignError):self.finish(start)
        self.assertEqual(self.http.request.call_count,2)
    def test_completed_authorization_is_bound_to_login_and_expires(self):
        start=self.start();self.finish(start)
        other=Authorization('67890','other-cookie','other-stoken')
        self.assertEqual(self.verifier.take_headers(other),{});self.assertEqual(self.verifier.take_headers(AUTH),{})
        self.verifier.approved=('server-authorization',time.monotonic()-1)
        self.assertEqual(self.verifier.take_headers(AUTH),{})
    def test_cancel_while_submission_is_in_flight_cannot_restore_authorization(self):
        entered=threading.Event();release=threading.Event()
        def response(method,*args,**kwargs):
            if method=='GET':return Response(CONFIG)
            entered.set();release.wait(3);return Response({'retcode':0,'data':{'challenge':'server-authorization'}})
        self.http.request.side_effect=response;start=self.start()
        with ThreadPoolExecutor(1) as pool:
            pending=pool.submit(self.finish,start);self.assertTrue(entered.wait(2));self.assertTrue(self.verifier.waiting())
            self.verifier.cancel();release.set()
            with self.assertRaises(SignError):pending.result(timeout=3)
        self.assertEqual(self.verifier.take_headers(AUTH),{});self.assertFalse(self.verifier.active())
