from tests.paths import REPO_ROOT
import io,json,time,tempfile,unittest
from pathlib import Path
from datetime import datetime,timezone,timedelta
from unittest.mock import patch,Mock
from PIL import Image
from genshin_assistant.bot.qq_bot import QQBot,QQApi,BotFeatures,MemberStore,BotError,key_for,download_image
from genshin_assistant.integrations.miyoushe import Authorization,Role,SignError
from genshin_assistant.features.cards.core import Recognition,Evidence,CARDS
from genshin_assistant.features.battles.records import BattleVerificationRequired,normalize
from tests.features.test_battle_records import onslaught,theater

HERE=REPO_ROOT
AUTH=Authorization('12345','cookie_token=test-cookie','test-stoken','test-mid')
ROLES=[Role('123456789','cn_gf01','测试角色')]
def message(text='帮助',group='groupA',member='memberA'):
    return {'scope':'group' if group else 'c2c','group':group,'member':member,'target':group or member,'id':'msg-1','content':text,'attachments':[],'received':time.monotonic()}
def event(text='帮助',identity='event1',group='groupA',member='memberA'):
    return {'content':text,'id':identity,'group_openid':group,'author':{'member_openid':member,'user_openid':member},'timestamp':datetime.now(timezone.utc).isoformat()}
class FakeApi:
    def __init__(self,*_):self.replies=[]
    def reply(self,*args):self.replies.append(args)
class FakeQr:
    def fetch(self):return 'https://user.mihoyo.com/example'
    def query(self):return 'Confirmed',AUTH
class Response:
    def __init__(self,data=None,status=200,raw=b''):
        self.data=data;self.status_code=status;self.content=raw or json.dumps(data).encode();self.headers={}
    def json(self):return self.data
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def iter_content(self,*_):yield self.content

class BotTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name)
        self.bot=QQBot(self.root,api_factory=FakeApi,qr_factory=FakeQr)
        self.bot.configure({'app_id':'1234567890','secret':'test-secret-123','remember':True})
        self.bot.groups['groupA']=True;self.bot.allow_group({'group':'groupA','allowed':True});self.bot.api=FakeApi();self.bot.online=True
    def tearDown(self):self.bot.stop();self.tmp.cleanup()
    def test_encrypted_config_restore_no_public_secret_or_autostart(self):
        self.assertNotIn(b'test-secret',self.bot.path.read_bytes())
        again=QQBot(self.root);public=json.dumps(again.snapshot());self.assertNotIn('test-secret',public)
        self.assertFalse(again.active());self.assertFalse(again.online);self.assertEqual(again.config['groups'],['groupA'])
        self.bot.configure({'app_id':'1234567890','secret':'','remember':False});self.assertFalse(self.bot.path.exists())
    def test_app_change_resets_groups_and_member_identity(self):
        first=key_for('1234567890','groupA','memberA');self.bot.configure({'app_id':'9876543210','secret':'different-secret'})
        self.assertEqual(self.bot.config['groups'],[]);self.assertNotEqual(first,key_for('9876543210','groupA','memberA'))
    def test_unapproved_group_seen_but_no_job_or_reply(self):
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event(group='groupB'))
        self.assertIn('groupB',self.bot.groups);self.assertTrue(self.bot.jobs.empty());self.assertEqual(self.bot.api.replies,[])
    def test_invalid_and_expired_events_no_commands(self):
        e=event();e['timestamp']=(datetime.now(timezone.utc)-timedelta(minutes=6)).isoformat();self.bot.receive('GROUP_AT_MESSAGE_CREATE',e)
        e=event(group='../../bad');self.bot.receive('GROUP_AT_MESSAGE_CREATE',e)
        self.assertTrue(self.bot.jobs.empty())
    def test_replay_dedup_keeps_distinct_commands_from_one_sender(self):
        e=event();self.bot.receive('GROUP_AT_MESSAGE_CREATE',e);self.bot.receive('GROUP_AT_MESSAGE_CREATE',e)
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event(identity='different'))
        self.assertEqual(self.bot.jobs.qsize(),2)
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event(identity='other',member='memberB'));self.assertEqual(self.bot.jobs.qsize(),3)
    def test_scope_names_and_mention_strip(self):
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event('<@!12345> /帮助'))
        m=self.bot.jobs.get();self.assertEqual(m['content'],'帮助');self.assertEqual(m['scope'],'group')
    def test_new_group_event_ignores_chatter_and_bots(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',event('吃饭了吗'))
        self.assertTrue(self.bot.jobs.empty())
        self.bot.receive('GROUP_MESSAGE_CREATE',event('帮助',identity='new',member='other'))
        self.assertEqual(self.bot.jobs.qsize(),1)
        e=event('帮助',identity='botmessage',member='bot');e['author']['bot']=True
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',e);self.assertEqual(self.bot.jobs.qsize(),1)
    def test_binding_requires_private_scan_then_original_member_exact_uid(self):
        self.bot.handle(message('绑定'));code=next(iter(self.bot.pending));key=key_for('1234567890','groupA','memberA')
        self.assertIsNone(self.bot.features.store.get(key));self.bot.handle(message('绑定 '+code,'','privateA'))
        self.assertIsNotNone(self.bot.api.replies[-1][-1]);self.assertIsNone(self.bot.features.store.get(key))
        with patch("genshin_assistant.bot.qq_bot.MiyousheClient") as factory:
            factory.return_value.roles.return_value=ROLES;self.bot.poll_login()
        with self.assertRaises(BotError):self.bot.handle(message('确认绑定 123456789',member='memberB'))
        with self.assertRaises(BotError):self.bot.handle(message('确认绑定 999999999'))
        self.assertIsNone(self.bot.features.store.get(key));self.bot.handle(message('确认绑定 123456789'))
        stored=self.bot.features.store.get(key);self.assertEqual(stored['auth']['account_id'],'12345');self.assertFalse(self.bot.pending)
        self.assertNotIn(b'test-stoken',self.bot.features.store.path(key).read_bytes())
        self.bot.handle(message('解除绑定'));self.assertIsNone(self.bot.features.store.get(key))
    def test_pair_code_cannot_be_reused_or_expired(self):
        self.bot.handle(message('绑定'));code=next(iter(self.bot.pending));self.bot.pending[code]['until']=0
        with self.assertRaises(BotError):self.bot.handle(message('绑定 '+code,'','privateA'))
        self.bot.poll_login();self.assertFalse(self.bot.pending)
    def test_unbind_cancels_unfinished_qr(self):
        self.bot.handle(message('绑定'));self.bot.handle(message('解除绑定'));self.assertFalse(self.bot.pending)
    def test_group_revocation_stops_queued_replies(self):
        self.bot.allow_group({'group':'groupA','allowed':False});self.bot.reply(message(),'must not send');self.assertEqual(self.bot.api.replies,[])
    def test_sign_does_not_use_desktop_authorization(self):
        with self.assertRaisesRegex(BotError,'绑定'):self.bot.features.run('a'*64,'游戏签到','123456789')
    def test_bound_query_cannot_access_other_uid_or_member(self):
        key=key_for('1234567890','groupA','memberA');self.bot.features.store.put(key,{'auth':AUTH.__dict__})
        with patch("genshin_assistant.bot.qq_bot.MiyousheClient") as factory,patch.object(self.bot.features.archives,'load') as load:
            factory.return_value.roles.return_value=ROLES
            with self.assertRaises(BotError):self.bot.features.run(key,'抽卡统计','999999999')
            load.assert_not_called()
            with self.assertRaises(BotError):self.bot.features.run(key_for('1234567890','groupA','memberB'),'抽卡统计','123456789')
    def test_game_and_community_separate_and_community_daily_dedup(self):
        key='a'*64;self.bot.features.store.put(key,{'auth':AUTH.__dict__})
        with patch("genshin_assistant.bot.qq_bot.MiyousheClient") as factory:
            c=factory.return_value;c.roles.return_value=ROLES;c.game_sign.return_value=[{'target':'123456789','status':'签到成功','detail':'确认'}];c.community_sign.return_value={'status':'签到成功','detail':'确认'}
            self.assertIn('成功',self.bot.features.run(key,'游戏签到','123456789'));c.community_sign.assert_not_called()
            self.bot.features.run(key,'社区签到','');self.assertIn('未重复',self.bot.features.run(key,'社区签到',''));c.community_sign.assert_called_once();c.game_sign.assert_called_once_with(ROLES)
    def test_ocr_preserves_two_and_clear_absent_and_header(self):
        result=Recognition();result.uids={'123456789'};result.roles={'测试角色'}
        result.evidence=[Evidence('恋人',2,'badge','test',(0,0,1,1)),Evidence('魔法师',0,'empty','test',(0,0,1,1)),Evidence('女祭司',None,'unknown','test',(0,0,1,1))]
        self.bot.features.recognizer=Mock();self.bot.features.recognizer.recognize.return_value=result
        with patch("genshin_assistant.bot.qq_bot.download_image",return_value=b'image'):
            text=self.bot.features.recognize([{}],'魔法师 测试角色')
        self.assertIn('恋人 ×2',text);self.assertIn('未拥有：魔法师',text);self.assertIn('待核对：女祭司',text);self.assertIn('匹配',text)
        self.assertEqual(list((self.root/'QQ群机器人/临时图片').iterdir()),[])
    def test_stop_blocks_replies_and_does_not_autostart(self):
        self.bot.stop();self.bot.reply(message(),'none');self.assertEqual(self.bot.api.replies,[])
    def test_stale_queue_job_cannot_execute_sign_or_fetch(self):
        for command in ('游戏签到','更新抽卡'):
            m=message(command);m['received']-=220
            with patch.object(self.bot.features,'run') as run:self.bot.handle(m);run.assert_not_called()
        self.assertEqual(len(self.bot.api.replies),2)
        self.assertTrue(all('本次未执行' in row[1] for row in self.bot.api.replies))
    def test_battle_command_returns_image_and_only_bound_role(self):
        key=key_for('1234567890','groupA','memberA');self.bot.features.store.put(key,{'auth':AUTH.__dict__})
        with patch("genshin_assistant.bot.qq_bot.MiyousheClient") as factory,patch.object(self.bot.features.battles,'fetch') as fetch,patch.object(self.bot.features.battles,'qq_image',return_value=b'image'):
            factory.return_value.auth=AUTH;factory.return_value.roles.return_value=ROLES
            fetch.return_value={'image':'image.png','report':{'title':'幽境危战','period':'上期'}}
            self.bot.handle(message('危战 123456789 上期 联机'))
            self.assertEqual(self.bot.api.replies[-1][-1],b'image');self.assertEqual(fetch.call_args.args[2:5],('onslaught','previous','mp'))
            fetch.reset_mock()
            with self.assertRaises(BotError):self.bot.handle(message('剧诗 999999999'))
            fetch.assert_not_called()
    def test_battle_aliases_route_independently_and_send_real_image_media(self):
        key=key_for('1234567890','groupA','memberA');self.bot.features.store.put(key,{'auth':AUTH.__dict__})
        session=Mock();session.request.side_effect=lambda *a,**kw:Response({'access_token':'token','expires_in':7200}) if a[1].endswith('getAppAccessToken') else Response({'file_info':'media'}) if a[1].endswith('/files') else Response({'id':'reply'})
        self.bot.api=QQApi('1234567890','test-secret',session)
        cases=[('危战','onslaught','current','single'),('幽境危战 上期 联机','onslaught','previous','mp'),('剧诗 123456789','theater','current','single'),('幻想真境剧诗 上期','theater','previous','single')]
        with patch("genshin_assistant.bot.qq_bot.MiyousheClient") as client,patch("genshin_assistant.features.battles.records.RecordClient") as record,patch.object(self.bot.features.battles.portraits,'get',return_value=None):
            client.return_value.auth=AUTH;client.return_value.roles.return_value=ROLES
            for command,kind,phase,mode in cases:
                with self.subTest(command=command):
                    record.return_value.fetch.return_value=normalize(onslaught() if kind=='onslaught' else theater(),ROLES[0],kind,phase,mode)
                    self.bot.handle(message(command))
                    record.return_value.fetch.assert_called_with(ROLES[0],kind,phase,mode,False)
                    upload=session.request.call_args_list[-3].kwargs['json'];mention=session.request.call_args_list[-2].kwargs['json'];reply=session.request.call_args.kwargs['json']
                    import base64
                    with Image.open(io.BytesIO(base64.b64decode(upload['file_data']))) as image:self.assertEqual(image.format,'JPEG');self.assertGreater(image.width,500)
                    self.assertEqual(reply['msg_type'],7);self.assertEqual(reply['media'],{'file_info':'media'});self.assertEqual(reply['msg_id'],'msg-1');self.assertNotIn('content',reply)
                    self.assertEqual(mention['msg_type'],2);self.assertEqual(mention['msg_seq'],1);self.assertEqual(reply['msg_seq'],2)
                    self.assertTrue(mention['markdown']['content'].startswith('<qqbot-at-user id="memberA" />'))
                    self.assertIn('幽境危战' if kind=='onslaught' else '幻想真境剧诗',mention['markdown']['content'])
                    self.assertFalse(upload['srv_send_msg'])
    def test_battle_bad_options_and_disabled_abyss_never_query_account(self):
        with patch.object(self.bot.features,'client') as client:
            for command in ('危战 本期 上期','危战 联机 单人','剧诗 联机','剧诗 123456789 987654321','危战 不存在'):
                with self.subTest(command=command),self.assertRaises(BotError):self.bot.handle(message(command))
            for command in ('深渊','深境螺旋 123456789'):
                self.bot.handle(message(command));self.assertIn('暂不可用',self.bot.api.replies[-1][1]);self.assertIsNone(self.bot.api.replies[-1][-1])
            with self.assertRaises(BotError):self.bot.features.battle('a'*64,'abyss','')
            client.assert_not_called()
    def test_battle_member_role_isolation_and_verification_does_not_send_image(self):
        key=key_for('1234567890','groupA','memberA');self.bot.features.store.put(key,{'auth':AUTH.__dict__})
        with patch("genshin_assistant.bot.qq_bot.MiyousheClient") as client,patch.object(self.bot.features.battles,'fetch') as fetch,patch.object(self.bot.features.battles,'qq_image') as image:
            client.return_value.auth=AUTH;client.return_value.roles.return_value=ROLES
            for command in ('危战 999999999','剧诗 999999999'):
                with self.assertRaises(BotError):self.bot.handle(message(command))
            with self.assertRaisesRegex(BotError,'绑定'):self.bot.handle(message('剧诗',member='memberB'))
            fetch.assert_not_called()
            fetch.side_effect=BattleVerificationRequired(5003)
            for command in ('危战','剧诗'):
                with self.assertRaisesRegex(BotError,'人工验证'):self.bot.handle(message(command))
            image.assert_not_called();self.assertEqual(self.bot.api.replies,[])
    def test_group_gateway_accepts_both_full_battle_names(self):
        for index,command in enumerate(('幽境危战','幻想真境剧诗')):
            self.bot.receive('GROUP_MESSAGE_CREATE',event(command,identity='battle'+str(index),member='member'+str(index)))
            self.assertEqual(self.bot.jobs.get_nowait()['content'],command)
    def test_panel_and_artifact_commands_return_images_but_refresh_lists_roles(self):
        key=key_for('1234567890','groupA','memberA');self.bot.features.store.put(key,{'auth':AUTH.__dict__})
        with patch("genshin_assistant.bot.qq_bot.MiyousheClient") as client,patch.object(self.bot.features.panels,'fetch') as fetch,patch.object(self.bot.features.panels,'report') as report,patch.object(self.bot.features.panels,'qq_image',return_value=b'panel-jpeg'):
            client.return_value.roles.return_value=ROLES;fetch.return_value={'characters':[{'name':'胡桃'}]}
            report.return_value={'image':'panel.png','report':{'name':'胡桃','rule':'生命双暴','version':'副词条加权 v1','score':123}}
            self.bot.handle(message('面板 胡桃'));self.assertEqual(self.bot.api.replies[-1][-1],b'panel-jpeg');report.assert_called_with('123456789','胡桃','自动')
            self.bot.handle(message('圣遗物 胡桃 123456789 生命双暴'));report.assert_called_with('123456789','胡桃','生命双暴')
            self.bot.handle(message('更新面板'));self.assertIsNone(self.bot.api.replies[-1][-1]);self.assertIn('胡桃',self.bot.api.replies[-1][1])
    def test_panel_foreign_uid_other_member_and_bad_format_do_not_fetch(self):
        key=key_for('1234567890','groupA','memberA');self.bot.features.store.put(key,{'auth':AUTH.__dict__})
        with patch("genshin_assistant.bot.qq_bot.MiyousheClient") as client,patch.object(self.bot.features.panels,'fetch') as fetch:
            client.return_value.roles.return_value=ROLES
            for command in ('面板 胡桃 999999999','更新面板 999999999','面板','更新面板 胡桃','圣遗物 胡桃 无效方案'):
                with self.subTest(command=command),self.assertRaises(BotError):self.bot.handle(message(command))
            with self.assertRaisesRegex(BotError,'绑定'):self.bot.handle(message('面板 胡桃',member='memberB'))
            fetch.assert_not_called()
    def test_panel_gateway_accepts_three_commands_and_errors_do_not_send_image(self):
        for index,command in enumerate(('面板 胡桃','圣遗物 胡桃','更新面板')):
            self.bot.receive('GROUP_MESSAGE_CREATE',event(command,identity='panel'+str(index),member='panelmember'+str(index)))
            self.assertEqual(self.bot.jobs.get_nowait()['content'],command)
        from genshin_assistant.features.panels.showcase import PanelError
        with patch.object(self.bot.features,'panel',side_effect=PanelError('未读取到公开角色详情。')):
            with self.assertRaises(PanelError):self.bot.handle(message('面板 胡桃'))
            self.assertEqual(self.bot.api.replies,[])
    def test_gate_handshake_heartbeat_ready_intake_and_cleanup(self):
        frames=[{'op':10,'d':{'heartbeat_interval':10000}},{'op':0,'s':1,'t':'READY','d':{'session_id':'session'}},{'op':11},{'op':0,'s':2,'t':'GROUP_AT_MESSAGE_CREATE','d':event()}]
        socket=Mock();socket.sent=[]
        socket.send.side_effect=lambda raw:socket.sent.append(json.loads(raw))
        socket.recv.side_effect=lambda:json.dumps(frames.pop(0))
        self.bot.api=Mock();self.bot.api.call.return_value={'url':'wss://api.sgroup.qq.com/websocket'};self.bot.api.access_token.return_value='secret-token'
        received=[]
        def collect(name,value):received.append((name,value));self.bot.stop_event.set()
        with patch('websocket.create_connection',return_value=socket),patch.object(self.bot,'receive',side_effect=collect):self.bot._connect()
        self.assertEqual(socket.sent[0]['op'],2);self.assertEqual(socket.sent[0]['d']['intents'],1<<25);self.assertTrue(any(p['op']==1 for p in socket.sent));self.assertEqual(len(received),1);socket.close.assert_called();self.assertFalse(self.bot.online)

class NetworkTests(unittest.TestCase):
    def test_token_cached_and_passive_media_has_message_sequence(self):
        session=Mock();session.request.side_effect=[Response({'access_token':'token','expires_in':'7200'}),Response({'file_info':'file'}),Response({'id':'reply'})]
        api=QQApi('1234567890','secret-value',session);api.reply(message('','',member='privateA'),'QR',2,b'png')
        self.assertEqual(session.request.call_count,3)
        body=session.request.call_args.kwargs['json'];self.assertEqual(body['msg_id'],'msg-1');self.assertEqual(body['msg_seq'],2);self.assertEqual(body['msg_type'],7)
        upload=session.request.call_args_list[1].kwargs['json'];self.assertFalse(upload['srv_send_msg']);self.assertEqual(upload['file_data'],'cG5n');self.assertEqual(api.access_token(),'token');self.assertEqual(session.request.call_count,3)
    def test_http_exception_and_response_body_never_leak_secrets(self):
        session=Mock();session.request.side_effect=RuntimeError('secret-request')
        with self.assertRaises(BotError) as error:QQApi('1234567890','secret',session).access_token()
        self.assertNotIn('secret',str(error.exception))
        session.request.side_effect=None;session.request.return_value=Response({'message':'secret-response','code':400},status=401)
        with self.assertRaises(BotError) as error:QQApi('1234567890','secret',session).access_token()
        self.assertNotIn('secret',str(error.exception));self.assertIn('401',str(error.exception))
    def test_attachment_allowed_hosts_only_no_authorization_redirects_or_local_files(self):
        session=Mock()
        for url in ('file:///D:/secret','https://127.0.0.1/a','https://evil.qpic.cn.example/a','https://user@multimedia.nt.qq.com.cn/a','http://gchat.qpic.cn/a'):
            with self.assertRaises(BotError):download_image({'url':url,'content_type':'image/png'},session)
        session.get.assert_not_called()
        data=io.BytesIO();Image.new('RGB',(10,10),'blue').save(data,format='PNG');session.get.return_value=Response(raw=data.getvalue())
        self.assertEqual(download_image({'url':'https://multimedia.nt.qq.com.cn/a','content_type':'image/png'},session),data.getvalue())
        kwargs=session.get.call_args.kwargs;self.assertFalse(kwargs['allow_redirects']);self.assertNotIn('Authorization',kwargs['headers']);self.assertNotIn('Cookie',kwargs['headers'])
    def test_attachment_oversized_or_not_image_rejected(self):
        session=Mock();r=Response(raw=b'not an image');session.get.return_value=r
        with self.assertRaises(BotError):download_image({'url':'https://gchat.qpic.cn/a','content_type':'image/png'},session)
        r.headers={'Content-Length':'13000000'}
        with self.assertRaises(BotError):download_image({'url':'https://gchat.qpic.cn/a','content_type':'image/png'},session)

if __name__=='__main__':unittest.main()
