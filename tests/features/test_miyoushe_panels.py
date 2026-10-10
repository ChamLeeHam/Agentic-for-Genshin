from tests.paths import REPO_ROOT
import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from genshin_assistant.integrations.miyoushe import Authorization,Role,SignError
from genshin_assistant.features.panels.showcase import PanelService,Metadata,PanelError,IconCache,icon_name,NoAmbientAuth
from genshin_assistant.features.panels.owned import OwnedPanels,OwnedClient,normalize_owned,PanelVerificationRequired,RECORD,CARD,WEB,cookie_value,trace_header
from genshin_assistant.common.secure_store import protected_bytes
from tests.features.test_character_panel import skirk_screenshot

HERE=REPO_ROOT;UID='123456789';AUTH=Authorization('123456','cookie_token=fixture-cookie','fixture-stoken','fixture-mid','fixture-device')
ROLE=Role(UID,'cn_gf01','示例玩家')

def fixture(identity=10000114):
    from genshin_assistant.features.panels.showcase import PROPS
    enka=skirk_screenshot();reverse={v:k for k,v in PROPS.items()};reverse['FIGHT_PROP_ICE_ADD_HURT']=46
    relics=[]
    for i,item in enumerate(enka['equipList'][:5],1):
        flat=item['flat'];main=flat['reliquaryMainstat'];value=main['statValue'];p=reverse[main['mainPropId']]
        relics.append({'id':40500+i,'name':'样例圣遗物'+str(i),'pos':i,'rarity':5,'level':20,'set':{'name':'深廊终曲'},'icon':'https://act-webstatic.mihoyo.com/sample.png',
            'main_property':{'property_type':p,'value':str(value)+('%' if p not in (2,5,8,28) else '')},
            'sub_property_list':[{'property_type':reverse[s['appendPropId']],'value':str(s['statValue'])+('%' if reverse[s['appendPropId']] not in (2,5,8,28) else ''),'times':0} for s in flat['reliquarySubstats']]})
    return {'base':{'id':identity,'name':'丝柯克','level':100,'element':'Cryo','actived_constellation_num':6,'icon':'https://act-webstatic.mihoyo.com/face.png'},
        'weapon':{'id':11517,'name':'苍耀','level':90,'affix_level':1,'icon':'https://act-webstatic.mihoyo.com/weapon.png'},'relics':relics,
        'skills':[{'skill_id':i+1000,'skill_type':1,'level':v,'name':n} for i,(v,n) in enumerate(zip((9,13,13),('普攻','战技','爆发')))],
        'constellations':[{'name':'命座'+str(i),'pos':i,'is_actived':True} for i in range(1,7)],
        'base_properties':[{'property_type':p,'base':str(b),'final':str(v)} for p,b,v in ((2000,13300,20639),(2001,1114,2336),(2002,864,887),(28,44,44))],
        'extra_properties':[{'property_type':p,'final':v} for p,v in ((20,'79.5%'),(22,'226.8%'),(23,'105.8%'))],
        'element_properties':[{'property_type':46,'final':'61.6%'}]}

class Response:
    def __init__(self,value,status=200,headers=None):self.raw=json.dumps(value).encode();self.status_code=status;self.headers=headers or {}
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def iter_content(self,*_):yield self.raw

class OwnedTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name);self.panels=PanelService(self.root);self.store=OwnedPanels(self.root,self.panels)
    def tearDown(self):self.store.clear_sessions();self.tmp.cleanup()
    def test_shared_score_matches_verified_screenshot_and_talents_are_not_added_twice(self):
        report=normalize_owned(fixture(),UID,'样例','自动',Metadata())
        self.assertEqual(report['score'],238);self.assertEqual(report['effective'],34.5)
        self.assertEqual([a['score'] for a in report['artifacts']],[49,52,42,38,57])
        self.assertEqual(report['talents'],['9','13','13']);self.assertEqual(report['cons'],6)
        self.assertEqual(report['weapon']['name'],'苍耀');self.assertEqual(report['stats'][4]['text'],'79.5%')
        self.assertEqual(report['artifacts'][0]['set'],'深廊终曲');self.assertEqual(len(report['constellations']),6)
    def test_no_equipment_and_negative_kokomi_crit_are_real_states(self):
        raw=fixture();raw['relics']=[];raw['weapon']={};raw['extra_properties'][0]['final']='-95.0%'
        r=normalize_owned(raw,UID,'样例','自动',Metadata())
        self.assertIsNone(r['score']);self.assertIsNone(r['weapon']);self.assertEqual(r['stats'][4]['text'],'-95.0%')
        self.assertEqual(r['artifacts'],[None]*5)
    def test_actual_names_work_without_metadata_or_invented_weights(self):
        raw=fixture(10000198);raw['base']['name']='未来示例角色'
        r=normalize_owned(raw,UID,'样例','自动',Metadata());self.assertEqual(r['name'],'未来示例角色');self.assertIsNone(r['score'])
        self.assertEqual(r['weapon']['name'],'苍耀');self.assertEqual(r['artifacts'][0]['set'],'深廊终曲')
    def test_official_image_allowlist_no_redirects_credentials_or_netrc(self):
        for bad in ('https://act-webstatic.mihoyo.com.evil/a','https://name:pass@act-webstatic.mihoyo.com/a','http://act-webstatic.mihoyo.com/a','https://act-webstatic.mihoyo.com:444/a'):
            self.assertEqual(icon_name(bad),'')
        with patch("genshin_assistant.features.panels.showcase.requests.get",return_value=Response({},status=302)) as get:
            cache=IconCache(self.root/'icons');self.assertIsNone(cache.get('https://act-webstatic.mihoyo.com/a.png'))
            self.assertFalse(get.call_args.kwargs['allow_redirects']);self.assertIsInstance(get.call_args.kwargs['auth'],NoAmbientAuth)
    def fake_client(self,total=53,missing=False,foreign=False,duplicate=False,index_count=None):
        client=Mock();ids=list(range(10000020,10000020+total));raw=fixture()
        def call(base,endpoint,**kwargs):
            if endpoint=='character/list':return {'list':[{'id':i} for i in ids]}
            if endpoint=='index':return {'stats':{'avatar_number':total if index_count is None else index_count}}
            batch=kwargs['payload']['character_ids'];chosen=batch[1:] if missing else batch
            if foreign:chosen=[10000198]
            if duplicate:chosen=[batch[0],batch[0]]
            rows=[]
            for i in chosen:
                c=copy.deepcopy(raw);c['base']['id']=i;rows.append(c)
            return {'list':rows}
        client.call.side_effect=call;return client
    def fetch(self,client):
        with patch("genshin_assistant.features.panels.owned.MiyousheClient") as mc,patch.object(self.store,'client',return_value=client),patch("genshin_assistant.features.panels.owned.time.sleep"):
            mc.return_value.roles.return_value=[ROLE];return self.store.fetch(AUTH,ROLE)
    def test_roster_over_showcase_limit_batches_of_twenty_and_encrypted_account_cache(self):
        client=self.fake_client();result=self.fetch(client)
        self.assertTrue(result['complete']);self.assertEqual(len(result['characters']),53)
        batches=[c.kwargs['payload']['character_ids'] for c in client.call.call_args_list if c.args[1]=='character/detail']
        self.assertEqual([len(b) for b in batches],[20,20,13])
        encrypted=self.store.path(AUTH,UID).read_bytes();self.assertNotIn(b'fixture-cookie',encrypted)
        clear=protected_bytes(encrypted,True);self.assertNotIn(b'cookie_token',clear);self.assertNotIn(b'fixture-stoken',clear)
        self.assertFalse(self.panels.path(UID).exists())
        other=Authorization('222222','cookie_token=other-cookie','other-stoken')
        self.assertEqual(self.store.view(other,ROLE)['characters'],[])
        report=self.store.report(AUTH,ROLE,'10000020',network=False);self.assertTrue(Path(report['image']).exists())
        self.assertIn('米游社',report['report']['source'])
    def test_partial_or_count_mismatch_never_reports_complete(self):
        result=self.fetch(self.fake_client(3,missing=True));self.assertFalse(result['complete']);self.assertTrue(result['missing_ids'])
        result=self.fetch(self.fake_client(3,index_count=4));self.assertFalse(result['complete'])
    def test_foreign_duplicate_and_captcha_preserve_old_cache_and_stop_requests(self):
        self.fetch(self.fake_client(3));before=self.store.path(AUTH,UID).read_bytes()
        for client in (self.fake_client(3,foreign=True),self.fake_client(3,duplicate=True)):
            with self.assertRaises(PanelError):self.fetch(client)
            self.assertEqual(self.store.path(AUTH,UID).read_bytes(),before)
        client=self.fake_client(53);previous=client.call.side_effect
        def call(base,endpoint,**kwargs):
            if endpoint=='character/detail':raise PanelVerificationRequired(1034)
            return previous(base,endpoint,**kwargs)
        client.call.side_effect=call
        with self.assertRaises(PanelVerificationRequired):self.fetch(client)
        self.assertEqual(sum(c.args[1]=='character/detail' for c in client.call.call_args_list),1)
        self.assertEqual(self.store.path(AUTH,UID).read_bytes(),before)
    def test_unbound_uid_stops_before_roster_and_guard_stops_before_cache_write(self):
        with patch("genshin_assistant.features.panels.owned.MiyousheClient") as mc,patch.object(self.store,'client') as get:
            mc.return_value.roles.return_value=[]
            with self.assertRaises(PanelError):self.store.fetch(AUTH,ROLE)
            get.assert_not_called()
        with self.assertRaises(PanelError):self.store.fetch(AUTH,ROLE,guard=Mock(side_effect=PanelError('账号切换')))
        self.assertFalse(self.store.path(AUTH,UID).exists())
    def test_weights_shared_with_public_scoring_engine_and_reset(self):
        self.fetch(self.fake_client(1));weights={k:0 for k in ('hp','atk','def','cpct','cdmg','mastery','recharge')};weights['cpct']=100
        view=self.store.configure_weights(AUTH,ROLE,'10000020',weights)
        self.assertEqual(view['weights'],weights);self.assertIn('自定义',view['rule'])
        self.assertNotIn('10000020',self.store.configure_weights(AUTH,ROLE,'10000020',reset=True)['rule'])
    def test_protocol_ds_signs_exact_post_body_and_only_registered_paths(self):
        session=Mock();session.request.return_value=Response({'retcode':0,'data':{'list':[]}});client=OwnedClient(AUTH,session)
        client.call(RECORD,'character/detail',method='POST',payload={'role_id':UID,'character_ids':[10000114]})
        args=session.request.call_args;self.assertEqual(json.loads(args.kwargs['data'])['character_ids'],[10000114])
        self.assertFalse(args.kwargs['allow_redirects']);self.assertIsInstance(session.auth,NoAmbientAuth)
        import hashlib
        from genshin_assistant.features.panels.owned import SALT
        t,r,h=args.kwargs['headers']['DS'].split(',');self.assertEqual(h,hashlib.md5(f"salt={SALT}&t={t}&r={r}&b={args.kwargs['data']}&q=".encode()).hexdigest())
        with self.assertRaises(PanelError):client.call('https://evil.example/','character/list')
    def test_verification_only_user_proof_once_and_cannot_replay(self):
        session=Mock();client=OwnedClient(AUTH,session);client.challenge_path=RECORD+'character/list'
        session.request.return_value=Response({'retcode':0,'data':{'gt':'fixture-gt','challenge':'fixture-challenge'}})
        start=client.verification_start(UID)
        session.request.return_value=Response({'retcode':0,'data':{'challenge':'issued-by-server'}})
        p={'uid':UID,'nonce':start['nonce'],'proof':{'geetest_challenge':'fixture-challenge','geetest_validate':'valid','geetest_seccode':'valid|jordan'}}
        self.assertTrue(client.verification_finish(p)['server_accepted']);self.assertEqual(client.challenge,'issued-by-server')
        with self.assertRaises(PanelError):client.verification_finish(p)
        self.assertEqual(client.challenge_scope[0],UID)
    def test_female_traveler_uses_existing_element_weight_key(self):
        raw=fixture(10000007);raw['base'].update(name='旅行者',element='Dendro')
        r=normalize_owned(raw,UID,'示例','自动',Metadata());self.assertIn('旅行者-草',r['rule'])
    def test_web_authorization_verifies_account_and_never_replaces_app_authorization(self):
        client=OwnedClient(AUTH);client.web_ticket='fixture-ticket';client.web_nonce='fixture-nonce';client.web_deadline=10**12
        client.web_cookies={'ltoken_v2':'v2_fixture_web_only','account_id_v2':AUTH.account_id}
        with patch.object(client,'call',return_value={'status':'Confirmed','user_info':{'aid':AUTH.account_id,'mid':'fixture-mid'}}) as call:
            result=client.web_login_query('fixture-nonce')
        self.assertEqual(result['status'],'Confirmed');self.assertIn('ltoken_v2=',client.record_cookie)
        self.assertNotIn('fixture-cookie',client.record_cookie);self.assertEqual(client.auth.cookie,AUTH.cookie)
        self.assertEqual(call.call_args.args[:2],(WEB,'queryQRLoginStatus'))
        client.close()
    def test_real_cookie_octets_not_url_id_regex_preserve_web_login_tokens(self):
        token='v2_fixture/%2B+.part=='
        self.assertTrue(cookie_value(token))
        for value in ('bad\r\nCookie:other','bad;other=token','has space','bad\\escape','bad"quote'):
            self.assertFalse(cookie_value(value))
        response=Response({'retcode':0,'data':{'status':'Confirmed','user_info':{'aid':AUTH.account_id}}})
        from types import SimpleNamespace
        response.raw=SimpleNamespace(headers=SimpleNamespace(getlist=lambda name:['ltoken_v2='+token+'; Path=/; HttpOnly','account_id_v2='+AUTH.account_id+'; Path=/']))
        response.iter_content=lambda size:[json.dumps({'retcode':0,'data':{'status':'Confirmed','user_info':{'aid':AUTH.account_id}}}).encode()]
        session=Mock();session.request.return_value=response
        client=OwnedClient(AUTH,session);client.web_ticket='fixture-ticket';client.web_nonce='nonce';client.web_deadline=10**12
        result=client.web_login_query('nonce')
        self.assertEqual(result['status'],'Confirmed');self.assertIn('ltoken_v2='+token,client.record_cookie)
        self.assertNotIn('fixture-cookie',client.record_cookie)
    def test_wrong_qr_account_and_nonce_do_not_grant_access(self):
        client=OwnedClient(AUTH);client.web_ticket='fixture-ticket';client.web_nonce='fixture-nonce';client.web_deadline=10**12
        with self.assertRaises(PanelError):client.web_login_query('wrong')
        client.web_cookies={'ltoken_v2':'v2_fixture_other_account'}
        with patch.object(client,'call',return_value={'status':'Confirmed','user_info':{'aid':'999999'}}):
            with self.assertRaises(PanelError):client.web_login_query('fixture-nonce')
        self.assertFalse(client.record_cookie);self.assertFalse(client.web_cookies);client.close()
    def test_scoped_web_credentials_are_encrypted_and_logout_clears_them(self):
        client=self.store.client(AUTH);client.device_id='web-fixture-device';client.device_fp='web-fp'
        client.record_cookie='ltoken_v2=v2_fixture_web_only;ltuid_v2='+AUTH.account_id
        self.store.persist_authorization(AUTH,client);path=self.store.folder/AUTH.account_id/'查询授权.bin'
        self.assertNotIn(b'v2_fixture_web_only',path.read_bytes());self.store.clear_sessions()
        restored=self.store.client(AUTH);self.assertEqual(restored.record_cookie,client.record_cookie if client.record_cookie else 'ltoken_v2=v2_fixture_web_only;ltuid_v2='+AUTH.account_id)
        self.assertEqual(restored.device_id,'web-fixture-device');self.store.forget_authorization(AUTH);self.assertFalse(path.exists())
    def test_diagnostic_excludes_cookies_proof_and_ids_and_card_uses_web_origin(self):
        session=Mock();session.request.return_value=Response({'retcode':10306,'message':'invalid path proof-secret-foo 123456789','data':{}})
        diagnostic=Mock();client=OwnedClient(AUTH,session,diagnostic=diagnostic);client.challenge_path=RECORD+'character/list'
        with self.assertRaises(SignError):client.call(CARD,'verifyVerification',method='POST',payload={'geetest_validate':'fixture-proof'})
        text=json.dumps(diagnostic.call_args.args[0]);self.assertNotIn('proof-secret-foo',text);self.assertNotIn(UID,text);self.assertNotIn('fixture-proof',text)
        self.assertEqual(session.request.call_args.kwargs['headers']['Origin'],'https://www.miyoushe.com')
        self.assertEqual(diagnostic.call_args.args[0]['code'],10306)
    def test_record_colon_trace_is_forwarded_to_verification_and_controls_are_rejected(self):
        trace='fixture-issuer:request-segment:1'
        session=Mock();session.request.return_value=Response({'retcode':5003,'data':{}},headers={'x-trace-id':trace})
        client=OwnedClient(AUTH,session)
        with self.assertRaises(PanelVerificationRequired):client.call(RECORD,'character/list',method='POST',payload={'role_id':UID,'server':'cn_gf01'})
        self.assertEqual(client.trace,trace)
        session.request.return_value=Response({'retcode':0,'data':{'gt':'fixture-gt','challenge':'fixture-challenge'}})
        client.verification_start(UID)
        self.assertEqual(session.request.call_args.kwargs['headers']['x-rpc-challenge_trace'],trace)
        self.assertEqual(session.request.call_args.kwargs['headers']['x-rpc-challenge_path'],RECORD+'character/list')
        for invalid in ('bad\r\nInjected:1','bad trace','x'*513):self.assertEqual(trace_header(invalid),'')

if __name__=='__main__':unittest.main()
