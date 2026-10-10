import json,unittest
from unittest.mock import Mock
import requests
from genshin_assistant.common.captcha_browser import CaptchaBrowser
from genshin_assistant.features.panels.showcase import PanelError
from genshin_assistant.integrations.miyoushe import SignError

class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.client=Mock();self.client.record_cookie='fixture-private-cookie-never-in-browser';self.client.verification_start.return_value={'nonce':'fixture-native-nonce','config':{'version':3,'gt':'fixture-public-gt','challenge':'fixture-public-challenge','offline':False,'new_captcha':True}}
        self.browser=CaptchaBrowser(self.client,'123456789',error_types=(PanelError,SignError));self.http=requests.Session();self.http.trust_env=False
    def tearDown(self):self.browser.close();self.http.close()
    def post(self,**kwargs):
        return self.http.post(self.browser.url+'/result',headers={'Origin':self.browser.origin,'Content-Type':'application/json'},data=json.dumps({'geetest_challenge':'fixture-challenge','geetest_validate':'fixture-validate','geetest_seccode':'fixture-seccode'}),timeout=5,**kwargs)
    def test_widget_page_contains_only_public_config_and_listener_is_loopback(self):
        response=self.http.get(self.browser.url,timeout=5)
        self.assertEqual(response.status_code,200);self.assertNotIn(self.client.record_cookie,response.text)
        self.assertNotIn('123456789',response.text);self.assertIn('static/tools/gt.js',response.text);self.assertIn('"product": "bind"',response.text)
        self.assertEqual(self.browser.server.server_address[0],'127.0.0.1');self.assertEqual(response.headers['Cache-Control'],'no-store')
    def test_wrong_path_origin_and_oversized_body_never_submit_to_miyoushe(self):
        self.assertEqual(self.http.get(self.browser.origin+'/wrong',timeout=5).status_code,404)
        self.assertEqual(self.http.post(self.browser.url+'/result',json={},headers={'Origin':'https://other.example'},timeout=5).status_code,403)
        self.assertEqual(self.http.post(self.browser.url+'/result',data='x'*9000,headers={'Origin':self.browser.origin,'Content-Type':'application/json'},timeout=5).status_code,413)
        self.client.verification_finish.assert_not_called()
    def test_human_proof_is_submitted_once_and_status_controls_next_step(self):
        self.assertEqual(self.browser.view()['status'],'waiting');response=self.post();self.assertTrue(response.json()['ok'])
        self.assertEqual(self.browser.view()['status'],'accepted');self.client.verification_finish.assert_called_once()
        payload=self.client.verification_finish.call_args.args[0];self.assertEqual(payload['uid'],'123456789');self.assertEqual(payload['nonce'],'fixture-native-nonce')
        self.assertEqual(self.post().status_code,409);self.client.verification_finish.assert_called_once()
    def test_api_rejection_is_preserved_without_an_automatic_replay(self):
        self.client.verification_finish.side_effect=SignError('验证码提交未完成（代码 10306）','需验证',10306)
        self.assertFalse(self.post().json()['ok']);self.assertEqual(self.browser.view()['code'],10306);self.assertEqual(self.browser.view()['status'],'failed')
        self.assertEqual(self.post().status_code,409)
    def test_changed_account_and_cancel_prevent_proof_submission(self):
        self.browser.guard=Mock(side_effect=PanelError('账号已切换'))
        response=self.post();self.assertFalse(response.json()['ok']);self.client.verification_finish.assert_not_called()
        self.browser.close();self.assertTrue(self.browser.stop.is_set());self.assertIsNone(self.client.pending)
        with self.assertRaises(requests.RequestException):self.http.get(self.browser.url,timeout=1)

    def test_retired_browser_cannot_clear_a_new_challenge(self):
        new_pending=('new-nonce','123456789','new-challenge',999999999)
        self.client.pending=new_pending
        self.browser.close()
        self.assertIs(self.client.pending,new_pending)

if __name__=='__main__':unittest.main()
