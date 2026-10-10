"""Concurrent simulated commands only; no QQ/MYS requests or live group messages."""
from tests.paths import REPO_ROOT
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch,Mock
import copy,json,queue,re,tempfile,threading,time,unittest
from genshin_assistant.bot.qq_bot import QQBot,QQApi,BotError
from genshin_assistant.common.concurrency import CommandQueue,RESOURCE_LOCKS
from tests.bot.test_qq_bot import FakeApi,FakeQr,message,event,Response,AUTH,ROLES
from tests.features.test_character_panel import fixture
from tests.features.test_gacha import row
from genshin_assistant.features.panels.showcase import PanelService
from genshin_assistant.features.panels.metadata import atomic_json
from genshin_assistant.features.gacha import ArchiveStore,GachaError
from genshin_assistant.features.battles.records import BattleService
from genshin_assistant.features.cards.core import Recognition,Evidence

HERE=REPO_ROOT

class ThreadApi(FakeApi):
    def __init__(self,*args):super().__init__(*args);self.condition=threading.Condition()
    def reply(self,m,text,sequence=1,image=None):
        with self.condition:self.replies.append((m,text,sequence,image));self.condition.notify_all()
    def wait_count(self,count,timeout=4):
        with self.condition:return self.condition.wait_for(lambda:len(self.replies)>=count,timeout)
    def wait_member(self,member,timeout=4):
        with self.condition:return self.condition.wait_for(lambda:any(r[0]['member']==member for r in self.replies),timeout)

class ConcurrentBotTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name);self.releases=[]
        self.bot=QQBot(self.root,api_factory=ThreadApi,qr_factory=FakeQr)
        self.bot.configure({'app_id':'1234567890','secret':'test-secret-123','remember':False})
        self.bot.groups['groupA']=True;self.bot.allow_group({'group':'groupA','allowed':True})
        self.bot.api=ThreadApi();self.bot.online=True
    def tearDown(self):
        for signal in self.releases:signal.set()
        self.bot.stop()
        for thread in [self.bot.thread,self.bot.login_worker,self.bot.notice_worker,*self.bot.workers]:
            if thread:thread.join(3)
        self.tmp.cleanup()
    def signal(self):
        result=threading.Event();self.releases.append(result);return result
    def launch(self,online=True):
        ready=threading.Event()
        def connect():self.bot.online=online;ready.set();self.bot.stop_event.wait()
        self.bot._connect=connect;self.bot.start();self.assertTrue(ready.wait(2))
    def send(self,text,identity,member):self.bot.receive('GROUP_AT_MESSAGE_CREATE',event(text,identity=identity,member=member))
    def test_burst_keeps_200_distinct_commands_and_deduplicates_gateway_copies(self):
        for i in range(100):
            self.send('抽卡统计',f'{i}-1',f'm{i}');self.send('抽卡记录',f'{i}-2',f'm{i}')
            self.bot.receive('GROUP_MESSAGE_CREATE',event('抽卡记录',identity=f'{i}-2',member=f'm{i}'))
        self.assertEqual(self.bot.jobs.qsize(),200);self.assertEqual(self.bot.notices.qsize(),0)
        self.assertEqual(self.bot.snapshot()['queue_capacity'],256)
    def test_chatter_does_not_hide_following_command_and_new_mention_format_is_parsed(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',event('今天刷什么',identity='chat'))
        self.send('<qqbot-at-user id="botOpenId" /> 帮助','command','memberA')
        self.assertEqual(self.bot.jobs.qsize(),1);self.assertEqual(self.bot.jobs.get_nowait()['content'],'帮助')
    def test_six_slow_users_overlap_and_help_has_a_separate_fast_worker(self):
        release=self.signal();condition=threading.Condition();active=0;peak=0
        def slow(*args):
            nonlocal active,peak
            with condition:active+=1;peak=max(peak,active);condition.notify_all()
            release.wait(3)
            with condition:active-=1
            return '统计完成'
        with patch.object(self.bot.features,'run',side_effect=slow):
            self.launch()
            for i in range(6):self.send('抽卡统计',f'slow-{i}',f'slowMember{i}')
            with condition:self.assertTrue(condition.wait_for(lambda:active==6,2))
            self.send('帮助','quick','quickMember')
            self.assertTrue(self.bot.api.wait_member('quickMember',2));self.assertFalse(release.is_set())
            release.set();self.assertTrue(self.bot.api.wait_count(7))
        self.assertEqual(peak,6)
    def test_120_commands_from_40_members_all_return_to_the_right_member_in_order(self):
        guard=threading.Lock();active=0;peak=0
        def calculate(key,command,argument):
            nonlocal active,peak
            with guard:active+=1;peak=max(peak,active)
            time.sleep(.005)
            with guard:active-=1
            return '结果 '+argument
        with patch.object(self.bot.features,'run',side_effect=calculate):
            self.launch()
            with ThreadPoolExecutor(8) as senders:
                list(senders.map(lambda i:[self.send('抽卡统计 '+str(100000000+i*10+j),f'{i}-{j}',f'm{i}') for j in range(3)],range(40)))
            self.assertTrue(self.bot.api.wait_count(120,8))
        self.assertEqual(len(self.bot.api.replies),120);self.assertGreaterEqual(peak,2);self.assertLessEqual(peak,6)
        for i in range(40):
            rows=[r for r in self.bot.api.replies if r[0]['member']==f'm{i}']
            self.assertEqual([r[0]['id'] for r in rows],[f'{i}-0',f'{i}-1',f'{i}-2'])
            for record in rows:
                self.assertTrue(record[1].startswith(f'<qqbot-at-user id="m{i}" />\n'))
                self.assertIn('结果 '+record[0]['content'].split()[1],record[1])
    def test_one_members_slow_first_command_does_not_occupy_other_workers(self):
        release=self.signal();entered=threading.Event()
        def slow(key,command,argument):
            if argument=='100000001':entered.set();release.wait(3)
            return argument
        with patch.object(self.bot.features,'run',side_effect=slow):
            self.launch();self.send('抽卡统计 100000001','a1','memberA');self.assertTrue(entered.wait(2))
            self.send('抽卡统计 100000002','a2','memberA');self.send('抽卡统计 100000003','b1','memberB')
            self.assertTrue(self.bot.api.wait_member('memberB',2))
            self.assertFalse(any(r[0]['id']=='a2' for r in self.bot.api.replies))
            release.set();self.assertTrue(self.bot.api.wait_count(3))
        self.assertEqual([r[0]['id'] for r in self.bot.api.replies if r[0]['member']=='memberA'],['a1','a2'])
    def test_worker_error_replies_to_sender_and_does_not_retry_operation(self):
        with patch.object(self.bot.features,'run',side_effect=[GachaError('模拟失败'), '第二条完成']) as run:
            self.launch();self.send('抽卡统计','first','memberA');self.send('抽卡统计','second','memberA')
            self.assertTrue(self.bot.api.wait_count(2));self.assertEqual(run.call_count,2)
        self.assertIn('模拟失败',self.bot.api.replies[0][1]);self.assertIn('第二条完成',self.bot.api.replies[1][1])
    def test_queue_overflow_returns_busy_notice_without_running_or_blocking_receive(self):
        self.bot.jobs=CommandQueue(maxsize=2)
        for i in range(3):self.send('抽卡统计',str(i),f'm{i}')
        self.assertEqual(self.bot.jobs.qsize(),2);self.assertEqual(self.bot.notices.qsize(),1)
        with patch.object(self.bot.features,'run') as run:
            worker=threading.Thread(target=self.bot._notify_loop);worker.start()
            try:self.assertTrue(self.bot.api.wait_count(1));run.assert_not_called()
            finally:self.bot.stop_event.set();worker.join(2)
        reply=self.bot.api.replies[0];self.assertEqual(reply[0]['member'],'m2');self.assertIn('本次未执行',reply[1])
    def test_disconnect_defers_accepted_commands_instead_of_discarding_them(self):
        with patch.object(self.bot.features,'run',return_value='查询完成') as run:
            self.launch(online=False);self.send('抽卡统计','queued','memberA')
            self.assertFalse(self.bot.api.wait_count(1,.15));run.assert_not_called()
            self.bot.online=True;self.assertTrue(self.bot.api.wait_count(1));run.assert_called_once()
    def test_two_ocr_jobs_do_not_fill_query_workers_and_more_ocr_stays_queued(self):
        q=CommandQueue()
        for i in range(5):q.put_nowait({**message(member=f'ocr{i}'),'kind':'ocr'})
        q.put_nowait(message('抽卡统计',member='query'))
        a=q.get_nowait();b=q.get_nowait();c=q.get_nowait()
        self.assertEqual((a['kind'],b['kind'],c['member']),('ocr','ocr','query'))
        with self.assertRaises(queue.Empty):q.get_nowait()
        q.task_done(a);self.assertEqual(q.get_nowait()['kind'],'ocr')
    def test_parallel_ocr_uses_two_exclusive_engines_and_separate_image_files(self):
        barrier=threading.Barrier(2);guard=threading.Lock();engines=[];busy=set()
        class Engine:
            def __init__(engine):engines.append(engine)
            def recognize(engine,path,*args):
                with guard:
                    self.assertNotIn(id(engine),busy);busy.add(id(engine))
                try:
                    barrier.wait(3);value=int(Path(path).read_bytes())
                    result=Recognition();result.evidence=[Evidence('恋人',value,'badge','mock',(0,0,1,1))];return result
                finally:
                    with guard:busy.remove(id(engine))
        with patch("genshin_assistant.bot.qq_bot.Recognizer",Engine),patch("genshin_assistant.bot.qq_bot.download_image",side_effect=lambda a:str(a['id']).encode()),ThreadPoolExecutor(4) as pool:
            results=list(pool.map(lambda i:self.bot.features.recognize([{'id':i}],'魔法师'),range(1,5)))
        self.assertEqual(len(engines),2)
        for i,result in enumerate(results,1):self.assertIn('恋人 ×'+str(i),result)
        self.assertFalse(list((self.root/'QQ群机器人/临时图片').iterdir()))
    def test_cancel_during_qr_query_cannot_restore_binding_or_pending_authorization(self):
        release=self.signal();entered=threading.Event()
        self.bot.handle(message('绑定'));code=next(iter(self.bot.pending));self.bot.handle(message('绑定 '+code,'','privateA'))
        p=self.bot.pending[code]
        def query():entered.set();release.wait(3);return 'Confirmed',AUTH
        p['qr'].query=query
        with patch("genshin_assistant.bot.qq_bot.MiyousheClient") as factory:
            factory.return_value.roles.return_value=ROLES
            worker=threading.Thread(target=self.bot.poll_login);worker.start()
            try:
                self.assertTrue(entered.wait(2));self.bot.handle(message('解除绑定'));release.set();worker.join(2)
            finally:release.set();worker.join(3)
        self.assertFalse(self.bot.pending);self.assertFalse(list(self.bot.features.store.directory.glob('*.bin')))
    def test_group_media_mentions_author_only_and_private_text_is_unchanged(self):
        http=Mock();http.request.side_effect=[Response({'access_token':'token','expires_in':'7200'}),Response({'file_info':'media'}),Response({'id':'mention'}),Response({'id':'sent'}),Response({'id':'private'})]
        self.bot.api=QQApi('1234567890','test-secret',http)
        m=message('危战',member='senderOne')
        self.bot.reply(m,'战绩 <qqbot-at-user id="other" />',image=b'png')
        body=http.request.call_args.kwargs['json'];self.assertEqual(body['msg_type'],7)
        self.assertNotIn('content',body);self.assertNotIn('markdown',body);self.assertEqual(body['msg_seq'],2)
        mention=http.request.call_args_list[-2].kwargs['json'];self.assertEqual(mention['msg_type'],2);self.assertEqual(mention['msg_seq'],1)
        self.assertTrue(mention['markdown']['content'].startswith('<qqbot-at-user id="senderOne" />\n指令：危战'))
        self.assertEqual(mention['markdown']['content'].count('<qqbot-at-user'),1);self.assertNotIn('content',mention)
        self.assertEqual(m['_sequence'],2)
        self.bot.reply(message('绑定','','privateA'),'私聊内容')
        self.assertEqual(http.request.call_args.kwargs['json']['content'],'私聊内容')
    def test_group_text_also_uses_markdown_and_escapes_user_formatting(self):
        http=Mock();http.request.side_effect=[Response({'access_token':'token','expires_in':'7200'}),Response({'id':'sent'})]
        self.bot.api=QQApi('1234567890','test-secret',http)
        self.bot.reply(message('帮助',member='senderOne'),'结果 [用户] *昵称*')
        body=http.request.call_args.kwargs['json'];self.assertEqual(body['msg_type'],2);self.assertNotIn('content',body)
        self.assertEqual(body['markdown']['content'],'<qqbot-at-user id="senderOne" />\n指令：帮助\n结果 \\[用户\\] \\*昵称\\*')
    def test_long_ai_reply_delivers_all_text_with_correct_mentions_sequences_and_escape_boundaries(self):
        http=Mock();http.request.side_effect=lambda method,url,**kw:Response({'access_token':'token','expires_in':'7200'}) if url.endswith('getAppAccessToken') else Response({'id':'sent'})
        self.bot.api=QQApi('1234567890','test-secret',http);m=message('AI 说明',member='senderOne')
        answer=('中文😀 [重点]*_<假标签>。\n'*170)+'完整结尾'
        with patch.object(self.bot.features,'ai',return_value=answer) as query,patch("genshin_assistant.bot.qq_bot.wants_image",return_value=False),patch("genshin_assistant.bot.qq_bot.plain_reply",side_effect=lambda s:s):self.bot.handle(m)
        payloads=[call.kwargs['json'] for call in http.request.call_args_list if call.args[1].endswith('/messages')]
        self.assertGreater(len(payloads),1);self.assertLessEqual(len(payloads),4);query.assert_called_once()
        self.assertEqual([p['msg_seq'] for p in payloads],list(range(1,len(payloads)+1)));self.assertEqual(m['_sequence'],len(payloads))
        fragments=[]
        for p in payloads:
            text=p['markdown']['content'];self.assertTrue(text.startswith('<qqbot-at-user id="senderOne" />\n'))
            self.assertEqual(text.count('<qqbot-at-user'),1);self.assertLess(len(text.encode('utf-16-le'))//2,3300)
            fragments.append(text.split('\n',2)[2])
        escaped=re.sub(r'([\\`*_\[\]{}()#!|~<>])',r'\\\1',answer)
        self.assertEqual(''.join(fragments),escaped);self.assertNotIn('_ai_split',m)
    def test_oversized_ai_reply_uses_four_parts_and_explicit_overflow_notice(self):
        http=Mock();http.request.side_effect=lambda method,url,**kw:Response({'access_token':'token','expires_in':'7200'}) if url.endswith('getAppAccessToken') else Response({'id':'sent'})
        self.bot.api=QQApi('1234567890','test-secret',http);m=message('AI 长文')
        with patch.object(self.bot.features,'ai',return_value='*😀'*12000),patch("genshin_assistant.bot.qq_bot.wants_image",return_value=False),patch("genshin_assistant.bot.qq_bot.plain_reply",side_effect=lambda s:s):self.bot.handle(m)
        payloads=[c.kwargs['json'] for c in http.request.call_args_list if c.args[1].endswith('/messages')]
        self.assertEqual(len(payloads),4);self.assertIn('余下内容未发送',payloads[-1]['markdown']['content']);self.assertIn('继续',payloads[-1]['markdown']['content'])
        self.assertTrue(all(len(p['markdown']['content'].encode('utf-16-le'))//2<3300 for p in payloads))
    def test_failed_middle_ai_part_stops_without_retry_and_reserves_failure_notice(self):
        http=Mock();http.request.side_effect=[Response({'access_token':'token','expires_in':'7200'}),Response({'id':'first'}),Response({'code':500},status=503),Response({'id':'failure-notice'})]
        self.bot.api=QQApi('1234567890','test-secret',http);m=message('AI 长文')
        with patch.object(self.bot.features,'ai',return_value='中'*9500) as query,patch("genshin_assistant.bot.qq_bot.wants_image",return_value=False):
            with self.assertRaisesRegex(BotError,'已确认发送 1 段'):self.bot.handle(m)
            query.assert_called_once()
        self.assertEqual(http.request.call_count,3);self.assertEqual(m['_sequence'],4);self.assertNotIn('_ai_split',m)
        self.bot.reply(m,'部分发送未完成，请稍后重试。')
        self.assertEqual(http.request.call_args.kwargs['json']['msg_seq'],5)
        with self.assertRaisesRegex(BotError,'回复次数'):self.bot.reply(m,'不得发送第六条')
        self.assertEqual(http.request.call_count,4)
    def test_ai_reply_checks_passive_deadline_between_parts(self):
        http=Mock();m=message('AI 长文');m['_ai_split']=True;m['deadline']=150;clock={'now':100}
        def request(method,url,**kwargs):
            if url.endswith('getAppAccessToken'):return Response({'access_token':'token','expires_in':'7200'})
            clock['now']=151;return Response({'id':'first'})
        http.request.side_effect=request;api=QQApi('1234567890','test-secret',http)
        with patch("genshin_assistant.bot.qq_bot.time.monotonic",side_effect=lambda:clock['now']),self.assertRaisesRegex(BotError,'回复时间'):api.reply(m,'中'*7000)
        self.assertEqual(http.request.call_count,2)
    def test_failed_markdown_does_not_send_unlabelled_image_or_repeat_mention(self):
        http=Mock();http.request.side_effect=[Response({'access_token':'token','expires_in':'7200'}),Response({'file_info':'media'}),Response({'code':304036},status=403),Response({'id':'error'})]
        self.bot.api=QQApi('1234567890','test-secret',http);m=message('面板 丝柯克')
        with self.assertRaises(BotError):self.bot.reply(m,'面板结果',image=b'png')
        self.assertEqual(http.request.call_count,3)
        self.assertNotIn('media',http.request.call_args.kwargs['json']);self.assertEqual(m['_sequence'],2)
        self.bot.reply(m,'QQ 未接受本次提醒。')
        self.assertEqual(http.request.call_args.kwargs['json']['msg_seq'],3)
    def test_image_send_failure_uses_third_sequence_for_error_and_never_reexecutes_query(self):
        http=Mock();http.request.side_effect=[Response({'access_token':'token','expires_in':'7200'}),Response({'file_info':'media'}),Response({'id':'mention'}),Response({'code':50055001},status=503),Response({'id':'error'})]
        self.bot.api=QQApi('1234567890','test-secret',http)
        m=message('面板 丝柯克');self.bot.jobs.put_nowait(m)
        with patch.object(self.bot.features,'panel',return_value=('面板结果',b'png')) as query:
            worker=threading.Thread(target=self.bot._process);worker.start()
            try:
                end=time.monotonic()+3
                while http.request.call_count<5 and time.monotonic()<end:time.sleep(.01)
                self.assertEqual(http.request.call_count,5);query.assert_called_once()
            finally:self.bot.stop_event.set();worker.join(3)
        messages=[call.kwargs['json'] for call in http.request.call_args_list if call.args[1].endswith('/messages')]
        self.assertEqual([(body['msg_seq'],body['msg_type']) for body in messages],[(1,2),(2,7),(3,2)])
        self.assertTrue(all(body['msg_id']==m['id'] for body in messages))
    def test_expired_after_upload_cannot_send_markdown_or_image(self):
        http=Mock();m=message('面板 丝柯克');clock={'now':100};m['deadline']=150
        def request(method,url,**kwargs):
            if url.endswith('getAppAccessToken'):return Response({'access_token':'token','expires_in':'7200'})
            clock['now']=200
            return Response({'file_info':'media'})
        http.request.side_effect=request;api=QQApi('1234567890','test-secret',http)
        with patch("genshin_assistant.bot.qq_bot.time.monotonic",side_effect=lambda:clock['now']),self.assertRaises(BotError):api.reply(m,'面板结果',image=b'png')
        self.assertEqual(http.request.call_count,2)
        self.assertFalse(any(call.args[1].endswith('/messages') for call in http.request.call_args_list))
    def test_concurrent_api_calls_refresh_token_once_and_network_calls_overlap(self):
        guard=threading.Lock();condition=threading.Condition();release=self.signal();count=0;tokens=0
        def request(method,url,**kwargs):
            nonlocal count,tokens
            if url.endswith('getAppAccessToken'):
                with guard:tokens+=1
                return Response({'access_token':'token','expires_in':'7200'})
            with condition:count+=1;condition.notify_all()
            release.wait(3);return Response({'id':'sent'})
        http=Mock();http.request.side_effect=request;api=QQApi('1234567890','test-secret',http)
        with ThreadPoolExecutor(4) as pool:
            futures=[pool.submit(api.call,'POST','/v2/groups/groupA/messages',{'content':str(i)}) for i in range(4)]
            try:
                with condition:self.assertTrue(condition.wait_for(lambda:count==4,2))
            finally:release.set()
            for future in futures:self.assertEqual(future.result(2),{'id':'sent'})
        self.assertEqual(tokens,1)

class ConcurrentStorageTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def test_parallel_archive_merges_do_not_lose_records(self):
        def save(i):return ArchiveStore(self.root/'records').save_many([('123456789','cn_gf01',[row(i+1)])])
        with ThreadPoolExecutor(8) as pool:list(pool.map(save,range(24)))
        value=ArchiveStore(self.root/'records').load('123456789')
        self.assertEqual(len(value['list']),24);self.assertEqual(len({r['id'] for r in value['list']}),24)
    def put_panel(self,service,uid):
        atomic_json(service.path(uid),{'uid':uid,'raw':{'playerInfo':{'nickname':'虚构示例'},'avatarInfoList':[fixture()]},'fetched_at':'2026-10-08T00:00:00','retry_at':time.time()+1000})
    def test_different_uids_render_concurrently_with_their_own_metadata(self):
        service=PanelService(self.root);uids=['123456789','987654321']
        for uid in uids:self.put_panel(service,uid)
        barrier=threading.Barrier(2)
        def draw(report,*args):barrier.wait(3);return report['uid']
        with patch("genshin_assistant.features.panels.showcase.render",side_effect=draw),ThreadPoolExecutor(2) as pool:
            values=list(pool.map(lambda uid:service.report(uid,'10000002',network=False),uids))
        self.assertEqual([v['report']['uid'] for v in values],uids)
    def test_two_services_fetch_same_uid_once_and_reuse_cache(self):
        first=PanelService(self.root);second=PanelService(self.root);started=threading.Event();release=threading.Event();self.addCleanup(release.set)
        raw={'uid':'123456789','playerInfo':{'nickname':'虚构示例'},'avatarInfoList':[fixture()],'ttl':60}
        def fetch(*args):started.set();release.wait(3);return raw
        # UID concurrency is tested against fixed metadata, not a live metadata refresh.
        metadata=first.metadata_snapshot()
        with patch.object(first,'metadata_snapshot',return_value=metadata),patch.object(second,'metadata_snapshot',return_value=metadata),patch("genshin_assistant.features.panels.showcase.public_json",side_effect=fetch) as request,ThreadPoolExecutor(2) as pool:
            a=pool.submit(first.fetch,'123456789');self.assertTrue(started.wait(2));b=pool.submit(second.fetch,'123456789')
            release.set();results=[a.result(3),b.result(3)]
        self.assertEqual(request.call_count,1);self.assertEqual([r['cached'] for r in results],[False,True])
    def test_different_battle_reports_render_concurrently(self):
        service=BattleService(self.root);barrier=threading.Barrier(2)
        def draw(report,portraits,path):barrier.wait(3);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'fixture')
        other=copy.copy(ROLES[0]);other=type(other)('987654321',other.region,other.nickname)
        with patch("genshin_assistant.features.battles.records.RecordClient") as factory,patch("genshin_assistant.features.battles.records.render",side_effect=draw),ThreadPoolExecutor(2) as pool:
            factory.return_value.fetch.side_effect=lambda role,*args:{'uid':role.uid,'kind':'theater','phase':'current','mode':'single'}
            results=list(pool.map(lambda role:service.fetch(AUTH,role,'theater'),[ROLES[0],other]))
        self.assertNotEqual(results[0]['image'],results[1]['image']);self.assertTrue(all(Path(v['image']).is_file() for v in results))

if __name__=='__main__':unittest.main()
