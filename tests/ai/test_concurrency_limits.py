"""Real request boundaries, live resizing and bounded bot admission."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
import json,queue,tempfile,threading,time,unittest
from genshin_assistant.ai.client import LLMClient,LLMError
from genshin_assistant.ai.concurrency_limits import DEFAULTS
from genshin_assistant.ai.context import RunScope,RUN_SCOPE,owner_key
from genshin_assistant.common.concurrency import ResizableSlots,ModelSlots,CapacityTimeout,CommandQueue
from genshin_assistant.common.secure_store import protected_bytes
from genshin_assistant.bot.qq_bot import QQBot
from tests.ai.test_llm_api import CONFIG
from tests.bot.test_qq_bot import event,FakeApi,message

class SettingsTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.client=LLMClient(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def save(self,limits):return self.client.configure({**CONFIG,'remember':True,'concurrency_limits':limits})
    def test_persist_restore_and_public_config_do_not_expose_key(self):
        limits={'provider':4,'model':1,'queue':9,'member':3};value=self.save(limits)
        self.assertEqual(value['concurrency_limits'],limits);self.assertNotIn(CONFIG['api_key'],json.dumps(value))
        restored=LLMClient(self.tmp.name);self.assertEqual(restored.concurrency_limits(),limits);self.assertEqual(restored.slots.limit,4)
    def test_legacy_config_uses_original_capacity(self):
        self.save(DEFAULTS);value=dict(self.client.config);value.pop('concurrency_limits')
        self.client.path.write_bytes(protected_bytes(json.dumps(value).encode()))
        restored=LLMClient(self.tmp.name);self.assertFalse(restored.restore_error);self.assertEqual(restored.concurrency_limits(),DEFAULTS)
    def test_invalid_update_preserves_saved_settings_and_epoch(self):
        self.save(DEFAULTS);raw=self.client.path.read_bytes();epoch=self.client.epoch
        for key,bad in [('provider',True),('provider',7),('model',0),('model',1.5),('queue',1025),('member',65),('unknown',2)]:
            with self.subTest(key=key,bad=bad),self.assertRaises(LLMError):self.save({**DEFAULTS,key:bad})
            self.assertEqual(self.client.path.read_bytes(),raw);self.assertEqual(self.client.epoch,epoch)
    def test_resize_cancels_old_runs_without_replacing_occupied_slots(self):
        self.save(DEFAULTS);slots=self.client.slots;self.assertTrue(slots.acquire(False));self.assertTrue(slots.acquire(False))
        with patch.object(self.client.agent.manager,'cancel') as cancel:self.save({**DEFAULTS,'provider':1})
        cancel.assert_called_once_with(code='config_changed');self.assertIs(self.client.slots,slots)
        self.assertFalse(slots.acquire(False));slots.release();self.assertFalse(slots.acquire(False));slots.release()
        self.assertTrue(slots.acquire(False));slots.release();self.assertEqual(slots.running(),0)
    def test_forget_resets_limits_and_retains_live_slot_accounting(self):
        self.save({**DEFAULTS,'provider':3});slots=self.client.slots;slots.acquire(False)
        self.client.forget();self.assertEqual(self.client.concurrency_limits(),DEFAULTS);self.assertIs(self.client.slots,slots)
        self.assertEqual(slots.running(),1);slots.release();self.assertFalse(self.client.path.exists())

class CapacityTests(unittest.TestCase):
    def test_different_models_and_providers_do_not_share_model_capacity(self):
        slots=ModelSlots();entered=threading.Event();release=threading.Event()
        def same_model():
            with slots.hold(('a','model'),1,time.monotonic()+3,lambda:None):entered.set();release.wait(2)
        with ThreadPoolExecutor(1) as pool:
            with slots.hold(('a','model'),1,time.monotonic()+3,lambda:None):
                job=pool.submit(same_model);self.assertFalse(entered.wait(.08))
                for key in [('a','other'),('b','model')]:
                    with slots.hold(key,1,time.monotonic()+1,lambda:None):self.assertEqual(slots.counts[key],1)
                release.set()
            job.result(3)
        self.assertTrue(entered.is_set());self.assertEqual(slots.counts,{})
    def test_waiting_timeout_does_not_release_another_request_slot(self):
        slots=ModelSlots()
        with slots.hold('same',1,time.monotonic()+1,lambda:None):
            with self.assertRaises(CapacityTimeout):
                with slots.hold('same',1,time.monotonic()+.06,lambda:None):self.fail('capacity exceeded')
            self.assertEqual(slots.counts,{'same':1})
        self.assertEqual(slots.counts,{})
    def test_cancelled_waiter_finishes_without_acquiring_capacity(self):
        slots=ModelSlots();cancel=threading.Event();started=threading.Event()
        def check():
            started.set()
            if cancel.is_set():raise ValueError('cancelled fixture')
        def wait():
            with slots.hold('same',1,time.monotonic()+3,check):self.fail('cancelled request entered')
        with slots.hold('same',1,time.monotonic()+3,lambda:None),ThreadPoolExecutor(1) as pool:
            job=pool.submit(wait);self.assertTrue(started.wait(1));cancel.set()
            with self.assertRaisesRegex(ValueError,'cancelled fixture'):job.result(1)
            self.assertEqual(slots.counts,{'same':1})
        self.assertEqual(slots.counts,{})
    def test_interface_error_releases_model_capacity(self):
        slots=ModelSlots()
        with self.assertRaisesRegex(ValueError,'fixture failure'):
            with slots.hold('model',1,time.monotonic()+1,lambda:None):raise ValueError('fixture failure')
        self.assertEqual(slots.counts,{})
    def test_provider_increase_wakes_waiter_and_shrink_keeps_occupied_count(self):
        slots=ResizableSlots(1);slots.acquire(False);entered=threading.Event()
        def wait():
            self.assertTrue(slots.acquire(timeout=1));entered.set();slots.release()
        with ThreadPoolExecutor(1) as pool:
            job=pool.submit(wait);self.assertFalse(entered.wait(.05));slots.configure(2);job.result(1)
        slots.configure(1);self.assertFalse(slots.acquire(False));slots.release();self.assertEqual(slots.running(),0)

class QueueTests(unittest.TestCase):
    def test_configured_ai_limit_retains_quick_instruction_capacity(self):
        jobs=CommandQueue(ai_limit=3)
        for i in range(4):jobs.put_nowait({**message(member=str(i)),'kind':'ai','quick':False})
        active=[jobs.get_nowait() for _ in range(3)]
        with self.assertRaises(queue.Empty):jobs.get_nowait()
        jobs.put_nowait({**message(member='control'),'kind':'query','quick':True})
        quick=jobs.get(quick_only=True,block=False);self.assertEqual(quick['member'],'control');jobs.task_done(quick)
        jobs.task_done(active[0]);self.assertEqual(jobs.get_nowait()['member'],'3')
    def test_queue_shrink_keeps_all_accepted_identifiers(self):
        jobs=CommandQueue(maxsize=4)
        for i in range(4):jobs.put_nowait({**message(member=str(i)),'id':str(i)})
        jobs.configure(1,1,1)
        with self.assertRaises(queue.Full):jobs.put_nowait(message(member='new'))
        received=[]
        for _ in range(4):
            item=jobs.get_nowait();received.append(item['id']);jobs.task_done(item)
        self.assertEqual(received,['0','1','2','3']);self.assertEqual(jobs.running(),0)
    def test_member_capacity_includes_current_execution(self):
        jobs=CommandQueue(per_member=1);jobs.put_nowait(message());first=jobs.get_nowait()
        with self.assertRaises(queue.Full):jobs.put_nowait(message())
        jobs.put_nowait(message(member='other'));self.assertEqual(jobs.qsize(),1)
        jobs.task_done(first);jobs.put_nowait(message());self.assertEqual(jobs.qsize(),2)
    def test_live_bot_admission_updates_without_replacing_queue_or_losing_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            bot=QQBot(directory,api_factory=FakeApi)
            try:
                bot.configure({'app_id':'1234567890','secret':'fixture-secret','remember':False})
                bot.groups['groupA']=True;bot.allow_group({'group':'groupA','allowed':True})
                jobs=bot.jobs
                for i in range(3):bot.receive('GROUP_AT_MESSAGE_CREATE',event('帮助',identity=str(i),member=str(i)))
                bot.features.llm.configure({**CONFIG,'concurrency_limits':{'provider':1,'model':1,'queue':1,'member':1}})
                bot.receive('GROUP_AT_MESSAGE_CREATE',event('帮助',identity='rejected',member='new'))
                self.assertIs(bot.jobs,jobs);self.assertEqual(jobs.qsize(),3);self.assertEqual(bot.notices.qsize(),1)
                snapshot=bot.snapshot();self.assertEqual(snapshot['queue_capacity'],1);self.assertEqual(snapshot['ai_parallel_limit'],1)
                self.assertEqual({jobs.get_nowait()['id'] for _ in range(3)},{'0','1','2'})
            finally:bot.stop()

@contextmanager
def provider_fixture():
    state={'active':0,'peak':0,'posts':0};lock=threading.Lock();entered=threading.Event();release=threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            value=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            with lock:state['active']+=1;state['posts']+=1;state['peak']=max(state['peak'],state['active'])
            entered.set()
            try:
                release.wait(4);question=value['messages'][-1]['content']
                raw=json.dumps({'choices':[{'message':{'content':'reply '+question},'finish_reason':'stop'}]}).encode()
                self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            finally:
                with lock:state['active']-=1
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield f'http://127.0.0.1:{server.server_port}/v1',state,entered,release
    finally:release.set();server.shutdown();server.server_close();thread.join(2)

class InterfaceTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.client=LLMClient(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def ask(self,number,model=None):
        token=RUN_SCOPE.set(RunScope('group',owner_key(str(number)),str(number)*32))
        try:return self.client.chat([{'role':'user','content':'question '+str(number)}],group=True,web=False,pipeline=False,_model=model)
        finally:RUN_SCOPE.reset(token)
    def test_three_requests_share_one_actual_model_interface_without_losing_identity(self):
        with provider_fixture() as (url,state,entered,release),ThreadPoolExecutor(3) as pool:
            self.client.configure({**CONFIG,'base_url':url,'api_key':'','group_enabled':True,'stream_enabled':False,'concurrency_limits':{'provider':3,'model':1}})
            first=pool.submit(self.ask,1);self.assertTrue(entered.wait(2));other=[pool.submit(self.ask,i) for i in (2,3)]
            cutoff=time.monotonic()+2
            while self.client.slots.running()<3 and time.monotonic()<cutoff:time.sleep(.01)
            self.assertEqual(self.client.slots.running(),3);self.assertEqual(state['posts'],1)
            release.set();answers=[first.result(4),*[job.result(4) for job in other]]
            self.assertEqual([r['text'] for r in answers],['reply question 1','reply question 2','reply question 3'])
            self.assertEqual(len({r['request_id'] for r in answers}),3);self.assertEqual(state['peak'],1)
        self.assertEqual(self.client.slots.running(),0);self.assertEqual(self.client.model_slots.counts,{})
    def test_provider_rejection_is_explicit_and_does_not_send_another_http_request(self):
        with provider_fixture() as (url,state,entered,release),ThreadPoolExecutor(1) as pool:
            self.client.configure({**CONFIG,'base_url':url,'api_key':'','group_enabled':True,'stream_enabled':False,'concurrency_limits':{'provider':1,'model':1}})
            first=pool.submit(self.ask,1);self.assertTrue(entered.wait(2))
            with self.assertRaises(LLMError) as error:self.ask(2)
            self.assertEqual(error.exception.code,'queue_rejected');self.assertEqual(state['posts'],1)
            release.set();first.result(3)
        self.assertEqual(self.client.slots.running(),0)
    def test_model_wait_timeout_sends_no_http_and_releases_provider_request(self):
        self.client.configure({**CONFIG,'group_enabled':True,'concurrency_limits':{'model':1},'time_limits':{'queue':1}})
        c=self.client.config
        with self.client.model_slots.hold((c['base_url'],c['model']),1,time.monotonic()+3,lambda:None),patch.object(self.client,'_model_completion') as post:
            with self.assertRaises(LLMError) as error:self.ask(1)
            self.assertEqual(error.exception.code,'queue_timeout');post.assert_not_called();self.assertEqual(self.client.slots.running(),0)
        self.assertEqual(self.client.model_slots.counts,{})
    def test_different_models_can_use_provider_capacity_in_parallel(self):
        with provider_fixture() as (url,state,entered,release),ThreadPoolExecutor(2) as pool:
            self.client.configure({**CONFIG,'base_url':url,'api_key':'','group_enabled':True,'stream_enabled':False,'concurrency_limits':{'provider':2,'model':1}})
            first=pool.submit(self.ask,1);self.assertTrue(entered.wait(2));second=pool.submit(self.ask,2,'another-model')
            cutoff=time.monotonic()+2
            while state['posts']<2 and time.monotonic()<cutoff:time.sleep(.01)
            self.assertEqual(state['peak'],2);release.set();first.result(3);second.result(3)
        self.assertEqual(self.client.slots.running(),0);self.assertEqual(self.client.model_slots.counts,{})
    def test_configuration_change_cancels_model_wait_before_second_http(self):
        with provider_fixture() as (url,state,entered,release),ThreadPoolExecutor(2) as pool:
            config={**CONFIG,'base_url':url,'api_key':'','group_enabled':True,'stream_enabled':False,'concurrency_limits':{'provider':2,'model':1}}
            self.client.configure(config);first=pool.submit(self.ask,1);self.assertTrue(entered.wait(2));second=pool.submit(self.ask,2)
            cutoff=time.monotonic()+2
            while self.client.slots.running()<2 and time.monotonic()<cutoff:time.sleep(.01)
            self.assertEqual(self.client.slots.running(),2)
            self.client.configure({**config,'concurrency_limits':{'provider':2,'model':2}})
            with self.assertRaises(LLMError):second.result(2)
            self.assertEqual(state['posts'],1);release.set()
            with self.assertRaises(LLMError):first.result(3)
        self.assertEqual(self.client.slots.running(),0);self.assertEqual(self.client.model_slots.counts,{})
