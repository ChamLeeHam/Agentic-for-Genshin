from tests.paths import REPO_ROOT
import json,sys,tempfile,unittest,zipfile
from PIL import Image
from genshin_assistant.integrations.launcher_theme import Theme
from pathlib import Path
from unittest.mock import patch
from genshin_assistant.application.native_service import AssistantService
from genshin_assistant.features.cards.core import CARDS,WorkbookFile,Q
from genshin_assistant.integrations.miyoushe import Authorization
from tests.fixtures.uid_fixture import make_uid_fixture
from tests.integrations.test_tencent import SimulatedSession,LINK
from genshin_assistant.integrations.tencent_docs import Credentials,TencentClient

HERE=REPO_ROOT
class NativeServiceTests(unittest.TestCase):
    def test_clear_knowledge_rpc(self):
        with patch.object(self.service.llm,'rag_clear',return_value={'deleted_chunks':7}) as clear:
            self.assertEqual(self.service.dispatch('ai_rag_clear',{}),{'deleted_chunks':7})
            clear.assert_called_once_with()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.temp.name)
        self.book=self.root/'塔罗牌.xlsx';self.book.write_bytes((HERE/'assets/塔罗牌.xlsx').read_bytes())
        self.service=AssistantService(self.root/'数据',self.book)
    def tearDown(self):self.temp.cleanup()
    def test_community_success_deduplicates_after_restart_but_not_next_day_or_other_account(self):
        self.service.auth=Authorization('12345','fixture-cookie','fixture-stoken')
        self.service.community_history.clock=lambda:'2026-10-11'
        with patch('genshin_assistant.application.native_service.MiyousheClient') as factory:
            factory.return_value.community_sign.return_value={'kind':'原神社区','target':'示例账号','status':'签到成功','detail':'确认'}
            self.service.sign({'kind':'community'});self.service.sign({'kind':'community'})
            factory.return_value.community_sign.assert_called_once()
            self.assertEqual(self.service.last_results[-1]['status'],'今日已签到')
            restored=AssistantService(self.service.data,self.book);restored.auth=self.service.auth;restored.community_history.clock=lambda:'2026-10-11'
            restored.sign({'kind':'community'});self.assertEqual(factory.return_value.community_sign.call_count,1)
            restored.auth=Authorization('67890','other-cookie','other-stoken');restored.sign({'kind':'community'})
            self.assertEqual(factory.return_value.community_sign.call_count,2)
            restored.auth=self.service.auth;restored.community_history.clock=lambda:'2026-10-12';restored.sign({'kind':'community'})
            self.assertEqual(factory.return_value.community_sign.call_count,3)
        saved=(self.service.data/'社区签到成功记录.json').read_text(encoding='utf-8')
        for private in ('fixture-cookie','fixture-stoken','12345','67890'):self.assertNotIn(private,saved)
    def test_community_failure_is_not_recorded_as_already_signed(self):
        from genshin_assistant.integrations.miyoushe import SignError
        self.service.auth=Authorization('12345','fixture-cookie','fixture-stoken')
        with patch('genshin_assistant.application.native_service.MiyousheClient') as factory:
            factory.return_value.community_sign.side_effect=SignError('需要验证码','需验证',1034)
            self.service.sign({'kind':'community'});self.service.sign({'kind':'community'})
            self.assertEqual(factory.return_value.community_sign.call_count,2)
        self.assertFalse((self.service.data/'社区签到成功记录.json').exists())
    def test_community_sign_retains_safe_error_metadata_without_retry(self):
        from genshin_assistant.integrations.miyoushe import SignError
        self.service.auth=Authorization('12345','fixture-cookie','fixture-stoken')
        with patch('genshin_assistant.application.native_service.MiyousheClient') as factory:
            factory.return_value.community_sign.side_effect=SignError('请完成社区验证码。','需验证',1034,'原神社区签到','api_code')
            self.service.sign({'kind':'community'})
            factory.return_value.community_sign.assert_called_once()
        payload=json.loads((self.service.data/'米游社签到结果.json').read_text(encoding='utf-8'))
        result=payload['results'][0]
        self.assertEqual((result['code'],result['stage'],result['verification_reason']),(1034,'原神社区签到','api_code'))
        self.assertIn('1034',result['detail']);self.assertIn('未完成',self.service.status)
        for secret in ('fixture-cookie','fixture-stoken','12345'):
            self.assertNotIn(secret,json.dumps(payload))
        self.assertIsNotNone(self.service.auth)
    def test_community_browser_acceptance_waits_for_explicit_sign_and_cancel_retires_it(self):
        from genshin_assistant.integrations.miyoushe import SignError
        self.service.auth=Authorization('12345','fixture-cookie','fixture-stoken')
        with self.assertRaises(SignError):self.service.community_verify_start()
        self.service.community_needs_verification=True
        with patch('genshin_assistant.application.native_service.CaptchaBrowser') as factory,patch('genshin_assistant.application.native_service.MiyousheClient') as client:
            client.return_value.auth=self.service.auth
            browser=factory.return_value;browser.nonce='fixture-nonce';browser.url='http://127.0.0.1/fixture';browser.view.return_value={'status':'accepted'}
            self.service.community_verify_start();client.return_value.community_sign.assert_not_called()
            self.service.community_verifier.approved=('server-authorization',float('inf'))
            self.service.community_verify_cancel({'nonce':'fixture-nonce','keep_accepted':True})
            client.return_value.community_sign.assert_not_called()
            self.assertEqual(self.service.community_verifier.take_headers(self.service.auth),{'x-rpc-challenge':'server-authorization'})
            self.service.community_verifier.approved=('server-authorization',float('inf'))
            self.service.community_verify_cancel();self.assertEqual(self.service.community_verifier.take_headers(self.service.auth),{})
    def test_qq_owned_panel_settings_rpc_defaults_off_persists_and_validates(self):
        initial=self.service.dispatch('bot_status',{})['panel_verification'];self.assertFalse(initial['enabled']);self.assertFalse(initial['running'])
        saved=self.service.dispatch('bot_panel_configure',{'origin':'https://verify.example.test','port':18731,'enabled':False})
        self.assertEqual(saved['origin'],'https://verify.example.test');self.assertFalse(saved['running'])
        from genshin_assistant.bot.panel_verifier import PanelVerifier
        self.assertEqual(PanelVerifier(self.root/'数据'/'QQ群机器人').snapshot()['origin'],saved['origin'])
        with self.assertRaises(ValueError):self.service.dispatch('bot_panel_configure',{'origin':'http://verify.example.test','enabled':True})
        self.assertFalse(self.service.bot.features.member_panels.verifier.server)
    def test_owned_panels_require_login_bound_uid_and_explicit_source(self):
        from unittest.mock import Mock
        from genshin_assistant.integrations.miyoushe import Role,SignError
        from genshin_assistant.features.panels.showcase import PanelError
        self.service.owned_panels.fetch=Mock()
        with self.assertRaises(SignError):self.service.dispatch('panel_owned_fetch',{'uid':'123456789'})
        self.service.auth=Authorization('123456','cookie_token=fixture-cookie','fixture-stoken')
        self.service.roles=[Role('123456789','cn_gf01','示例')]
        for method in ('panel_view','panel_render','panel_weights_view'):
            with self.assertRaises(PanelError):self.service.dispatch(method,{'uid':'234567890','source':'miyoushe','character':'10000114'})
        self.service.owned_panels.fetch.assert_not_called()
        self.service.owned_panels.view=Mock(return_value={'characters':[],'source':'miyoushe'})
        self.assertEqual(self.service.panel_view({'uid':'123456789','source':'miyoushe'})['source'],'miyoushe')
        with self.assertRaises(PanelError):self.service.panel_view({'uid':'123456789','source':'unknown'})
        self.service.owned_panels.clear_sessions=Mock();self.service.logout();self.service.owned_panels.clear_sessions.assert_called_once()
    def test_local_ai_reading_preview_needs_no_model_and_does_not_save_chat(self):
        import base64
        from io import BytesIO
        from unittest.mock import Mock
        self.service.llm.chat=Mock(side_effect=AssertionError('must not call a model'))
        before={str(p.relative_to(self.root)) for p in self.root.rglob('*') if p.is_file()}
        result=self.service.dispatch('ai_reply_preview',{'text':'# 测试方案\n\n**固定内容**，只在内存中排版。'})
        self.assertEqual(len(result['pages']),1)
        with Image.open(BytesIO(base64.b64decode(result['pages'][0]))) as image:self.assertEqual(image.width,1080)
        self.service.llm.chat.assert_not_called()
        self.assertEqual(before,{str(p.relative_to(self.root)) for p in self.root.rglob('*') if p.is_file()})
        for text in (None,'',[], 'x'*64001):
            with self.assertRaises(ValueError):self.service.dispatch('ai_reply_preview',{'text':text})
    def test_verification_diagnostic_contains_only_sanitized_metadata(self):
        from unittest.mock import Mock
        from genshin_assistant.features.battles.verification import RecordVerification
        from genshin_assistant.integrations.miyoushe import SignError
        from tests.features.test_battle_records import AUTH,ROLE,Response
        session=Mock();session.request.return_value=Response({'retcode':10306,'message':'验证参数错误 secret-token 109699840','data':{'Cookie':'secret-token'}})
        verifier=RecordVerification(session,diagnostic=self.service._battle_verification_diagnostic)
        with self.assertRaises(SignError):verifier.start(AUTH,ROLE.uid,'abyss','current','single')
        path=self.root/'数据/战绩验证诊断.json';encoded=path.read_text('utf-8');value=json.loads(encoded)
        self.assertEqual(value['code'],10306);self.assertEqual(value['stage'],'生成验证码');self.assertIn('time',value)
        for secret in ('secret-token','109699840','Cookie','geetest','nonce'):self.assertNotIn(secret,encoded)
        self.assertFalse(path.with_suffix('.tmp').exists())
    def test_disabled_abyss_blocks_fetch_and_verification_before_network(self):
        from unittest.mock import Mock
        self.service._battle_role=Mock(side_effect=AssertionError('must not query roles'))
        self.service.battles.fetch=Mock(side_effect=AssertionError('must not fetch records'))
        self.service.battle_verifier.start=Mock(side_effect=AssertionError('must not request captcha'))
        for method in ('battle_fetch','battle_verify_start'):
            with self.assertRaisesRegex(ValueError,'深境螺旋暂不可用'):self.service.dispatch(method,{'uid':'109699840','kind':'abyss'})
        self.service._battle_role.assert_not_called();self.service.battles.fetch.assert_not_called();self.service.battle_verifier.start.assert_not_called()
    def test_other_battle_kinds_still_fetch(self):
        from unittest.mock import Mock
        from tests.features.test_battle_records import AUTH,ROLE
        self.service.auth=AUTH;self.service._battle_role=Mock(return_value=ROLE)
        self.service.battles.fetch=Mock(return_value={'image':'fixture.png'})
        for kind in ('onslaught','theater'):
            self.assertEqual(self.service.battle_fetch({'uid':ROLE.uid,'kind':kind})['image'],'fixture.png')
            self.assertEqual(self.service.battles.fetch.call_args.args[2],kind)
    def test_panel_public_read_no_login_and_export_cannot_overwrite_internal_data(self):
        from unittest.mock import Mock
        from tests.features.test_character_panel import fixture,Response
        from genshin_assistant.features.panels.showcase import PanelService,PanelError
        session=Mock();session.get.return_value=Response({'uid':'123456789','ttl':60,'playerInfo':{'nickname':'测试'},'avatarInfoList':[fixture()]})
        self.service.panels=PanelService(self.service.data,session);self.assertIsNone(self.service.auth)
        params={'uid':'123456789','character':'10000002','strategy':'攻击双暴'}
        result=self.service.dispatch('panel_fetch',params);self.assertEqual(len(result['characters']),1)
        view=self.service.dispatch('panel_render',params);self.assertIn('角色面板',view['image'])
        session.get.assert_called_once()
        for path in (self.service.data/'guard.png',self.book):
            with self.assertRaises(PanelError):self.service.dispatch('panel_export',{**params,'path':str(path)})
        target=self.root/'导出图片.jpg';self.service.dispatch('panel_export',{**params,'path':str(target)})
        with Image.open(target) as image:self.assertEqual(image.format,'JPEG');self.assertEqual(image.size,(1500,1140))
    def test_numeric_replacement_blanks_and_formula(self):
        s=self.service;s.row_edit({'name':'恋人','quantity':'2'});s.row_edit({'name':'魔法师','quantity':''})
        s.save_local({'verified':True});book=WorkbookFile(self.book);layout=book.layout(s.sheet);col=layout['headers'][s.role]
        self.assertEqual(book.inventory(s.sheet,s.role)['恋人'],2)
        self.assertIsNone(book.inventory(s.sheet,s.role)['魔法师'])
        self.assertIsNotNone(layout['cells'][f'{col}{layout["total"]}'].find(Q('f')))
        self.assertNotEqual(layout['cells'][f'{col}{layout["rows"]["恋人"]}'].get('t'),'s')
        s.row_edit({'name':'恋人','quantity':'2'});s.save_local({'verified':True})
        self.assertEqual(WorkbookFile(self.book).inventory(s.sheet,s.role)['恋人'],2)
    def test_uid_conflict_blocks_before_write(self):
        s=self.service;s.row_edit({'name':'恋人','quantity':'2'});s.uids={'267480196','123456789'}
        before=self.book.read_bytes()
        with self.assertRaisesRegex(ValueError,'UID'):s.save_local({'verified':True})
        self.assertEqual(before,self.book.read_bytes())
    def test_readonly_test_badge_and_uid(self):
        s=self.service;before=s.state();raw=self.book.read_bytes()
        result=s.test_recognize({'path':str(HERE/'assets/quantity-reference.png'),'start':CARDS[0],'role':s.role})
        rows={r['name']:r for r in result['rows']}
        self.assertEqual(rows['恋人']['quantity'],'2');self.assertEqual(rows['魔法师']['quantity'],'')
        self.assertEqual(result['uid'],'267480196');self.assertEqual(s.state(),before);self.assertEqual(raw,self.book.read_bytes())
    def test_header_preserves_existing_cells(self):
        s=self.service;old=s.book.inventory(s.sheet,s.role);target=s.header_targets()[0]
        s.header_add({'name':'新角色','column':target['column']})
        self.assertIn('新角色',s.state()['headers']);self.assertEqual(s.book.inventory(s.sheet,'零落'),old)
    def test_unknown_and_unverified_blocked(self):
        s=self.service
        with self.assertRaises(ValueError):s.save_local({})
        with self.assertRaises(ValueError):s.dispatch('__dict__',{})
        with self.assertRaises(ValueError):s.row_edit({'name':'恋人','quantity':'=2'})
    def test_authorization_restore_and_no_public_secret(self):
        s=self.service;s.auth=Authorization('123456','cookie_token=secret-cookie-token; account_id=123456','v2_secret-stoken','secret-mid','550e8400-e29b-41d4-a716-446655440000')
        s._persist_auth();again=AssistantService(self.root/'数据',self.book)
        self.assertIsNotNone(again.auth);public=json.dumps(again.state())
        self.assertNotIn('secret',public);self.assertNotIn('cookie',public);self.assertTrue(again.state()['account']['logged_in'])
        again.logout();last=AssistantService(self.root/'数据',self.book);self.assertIsNone(last.auth)
    def test_theme_offline_never_network(self):
        with patch.object(self.service.theme,'refresh',side_effect=AssertionError('network')):
            result=self.service.theme_refresh({'allow_network':False});self.assertTrue(Path(result['image']).is_file())
    def test_full_theme_image_and_version_cache(self):
        image=Image.new('RGB',(320,180),'#2277CC');image.putpixel((0,0),(255,20,10));image.putpixel((319,179),(10,255,20))
        first=Theme(image,'https://launcher-webstatic.mihoyo.com/v1.png','now')
        with patch.object(self.service.theme,'cached',return_value=first):
            result=self.service.theme_refresh({'allow_network':False});path=Path(result['image'])
            with Image.open(path) as full:
                self.assertEqual(full.size,image.size);self.assertEqual(full.getpixel((0,0)),(255,20,10));self.assertEqual(full.getpixel((319,179)),(10,255,20))
            before=path.stat().st_mtime_ns;second=self.service.theme_refresh({'allow_network':False})
            self.assertEqual(result['version'],second['version']);self.assertEqual(before,path.stat().st_mtime_ns)
        changed=Theme(Image.new('RGB',(320,180),'#112233'),'https://launcher-webstatic.mihoyo.com/v2.png','later')
        with patch.object(self.service.theme,'cached',return_value=changed):
            updated=self.service.theme_refresh({'allow_network':False});self.assertNotEqual(result['version'],updated['version'])
    def test_error_redaction_including_failed_new_token(self):
        secret='new-token-not-stored'
        self.assertNotIn(secret,self.service.safe_error(ValueError('bad '+secret),[secret]))
    def test_uid_real_number_at_row_two(self):
        source=make_uid_fixture(self.book,self.root/'uid.xlsx');s=self.service;s.open_book({'path':str(source)})
        s.uids={'267480196'};s.row_edit({'name':'恋人','quantity':'2'});s.save_local({'verified':True,'write_uid':True})
        layout=s.book.layout(s.sheet);address=layout['headers'][s.role]+'2'
        self.assertEqual(s.book.cell_value(layout['cells'][address]),267480196)
        self.assertIsNone(layout['cells'][address].get('t'))
    def test_online_preview_consumed_and_formula_untouched(self):
        s=self.service;session=SimulatedSession();client=TencentClient(Credentials('test-client','test-user','test-secret'),session)
        file,tab=client.resolve(LINK);s.qq_client=client;s.qq_file=file;s.qq_link=LINK;s.qq_entries=client.sheets(file)
        s.qq_load({'sheet':'工作表1'});s.row_edit({'name':'恋人','quantity':'2'});s.row_edit({'name':'魔法师','quantity':''})
        preview=s.online_preview({'verified':True})
        self.assertNotIn('B24',[r['address'] for r in preview['plan']]);outcome=s.online_save({'token':preview['token']})
        self.assertFalse(outcome['pending']);self.assertEqual(session.cells['B7']['cellValue'],{'number':2})
        with self.assertRaises(ValueError):s.online_save({'token':preview['token']})
    def test_qr_cancel_cannot_commit_late_confirmation(self):
        s=self.service;s.login_id=1;s.previous_auth=None;s.pending_auth=Authorization('123','cookie=x','stoken')
        s.qr_cancel({'login_id':1})
        with self.assertRaises(ValueError):s.qr_commit({'login_id':1})
        self.assertFalse(s.state()['account']['logged_in'])

if __name__=='__main__':unittest.main()
