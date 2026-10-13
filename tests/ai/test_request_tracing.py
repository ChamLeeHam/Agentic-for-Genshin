"""Actual QQ routing, Harness, transport and send boundaries with anonymous journals."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
from unittest.mock import patch
import unittest
from genshin_assistant.ai.context import owner_key, RunScope
from genshin_assistant.ai.telemetry import CURRENT_REQUEST, TraceStore, request_context
from genshin_assistant.ai.client import LLMError
import tests.ai.test_agent_harness as harness_fixture
from tests.ai.test_agent_pipeline import intent
from tests.ai.test_llm_api import response
import tests.ai.test_llm_vision as vision_fixture
from tests.bot.test_qq_bot import event

class RequestTracingTests(unittest.TestCase):
    def setUp(self):harness_fixture.HarnessTests.setUp(self)
    def tearDown(self):harness_fixture.HarnessTests.tearDown(self)
    def test_desktop_request_and_stages_share_id_and_persist_no_contents(self):
        result=self.client.chat([{'role':'user','content':'private-question-keyword'}])
        record=self.client.runs()['requests']['recent'][-1]
        harness=self.client.runs()['recent'][-1]
        self.assertEqual(result['request_id'],record['request_id']);self.assertEqual(harness['request_id'],record['request_id'])
        self.assertTrue(all(e['request_id']==result['request_id'] for e in record['events']))
        self.assertTrue(any(e['kind']=='model_started' and e.get('call_id') for e in record['events']))
        persisted=(self.root/'journal'/'请求链路.json').read_text('utf-8')
        for value in ('private-question-keyword',self.client.config['api_key'],'answer',self.client.desktop_session):
            # "answer" is also a fixed stage name, so check the output field instead.
            if value!='answer':self.assertNotIn(value,persisted)
        self.assertNotIn('"text":',persisted);self.assertIsNone(CURRENT_REQUEST.get())
    def test_same_session_different_requests_parallel_users_isolated(self):
        barrier=threading.Barrier(2)
        def answer(*args,**kwargs):barrier.wait(5);return response('ok')
        self.http.post.side_effect=answer
        with ThreadPoolExecutor(2) as pool:
            a=pool.submit(self.client.group_chat,'secret-member-A','question-A')
            b=pool.submit(self.client.group_chat,'secret-member-B','question-B')
            results=[a.result(10),b.result(10)]
        records=self.client.runs()['requests']['recent']
        self.assertEqual(len({r['request_id'] for r in records}),2)
        self.assertEqual(len({r['session_hash'] for r in records}),2)
        self.assertEqual(len({r['owner'] for r in records}),2)
        for record in records:
            self.assertTrue(all(e['request_id']==record['request_id'] and e['stage_id'].startswith(record['request_id']+':') for e in record['events']))
        self.http.post.side_effect=None
        again=self.client.group_chat('secret-member-A','again')
        old=next(r for r in records if r['request_id']==results[0]['request_id'])
        current=self.client.runs()['requests']['recent'][-1]
        self.assertEqual(old['session_hash'],current['session_hash']);self.assertNotEqual(old['request_id'],again['request_id'])
    def test_model_error_marks_stage_and_context_does_not_leak_to_next_request(self):
        import requests
        self.http.post.side_effect=requests.ReadTimeout('private-error-keyword')
        with self.assertRaises(LLMError):self.client.group_chat('A','private-question')
        record=self.client.runs()['requests']['recent'][-1]
        self.assertEqual(record['status'],'failed');self.assertEqual(record['error_code'],'model_timeout')
        self.assertTrue(any(e['kind']=='model_timeout' and e.get('call_id') for e in record['events']))
        self.assertIsNone(CURRENT_REQUEST.get());self.assertFalse(self.client.runs()['requests']['active'])
        self.http.post.side_effect=None;self.http.post.return_value=response('ok')
        self.assertNotEqual(self.client.group_chat('B','new')['request_id'],record['request_id'])
        self.assertNotIn('private-error-keyword',json.dumps(record))
    def test_foreign_request_identity_cannot_attach_to_another_owner(self):
        trace=self.client.agent.manager.traces.begin('group',owner_key('different-owner'))
        with request_context(trace),self.assertRaisesRegex(ValueError,'身份'):
            self.client.group_chat('A','question')
        self.http.post.assert_not_called();trace.finish()
        self.assertIsNone(CURRENT_REQUEST.get())
    def test_fixed_event_fields_bound_retention_and_disk_failure_no_repeat(self):
        store=TraceStore(self.root/'bounded',retain=2)
        for n in range(3):
            trace=store.begin('desktop',owner_key(str(n)))
            trace.event('private-prompt-secret',tool='private-url-secret',http_status='private-value')
            for _ in range(200):trace.event('stage_started',stage='answer')
            trace.finish()
        records=store.snapshot()['recent'];self.assertEqual(len(records),2)
        self.assertGreater(records[0]['dropped_events'],0)
        self.assertLessEqual(len(records[0]['events']),192)
        self.assertNotIn('private-',json.dumps(records))
        blocked=self.root/'not-a-directory';blocked.write_text('x')
        store=TraceStore(blocked);trace=store.begin('desktop',owner_key('D'));trace.finish()
        self.assertEqual(store.snapshot()['recent'][-1]['status'],'completed')
    def test_stage_occurrences_and_call_pairs_have_distinct_ids(self):
        store=TraceStore();trace=store.begin('desktop',owner_key('D'))
        trace.event('stage_started',stage='research')
        start=trace.event('tool_started',stage='research',tool='web_search')
        end=trace.event('tool_finished',stage='research',tool='web_search')
        self.assertEqual(start['stage_id'],end['stage_id']);self.assertEqual(start['call_id'],end['call_id'])
        trace.event('stage_started',stage='research')
        second=trace.event('tool_started',stage='research',tool='web_search')
        self.assertNotEqual(start['stage_id'],second['stage_id']);self.assertNotEqual(start['call_id'],second['call_id'])
    def test_queued_cancellation_does_not_close_a_reserved_worker_or_desktop_trace(self):
        store=TraceStore();waiting=store.begin('group',owner_key('waiting'));waiting.event('enqueued',stage='queue')
        reserved=store.begin('group',owner_key('reserved'));reserved.event('enqueued',stage='queue')
        desktop=store.begin('desktop',owner_key('desktop'))
        store.cancel_queued({waiting.request_id})
        self.assertTrue(waiting.closed);self.assertFalse(reserved.closed);self.assertFalse(desktop.closed)
        reserved.finish();desktop.finish()
    def test_schema_checker_rejects_cross_request_events_and_content_fields(self):
        import importlib.util,copy
        spec=importlib.util.spec_from_file_location('trace_checker',Path(__file__).resolve().parents[2]/'scripts'/'validate-ai-request-traces.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        store=TraceStore();trace=store.begin('desktop',owner_key('D'));trace.finish()
        records=store.snapshot()['recent'];self.assertTrue(module.validate(records)['valid'])
        changed=copy.deepcopy(records);changed[0]['events'][0]['request_id']='a'*32
        with self.assertRaisesRegex(ValueError,'其他请求'):module.validate(changed)
        changed=copy.deepcopy(records);changed[0]['text']='private-prompt'
        with self.assertRaisesRegex(ValueError,'字段'):module.validate(changed)
    def test_native_rpc_response_retains_request_until_backend_send(self):
        import io
        from unittest.mock import Mock
        from genshin_assistant.application.native_service import main
        service=Mock();service.llm=self.client
        service.dispatch.side_effect=lambda method,params:self.client.chat(params['messages'])
        incoming=io.StringIO(json.dumps({'id':1,'method':'ai_chat','params':{'messages':[{'role':'user','content':'private-rpc-question'}]}})+'\n')
        outgoing=io.StringIO()
        with patch('genshin_assistant.application.native_service.AssistantService',return_value=service),patch('sys.argv',['service','--data-dir',str(self.root)]),patch('sys.stdin',incoming),patch('sys.stdout',outgoing):main()
        value=json.loads(outgoing.getvalue());record=self.client.runs()['requests']['recent'][-1]
        self.assertEqual(value['result']['request_id'],record['request_id'])
        self.assertEqual([e['kind'] for e in record['events']][-3:],['send_started','send_finished','request_finished'])
        self.assertEqual(record['events'][-1]['stage'],'send');self.assertIsNone(CURRENT_REQUEST.get())
        self.http.post.side_effect=__import__('requests').ReadTimeout('private-rpc-error')
        service.safe_error.return_value='安全提示';service.state.return_value={}
        incoming=io.StringIO(json.dumps({'id':2,'method':'ai_chat','params':{'messages':[{'role':'user','content':'private-rpc-error-question'}]}})+'\n')
        outgoing=io.StringIO()
        with patch('genshin_assistant.application.native_service.AssistantService',return_value=service),patch('sys.argv',['service','--data-dir',str(self.root)]),patch('sys.stdin',incoming),patch('sys.stdout',outgoing):main()
        value=json.loads(outgoing.getvalue());record=self.client.runs()['requests']['recent'][-1]
        self.assertFalse(value['ok']);self.assertEqual(value['request_id'],record['request_id'])
        self.assertEqual(record['status'],'failed');self.assertEqual(record['error_code'],'model_timeout')
        self.assertEqual(record['events'][-1]['kind'],'request_finished');self.assertIsNone(CURRENT_REQUEST.get())

class QQRequestTracingTests(unittest.TestCase):
    def setUp(self):vision_fixture.VisionRoutingTests.setUp(self)
    def tearDown(self):vision_fixture.VisionRoutingTests.tearDown(self)
    def receive(self,text,identity='one',member='memberA',**fields):
        value=event(text,identity=identity,member=member);value.update(fields)
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',value);return self.bot.jobs.get_nowait()
    def transport(self,side_effect):
        from unittest.mock import Mock
        http=Mock();http.__enter__=Mock(return_value=http);http.__exit__=Mock(return_value=False)
        http.post.side_effect=side_effect;self.bot.features.llm.session_factory=lambda:http;return http
    def test_receive_to_send_one_request_and_named_pipeline_stages(self):
        client=self.bot.features.llm
        client.configure({**client.config,'multi_agent_enabled':True,'intent_model':'intent','review_model':'organize'})
        http=self.transport([intent('answer'),response('private-answer'),response('private-final')])
        m=self.receive('解释 private-question');request_id=m['_request_id']
        self.bot.handle(m);self.bot.jobs.task_done(m)
        record=client.runs()['requests']['recent'][-1]
        self.assertEqual(record['request_id'],request_id);self.assertEqual(client.runs()['recent'][-1]['request_id'],request_id)
        kinds=[e['kind'] for e in record['events']]
        for kind in ('received','enqueued','handling_started','routing_started','routing_finished','model_started','answer_ready','presentation_started','send_started','send_finished','request_finished'):
            self.assertIn(kind,kinds)
        self.assertLess(kinds.index('routing_finished'),kinds.index('model_started'))
        self.assertEqual({e['stage'] for e in record['events'] if e['kind']=='model_started'},{'intent','answer','organize'})
        raw=json.dumps(record)
        for private in ('private-question','private-final','memberA','groupA',client.config['api_key']):self.assertNotIn(private,raw)
        self.assertNotIn(request_id,json.dumps(http.post.call_args.kwargs['json']))
        self.assertTrue(record['session_hash']);self.assertTrue(record['group_hash'])
    def test_image_reply_and_queue_cancellation_keep_trace_identity(self):
        self.transport([response('看到了测试图片')])
        m=self.receive('描述图片',attachments=[self.attachment])
        with patch('genshin_assistant.bot.qq_bot.download_image',return_value=vision_fixture.picture()):self.bot.handle(m)
        self.bot.jobs.task_done(m)
        record=self.bot.features.llm.runs()['requests']['recent'][-1]
        self.assertEqual(record['request_id'],m['_request_id'])
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event('AI hello',identity='queued'))
        pending=self.bot.features.llm.runs()['requests']['active'][0]['request_id']
        self.bot.stop()
        cancelled=next(r for r in self.bot.features.llm.runs()['requests']['recent'] if r['request_id']==pending)
        self.assertEqual(cancelled['error_code'],'cancelled')
    def test_send_failure_remains_same_request_and_contains_no_exception_text(self):
        self.transport([response('answer')]);m=self.receive('question')
        with patch.object(self.bot.api,'reply',side_effect=RuntimeError('private-send-secret')):
            with self.assertRaises(RuntimeError):self.bot.handle(m)
        self.bot.jobs.task_done(m)
        record=self.bot.features.llm.runs()['requests']['recent'][-1]
        self.assertEqual(record['request_id'],m['_request_id']);self.assertEqual(record['error_code'],'send_failed')
        self.assertNotIn('private-send-secret',json.dumps(record));self.assertIsNone(CURRENT_REQUEST.get())
    def test_worker_error_reply_can_be_traced_after_harness_failed(self):
        import requests
        self.transport([requests.ReadTimeout()]);m=self.receive('question');m['_worker_managed']=True
        try:
            with self.assertRaises(LLMError):self.bot.handle(m)
            self.bot.reply(m,'离线失败提示')
        finally:self.bot.finish_request(m);self.bot.jobs.task_done(m)
        record=self.bot.features.llm.runs()['requests']['recent'][-1]
        self.assertTrue(any(e['kind']=='send_finished' for e in record['events']))
        self.assertEqual(record['status'],'failed');self.assertEqual(record['request_id'],m['_request_id'])
    def test_other_group_same_member_and_duplicates_do_not_mix_traces(self):
        self.bot.config['groups'].append('groupB');self.transport([response('a'),response('b')])
        m=self.receive('question',identity='A');self.bot.handle(m);self.bot.jobs.task_done(m)
        value=event('question',identity='B',group='groupB');self.bot.receive('GROUP_AT_MESSAGE_CREATE',value)
        other=self.bot.jobs.get_nowait();self.bot.handle(other);self.bot.jobs.task_done(other)
        records=self.bot.features.llm.runs()['requests']['recent']
        self.assertNotEqual(records[0]['group_hash'],records[1]['group_hash'])
        self.assertEqual(records[0]['user_hash'],records[1]['user_hash'])
        self.assertNotEqual(records[0]['session_hash'],records[1]['session_hash'])
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',value)
        self.assertTrue(self.bot.jobs.empty());self.assertEqual(len(self.bot.features.llm.runs()['requests']['recent']),2)

if __name__=='__main__':unittest.main()
