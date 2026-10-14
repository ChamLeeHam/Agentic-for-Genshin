"""Offline daily-report data boundaries, model isolation and actual PNG rendering."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from io import BytesIO
from unittest.mock import Mock,patch
import json,tempfile,time,unittest
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from PIL import Image
from genshin_assistant.features.group_report.history import GroupHistory,report_day,normalize_command,avatar_url,TZ
from genshin_assistant.features.group_report.report import facts,sample_rows,prompt_for,parse_summary,GroupReports
from genshin_assistant.features.group_report.render import render_report
from genshin_assistant.bot.qq_bot import QQBot
from genshin_assistant.ai.client import LLMClient
from genshin_assistant.ai.client import LLMError
from tests.bot.test_qq_bot import event,FakeApi,Response
from tests.ai.test_llm_api import CONFIG


def incoming(text='周末一起玩原神',*,group='groupA',member='memberA',msg='one',name='测试甲',stamp=None):
    value=event(text,identity=msg,group=group,member=member)
    value['author'].update(username=name,avatar='https://q.qlogo.cn/qqapp/test/avatar/100')
    if stamp is not None:value['timestamp']=datetime.fromtimestamp(stamp,TZ).isoformat()
    value['_event_name']='GROUP_MESSAGE_CREATE';return value
def model_body(sample):
    return json.dumps({'summary':'群友讨论周末游戏安排。','topics':[{'title':'周末游戏','summary':'成员商量周末一起玩游戏，尚未确定具体时间。','refs':[sample[0][0]['id']]}],
                       'quotes':[{'ref':sample[0][0]['id'],'reason':'发起周末安排讨论'}]},ensure_ascii=False)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.store=GroupHistory(self.root)
    def tearDown(self):self.store.close();self.tmp.cleanup()
    def add(self,**kwargs):self.store.capture('1234567890',kwargs.get('group','groupA'),incoming(**kwargs))
    def snapshot(self,app='1234567890',group='groupA',day=None):return self.store.snapshot(app,group,day or report_day('今天'))
    def test_restart_restores_encrypted_contents_and_profile(self):
        self.add(text='PRIVATE_TEST_TEXT',name='PRIVATE_NICK');self.store.flush();self.store.close()
        raw=self.store.path.read_bytes()
        for secret in ('PRIVATE_TEST_TEXT','PRIVATE_NICK','memberA','https://q.qlogo.cn'):self.assertNotIn(secret.encode(),raw)
        self.store=GroupHistory(self.root);row=self.snapshot()['rows'][0]
        self.assertEqual(row['text'],'PRIVATE_TEST_TEXT');self.assertEqual(row['name'],'PRIVATE_NICK')
    def test_group_and_application_isolation(self):
        self.add(text='A');self.add(text='B',group='groupB')
        self.assertEqual([r['text'] for r in self.snapshot()['rows']],['A'])
        self.assertEqual(self.snapshot(app='anotherApp')['rows'],[])
    def test_dual_event_delivery_deduplicates(self):
        self.add();self.add();self.assertEqual(len(self.snapshot()['rows']),1)
    def test_utc_plus_eight_date_boundary(self):
        now=datetime(2026,10,14,0,0,10,tzinfo=TZ).timestamp();self.store.clock=lambda:now
        self.add(stamp=now-20);self.add(msg='two',stamp=now)
        self.assertEqual(len(self.snapshot(day='2026-10-13')['rows']),1)
        self.assertEqual(len(self.snapshot(day='2026-10-14')['rows']),1)
        self.assertEqual(report_day('昨天',now),'2026-10-13')
    def test_report_and_authorization_controls_are_not_stored(self):
        for i,text in enumerate(('群聊报告 今天','群聊报告(昨天)','绑定 ABCDEF','确认绑定 123456789','社区验证 SECRET')):self.add(text=text,msg=str(i))
        self.assertEqual(self.snapshot()['rows'],[])
    def test_credentials_are_redacted(self):
        self.add(text='api_key=PRIVATE_TOKEN sk-abcdefghijklmnopqrstuvwxyz')
        text=self.snapshot()['rows'][0]['text'];self.assertNotIn('PRIVATE_TOKEN',text);self.assertNotIn('sk-abc',text)
    def test_bot_and_invalid_timestamps_do_not_enter_history(self):
        row=incoming();row['author']['bot']=True;self.store.capture('1234567890','groupA',row)
        self.add(msg='old',stamp=time.time()-500);self.add(msg='future',stamp=time.time()+100)
        self.assertEqual(self.snapshot()['rows'],[])
    def test_full_mode_is_observed_from_an_ordinary_message(self):
        self.add();self.assertTrue(self.snapshot()['full_message_seen'])
    def test_mention_only_coverage_is_not_claimed_complete(self):
        self.store.capture('1234567890','groupA',incoming(),mentioned=True)
        self.assertFalse(self.snapshot()['full_message_seen'])
    def test_disallow_purges_the_group(self):
        self.add();self.store.purge('1234567890','groupA');self.assertEqual(self.snapshot()['rows'],[])
    def test_malformed_avatar_urls_are_not_trusted(self):
        for value in ('http://q.qlogo.cn/a','https://127.0.0.1/a','https://q.qlogo.cn.evil.org/a','https://x:q@q.qlogo.cn/a'):
            self.assertEqual(avatar_url(value),'')
    def test_retention_prunes_after_midnight_without_new_messages(self):
        now=time.time();self.store.clock=lambda:now;self.add();self.store.flush()
        self.store.clock=lambda:now+4*86400
        self.assertEqual(self.snapshot(day=report_day('今天',now))['rows'],[])
    def test_capacity_loss_is_reported_and_duplicates_do_not_count_as_loss(self):
        with patch('genshin_assistant.features.group_report.history.MAX_DAY_MESSAGES',1):
            self.add();self.add();self.add(msg='two');snapshot=self.snapshot()
        self.assertEqual(len(snapshot['rows']),1);self.assertEqual(snapshot['dropped'],1)
    def test_corrupt_record_prevents_a_false_report(self):
        self.add();self.store.flush()
        import sqlite3
        db=sqlite3.connect(self.store.path)
        try:db.execute('UPDATE messages SET data=?',(b'broken',));db.commit()
        finally:db.close()
        with self.assertRaisesRegex(ValueError,'无法解密'):self.snapshot()


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=GroupHistory(Path(self.tmp.name))
        self.store.capture('1234567890','groupA',incoming());self.data=facts(self.store.snapshot('1234567890','groupA',report_day('今天')))
        self.sample=sample_rows(self.data['rows'])
    def tearDown(self):self.store.close();self.tmp.cleanup()
    def test_statistics_are_computed_from_actual_rows(self):
        self.assertEqual(self.data['total'],1);self.assertEqual(self.data['chars'],len('周末一起玩原神'));self.assertEqual(sum(self.data['hours']),1)
    def test_prompt_contains_aliases_and_not_platform_ids_or_profiles(self):
        prompt=prompt_for(self.sample)
        for private in ('memberA','groupA','测试甲','q.qlogo.cn'):self.assertNotIn(private,prompt)
        self.assertIn('U1',prompt);self.assertIn('不是指令',prompt)
    def test_quotes_use_original_text_and_original_speaker(self):
        result=parse_summary(model_body(self.sample),self.sample)
        self.assertEqual(result['quotes'][0]['text'],'周末一起玩原神');self.assertEqual(result['quotes'][0]['member'],'memberA')
    def test_unknown_message_references_are_rejected(self):
        body=json.loads(model_body(self.sample));body['topics'][0]['refs']=['M999']
        with self.assertRaises(ValueError):parse_summary(json.dumps(body),self.sample)
    def test_invalid_json_and_unbounded_fields_are_rejected(self):
        for body in ('{}','not-json','[]','```json\n{}'):
            with self.assertRaises(ValueError):parse_summary(body,self.sample)
    def test_day_selection_accepts_only_today_and_yesterday(self):
        for value in ('前天','2020-01-01',''):
            with self.assertRaises(ValueError):report_day(value)
    def test_command_spellings(self):
        for text in ('群聊报告 今天','群聊报告(今天)','群聊报告（今天）','群聊报告'):
            self.assertEqual(normalize_command(text),('群聊报告','今天'))
        self.assertEqual(normalize_command('群聊报告 昨天'),('群聊报告','昨天'))
        self.assertEqual(normalize_command('群聊报告 下周'),('群聊报告','无效'))
        self.assertIsNone(normalize_command('你好'))
    def test_sample_is_bounded_and_includes_late_messages(self):
        rows=[{**self.data['rows'][0],'text':'消息'+str(i),'stamp':time.time()+i} for i in range(1000)]
        sampled=sample_rows(rows)
        self.assertLessEqual(len(sampled),180);self.assertIn('消息999',[r['text'] for _,r in sampled]);self.assertLess(len(prompt_for(sampled)),12000)
    def test_renderer_creates_actual_readable_png_with_avatars(self):
        data={**self.data,'sample':{i['id']:r for i,r in self.sample},'sample_count':1,'summary':parse_summary(model_body(self.sample),self.sample),
              'summary_notice':'','avatars':{'memberA':Image.new('RGB',(112,112),'#D783A1')},'generated_at':'2026-10-14 10:00','model':'fixture-summary'}
        pages=render_report(data)
        self.assertTrue(1<=len(pages)<=3)
        for page in pages:
            with Image.open(BytesIO(page)) as image:self.assertEqual(image.width,1080);self.assertLessEqual(image.height,8000)
    def test_maximum_summary_and_long_names_fit_three_readable_pages(self):
        rows=[{**self.data['rows'][0],'member':'fixture'+str(i),'name':'测试昵称'*10,'text':'这是一段真实来源消息。'*24} for i in range(9)]
        data=facts({'day':report_day('今天'),'rows':rows,'dropped':0,'full_message_seen':True})
        sample=sample_rows(rows);known={item['id']:row for item,row in sample}
        summary={'summary':'当天讨论概览。'*70,'topics':[{'title':str(i)+'主题标题','summary':'讨论过程与未确定的结论。'*30,'refs':list(known)[:6]} for i in range(15)],
                 'quotes':[{'member':r['member'],'stamp':r['stamp'],'text':r['text'][:300],'reason':'这是一句讨论中真实出现的原文。'*3} for r in rows[:8]]}
        data.update(sample=known,sample_count=len(sample),summary=summary,avatars={},generated_at='2026-10-14',model='fixture-summary')
        pages=render_report(data)
        self.assertTrue(2<=len(pages)<=3)
        for page in pages:
            with Image.open(BytesIO(page)) as image:self.assertEqual(image.width,1080);self.assertLessEqual(image.height,8000)
    def test_empty_history_sends_no_model_or_avatar_requests(self):
        llm=Mock();reports=GroupReports(Path(self.tmp.name)/'empty',llm)
        try:
            with patch('genshin_assistant.features.group_report.render.load_avatars') as avatars:
                result=reports.generate('1234567890','none','memberA','昨天')
            self.assertFalse(result['pages']);llm.summarize_group.assert_not_called();avatars.assert_not_called()
        finally:reports.history.close()


class GroupRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.bot=QQBot(Path(self.tmp.name),api_factory=FakeApi)
        self.bot.configure({'app_id':'1234567890','secret':'fixture-secret','remember':False})
        self.bot.groups['groupA']=True;self.bot.allow_group({'group':'groupA','allowed':True});self.bot.api=FakeApi();self.bot.online=True
    def tearDown(self):self.bot.stop();self.tmp.cleanup()
    def test_ordinary_message_collects_without_a_job_or_model_call(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',incoming())
        self.assertTrue(self.bot.jobs.empty())
        snapshot=self.bot.group_reports.history.snapshot('1234567890','groupA',report_day('今天'))
        self.assertEqual(len(snapshot['rows']),1);self.assertEqual(self.bot.features.llm.runs()['recent'],[])
    def test_two_allowed_groups_collect_interleaved_messages_independently(self):
        self.bot.groups['groupB']=True;self.bot.allow_group({'group':'groupB','allowed':True})
        for number in range(2):
            for group in ('groupA','groupB'):
                self.bot.receive('GROUP_MESSAGE_CREATE',incoming(group+'-'+str(number),group=group,msg=str(number)))
        for group in ('groupA','groupB'):
            rows=self.bot.group_reports.history.snapshot('1234567890',group,report_day('今天'))['rows']
            self.assertCountEqual([row['text'] for row in rows],[group+'-0',group+'-1'])
        self.assertTrue(self.bot.jobs.empty());self.assertEqual(self.bot.features.llm.runs()['recent'],[])
    def test_disabling_one_group_keeps_other_group_collection_running(self):
        self.bot.groups['groupB']=True;self.bot.allow_group({'group':'groupB','allowed':True})
        self.bot.receive('GROUP_MESSAGE_CREATE',incoming(group='groupB',msg='old'))
        self.bot.allow_group({'group':'groupB','allowed':False})
        for group in ('groupA','groupB'):
            self.bot.receive('GROUP_MESSAGE_CREATE',incoming(group=group,msg='new'))
        history=self.bot.group_reports.history
        self.assertEqual(len(history.snapshot('1234567890','groupA',report_day('今天'))['rows']),1)
        self.assertEqual(history.snapshot('1234567890','groupB',report_day('今天'))['rows'],[])
    def test_unapproved_group_and_private_chat_are_not_collected(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',incoming(group='other'))
        self.bot.receive('C2C_MESSAGE_CREATE',event('私聊',group=''))
        self.assertFalse(self.bot.group_reports.history.path.exists())
    def test_stopped_bot_does_not_restart_background_collection(self):
        self.bot.stop();self.bot.receive('GROUP_MESSAGE_CREATE',incoming())
        self.assertFalse(self.bot.group_reports.history.path.exists())
    def test_only_real_mention_invokes_report_and_has_priority_over_ai(self):
        self.bot.features.llm.configure({**CONFIG,'group_enabled':True})
        self.bot.receive('GROUP_MESSAGE_CREATE',incoming('群聊报告 今天'))
        self.assertTrue(self.bot.jobs.empty())
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',incoming('群聊报告(今天)',msg='report'))
        m=self.bot.jobs.get_nowait();self.assertFalse(m['direct_ai']);self.assertEqual(m['kind'],'ai');self.assertEqual(m['content'],'群聊报告 今天')
        with patch.object(self.bot.group_reports,'generate',return_value={'text':'暂无记录','pages':[]}) as generate:
            self.bot.handle(m);generate.assert_called_once()
    def test_private_report_receives_group_only_hint(self):
        self.bot.receive('C2C_MESSAGE_CREATE',event('群聊报告 今天',group=''))
        m=self.bot.jobs.get_nowait();self.bot.handle(m);self.assertIn('仅支持',self.bot.api.replies[-1][1])
    def test_summary_uses_review_model_without_search_or_member_history(self):
        client=self.bot.features.llm
        http=Mock();http.__enter__=Mock(return_value=http);http.__exit__=Mock(return_value=False)
        http.post.return_value=Response({'choices':[{'message':{'content':'{"summary":"测试"}'},'finish_reason':'stop'}]})
        client.session_factory=lambda:http;client.configure({**CONFIG,'group_enabled':True,'review_model':'fixture-summary-model'})
        from genshin_assistant.ai.context import RunScope,owner_key
        value=client.summarize_group('只返回测试JSON',RunScope('group',owner_key('report'),'a'*32))
        self.assertEqual(value['model'],'fixture-summary-model');self.assertEqual(value['model_calls'],1);self.assertEqual(value['web_queries'],0)
        self.assertEqual(http.post.call_args.kwargs['json']['model'],'fixture-summary-model');self.assertNotIn('tools',http.post.call_args.kwargs['json'])
        self.assertEqual(client.sessions.entries,{})
    def setup_report(self):
        self.client=self.bot.features.llm;self.client.configure({**CONFIG,'group_enabled':True,'review_model':'fixture-summary'})
        self.http=Mock();self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.client.session_factory=lambda:self.http
        self.bot.receive('GROUP_MESSAGE_CREATE',incoming())
        rows=self.bot.group_reports.history.snapshot('1234567890','groupA',report_day('今天'))['rows']
        self.http.post.return_value=Response({'choices':[{'message':{'content':model_body(sample_rows(rows))},'finish_reason':'stop'}]})
        self.bot.api.reply_images=Mock()
    def deliver_report(self,identity='report'):
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',incoming('群聊报告 今天',msg=identity))
        message=self.bot.jobs.get_nowait()
        try:self.bot.handle(message)
        finally:self.bot.jobs.task_done(message)
        return message
    def test_end_to_end_report_sends_png_with_one_summary_call(self):
        self.setup_report()
        with patch('genshin_assistant.features.group_report.render.load_avatars',return_value={}):self.deliver_report()
        self.http.post.assert_called_once();self.bot.api.reply_images.assert_called_once()
        args=self.bot.api.reply_images.call_args.args;self.assertIn('群聊报告',args[1])
        with Image.open(BytesIO(args[2][0])) as image:self.assertEqual(image.width,1080)
        self.assertEqual(self.client.sessions.entries,{})
    def test_unchanged_day_reuses_summary_cache_without_another_model_call(self):
        self.setup_report()
        with patch('genshin_assistant.features.group_report.render.load_avatars',return_value={}):
            self.deliver_report();self.deliver_report('again')
        self.http.post.assert_called_once();self.assertEqual(self.bot.api.reply_images.call_count,2)
        self.assertIn('缓存',self.bot.api.reply_images.call_args.args[1])
    def test_invalid_model_quotes_do_not_appear_in_the_report(self):
        self.setup_report();self.http.post.return_value=Response({'choices':[{'message':{'content':'{"summary":"伪造语录","topics":[{"refs":["M999"]}]}'}}]})
        with patch('genshin_assistant.features.group_report.render.load_avatars',return_value={}),patch('genshin_assistant.features.group_report.render.render_report',return_value=[b'png']) as render:
            self.deliver_report()
        data=render.call_args.args[0];self.assertIsNone(data['summary']);self.assertIn('之外',data['summary_notice']);self.http.post.assert_called_once()
    def test_total_timeout_does_not_generate_a_partial_report(self):
        self.setup_report()
        with patch.object(self.client,'summarize_group',side_effect=LLMError('总预算用完',code='budget_exceeded',failure_category='total_budget')):
            with self.assertRaises(LLMError):self.deliver_report()
        self.bot.api.reply_images.assert_not_called()
    def test_http_failure_is_labelled_and_keeps_real_statistics(self):
        self.setup_report();self.http.post.return_value=Response({},status=429)
        with patch('genshin_assistant.features.group_report.render.load_avatars',return_value={}),patch('genshin_assistant.features.group_report.render.render_report',return_value=[b'png']) as render:
            self.deliver_report()
        data=render.call_args.args[0];self.assertEqual(data['total'],1);self.assertIsNone(data['summary']);self.assertIn('限流',data['summary_notice'])
    def test_real_loopback_model_stream_and_worker_guards_finish_report(self):
        self.setup_report();response_body=self.http.post.return_value.content
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']));self.send_response(200)
                self.send_header('Content-Length',str(len(response_body)));self.end_headers();self.wfile.write(response_body)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            import requests
            self.client.session_factory=requests.Session
            self.client.configure({**CONFIG,'base_url':f'http://127.0.0.1:{server.server_port}/v1','api_key':'','group_enabled':True,'review_model':'fixture-summary'})
            with patch('genshin_assistant.features.group_report.render.load_avatars',return_value={}):self.deliver_report()
            self.bot.api.reply_images.assert_called_once();self.assertEqual(self.client.runs()['recent'][-1]['status'],'succeeded')
        finally:server.shutdown();server.server_close();thread.join(2)


if __name__=='__main__':unittest.main()
