"""App and web login accept cookie octets without accepting header injection."""
import unittest
from unittest.mock import Mock
from miyoushe import Authorization
from miyoushe_panels import OwnedClient,PanelError,cookie_value

class TokenAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.client=OwnedClient(Authorization('12345','cookie_token=fixture','test-stoken','test-mid'))
        self.addCleanup(self.client.close)
    def test_valid_cookie_octets_survive_app_authorization_exactly(self):
        for token in ('v2_base+64/token==','v2_jwt.part.signature','v2_percent%2Fencoded','legacy+token/with.pad=','v2_'+ 'x'*4093):
            with self.subTest(token_kind=token[:12]):
                self.client.record_cookie='';self.client.call=Mock(return_value={'ltoken':token,'uid':'12345'})
                self.client.prepare_authorization()
                field='ltoken_v2' if token.startswith('v2_') else 'ltoken'
                self.assertIn(';'+field+'='+token+';',self.client.record_cookie)
                self.assertTrue(cookie_value(token))
    def test_invalid_tokens_leave_authorization_empty(self):
        for token in (None,False,123,'','short','v2_unsafe;new=cookie','v2_unsafe\r\nHeader:value','v2_unsafe token','v2_unsafe,token','v2_unsafe"token','v2_unsafe\\token','v2_中文令牌','x'*4097):
            with self.subTest(token_type=type(token).__name__):
                self.client.call=Mock(return_value={'ltoken':token,'uid':'12345'})
                with self.assertRaises(PanelError):self.client.prepare_authorization()
                self.assertEqual(self.client.record_cookie,'')
    def test_wrong_account_never_grants_authorization(self):
        self.client.call=Mock(return_value={'ltoken':'v2_valid+token/==','uid':'54321'})
        with self.assertRaises(PanelError):self.client.prepare_authorization()
        self.assertEqual(self.client.record_cookie,'')
    def test_existing_authorization_does_not_exchange_again(self):
        self.client.record_cookie='ltoken_v2=existing';self.client.call=Mock(side_effect=AssertionError('no new token request'))
        self.client.prepare_authorization();self.client.call.assert_not_called()

if __name__=='__main__':unittest.main()
