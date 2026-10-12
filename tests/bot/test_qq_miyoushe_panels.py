from tests.paths import REPO_ROOT
import copy,json,tempfile,time,unittest,socket,threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock,patch
import requests
from genshin_assistant.bot.qq_bot import QQBot,QQApi,key_for,BotError
from tests.bot.test_qq_bot import FakeApi,FakeQr,message,event,AUTH,ROLES
from genshin_assistant.features.panels.showcase import PanelService,PanelError
from genshin_assistant.bot.miyoushe_panels import MemberPanels,MemberVerificationRequired
from genshin_assistant.features.panels.owned import PanelVerificationRequired
from genshin_assistant.bot.panel_verifier import PanelVerifier,public_origin
from tests.features.test_miyoushe_panels import fixture
from genshin_assistant.integrations.miyoushe import Authorization

HERE=REPO_ROOT
class GroupPanelsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name)
        self.bot=QQBot(self.root,api_factory=FakeApi,qr_factory=FakeQr);self.bot.configure({'app_id':'1234567890','secret':'test-secret-123','remember':False})
        self.bot.groups['groupA']=True;self.bot.allow_group({'group':'groupA','allowed':True});self.bot.api=FakeApi();self.bot.online=True
        self.key=key_for(self.bot.config['app_id'],'groupA','memberA');self.bot.features.store.put(self.key,{'auth':AUTH.__dict__})
    def tearDown(self):self.bot.stop();self.tmp.cleanup()
    def binding(self,member):
        key=key_for(self.bot.config['app_id'],'groupA',member);self.bot.features.store.put(key,{'auth':AUTH.__dict__});return key
    def seed(self,key):
        from genshin_assistant.common.secure_store import protected_bytes
        scope=self.bot.features.member_panels.context(key)
        value={'account_id':AUTH.account_id,'uid':ROLES[0].uid,'nickname':'示例','characters':[fixture()],'expected_count':1,'missing_ids':[],'complete':True,'message':'已获取 1 / 1 个角色。','fetched_at':'2026-10-10T00:00:00'}
        p=scope.path(AUTH,ROLES[0].uid);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(protected_bytes(json.dumps(value).encode()));return scope
    def members(self):
        mock=patch("genshin_assistant.bot.qq_bot.MiyousheClient");factory=mock.start();self.addCleanup(mock.stop);factory.return_value.auth=AUTH;factory.return_value.roles.return_value=ROLES
    def test_registered_commands_do_not_fall_into_ai_and_reply_to_requester(self):
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event('米游社面板 丝柯克'));self.assertEqual(self.bot.jobs.get_nowait()['kind'],'query')
        self.members();scope=self.seed(self.key)
        with patch.object(scope,'report',return_value={'image':'fixture.png','report':{'name':'丝柯克','rule':'提瓦特参考','fetched_at':'2026-10-10','score':238}}),patch.object(self.bot.features.panels,'qq_image',return_value=b'fixture-image'):
            self.bot.handle(message('米游社面板 丝柯克'))
        reply=self.bot.api.replies[-1];self.assertEqual(reply[0]['member'],'memberA');self.assertEqual(reply[-1],b'fixture-image')
        self.assertIn('<qqbot-at-user id="memberA"',reply[1]);self.assertIn('米游社面板',reply[1])
    def test_member_cached_panels_do_not_reuse_desktop_or_other_members(self):
        self.members();scope=self.seed(self.key);other=self.binding('memberB');self.assertIsNone(self.bot.features.member_panels.context(other).cached(AUTH,ROLES[0].uid))
        self.assertFalse(self.bot.features.panels.path(ROLES[0].uid).exists())
        self.assertIn(self.key,str(scope.path(AUTH,ROLES[0].uid)))
        self.bot.handle(message('米游社角色'));self.assertIn('丝柯克',self.bot.api.replies[-1][1])
        with self.assertRaises(PanelError):self.bot.features.miyoushe_panel(self.key,'米游社面板','丝柯克 987654321',lambda:None)
    def test_authorization_pair_is_private_checks_binding_and_poll_saves_only_member_scope(self):
        self.members();self.bot.handle(message('授权米游社面板'));code=next(iter(self.bot.pending));self.assertEqual(self.bot.pending[code]['kind'],'panel-auth')
        with patch.object(self.bot.features.member_panels,'auth_start',return_value=('https://user.mihoyo.com/fixture','nonce')):
            self.bot.handle(message('米游社授权 '+code,'','privateA'))
        self.assertEqual(self.bot.pending[code]['stage'],'scan');self.assertEqual(self.bot.api.replies[-1][0]['scope'],'c2c');self.assertIsNotNone(self.bot.api.replies[-1][-1])
        with patch.object(self.bot.features.member_panels,'auth_poll',return_value='Confirmed') as poll,patch.object(self.bot.features,'client',side_effect=AssertionError('Polling must not repeat the role query')):self.bot.poll_login()
        self.assertEqual(poll.call_args.args[0],self.key);self.assertFalse(self.bot.pending);self.assertIn('已保存',self.bot.api.replies[-1][1])
    def test_no_binding_cannot_authorize_and_wrong_or_expired_code_is_not_usable(self):
        with self.assertRaises(BotError):self.bot.handle(message('授权米游社面板',member='unbound'))
        with self.assertRaises(BotError):self.bot.handle(message('米游社授权 BADCODE','','privateA'))
        self.members();self.bot.handle(message('授权米游社面板'));code=next(iter(self.bot.pending));self.bot.pending[code]['until']=0
        with self.assertRaises(BotError):self.bot.handle(message('米游社授权 '+code,'','privateA'))
    def test_query_authorization_code_cannot_be_consumed_as_native_binding(self):
        self.members();self.bot.handle(message('授权米游社面板'));code=next(iter(self.bot.pending))
        with self.assertRaises(BotError):self.bot.handle(message('绑定 '+code,'','privateA'))
        self.assertEqual(self.bot.pending[code]['stage'],'code')
    def test_missing_public_deployment_gives_honest_prompt_no_local_link(self):
        with patch.object(self.bot.features,'miyoushe_panel',side_effect=MemberVerificationRequired(ROLES[0].uid,1034)):
            self.bot.handle(message('更新米游社面板'))
        text=self.bot.api.replies[-1][1];self.assertIn('尚未部署',text);self.assertNotIn('127.0.0.1',text);self.assertFalse(self.bot.pending)
    def test_verification_link_sent_only_to_fresh_private_request(self):
        self.members();verifier=self.bot.features.member_panels.verifier;verifier.server=Mock()
        with patch.object(self.bot.features,'miyoushe_panel',side_effect=MemberVerificationRequired(ROLES[0].uid,1034)):
            self.bot.handle(message('更新米游社面板'))
        code=next(iter(self.bot.pending));self.assertNotIn('https://verify',self.bot.api.replies[-1][1])
        with patch.object(self.bot.features.member_panels,'verification',return_value='https://verify.example.test/mys-panel/opaque') as verify:
            self.bot.handle(message('米游社验证 '+code,'','privateA'))
        self.assertEqual(verify.call_args.args[:3],(self.key,AUTH,ROLES[0].uid));self.assertEqual(self.bot.api.replies[-1][0]['scope'],'c2c');self.assertIn('https://verify',self.bot.api.replies[-1][1]);self.assertFalse(self.bot.pending);verifier.server=None
    def test_revoked_binding_group_and_stop_cancel_guard(self):
        guard=self.bot.features.member_panels.guard(self.key,AUTH,self.bot._panel_permission('groupA',self.bot.config['app_id']))
        guard();self.bot.features.store.remove(self.key)
        with self.assertRaises(PanelError):guard()
        self.bot.features.store.put(self.key,{'auth':AUTH.__dict__});self.bot.allow_group({'group':'groupA','allowed':False})
        with self.assertRaises(PanelError):guard()
    def test_refresh_reads_all_once_while_character_query_uses_member_cache(self):
        self.members();scope=self.seed(self.key)
        with patch.object(scope,'fetch',return_value=scope.summary(scope.cached(AUTH,ROLES[0].uid))) as fetch,patch.object(scope,'client',return_value=Mock(record_cookie='fixture')):
            self.bot.handle(message('米游社角色'));fetch.assert_not_called()
            self.bot.handle(message('更新米游社面板'));fetch.assert_called_once()
    def test_unbind_closes_member_session_and_removes_query_authorization(self):
        self.members();scope=self.seed(self.key);path=scope.folder/AUTH.account_id/'查询授权.bin';path.write_bytes(b'fixture-only')
        self.bot.handle(message('解除绑定'));self.assertFalse(path.exists());self.assertIsNone(self.bot.features.store.get(self.key))
    def test_different_members_fetch_in_parallel_without_sharing_sessions(self):
        other=self.binding('memberB');service=self.bot.features.member_panels
        scopes={self.key:self.seed(self.key),other:self.seed(other)};barrier=threading.Barrier(2)
        def fetch(key,scope):
            barrier.wait(timeout=3);return scope.summary(scope.cached(AUTH,ROLES[0].uid))
        with patch.object(scopes[self.key],'client',return_value=Mock(record_cookie='member-a')),patch.object(scopes[other],'client',return_value=Mock(record_cookie='member-b')),patch.object(scopes[self.key],'fetch',side_effect=lambda *_:fetch(self.key,scopes[self.key])),patch.object(scopes[other],'fetch',side_effect=lambda *_:fetch(other,scopes[other])),ThreadPoolExecutor(2) as pool:
            jobs=[pool.submit(service.query,key,AUTH,ROLES,'更新米游社面板','',lambda:None) for key in scopes]
            for job in jobs:self.assertIn('丝柯克',job.result(timeout=5)[0])
        self.assertFalse(service.busy)
    def test_same_member_query_and_private_authorization_are_serialized(self):
        service=self.bot.features.member_panels;scope=self.seed(self.key);entered=threading.Event();release=threading.Event();started=threading.Event()
        def fetch(*_):entered.set();self.assertTrue(release.wait(3));return scope.summary(scope.cached(AUTH,ROLES[0].uid))
        def authorize(*_):started.set();return 'fixture','nonce'
        with patch.object(scope,'fetch',side_effect=fetch),patch.object(scope,'client',return_value=Mock(record_cookie='fixture',web_login_start=authorize)),ThreadPoolExecutor(2) as pool:
            query=pool.submit(service.query,self.key,AUTH,ROLES,'更新米游社面板','',lambda:None);self.assertTrue(entered.wait(2))
            auth=pool.submit(service.auth_start,self.key,AUTH,lambda:None)
            try:self.assertFalse(started.wait(0.15))
            finally:release.set()
            query.result(timeout=3);self.assertEqual(auth.result(timeout=3),('fixture','nonce'))
        self.assertFalse(service.busy)
    def test_expired_authorization_releases_the_pending_web_ticket(self):
        scope=self.seed(self.key);client=scope.client(AUTH);client.web_ticket=('fixture',time.monotonic()+100)
        self.bot.pending['CODE']={'key':self.key,'group':'groupA','kind':'panel-auth','until':0,'stage':'scan','next_poll':0}
        self.bot.poll_login();self.assertIsNone(client.web_ticket);self.assertFalse(self.bot.pending)
    def test_verification_resets_old_query_deadline_and_checks_current_binding(self):
        service=self.bot.features.member_panels;scope=self.seed(self.key);client=scope.client(AUTH)
        with patch.object(service.verifier,'register',return_value='https://verify.example.test/mys-panel/fixture') as register:
            service.verification(self.key,AUTH,ROLES[0].uid,ROLES,lambda:None)
        adapter=register.call_args.args[1]
        client.guard=lambda:(_ for _ in ()).throw(PanelError('old query expired'))
        with patch.object(client,'verification_finish',side_effect=lambda _:client.guard()) as finish:adapter.verification_finish({'fixture':True});finish.assert_called_once()
        self.bot.features.store.remove(self.key)
        with patch.object(client,'verification_finish') as finish:
            with self.assertRaises(PanelError):adapter.verification_finish({'fixture':True})
            finish.assert_not_called()

class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name);self.verifier=PanelVerifier(self.root)
        self.http=requests.Session();self.http.trust_env=False
    def tearDown(self):self.verifier.close();self.http.close();self.tmp.cleanup()
    def start(self):
        with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
        self.verifier.configure({'origin':'https://verify.example.test','port':port,'enabled':True});self.verifier.start()
        self.address='http://127.0.0.1:'+str(port)
        self.headers={'Host':'verify.example.test','X-Forwarded-Proto':'https'}
    def client(self):
        c=Mock();c.verification_start.return_value={'nonce':'native-fixture','config':{'version':3,'gt':'fixture-gt','challenge':'fixture-challenge','offline':False,'new_captcha':True}};return c
    def test_no_domain_defaults_off_and_invalid_or_non_https_roots_rejected(self):
        self.verifier.start();self.assertIsNone(self.verifier.server)
        for value in ('http://verify.example.com','https://u:p@verify.example.com','https://verify.example.com/path','https://127.0.0.1','https://verify.example.com?key=secret'):
            with self.assertRaises(PanelError):public_origin(value)
        with self.assertRaises(PanelError):self.verifier.configure({'origin':'','enabled':True})
    def test_https_proxy_page_has_no_credentials_and_proof_submits_once_for_correct_member(self):
        self.start();client=self.client();client.record_cookie='not-for-browser';url=self.verifier.register('member-a',client,'123456789',lambda:None);route=url.split('https://verify.example.test')[1]
        r=self.http.get(self.address+route,headers=self.headers,timeout=5);self.assertEqual(r.status_code,200);self.assertNotIn('not-for-browser',r.text);self.assertNotIn('123456789',r.text)
        self.assertEqual(self.http.get(self.address+route,timeout=5).status_code,403)
        h={**self.headers,'Origin':'https://wrong.example','Content-Type':'application/json'}
        self.assertEqual(self.http.post(self.address+route+'/result',headers=h,json={},timeout=5).status_code,403);client.verification_finish.assert_not_called()
        h['Origin']='https://verify.example.test';proof={'geetest_challenge':'fixture','geetest_validate':'fixture','geetest_seccode':'fixture'}
        r=self.http.post(self.address+route+'/result',headers=h,json=proof,timeout=5);self.assertTrue(r.json()['ok']);client.verification_finish.assert_called_once()
        # Consumed while live returns 409; the completed inner listener returns 410.
        self.assertIn(self.http.post(self.address+route+'/result',headers=h,json=proof,timeout=5).status_code,(409,410))
        client.verification_finish.assert_called_once()
    def test_cancel_and_expiry_remove_links_and_do_not_touch_other_members(self):
        self.start();a=self.client();b=self.client();url_a=self.verifier.register('a',a,'123456789',lambda:None);url_b=self.verifier.register('b',b,'234567890',lambda:None)
        self.verifier.cancel('a');route_a=url_a.split(self.verifier.config['origin'])[1];route_b=url_b.split(self.verifier.config['origin'])[1]
        self.assertEqual(self.http.get(self.address+route_a,headers=self.headers,timeout=5).status_code,404)
        self.assertEqual(self.http.get(self.address+route_b,headers=self.headers,timeout=5).status_code,200)
        with self.verifier.lock:self.verifier.sessions[route_b]['created']=time.monotonic()-301;self.verifier.prune()
        self.assertEqual(self.http.get(self.address+route_b,headers=self.headers,timeout=5).status_code,404)
    def test_community_gateway_uses_separate_route_and_sign_instruction(self):
        self.start();client=self.client()
        url=self.verifier.register(('community','member-a'),client,'12345',lambda:None,purpose='community')
        route=url.split(self.verifier.config['origin'])[1];self.assertTrue(route.startswith('/mys-community/'))
        response=self.http.get(self.address+route,headers=self.headers,timeout=5)
        self.assertEqual(response.status_code,200);self.assertIn('社区签到',response.text);self.assertNotIn('角色查询',response.text)
        self.assertNotIn('12345',response.text)
        headers={**self.headers,'Origin':self.verifier.config['origin'],'Content-Type':'application/json'}
        self.assertTrue(self.http.post(self.address+route+'/result',headers=headers,json={},timeout=5).json()['ok'])
        client.verification_finish.assert_called_once()
    def test_different_members_create_challenges_in_parallel(self):
        self.start();barrier=threading.Barrier(2)
        clients=[self.client(),self.client()]
        for client in clients:
            result=client.verification_start.return_value
            client.verification_start.side_effect=lambda _,result=result:(barrier.wait(timeout=3),result)[1]
        with ThreadPoolExecutor(2) as pool:
            jobs=[pool.submit(self.verifier.register,str(i),client,'123456789',lambda:None) for i,client in enumerate(clients)]
            urls=[job.result(timeout=5) for job in jobs]
        self.assertEqual(len(set(urls)),2);self.assertEqual(len(self.verifier.sessions),2);self.assertFalse(self.verifier.creating)
    def test_cancellation_during_challenge_creation_does_not_publish_link(self):
        self.start();entered=threading.Event();release=threading.Event();client=self.client();result=client.verification_start.return_value
        def challenge(_):entered.set();self.assertTrue(release.wait(3));return result
        client.verification_start.side_effect=challenge
        with ThreadPoolExecutor(1) as pool:
            job=pool.submit(self.verifier.register,'a',client,'123456789',lambda:None);self.assertTrue(entered.wait(2));self.verifier.cancel('a');release.set()
            with self.assertRaises(PanelError):job.result(timeout=3)
        self.assertFalse(self.verifier.sessions);self.assertFalse(self.verifier.creating)

    def test_finished_challenges_release_member_without_replaying_old_proof(self):
        self.start()
        for failed in (False,True):
            with self.subTest(failed=failed):
                self.verifier.cancel('member')
                client=self.client()
                if failed:client.verification_finish.side_effect=PanelError('fixture rejection')
                old=self.verifier.register('member',client,'123456789',lambda:None)
                route=old.split(self.verifier.config['origin'])[1]
                headers={**self.headers,'Origin':self.verifier.config['origin'],'Content-Type':'application/json'}
                result=self.http.post(self.address+route+'/result',headers=headers,json={},timeout=5)
                self.assertEqual(result.json()['ok'],not failed)
                new=self.verifier.register('member',self.client(),'123456789',lambda:None)
                self.assertNotEqual(old,new)
                self.assertEqual(len(self.verifier.sessions),1)
                self.assertEqual(self.http.post(self.address+route+'/result',headers=headers,json={},timeout=5).status_code,409)
                self.assertEqual(client.verification_finish.call_count,1)
                wrong={**headers,'Origin':'https://wrong.example'}
                self.assertEqual(self.http.post(self.address+route+'/result',headers=wrong,json={},timeout=5).status_code,403)
                self.verifier.cancel('member')
                self.assertEqual(self.http.get(self.address+route,headers=self.headers,timeout=5).status_code,404)

    def test_waiting_and_submitting_still_reserve_member(self):
        self.start();url=self.verifier.register('member',self.client(),'123456789',lambda:None)
        browser=self.verifier.sessions[url.split(self.verifier.config['origin'])[1]]['browser']
        for status in ('waiting','submitting'):
            with browser.lock:browser.status=status
            with self.assertRaises(PanelError):self.verifier.register('member',self.client(),'123456789',lambda:None)
        self.assertEqual(len(self.verifier.sessions),1)

    def test_terminal_results_expire_and_remain_bounded(self):
        self.start()
        for i in range(40):
            browser=Mock(lock=threading.RLock(),status='accepted',error='',stop=threading.Event())
            self.verifier.sessions[str(i)]={'browser':browser,'key':str(i),'guard':lambda:None,'created':time.monotonic()}
            self.verifier.prune()
        self.assertFalse(self.verifier.sessions);self.assertEqual(len(self.verifier.completed),32)
        for entry in self.verifier.completed.values():entry['created']=time.monotonic()-61
        self.verifier.prune();self.assertFalse(self.verifier.completed)

    def test_excess_slow_headers_do_not_create_extra_handlers_and_slots_recover(self):
        self.start();sockets=[]
        def handlers():return sum('process_request_thread' in t.name for t in threading.enumerate())
        initial=handlers()
        try:
            for _ in range(8):
                connection=socket.create_connection(self.verifier.server.server_address,timeout=2)
                sockets.append(connection);connection.sendall(b'GET / HTTP/1.1\r\n')
            deadline=time.monotonic()+2
            while handlers()<initial+8 and time.monotonic()<deadline:time.sleep(.01)
            self.assertEqual(handlers(),initial+8)
            for _ in range(4):
                connection=socket.create_connection(self.verifier.server.server_address,timeout=2)
                sockets.append(connection)
                try:closed=connection.recv(1)==b''
                except ConnectionResetError:closed=True
                except socket.timeout:self.fail('Excess slow connection was retained')
                self.assertTrue(closed,'Excess connection must close before parsing headers')
            self.assertLessEqual(handlers(),initial+8)
        finally:
            for connection in sockets:connection.close()
        deadline=time.monotonic()+2
        while handlers()>initial and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(self.http.get(self.address+'/missing',headers=self.headers,timeout=3).status_code,404)

    def test_terminal_result_checks_revoked_permission(self):
        self.start();guard=Mock()
        url=self.verifier.register('member',self.client(),'123456789',guard)
        route=url.split(self.verifier.config['origin'])[1]
        headers={**self.headers,'Origin':self.verifier.config['origin'],'Content-Type':'application/json'}
        self.assertTrue(self.http.post(self.address+route+'/result',headers=headers,json={},timeout=5).json()['ok'])
        self.verifier.prune();guard.side_effect=PanelError('revoked')
        self.assertEqual(self.http.get(self.address+route,headers=self.headers,timeout=5).status_code,410)

if __name__=='__main__':unittest.main()
