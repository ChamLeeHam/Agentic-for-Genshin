"""Observed timing boundaries, partial failures, and real API acceptance callbacks."""
import copy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
from genshin_assistant.ai.context import owner_key
from genshin_assistant.ai.telemetry import TraceStore,request_context
from genshin_assistant.bot.qq_bot import QQApi,BotError
import tests.ai.test_request_tracing as tracing_fixture
from tests.ai.test_agent_pipeline import intent
from tests.ai.test_llm_api import response


class RequestTimingTests(unittest.TestCase):
    def setUp(self):
        self.now=100.
        self.clock=patch('genshin_assistant.ai.telemetry.time.monotonic',side_effect=lambda:self.now)
        self.clock.start();self.addCleanup(self.clock.stop)
        self.store=TraceStore()
    def begin(self,origin='group'):return self.store.begin(origin,owner_key('local'))
    def metrics(self,trace):return trace.snapshot()['timings']['metrics']
    def test_queue_wait_execution_and_unexecuted_are_distinct(self):
        trace=self.begin();trace.event('enqueued',stage='queue');self.now+=2
        trace.event('dequeued',stage='queue');self.now+=1
        trace.event('handling_started',stage='queue');trace.event('routing_started',stage='route')
        self.now+=.25;trace.event('routing_finished',stage='route')
        trace.event('stage_started',stage='answer');self.now+=3
        trace.event('stage_finished',stage='answer');trace.event('send_started',stage='send')
        self.now+=.75;trace.event('send_finished',stage='send');trace.finish()
        metrics=self.metrics(trace)
        self.assertEqual(metrics['queue_wait']['duration_ms'],2000)
        self.assertEqual(metrics['execution']['duration_ms'],5000)
        self.assertEqual(metrics['route']['duration_ms'],250)
        self.assertEqual(metrics['send']['duration_ms'],750)
        self.assertEqual(metrics['intent'],{'status':'not_executed','duration_ms':None,'occurrences':0})
        before=trace.snapshot();self.now+=1000
        self.assertEqual(trace.snapshot(),before,'Finished timings must not keep increasing')
    def test_repeated_stages_and_nested_tools_are_not_added_to_execution(self):
        trace=self.begin('desktop')
        for _ in range(2):
            trace.event('stage_started',stage='research');trace.event('tool_started',stage='research')
            self.now+=1;trace.event('tool_finished',stage='research')
            self.now+=.5;trace.event('stage_finished',stage='research')
        trace.finish();metrics=self.metrics(trace)
        self.assertEqual(metrics['research']['duration_ms'],3000)
        self.assertEqual(metrics['tools']['duration_ms'],2000)
        self.assertEqual(metrics['research']['occurrences'],2)
        self.assertEqual(metrics['execution']['duration_ms'],3000)
    def test_failed_model_duration_ends_before_slow_fallback_send(self):
        trace=self.begin('desktop');trace.event('stage_started',stage='answer')
        trace.event('model_started',stage='answer');self.now+=2
        row=trace.event('model_failed',stage='answer');trace.event('stage_failed',stage='answer')
        self.assertEqual(row['duration_ms'],2000);self.assertIn('call_id',row)
        self.now+=10;trace.fail('model_timeout');trace.event('send_started',stage='send')
        self.now+=1;trace.event('send_finished',stage='send');trace.finish()
        metrics=self.metrics(trace)
        for name in ('model','answer'):
            self.assertEqual(metrics[name]['duration_ms'],2000);self.assertEqual(metrics[name]['status'],'interrupted')
        self.assertEqual(metrics['execution']['duration_ms'],13000)
    def test_cancelled_queue_has_partial_wait_and_no_execution(self):
        trace=self.begin();trace.event('enqueued',stage='queue');self.now+=3
        self.store.cancel_queued({trace.request_id});metrics=self.metrics(trace)
        self.assertEqual(metrics['queue_wait']['status'],'interrupted')
        self.assertEqual(metrics['queue_wait']['duration_ms'],3000)
        self.assertIsNone(metrics['execution']['duration_ms'])
        self.assertIsNone(trace.snapshot()['timings']['first_reply_ms'])
    def test_deferred_worker_wait_is_added_to_queue_not_execution(self):
        trace=self.begin();trace.event('enqueued',stage='queue');self.now+=2
        trace.event('dequeued',stage='queue');self.now+=.2;trace.event('queue_deferred',stage='queue')
        self.now+=4;trace.event('dequeued',stage='queue');self.now+=1;trace.finish()
        metrics=self.metrics(trace)
        self.assertEqual(metrics['queue_wait']['duration_ms'],6000)
        self.assertEqual(metrics['execution']['duration_ms'],1200)
    def test_first_model_content_and_first_accepted_reply_are_separate(self):
        trace=self.begin('desktop');trace.event('model_started',stage='answer');self.now+=1
        trace.event('first_content',stage='answer');self.now+=2
        trace.event('model_finished',stage='answer');trace.event('send_started',stage='send')
        self.now+=.1;trace.event('reply_part_accepted',stage='send');self.now+=.4
        trace.event('reply_part_accepted',stage='send');trace.event('send_finished',stage='send');trace.finish()
        timing=trace.snapshot()['timings']
        self.assertEqual(timing['first_model_content_ms'],1000)
        self.assertEqual(timing['first_reply_ms'],3100)
        self.assertEqual(timing['complete_reply_ms'],3500)
    def test_partial_send_never_claims_complete_reply(self):
        trace=self.begin('desktop');trace.event('send_started',stage='send');self.now+=1
        trace.event('reply_part_accepted',stage='send');self.now+=1
        trace.event('send_failed',stage='send');trace.fail('send_failed');trace.finish()
        self.assertEqual(trace.snapshot()['timings']['first_reply_ms'],1000)
        self.assertIsNone(trace.snapshot()['timings']['complete_reply_ms'])
        self.assertEqual(self.metrics(trace)['send']['status'],'interrupted')
    def test_real_api_callback_only_counts_messages_not_uploads(self):
        trace=self.begin('desktop');api=QQApi('123','local');api.access_token=lambda:'mock'
        def request(*args,**kwargs):self.now+=1;return {}
        with request_context(trace),patch.object(api,'_request',side_effect=request):
            api.call('POST','/v2/groups/test/files',{})
            self.assertIsNone(trace.snapshot()['timings']['first_reply_ms'])
            api.call('POST','/v2/groups/test/messages',{})
        self.assertEqual(trace.snapshot()['timings']['first_reply_ms'],2000)
        trace.finish()
    def test_schema_preserves_old_journals_but_rejects_missing_new_timings(self):
        spec=importlib.util.spec_from_file_location('timing_checker',Path(__file__).resolve().parents[2]/'scripts'/'validate-ai-request-traces.py')
        checker=importlib.util.module_from_spec(spec);spec.loader.exec_module(checker)
        trace=self.begin('desktop');trace.finish();records=self.store.snapshot()['recent']
        self.assertTrue(checker.validate(records)['valid'])
        legacy=copy.deepcopy(records);legacy[0]['trace_version']='1.0';legacy[0].pop('timings')
        self.assertFalse(checker.validate(legacy)['records'][0]['timings_available'])
        with self.assertRaisesRegex(ValueError,'旧记录'):checker.validate(legacy,require_timings=True)
        broken=copy.deepcopy(records);broken[0].pop('timings')
        with self.assertRaises(ValueError):checker.validate(broken)
        broken=copy.deepcopy(records);broken[0]['timings']['metrics']['tools']['duration_ms']=0
        with self.assertRaisesRegex(ValueError,'未执行'):checker.validate(broken)


class QQRequestTimingTests(unittest.TestCase):
    def setUp(self):tracing_fixture.QQRequestTracingTests.setUp(self)
    def tearDown(self):tracing_fixture.QQRequestTracingTests.tearDown(self)
    receive=tracing_fixture.QQRequestTracingTests.receive
    transport=tracing_fixture.QQRequestTracingTests.transport
    def test_actual_pipeline_tracks_program_format_and_send_without_extra_model_calls(self):
        client=self.bot.features.llm
        client.configure({**client.config,'multi_agent_enabled':True,'intent_model':'intent','review_model':'organize'})
        self.transport([intent('answer'),response('draft'),response('final')])
        m=self.receive('question');self.bot.handle(m);self.bot.jobs.task_done(m)
        record=client.runs()['requests']['recent'][-1];metrics=record['timings']['metrics']
        for name in ('queue_wait','execution','route','intent','answer','organize','format','presentation','model','send'):
            self.assertEqual(metrics[name]['status'],'completed',name)
            self.assertIsNotNone(metrics[name]['duration_ms'],name)
        self.assertEqual(metrics['answer']['occurrences'],1,'Nested model call must not duplicate stage interval')
        self.assertEqual(metrics['tools']['status'],'not_executed')
        self.assertEqual(client.runs()['recent'][-1]['model_calls'],3)
        self.assertIsNotNone(record['timings']['first_reply_ms'])
    def test_actual_chunked_send_captures_first_part_when_next_part_fails(self):
        m=self.receive('question');api=QQApi('123','local');api.access_token=lambda:'mock';self.bot.api=api
        calls=0
        def request(*args,**kwargs):
            nonlocal calls
            calls+=1
            if calls>1:raise BotError('local test failure')
            return {}
        m['_ai_split']=True
        with patch.object(api,'_request',side_effect=request),self.assertRaises(BotError):self.bot.reply(m,'x'*5000)
        self.bot.finish_request(m);self.bot.jobs.task_done(m)
        timing=self.bot.features.llm.runs()['requests']['recent'][-1]['timings']
        self.assertIsNotNone(timing['first_reply_ms']);self.assertIsNone(timing['complete_reply_ms'])
    def test_model_failure_in_caught_pipeline_fallback_keeps_interrupted_stage(self):
        import requests
        client=self.bot.features.llm
        client.configure({**client.config,'multi_agent_enabled':True,'intent_model':'intent'})
        self.transport([intent('answer'),requests.ReadTimeout()])
        m=self.receive('question');self.bot.handle(m);self.bot.jobs.task_done(m)
        record=client.runs()['requests']['recent'][-1]
        self.assertEqual(record['timings']['metrics']['answer']['status'],'interrupted')
        self.assertEqual(record['timings']['metrics']['model']['status'],'interrupted')
        self.assertEqual(record['status'],'fallback')


if __name__=='__main__':unittest.main()
