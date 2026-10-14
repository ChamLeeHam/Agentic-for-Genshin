"""Budget persistence, shared deadlines, timeout attribution and capacity release."""
import json,tempfile,time,unittest,threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock,patch
from genshin_assistant.ai.client import LLMClient,LLMError
from genshin_assistant.ai.context import AGENT_DEADLINE,RunScope,owner_key,BudgetExceeded
from genshin_assistant.ai.harness import RunManager,RunLimits
from genshin_assistant.ai.telemetry import request_context
from genshin_assistant.ai.time_limits import DEFAULTS,validated
from genshin_assistant.common.secure_store import protected_bytes
from tests.ai.test_llm_api import CONFIG,response
from tests.bot.test_qq_bot import FakeApi,message
from genshin_assistant.bot.qq_bot import QQBot,download_image,BotFeatures
from tests.ai.test_llm_vision import picture
from tests.bot.test_qq_bot import Response


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.client=LLMClient(self.root)
    def tearDown(self):self.tmp.cleanup()
    def test_persist_restore_and_omit_retains_policy(self):
        policy={**DEFAULTS,'queue':7,'total':90,'connect':4,'model':15,'tools':12,'answer':40}
        self.client.configure({**CONFIG,'remember':True,'time_limits':policy})
        self.assertEqual(LLMClient(self.root).snapshot()['time_limits'],policy)
        self.client.configure({**CONFIG,'remember':True})
        self.assertEqual(self.client.time_limits(),policy)
        public=self.client.snapshot();public['time_limits']['total']=1
        self.assertEqual(self.client.time_limits()['total'],90)
        self.assertNotIn(CONFIG['api_key'].encode(),self.client.path.read_bytes())
    def test_legacy_encrypted_configuration_migrates(self):
        self.client.configure({**CONFIG,'remember':True})
        legacy=json.loads(protected_bytes(self.client.path.read_bytes(),True));legacy.pop('time_limits')
        self.client.path.write_bytes(protected_bytes(json.dumps(legacy).encode()))
        restored=LLMClient(self.root)
        self.assertEqual(restored.time_limits(),DEFAULTS);self.assertFalse(restored.restore_error)
    def test_partial_values_fill_defaults(self):
        self.client.configure({**CONFIG,'time_limits':{'total':60}})
        self.assertEqual(self.client.time_limits(),{**DEFAULTS,'total':60})
    def test_invalid_policy_is_atomic(self):
        self.client.configure({**CONFIG,'remember':True});before=self.client.path.read_bytes();state=self.client.snapshot()
        for policy in ([],True,{'other':10},{'total':0},{'answer':601},{'connect':61},{'tools':True},{'model':1.5},{'queue':'1'}):
            with self.subTest(policy=policy),self.assertRaises(LLMError):
                self.client.configure({**CONFIG,'remember':True,'time_limits':policy})
            self.assertEqual(self.client.path.read_bytes(),before);self.assertEqual(self.client.snapshot(),state)
    def test_forget_resets_time_limits(self):
        self.client.configure({**CONFIG,'time_limits':{'total':60}})
        self.assertEqual(self.client.forget()['time_limits'],DEFAULTS)
    def test_policy_change_cancels_existing_run(self):
        self.client.configure(CONFIG);manager=self.client.agent.manager
        run=manager.begin(RunScope('desktop',owner_key('A'),'a'*32),[])
        self.client.configure({**CONFIG,'time_limits':{'total':60}})
        self.assertTrue(run.cancelled.is_set());self.assertEqual(run.cancel_code,'config_changed')
        manager.finish(run)


class StageDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.now=100.;self.clock=patch('time.monotonic',side_effect=lambda:self.now);self.clock.start()
        self.run=RunManager().begin(RunScope('desktop',owner_key('A'),'a'*32),[],limits=RunLimits(timeout=20,stage_timeouts=(('answer',8),('research',15))))
    def tearDown(self):self.clock.stop()
    def test_nested_stage_does_not_restart_deadline(self):
        with self.run.stage_span('answer'):
            self.now=103
            with self.run.stage_span('answer'):self.assertEqual(self.run.effective_deadline(),108)
        self.now=104
        with self.run.stage_span('answer'):self.assertEqual(self.run.effective_deadline(),108)
    def test_later_stage_inherits_remaining_total(self):
        with self.run.stage_span('answer'):self.now=107
        with self.run.stage_span('research'):self.assertEqual(self.run.effective_deadline(),120)
    def test_stage_exhaustion_prevents_followup(self):
        with self.assertRaises(BudgetExceeded) as caught:
            with self.run.stage_span('answer'):self.now=108;self.run.check()
        self.assertEqual(caught.exception.failure_category,'stage_timeout')
        self.assertGreater(self.run.budget.deadline-self.now,0)
        with self.assertRaises(BudgetExceeded):
            with self.run.stage_span('answer'):self.fail('Expired stage resumed')
    def test_total_deadline_has_priority(self):
        with self.assertRaises(BudgetExceeded) as caught:
            with self.run.stage_span('answer'):self.now=120;self.run.check()
        self.assertEqual(caught.exception.failure_category,'total_budget')
    def test_inherited_request_deadline_caps_all_stages(self):
        token=AGENT_DEADLINE.set(103)
        try:run=RunManager().begin(self.run.scope,[],limits=self.run.budget.limits)
        finally:AGENT_DEADLINE.reset(token)
        with run.stage_span('research'):self.assertEqual(run.effective_deadline(),103)
    def test_tool_interface_uses_smallest_remaining_limit(self):
        with self.run.stage_span('research'):
            self.assertEqual(self.run.tool_deadline(7),107)
            self.now=114;self.assertEqual(self.run.tool_deadline(7),115)


class ClientBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.http=Mock();self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.http.post.return_value=response();self.client=LLMClient(self.root,lambda:self.http)
        self.client.configure({**CONFIG,'group_enabled':True})
    def tearDown(self):self.tmp.cleanup()
    def configure(self,**limits):self.client.configure({**CONFIG,'group_enabled':True,'time_limits':limits})
    def failure(self):return self.client.runs()['requests']['recent'][-1]['failures'][-1]
    def assert_released(self):
        self.assertFalse(self.client.agent.manager.active)
        self.assertTrue(self.client.slots.acquire(blocking=False));self.assertTrue(self.client.slots.acquire(blocking=False))
        self.client.slots.release();self.client.slots.release()
    def test_queue_time_is_deducted_from_desktop_trace_budget(self):
        self.configure(total=10,model=60,answer=60,connect=30)
        trace=self.client.agent.manager.traces.begin('desktop',self.client.desktop_owner);trace.started-=7
        with request_context(trace):self.client.chat([{'role':'user','content':'你好'}])
        trace.finish()
        timeout=self.http.post.call_args.kwargs['timeout'];connect,read=timeout.connect_timeout,timeout.read_timeout
        self.assertGreater(read,0);self.assertLessEqual(read,3);self.assertLessEqual(connect,3)
    def test_expired_request_sends_no_model_and_releases_slots(self):
        self.configure(total=1)
        trace=self.client.agent.manager.traces.begin('group',owner_key('A'));trace.started-=2
        with request_context(trace),self.assertRaises(LLMError):self.client.group_chat('A','你好')
        trace.finish();self.http.post.assert_not_called();self.assertEqual(self.failure()['category'],'total_budget')
        self.assert_released();self.assertIsNone(AGENT_DEADLINE.get())
    def test_model_interface_timeout_does_not_commit(self):
        self.configure(model=1,total=60,answer=30)
        clock=time.monotonic;offset=[0]
        def chunks(*args):offset[0]=2;yield b'{}'
        self.http.post.return_value.iter_content=chunks
        with patch('time.monotonic',side_effect=lambda:clock()+offset[0]),self.assertRaises(LLMError) as caught:
            self.client.group_chat('A','你好')
        self.assertEqual(caught.exception.failure_category,'model_timeout');self.assertEqual(self.failure()['category'],'model_timeout')
        self.assertEqual(self.client.group_session('A')['turns'],0);self.assert_released()
    def test_answer_stage_timeout_is_distinct(self):
        self.configure(model=60,total=60,answer=1)
        clock=time.monotonic;offset=[0]
        def chunks(*args):offset[0]=2;yield b'{}'
        self.http.post.return_value.iter_content=chunks
        with patch('time.monotonic',side_effect=lambda:clock()+offset[0]),self.assertRaises(LLMError) as caught:
            self.client.group_chat('A','你好')
        self.assertEqual(caught.exception.failure_category,'stage_timeout');self.assertEqual(self.failure()['stage'],'answer')
        self.assert_released()
    def test_total_wins_when_model_and_stage_also_expire(self):
        self.configure(model=1,total=1,answer=1)
        clock=time.monotonic;offset=[0]
        def chunks(*args):offset[0]=2;yield b'{}'
        self.http.post.return_value.iter_content=chunks
        with patch('time.monotonic',side_effect=lambda:clock()+offset[0]),self.assertRaises(LLMError):self.client.group_chat('A','你好')
        self.assertEqual(self.failure()['category'],'total_budget');self.assert_released()
    def test_tools_and_organizer_share_total_deadline(self):
        self.configure(total=10,tools=4,research=6,organize=60,model=60)
        self.client.configure({**self.client.config,'multi_agent_enabled':True,'web_enabled':True})
        search=Mock();self.client.agent.search=search;self.client.agent.reader=Mock()
        clock=time.monotonic;offset=[0];started=clock()
        def searched(*args,**kwargs):
            self.assertLessEqual(kwargs['deadline'],started+4.1);offset[0]=7
            return {'status':'ok','results':[{'title':'示例','url':'https://example.org','snippet':'示例内容'}]}
        search.search.side_effect=searched
        with patch('time.monotonic',side_effect=lambda:clock()+offset[0]),self.assertRaises(LLMError):
            self.client.group_chat('A','联网搜索最新原神公告')
        self.assertEqual(self.failure()['category'],'stage_timeout');self.http.post.assert_not_called();self.assert_released()
    def test_search_test_inherits_tool_and_total_limit(self):
        self.configure(total=3,tools=8);search=Mock();self.client.agent.search=search
        search.search.return_value={'status':'empty','results':[]}
        now=time.monotonic();self.client.search_test()
        self.assertLessEqual(search.search.call_args.kwargs['deadline'],now+3.1);self.http.post.assert_not_called()


class QueueBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.bot=QQBot(Path(self.tmp.name),api_factory=FakeApi)
        self.bot.configure({'app_id':'1234567890','secret':'test-secret-123','remember':False})
        self.bot.groups['groupA']=True;self.bot.allow_group({'group':'groupA','allowed':True});self.bot.api=FakeApi();self.bot.online=True
        self.bot.features.llm.configure({**CONFIG,'group_enabled':True,'time_limits':{'queue':2,'total':10}})
    def tearDown(self):self.bot.stop();self.tmp.cleanup()
    def test_queue_expired_never_executes_ai(self):
        m=message('AI 你好');m['received']-=3
        with patch.object(self.bot.features,'ai') as ai:
            self.bot.handle(m);ai.assert_not_called()
        self.assertIn('排队',self.bot.api.replies[-1][1])
    def test_total_expired_in_queue_uses_total_hint(self):
        self.bot.features.llm.configure({**self.bot.features.llm.config,'time_limits':{'queue':10,'total':2}})
        m=message('AI 你好');m['received']-=3
        with patch.object(self.bot.features,'ai') as ai:self.bot.handle(m);ai.assert_not_called()
        self.assertIn('总等待',self.bot.api.replies[-1][1])
    def test_queue_time_reduces_agent_remaining_time(self):
        m=message('AI 你好');m['received']-=1
        def ai(*args):
            self.assertAlmostEqual(AGENT_DEADLINE.get(),m['received']+10);return '正常'
        with patch.object(self.bot.features,'ai',side_effect=ai):self.bot.handle(m)
        self.assertIsNone(AGENT_DEADLINE.get())
    def test_regular_business_command_uses_existing_queue_policy(self):
        m=message('帮助');m['received']-=3;self.bot.handle(m)
        self.assertNotIn('排队时间过长',self.bot.api.replies[-1][1])


class StreamingDeadlineTests(unittest.TestCase):
    """Real loopback HTTP: an idle gap after partial output cannot reset a budget."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.headers=threading.Event();self.release=threading.Event();self.requests=[];owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));owner.requests.append(body)
                if body['messages'][-1]['content']=='正常':
                    raw=json.dumps({'choices':[{'message':{'content':'正常回答'}}]}).encode()
                    self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
                self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Connection','close');self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'+b' '*256);self.wfile.flush();owner.headers.set()
                owner.release.wait(4)
                try:self.wfile.write(b'data: [DONE]\n\n');self.wfile.flush()
                except OSError:pass
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.client=LLMClient(Path(self.tmp.name))
        self.client.configure({'base_url':f'http://127.0.0.1:{self.server.server_port}/v1','model':'local-test','api_key':'','remember':False,'group_enabled':True,'web_enabled':False})
    def tearDown(self):
        self.release.set();self.server.shutdown();self.server.server_close();self.thread.join(2);self.tmp.cleanup()
    def timeout(self,category,**policy):
        self.client.configure({**self.client.config,'time_limits':policy});started=time.monotonic()
        with self.assertRaises(LLMError) as caught:self.client.group_chat('A','慢回答')
        self.assertLess(time.monotonic()-started,1.8);self.assertEqual(caught.exception.failure_category,category)
        self.assertEqual(len(self.requests),1);self.assertEqual(self.client.group_session('A')['turns'],0)
        self.assertFalse(self.client.agent.manager.active)
        self.assertEqual(self.client.group_chat('A','正常')['text'],'正常回答')

    def test_stalled_stream_ends_at_model_deadline(self):self.timeout('model_timeout',model=1,total=6,answer=6)
    def test_stalled_stream_ends_at_stage_deadline(self):self.timeout('stage_timeout',model=6,total=6,answer=1)
    def test_stalled_stream_ends_at_total_deadline(self):self.timeout('total_budget',model=6,total=1,answer=6)
    def test_cancel_stalled_stream_releases_capacity(self):
        self.client.configure({**self.client.config,'time_limits':{'model':6,'total':6,'answer':6}})
        with ThreadPoolExecutor(max_workers=1) as pool:
            job=pool.submit(self.client.group_chat,'A','慢回答');self.assertTrue(self.headers.wait(2))
            started=time.monotonic();self.assertEqual(self.client.cancel_group('A')['cancelled'],1)
            with self.assertRaises(LLMError) as caught:job.result(timeout=1)
            self.assertEqual(caught.exception.code,'cancelled');self.assertLess(time.monotonic()-started,1)
        self.assertEqual(len(self.requests),1);self.assertFalse(self.client.agent.manager.active)
        self.assertEqual(self.client.group_chat('A','正常')['text'],'正常回答')


class ImageDownloadBudgetTests(unittest.TestCase):
    def setUp(self):
        self.attachment={'url':'https://gchat.qpic.cn/image','content_type':'image/png'}
        self.http=Mock();self.http.get.return_value=Response(raw=picture())
    def test_expired_budget_does_not_download(self):
        token=AGENT_DEADLINE.set(time.monotonic()-1)
        try:
            with self.assertRaises(LLMError) as caught:download_image(self.attachment,self.http)
        finally:AGENT_DEADLINE.reset(token)
        self.assertEqual(caught.exception.failure_category,'total_budget');self.http.get.assert_not_called()
    def test_download_socket_limits_use_remaining_request_budget(self):
        token=AGENT_DEADLINE.set(time.monotonic()+1)
        try:self.assertEqual(download_image(self.attachment,self.http),picture())
        finally:AGENT_DEADLINE.reset(token)
        timeout=self.http.get.call_args.kwargs['timeout']
        self.assertLessEqual(timeout.connect_timeout,1);self.assertLessEqual(timeout.read_timeout,1)
    def test_vision_preparation_preserves_total_timeout_category(self):
        with tempfile.TemporaryDirectory() as root:
            features=BotFeatures(Path(root));features.llm.configure({**CONFIG,'group_enabled':True,'vision_mode':'enabled'})
            failure=LLMError('总预算用完',code='budget_exceeded',failure_category='total_budget')
            with patch('genshin_assistant.bot.qq_bot.download_image',side_effect=failure),self.assertRaises(LLMError) as caught:
                features.ai_vision('A','看图',[self.attachment])
            self.assertEqual(caught.exception.failure_category,'total_budget')


if __name__=='__main__':unittest.main()
