from tests.paths import REPO_ROOT
import copy,hashlib,io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from PIL import Image
from genshin_assistant.integrations.miyoushe import Authorization,Role,SignError
from genshin_assistant.features.battles.records import RecordClient,BattleService,BattleError,PortraitCache,normalize,render,signed_query

HERE=REPO_ROOT
ROLE=Role('123456789','cn_gf01','示例旅行者');AUTH=Authorization('12345','cookie_token=test-cookie;account_id=12345','test-stoken','test-mid')
def avatar(name='神里绫华',identity=10000002):return {'id':identity,'avatar_id':identity,'name':name,'icon':'https://upload-os-bbs.mihoyo.com/game_record/genshin/character_icon/UI_AvatarIcon_Ayaka.png','level':90,'rarity':5,'rank':2}
def abyss():
    return {'is_unlock':True,'schedule_id':100,'start_time':1790784000,'end_time':1793462399,'total_star':36,'total_battle_times':12,'max_floor':'12-3',
            'floors':[{'index':12,'star':9,'max_star':9,'levels':[{'index':1,'star':3,'max_star':3,'battles':[{'index':1,'avatars':[avatar()]},{'index':2,'avatars':[avatar('刻晴',10000042)]}]}]}]}
def schedule(identity=100,start=1790784000):return {'schedule_id':identity,'start_time':start,'end_time':start+2400000,'is_valid':True}
def onslaught():
    return {'data':[{'schedule':schedule(),'single':{'has_data':True,'best':{'difficulty':6,'second':142},'challenge':[{'name':'第一战','second':43,'monster':{'name':'测试首领'},'teams':[avatar()]}]},'mp':{'has_data':False}}]}
def theater():
    return {'is_unlock':True,'data':[{'schedule':schedule(),'has_data':True,'has_detail_data':True,'stat':{'difficulty_id':4,'max_round_id':10,'medal_num':9,'tarot_finished_cnt':3},
                                   'detail':{'fight_statisic':{'total_use_time':600},'rounds_data':[{'round_id':1,'is_get_medal':True,'avatars':[avatar()]}]}}]}
class Response:
    def __init__(self,body,status=200):self.content=json.dumps(body).encode();self.status_code=status;self.headers={}
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def iter_content(self,*_):yield self.content

class BattleTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def test_query_signature_exact_and_read_only_paths(self):
        query,signature=signed_query({'server':'cn_gf01','role_id':'123456789','schedule_type':'2'},1700000000,123456)
        self.assertEqual(query,'role_id=123456789&schedule_type=2&server=cn_gf01')
        expected=hashlib.md5(('salt=xV8v4Qu54lUKrEYFZkJhB8cuOh9Asafs&t=1700000000&r=123456&b=&q='+query).encode()).hexdigest()
        self.assertEqual(signature,'1700000000,123456,'+expected)
        session=Mock();session.get.return_value=Response({'retcode':0,'data':abyss()})
        record=RecordClient(AUTH,session).fetch(ROLE,'abyss','previous',verify=False)
        url=session.get.call_args.args[0];self.assertIn('/spiralAbyss?',url);self.assertIn('schedule_type=2',url);self.assertFalse(session.get.call_args.kwargs['allow_redirects'])
        self.assertNotIn('test-cookie',json.dumps(record));self.assertNotIn('test-stoken',url);self.assertEqual(record['period'],'上期')
    def test_ownership_checked_before_record_network(self):
        session=Mock()
        with patch("genshin_assistant.features.battles.records.MiyousheClient") as client:
            client.return_value.roles.return_value=[]
            with self.assertRaises(BattleError):RecordClient(AUTH,session).fetch(ROLE,'abyss')
        session.get.assert_not_called()
    def test_visibility_and_verification_do_not_change_settings(self):
        for code,error in [(10102,BattleError),(1034,SignError),(5003,SignError),(-100,SignError),(1008,BattleError)]:
            session=Mock();session.get.return_value=Response({'retcode':code,'data':{},'message':'never expose raw secret'})
            with self.assertRaises(error) as exc:RecordClient(AUTH,session).fetch(ROLE,'abyss',verify=False)
            self.assertNotIn('secret',str(exc.exception));self.assertEqual(session.get.call_count,1);session.post.assert_not_called()
    def test_network_exception_never_echoes_credentials(self):
        session=Mock();session.get.side_effect=RuntimeError('cookie_token=secret URL')
        with self.assertRaises(BattleError) as exc:RecordClient(AUTH,session).fetch(ROLE,'abyss',verify=False)
        self.assertNotIn('secret',str(exc.exception))
    def test_abyss_stars_and_each_half_team(self):
        record=normalize(abyss(),ROLE,'abyss');self.assertEqual(record['metrics'][0]['value'],'36 星');self.assertEqual(len(record['sections']),3)
        self.assertIn('上半',record['sections'][1]['title']);self.assertIn('下半',record['sections'][2]['title']);self.assertEqual(record['sections'][1]['avatars'][0]['rank'],'2')
    def test_unlocked_false_does_not_render_stale_success(self):
        raw=abyss();raw['is_unlock']=False;record=normalize(raw,ROLE,'abyss');self.assertEqual(record['sections'],[]);self.assertEqual(record['metrics'],[]);self.assertIn('未解锁',record['empty'])
    def test_empty_and_missing_numbers_never_imply_full_stars(self):
        raw=abyss();raw['floors']=[];raw.pop('total_star');record=normalize(raw,ROLE,'abyss');self.assertEqual(record['metrics'][0]['value'],'—');self.assertTrue(record['empty'])
        for source,kind in ((onslaught(),'onslaught'),(theater(),'theater')):
            if kind=='onslaught':source['data'][0]['single']['has_data']=False
            else:source['data'][0]['has_data']=False
            record=normalize(source,ROLE,kind);self.assertEqual(record['metrics'],[]);self.assertEqual(record['sections'],[])
    def test_malformed_state_is_error_not_no_record(self):
        raw=onslaught();raw['data'][0]['single'].pop('has_data')
        with self.assertRaises(BattleError):normalize(raw,ROLE,'onslaught')
    def test_single_and_mp_not_combined(self):
        record=normalize(onslaught(),ROLE,'onslaught');self.assertEqual(record['metrics'][2]['value'],'2分22秒')
        mp=normalize(onslaught(),ROLE,'onslaught',mode='mp');self.assertFalse(mp['sections']);self.assertIn('联机',mp['empty'])
    def test_schedules_sorted_not_filtered_by_success(self):
        raw=onslaught();old=copy.deepcopy(raw['data'][0]);old['schedule']=schedule(99,1788192000);raw['data'][0]['single']['has_data']=False;raw['data'].insert(0,old)
        current=normalize(raw,ROLE,'onslaught');previous=normalize(raw,ROLE,'onslaught','previous');self.assertEqual(current['schedule_id'],'100');self.assertTrue(current['empty']);self.assertEqual(previous['schedule_id'],'99');self.assertTrue(previous['metrics'])
        raw['data'][0]['schedule']['schedule_id']=100
        with self.assertRaises(BattleError):normalize(raw,ROLE,'onslaught')
    def test_missing_previous_is_explicit(self):
        self.assertIn('上期',normalize(theater(),ROLE,'theater','previous')['empty'])
    def test_theater_medals_tarot_and_rounds(self):
        record=normalize(theater(),ROLE,'theater');self.assertEqual(record['metrics'][0]['value'],'卓越');self.assertEqual(record['metrics'][2]['value'],'9');self.assertEqual(record['sections'][0]['avatars'][0]['name'],'神里绫华')
    def test_detail_flag_does_not_show_stale_rounds(self):
        raw=theater();raw['data'][0]['has_detail_data']=False;record=normalize(raw,ROLE,'theater')
        self.assertEqual(len(record['sections']),1);self.assertEqual(record['sections'][0]['avatars'],[])
    def test_bounds_and_untrusted_portrait_urls(self):
        raw=abyss();raw['floors']*=21
        with self.assertRaises(BattleError):normalize(raw,ROLE,'abyss')
        raw=abyss();raw['floors'][0]['levels'][0]['battles'][0]['avatars'][0]['icon']='https://127.0.0.1/secret';record=normalize(raw,ROLE,'abyss');self.assertEqual(record['sections'][1]['avatars'][0]['icon'],'')
    def test_render_each_kind_offline_and_qq_media(self):
        cache=PortraitCache(self.root/'icons')
        with patch("genshin_assistant.features.battles.records.requests.Session",side_effect=AssertionError('network')):
            for kind,raw in (('abyss',abyss()),('onslaught',onslaught()),('theater',theater())):
                path=render(normalize(raw,ROLE,kind),cache,self.root/(kind+'.png'),False)
                with Image.open(path) as image:self.assertEqual(image.width,1200);self.assertGreater(image.height,500);self.assertEqual(image.format,'PNG')
                data=BattleService.qq_image(path)
                with Image.open(io.BytesIO(data)) as image:self.assertEqual(image.format,'JPEG')
    def test_image_download_has_no_account_headers_or_redirects(self):
        raw=io.BytesIO();Image.new('RGBA',(90,90),'blue').save(raw,format='PNG');response=Response({});response.content=raw.getvalue()
        session=Mock();session.get.return_value=response;cache=PortraitCache(self.root,session);url=avatar()['icon'];self.assertIsNotNone(cache.get(url));kwargs=session.get.call_args.kwargs
        self.assertFalse(kwargs['allow_redirects']);self.assertNotIn('Cookie',kwargs['headers']);self.assertNotIn('Authorization',kwargs['headers']);self.assertIsNotNone(cache.get(url,False));self.assertEqual(session.get.call_count,1)
        self.assertIsNone(cache.get('http://localhost/secret'));self.assertEqual(session.get.call_count,1)
    def test_cache_account_uid_and_selection_isolation(self):
        service=BattleService(self.root);path=service.path('12345','123456789','abyss','current','single');report=normalize(abyss(),ROLE,'abyss');render(report,service.portraits,path,False);path.with_suffix('.json').write_text(json.dumps(report),encoding='utf-8')
        self.assertTrue(service.cached(AUTH,ROLE,'abyss')['image']);other=Authorization('77777','othercookie','otherstoken');self.assertEqual(service.cached(other,ROLE,'abyss')['image'],'');self.assertEqual(service.cached(AUTH,ROLE,'theater')['image'],'')
        with self.assertRaises(BattleError):service.path('../secret',ROLE.uid,'abyss','current','single')
    def test_native_export_png_jpeg_and_logout_access(self):
        from genshin_assistant.application.native_service import AssistantService
        book=self.root/'塔罗牌.xlsx';book.write_bytes((HERE/'assets/塔罗牌.xlsx').read_bytes())
        service=AssistantService(self.root/'数据',book);service.auth=AUTH;service.roles=[ROLE]
        path=service.battles.path(AUTH.account_id,ROLE.uid,'abyss','current','single');report=normalize(abyss(),ROLE,'abyss')
        render(report,service.battles.portraits,path,False);path.with_suffix('.json').write_text(json.dumps(report),encoding='utf-8')
        for suffix,format in (('png','PNG'),('jpg','JPEG')):
            target=self.root/('export.'+suffix);result=service.battle_export({'uid':ROLE.uid,'kind':'abyss','path':str(target)})
            self.assertEqual(result['path'],str(target))
            with Image.open(target) as image:self.assertEqual(image.format,format)
        with self.assertRaises(BattleError):service.battle_export({'uid':ROLE.uid,'path':str(service.data/'overwrite.png')})
        with self.assertRaises(BattleError):service.battle_view({'uid':'999999999'})
        service.logout();self.assertEqual(service.battle_view({'uid':ROLE.uid})['image'],'')

if __name__=='__main__':unittest.main()
