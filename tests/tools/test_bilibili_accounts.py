"""Public Bilibili responses and conversation isolation; all HTTP is simulated."""
import json,time,unittest,requests
from unittest.mock import Mock
from genshin_assistant.tools.providers.bilibili import BilibiliClient,BilibiliError,AccountTargets,profile_uid
from genshin_assistant.ai.context import RunScope,owner_key,RunCancelled
from tests.bot.test_qq_bot import Response

PROFILE={'card':{'mid':'123','name':'星星','sign':'游戏直播'},'follower':42,'archive_count':2}
LIVE={'uid':123,'room_id':456,'live_status':1,'title':'一起玩原神','area_name':'原神','parent_area_name':'手游','description':'公开简介','tags':'游戏'}

def fixture(uid='123',name='星星',recent='ok'):
    return {'status':'ok','profile':{'uid':uid,'name':name},'recent_videos':{'status':recent,'items':[]},
            'notice':'当前分区不是长期习惯。','results':[{'title':name+'的个人空间','url':'https://space.bilibili.com/'+uid,'snippet':'账号资料','content':json.dumps({'uid':uid,'name':name,'recent_status':recent},ensure_ascii=False)},
            {'title':name+'的直播间','url':'https://live.bilibili.com/456','snippet':'当前分区：原神','content':json.dumps({'uid':uid,'live':LIVE,'notice':'当前分区不是长期习惯。'},ensure_ascii=False)}]}

class AccountClientTests(unittest.TestCase):
    def setUp(self):
        self.http=Mock();self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.videos={'code':0,'data':{'list':{'vlist':[{'mid':123,'title':'直播录播','bvid':'BV1234567890','created':1},{'mid':999,'title':'其他账号视频','bvid':'BV1234567891'}]}}}
        self.detail=dict(LIVE)
        def get(url,**kwargs):
            data={'code':0,'data':PROFILE} if url.endswith('/card') else {'code':0,'data':{'roomid':456,'link':'https://evil.example/stream'}} if url.endswith('getRoomInfoOld') else {'code':0,'data':self.detail} if url.endswith('get_info') else self.videos
            return Response(data)
        self.http.get.side_effect=get;self.client=BilibiliClient(lambda:self.http)
    def test_verified_profile_live_and_same_owner_videos(self):
        result=self.client.query('123')
        self.assertEqual(result['profile']['name'],'星星');self.assertEqual(result['live']['category'],'原神')
        self.assertEqual(len(result['recent_videos']['items']),1);self.assertEqual(self.http.get.call_count,4)
        self.assertNotIn('evil.example',json.dumps(result));self.assertIn('不是完整直播历史',result['notice'])
        for call in self.http.get.call_args_list:
            kw=call.kwargs;self.assertFalse(kw['allow_redirects']);self.assertNotIn('Cookie',kw['headers']);self.assertNotIn('Authorization',kw['headers'])
            request=requests.Request('GET',call.args[0],headers={'Authorization':'model-private','Cookie':'game-private'}).prepare();kw['auth'](request)
            self.assertNotIn('Authorization',request.headers);self.assertNotIn('Cookie',request.headers)
    def test_video_access_limit_preserves_live_facts(self):
        self.videos={'code':-412,'data':None,'message':'private_error'}
        result=self.client.query('123')
        self.assertEqual(result['status'],'ok');self.assertEqual(result['live']['category'],'原神')
        self.assertEqual(result['recent_videos']['status'],'unavailable');self.assertNotIn('private_error',json.dumps(result))
    def test_live_uid_mismatch_is_not_mixed_into_account(self):
        self.detail['uid']=999
        result=self.client.query('123');self.assertEqual(result['live'],{})
        self.assertTrue(all('live.bilibili.com' not in r['url'] for r in result['results']))
    def test_cache_is_short_lived_and_copies_returned_data(self):
        first=self.client.query('123');first['live']['category']='恶意修改'
        again=self.client.query('123');self.assertEqual(again['live']['category'],'原神');self.assertEqual(self.http.get.call_count,4)
        self.client.cache['123']=(time.monotonic()-61,self.client.cache['123'][1]);self.client.query('123');self.assertEqual(self.http.get.call_count,8)
    def test_invalid_uid_and_cancel_stop_before_network(self):
        for uid in (True,'../x','https://example.org/','0','1'*17):
            with self.assertRaises(BilibiliError):self.client.query(uid)
        def guard():raise RunCancelled('已取消')
        with self.assertRaises(RunCancelled):self.client.query('123',guard=guard)
        self.http.get.assert_not_called()
    def test_http_failure_never_retries_or_claims_no_account(self):
        self.http.get.side_effect=lambda *a,**kw:Response({'error':'raw_secret'},status=412)
        result=self.client.query('123');self.assertEqual(result['status'],'failed');self.assertEqual(self.http.get.call_count,3)
        self.assertNotIn('raw_secret',json.dumps(result));self.assertEqual(result['results'],[])

class TargetTests(unittest.TestCase):
    def setUp(self):self.targets=AccountTargets();self.a=RunScope('group',owner_key('a'),'a'*32);self.b=RunScope('group',owner_key('b'),'a'*32)
    def test_followups_are_isolated_by_owner_and_session(self):
        self.targets.put(self.a,'123','星星');self.assertEqual(self.targets.resolve(self.a,'他一般直播什么')['uid'],'123')
        self.assertIsNone(self.targets.resolve(self.b,'他一般直播什么'));self.assertIsNone(self.targets.resolve(RunScope('group',self.a.owner,'b'*32),'他一般直播什么'))
        self.assertIsNone(self.targets.resolve(self.a,'B站的月亮'));self.assertIsNone(self.targets.resolve(self.a,'原神UID 123'))
    def test_only_unique_exact_profile_search_establishes_target(self):
        self.targets.remember_search(self.a,'B站的星星',[{'title':'星星个人主页','url':'https://space.bilibili.com/123','snippet':''}])
        self.assertEqual(self.targets.resolve(self.a,'他直播什么')['uid'],'123')
        self.targets.remember_search(self.b,'B站的星星',[{'title':'星星个人主页','url':'https://space.bilibili.com/123'},{'title':'星星个人主页','url':'https://space.bilibili.com/456'}])
        self.assertIsNone(self.targets.resolve(self.b,'他直播什么'))
    def test_explicit_public_profile_and_platform_uid_are_supported(self):
        self.assertEqual(self.targets.resolve(self.a,'https://space.bilibili.com/123')['uid'],'123')
        self.assertEqual(self.targets.resolve(self.a,'B站 UID: 123 现在直播什么')['uid'],'123')
        self.assertEqual(profile_uid('https://m.bilibili.com/space/123'),'123')
        self.assertEqual(profile_uid('https://evil.example/123'),'')

if __name__=='__main__':unittest.main()
