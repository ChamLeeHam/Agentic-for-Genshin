import tempfile,unittest,threading,io
from PIL import Image
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock,patch
from tests.paths import REPO_ROOT
from tests.bot.test_qq_bot import FakeApi,FakeQr,message,AUTH
from genshin_assistant.bot.qq_bot import QQBot,key_for,BotError
from genshin_assistant.integrations.miyoushe import SignError,MiyousheClient

class GroupCommunityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=REPO_ROOT/'tmp')
        self.bot=QQBot(Path(self.temp.name),api_factory=FakeApi,qr_factory=FakeQr)
        self.bot.configure({'app_id':'1234567890','secret':'fixture-secret'});self.bot.groups['groupA']=True
        self.bot.allow_group({'group':'groupA','allowed':True});self.bot.api=FakeApi();self.bot.online=True
        self.key=key_for('1234567890','groupA','memberA');self.bot.features.store.put(self.key,{'auth':AUTH.__dict__})
    def tearDown(self):self.bot.stop();self.temp.cleanup()
    def rejection(self):return SignError('需要社区验证码','需验证',1034,'原神社区签到','api_code')
    def deployed(self):self.bot.features.member_panels.verifier.server=Mock()
    def test_unconfigured_gateway_does_not_give_remote_user_a_localhost_link(self):
        with patch.object(self.bot.features,'run',side_effect=self.rejection()) as run:self.bot.handle(message('社区签到'))
        run.assert_called_once();text=self.bot.api.replies[-1][1]
        self.assertIn('米游社 App',text);self.assertNotIn('127.0.0.1',text);self.assertFalse(self.bot.pending)
        self.assertEqual(self.bot.features.store.get(self.key).get('community_day'),None)
    def test_pair_link_stays_private_and_returns_to_original_group(self):
        self.deployed()
        with patch.object(self.bot.features,'run',side_effect=self.rejection()):self.bot.handle(message('社区签到'))
        code=next(iter(self.bot.pending));self.assertEqual(self.bot.pending[code]['key'],self.key)
        self.assertEqual(self.bot.pending[code]['kind'],'community-verify');self.assertIn('社区验证 '+code,self.bot.api.replies[-1][1])
        with patch.object(self.bot.features,'client',return_value=(None,Mock(auth=AUTH),[])),patch.object(self.bot.features.community_signs,'verification',return_value='https://verify.example.test/mys-community/fixture') as verify:
            self.bot.handle(message('社区验证 '+code,'','privateA'))
            self.assertEqual(verify.call_args.args[:2],(self.key,AUTH))
        text=self.bot.api.replies[-1][1];self.assertIn('https://verify.example.test/mys-community/',text);self.assertIn('回原群',text)
        self.assertIn('二维码',text)
        with Image.open(io.BytesIO(self.bot.api.replies[-1][-1])) as qr:self.assertEqual(qr.format,'PNG')
        self.assertEqual(self.bot.api.replies[-1][0]['scope'],'c2c');self.assertFalse(self.bot.pending)
        with self.assertRaises(BotError):self.bot.handle(message('社区验证 '+code,'','privateA'))
    def test_verification_checks_member_binding_and_other_members_cannot_consume_it(self):
        service=self.bot.features.community_signs
        with patch.object(service.gateway,'register',return_value='https://verify.example.test/mys-community/fixture'):
            service.verification(self.key,AUTH,lambda:None)
        context=service.contexts[self.key];context.approved=('server-authorization',float('inf'))
        other=key_for('1234567890','groupA','memberB')
        self.assertEqual(service.headers(other,AUTH),{})
        self.assertEqual(service.headers(self.key,AUTH),{'x-rpc-challenge':'server-authorization'})
        self.assertEqual(service.headers(self.key,AUTH),{})
        guard=service.guard(self.key,AUTH,lambda:None);self.bot.features.store.remove(self.key)
        with self.assertRaises(SignError):guard()
    def test_wrong_code_and_group_revocation_do_not_generate_captcha(self):
        self.deployed()
        with patch.object(self.bot.features,'run',side_effect=self.rejection()):self.bot.handle(message('社区签到'))
        code=next(iter(self.bot.pending));self.bot.allow_group({'group':'groupA','allowed':False})
        with patch.object(self.bot.features.community_signs,'verification') as verify:
            with self.assertRaises(BotError):self.bot.handle(message('社区验证 '+code,'','privateA'))
            verify.assert_not_called()
    def test_failed_sign_after_verification_is_not_cached_as_success(self):
        with patch('genshin_assistant.bot.qq_bot.MiyousheClient') as factory,patch.object(self.bot.features.community_signs,'headers',return_value={'x-rpc-challenge':'server-authorization'}):
            client=factory.return_value;client.auth=AUTH;client.roles.return_value=[]
            client.community_sign.side_effect=self.rejection()
            with self.assertRaises(SignError):self.bot.features.run(self.key,'社区签到','')
            client.community_sign.assert_called_once_with({'x-rpc-challenge':'server-authorization'})
        self.assertIsNone(self.bot.features.store.get(self.key).get('community_day'))
    def test_1008_is_already_signed_and_prevents_another_bot_sign_request(self):
        http=Mock();http.request.return_value=Mock(status_code=200,headers={})
        http.request.return_value.json.return_value={'retcode':1008,'data':None}
        client=MiyousheClient(AUTH,http)
        with patch('genshin_assistant.bot.qq_bot.MiyousheClient',return_value=client),patch.object(client,'roles',return_value=[]):
            self.assertIn('今日已签到',self.bot.features.run(self.key,'社区签到',''))
            self.assertIn('未重复',self.bot.features.run(self.key,'社区签到',''))
        http.request.assert_called_once();self.assertIsNotNone(self.bot.features.store.get(self.key).get('community_day'))
    def test_retired_creation_cannot_clear_new_member_reservation(self):
        service=self.bot.features.community_signs
        entered=[threading.Event(),threading.Event()];released=[threading.Event(),threading.Event()]
        counter=iter(range(2))
        def register(*args,**kwargs):
            index=next(counter);entered[index].set();released[index].wait(3)
            return 'https://verify.example.test/mys-community/'+str(index)
        with patch.object(service.gateway,'register',side_effect=register),ThreadPoolExecutor(2) as pool:
            old=pool.submit(service.verification,self.key,AUTH,lambda:None);self.assertTrue(entered[0].wait(2))
            service.cancel(self.key)
            new=pool.submit(service.verification,self.key,AUTH,lambda:None);self.assertTrue(entered[1].wait(2))
            try:
                released[0].set()
                with self.assertRaises(SignError):old.result(timeout=2)
                self.assertIn(self.key,service.creating)
                with self.assertRaises(SignError):service.headers(self.key,AUTH)
            finally:released[1].set()
            self.assertTrue(new.result(timeout=2).endswith('/1'))
        self.assertFalse(service.creating)
