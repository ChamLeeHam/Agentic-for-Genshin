from tests.paths import REPO_ROOT
import json,tempfile,unittest,os
from pathlib import Path
from unittest.mock import patch
import requests
from genshin_assistant.features.gacha import ArchiveStore,WishClient,GachaError,merge,statistics,record,cached_link,_read_cache_bytes
from genshin_assistant.application.native_service import AssistantService
from genshin_assistant.integrations.miyoushe import Authorization,Role
HERE=REPO_ROOT
UID='123456789'
def row(identity,rank='3',pool='301',uid=UID):
    return {'id':str(identity),'uid':uid,'rank_type':rank,'gacha_type':pool,'name':'测试五星' if rank=='5' else '测试武器','item_type':'角色' if rank=='5' else '武器','item_id':'1001' if rank=='5' else '2001','time':'2026-10-07 12:00:00','count':'1'}
class Response:
    status_code=200
    def __init__(self,entries,code=0):self.entries=entries;self.code=code
    def json(self):return {'retcode':self.code,'message':'not echoed','data':{'list':self.entries,'region':'cn_gf01'}}
class Session:
    def __init__(self,pages):self.pages=pages;self.calls=[]
    def get(self,url,**kw):
        self.calls.append((url,kw));params=kw['params'];assert 'Cookie' not in kw['headers'];assert kw['allow_redirects'] is False
        return Response(self.pages.get((params['gacha_type'],params['page']),[]))
class WishTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.directory=Path(self.temp.name);self.store=ArchiveStore(self.directory/'records')
    def tearDown(self):self.temp.cleanup()
    def test_duplicates_and_character_two_shared_statistics(self):
        values=merge([],[row(1),row(2,'5'),row(3,'3','302'),row(4,'3','400'),row(5,'5','400'),row(6,'4'),row(7)],UID)
        self.assertEqual(len(merge(values,values,UID)),7)
        summaries,five=statistics(values);character=summaries[0]
        self.assertEqual(character['total'],6);self.assertEqual(character['five'],2);self.assertEqual(character['since_five'],'2');self.assertEqual(character['average'],'2.0')
        self.assertEqual(five[0]['interval'],'2');self.assertEqual(five[1]['interval'],'至少 2')
    def test_large_ids_stay_strings_and_numeric_order(self):
        values=merge([],[row('2000000000000000001'),row('2000000000000000000')],UID)
        self.assertEqual(values[0]['id'],'2000000000000000000');self.assertIsInstance(values[0]['id'],str)
        with self.assertRaises(GachaError):record({**row(1),'id':123},UID)
    def test_first_star_and_missing_rank_not_fake_pity(self):
        summaries,_=statistics(merge([],[row(1),row(2)],UID));self.assertEqual(summaries[0]['since_five'],'至少 2');self.assertEqual(summaries[0]['average'],'—')
        summaries,_=statistics(merge([],[row(1,''),row(2,'5'),row(3)],UID));self.assertEqual(summaries[0]['since_five'],'信息不完整');self.assertEqual(summaries[0]['unknown'],1)
    def test_identity_conflict_does_not_overwrite(self):
        self.store.save_many([(UID,'cn_gf01',[row(1)])]);file=self.directory/'records'/f'{UID}.json';before=file.read_bytes()
        with self.assertRaises(GachaError):self.store.save_many([(UID,'cn_gf01',[row(1,'5')])])
        self.assertEqual(file.read_bytes(),before)
    def test_export_roundtrip_and_uid_separation(self):
        self.store.save_many([(UID,'cn_gf01',[row('2000000000000000001','5'),row('2000000000000000002')])]);file=self.directory/'export.json'
        self.store.export(UID,file);body=json.loads(file.read_text('utf-8'))
        self.assertEqual(body['info']['version'],'v4.2');self.assertNotIn('authkey',file.read_text('utf-8'))
        self.assertEqual(self.store.import_file(file)[0]['added'],0)
        other='987654321';self.store.save_many([(other,'cn_gf01',[row(1,uid=other)])]);self.assertEqual(len(self.store.accounts()),2)
    def test_all_accounts_validated_before_import(self):
        file=self.directory/'bad.json';file.write_text(json.dumps({'hk4e':[{'uid':UID,'timezone':8,'list':[row(1)]},{'uid':'bad','list':[row(2)]}]}))
        with self.assertRaises(GachaError):self.store.import_file(file)
        self.assertFalse((self.directory/'records'/f'{UID}.json').exists())
    def test_link_validation_and_plus_encoding(self):
        base='https://webstatic.mihoyo.com/hk4e/event/e20190909gacha-v3/index.html?authkey=a+b%2Bc&region=cn_gf01&game_biz=hk4e_cn'
        self.assertEqual(WishClient.link_parameters(base)['authkey'],'a+b+c')
        for value in ('http://webstatic.mihoyo.com/?authkey=x','https://evil.example/?authkey=x','https://webstatic.mihoyo.com.evil.example/?authkey=x','https://webstatic.mihoyo.com/?authkey=x&game_biz=nap_cn','https://webstatic.mihoyo.com/?authkey=x&authkey=y'):
            with self.assertRaises(GachaError):WishClient.link_parameters(value)
    def test_pagination_merge_and_no_authkey_in_archive(self):
        pages={('301',1):[row(i) for i in range(40,20,-1)],('301',2):[row(i,'5' if i==20 else '3') for i in range(20,0,-1)]}
        session=Session(pages);client=WishClient(session,delay=0)
        parameters={'authkey':'private-key','region':'cn_gf01'}
        result=client.fetch(parameters,self.store,UID)
        self.assertEqual(result['total'],40);self.assertEqual(session.calls[1][1]['params']['end_id'],'21')
        self.assertNotIn('private-key',(self.directory/'records'/f'{UID}.json').read_text('utf-8'))
        second=WishClient(Session(pages),delay=0).fetch(parameters,self.store,UID);self.assertEqual(second['added'],0)
    def test_wrong_uid_or_loop_keeps_old_archive(self):
        self.store.save_many([(UID,'cn_gf01',[row(1)])]);file=self.directory/'records'/f'{UID}.json';before=file.read_bytes()
        with self.assertRaises(GachaError):WishClient(Session({('301',1):[row(2,uid='987654321')]}),delay=0).fetch({},self.store,UID)
        page=[row(i) for i in range(40,20,-1)]
        with self.assertRaises(GachaError):WishClient(Session({('301',1):page,('301',2):page}),delay=0).fetch({},self.store,UID)
        self.assertEqual(file.read_bytes(),before)
    def test_network_error_never_echoes_secret(self):
        client=WishClient()
        with patch.object(client.session,'get',side_effect=requests.RequestException('authkey=do-not-echo')):
            with self.assertRaises(GachaError) as caught:client.page({'authkey':'do-not-echo'},'301',1,'0')
        self.assertNotIn('do-not-echo',str(caught.exception))
    def test_authorization_uses_stoken_only_at_binding_endpoint(self):
        auth=Authorization('123','cookie_token=abc','v2_private','mid','fixed-device');role=Role(UID,'cn_gf01','角色')
        with patch("genshin_assistant.features.gacha.MiyousheClient") as client,patch("genshin_assistant.features.gacha.request",return_value={'authkey':'opaque-key'}) as req:
            client.return_value.roles.return_value=[role]
            result=WishClient.from_authorization(auth,role);kwargs=req.call_args.kwargs
            self.assertEqual(result['authkey'],'opaque-key');self.assertIn('stoken=v2_private',kwargs['headers']['Cookie']);self.assertEqual(kwargs['json']['auth_appid'],'webview_gacha')
            self.assertEqual(kwargs['headers']['x-rpc-device_id'],'fixed-device')
    def test_read_cache_no_changes(self):
        exe=self.directory/'YuanShen.exe';exe.write_bytes(b'fake');cache=self.directory/'YuanShen_Data/webCaches/1.0/Cache/Cache_Data';cache.mkdir(parents=True)
        file=cache/'data_2';url='https://webstatic.mihoyo.com/path?auth_appid=webview_gacha&authkey=fake-key&game_biz=hk4e_cn&timestamp=123'
        content=b'\x00'+url.encode()+b'\x00';file.write_bytes(content)
        self.assertEqual(cached_link(exe),url);self.assertEqual(file.read_bytes(),content)
    def cache_fixture(self):
        exe=self.directory/'YuanShen.exe';exe.write_bytes(b'fake')
        cache=self.directory/'YuanShen_Data/webCaches/1.0/Cache/Cache_Data';cache.mkdir(parents=True)
        url='https://webstatic.mihoyo.com/path?authkey=fake-key&game_biz=hk4e_cn&timestamp=123'
        return exe,cache,url
    def test_cache_skips_unreadable_and_empty_files(self):
        exe,cache,url=self.cache_fixture()
        (cache/'data_2').write_bytes(b'locked');(cache/'data_0').write_bytes(b'');(cache/'data_1').write_bytes(url.encode())
        original=_read_cache_bytes;attempted=[]
        def read(file,limit):
            attempted.append(file.name)
            if file.name=='data_2':raise PermissionError('private-path-not-for-ui')
            return original(file,limit)
        with patch("genshin_assistant.features.gacha._read_cache_bytes",side_effect=read):self.assertEqual(cached_link(exe),url)
        self.assertEqual(attempted,['data_2','data_1'])
    def test_cache_all_locked_gives_actionable_error_without_raw_path(self):
        exe,cache,_=self.cache_fixture();(cache/'data_0').write_bytes(b'locked')
        with patch("genshin_assistant.features.gacha._read_cache_bytes",side_effect=PermissionError('private-path-not-for-ui')):
            with self.assertRaises(GachaError) as caught:cached_link(exe)
        self.assertIn('从登录账号获取',str(caught.exception));self.assertNotIn('private-path',str(caught.exception));self.assertNotIn('Errno',str(caught.exception))
    def test_cache_chooses_newest_valid_link_across_files(self):
        exe,cache,url=self.cache_fixture();new=url.replace('timestamp=123','timestamp=456')
        (cache/'data_2').write_bytes(url.encode());(cache/'data_1').write_bytes(new.encode())
        self.assertEqual(cached_link(exe),new)
    def test_missing_cache_and_file_disappearing_are_handled(self):
        exe,cache,url=self.cache_fixture()
        with self.assertRaisesRegex(GachaError,'没有找到'):cached_link(exe)
        (cache/'data_2').write_bytes(url.encode());(cache/'data_1').write_bytes(url.encode())
        original=_read_cache_bytes
        def read(file,limit):
            if file.name=='data_2':raise FileNotFoundError()
            return original(file,limit)
        with patch("genshin_assistant.features.gacha._read_cache_bytes",side_effect=read):self.assertEqual(cached_link(exe),url)
    @unittest.skipUnless(os.name=='nt','Windows cache sharing')
    def test_windows_shared_read_handles_browser_delete_access_and_closes(self):
        import ctypes
        from ctypes import wintypes
        exe,cache,url=self.cache_fixture();file=cache/'data_2';content=url.encode();file.write_bytes(content)
        kernel=ctypes.WinDLL('kernel32',use_last_error=True);create=kernel.CreateFileW
        create.argtypes=(wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE);create.restype=wintypes.HANDLE
        close=kernel.CloseHandle;close.argtypes=(wintypes.HANDLE,);close.restype=wintypes.BOOL
        handle=create(str(file),0x80010000,7,None,3,0x80,None)
        self.assertNotEqual(handle,ctypes.c_void_p(-1).value)
        try:
            with self.assertRaises(PermissionError):file.read_bytes()
            self.assertEqual(cached_link(exe),url)
        finally:close(handle)
        # An exclusive open succeeding proves the helper released its handle.
        exclusive=create(str(file),0x80000000,0,None,3,0x80,None)
        self.assertNotEqual(exclusive,ctypes.c_void_p(-1).value)
        close(exclusive);self.assertEqual(file.read_bytes(),content)
    def test_service_view_no_workbook_or_login_mutation(self):
        service=AssistantService(self.directory/'data',HERE/'assets/塔罗牌.xlsx');before=service.state()
        service.gacha.save_many([(UID,'cn_gf01',[row(1),row(2,'5'),row(3,'4')])])
        view=service.gacha_view({'uid':UID,'star':'5'});self.assertEqual(len(view['rows']),1);self.assertEqual(view['total'],3);self.assertEqual(view['rows'][0]['interval'],'至少 2')
        self.assertEqual(service.state(),before)

if __name__=='__main__':unittest.main()
