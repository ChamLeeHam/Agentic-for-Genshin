"""Real client/harness with fixed JSON/SSE and failures; no network or paid models."""
import copy,json,importlib.util,unittest,requests
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from genshin_assistant.ai.usage import UsageLedger,provider_usage
from genshin_assistant.ai.client import LLMError
from genshin_assistant.ai.harness import RunLimits
from tests.bot.test_qq_bot import Response
from tests.ai.test_llm_stream import event
import tests.ai.test_agent_harness as harness_fixture
import tests.ai.test_llm_api as fixture


def reported(text='answer',input=21,output=7,reasoning=None,finish='stop'):
    usage={'prompt_tokens':input,'completion_tokens':output,'total_tokens':input+output}
    if reasoning is not None:usage['completion_tokens_details']={'reasoning_tokens':reasoning}
    return Response({'choices':[{'message':{'content':text},'finish_reason':finish}],'usage':usage})


class UsageTests(unittest.TestCase):
    def test_provider_total_does_not_add_reasoning_twice(self):
        counts,status=provider_usage({'prompt_tokens':10,'completion_tokens':8,'total_tokens':18,
                                     'completion_tokens_details':{'reasoning_tokens':5}})
        self.assertEqual(status,'reported');self.assertEqual(counts,{'input_tokens':10,'output_tokens':8,'total_tokens':18,'reasoning_tokens':5})
    def test_missing_and_invalid_core_values_are_unknown(self):
        for value in (None,{}, {'prompt_tokens':None}):self.assertIsNone(provider_usage(value)[0]['total_tokens'])
        for value in ({'prompt_tokens':True,'completion_tokens':2,'total_tokens':3},
                      {'prompt_tokens':-1,'completion_tokens':2,'total_tokens':1},
                      {'prompt_tokens':1,'completion_tokens':2,'total_tokens':4},'private value'):
            counts,status=provider_usage(value)
            self.assertEqual(status,'invalid');self.assertTrue(all(n is None for n in counts.values()))
    def test_reasoning_is_unknown_if_absent_or_invalid_but_explicit_zero_is_known(self):
        for reasoning,expected in ((None,None),(True,None),(9,None),(0,0)):
            usage={'prompt_tokens':10,'completion_tokens':8,'total_tokens':18,'completion_tokens_details':{'reasoning_tokens':reasoning}}
            self.assertEqual(provider_usage(usage)[0]['reasoning_tokens'],expected)
    def test_partial_fields_are_not_guessed(self):
        counts,status=provider_usage({'prompt_tokens':12,'completion_tokens':8})
        self.assertEqual(status,'partial');self.assertIsNone(counts['total_tokens'])
    def test_ledger_preserves_partial_known_tokens_and_unknown_totals(self):
        ledger=UsageLedger('a'*32)
        one=ledger.begin('answer');ledger.finish(one,usage={'prompt_tokens':10,'completion_tokens':8,'total_tokens':18},final=True)
        two=ledger.begin('organize');ledger.finish(two,final=True)
        ledger.finish(one,usage={'prompt_tokens':100,'completion_tokens':80,'total_tokens':180},final=True)
        value=ledger.snapshot();self.assertEqual(value['model_calls'],2)
        self.assertEqual(value['stages']['answer']['total_tokens'],18)
        self.assertIsNone(value['total_tokens']);self.assertEqual(value['known_tokens']['total_tokens'],18)
        self.assertFalse(value['usage_complete']);self.assertIsNone(value['reasoning_tokens'])
        self.assertIsNone(value['estimated_tokens'])
    def test_zero_model_calls_are_known_zero_even_with_search_tool(self):
        ledger=UsageLedger('a'*32);ledger.tool_started('research');value=ledger.snapshot()
        self.assertEqual(value['model_calls'],0);self.assertEqual(value['tool_calls'],1)
        self.assertEqual(value['total_tokens'],0);self.assertTrue(value['usage_complete'])


class StageTransportTests(unittest.TestCase):
    def setUp(self):harness_fixture.HarnessTests.setUp(self)
    def tearDown(self):harness_fixture.HarnessTests.tearDown(self)
    def check_trace(self):
        spec=importlib.util.spec_from_file_location('usage_checker',Path(__file__).resolve().parents[2]/'scripts'/'validate-ai-request-traces.py')
        checker=importlib.util.module_from_spec(spec);spec.loader.exec_module(checker)
        records=self.client.runs()['requests']['recent'];self.assertTrue(checker.validate(records,require_usage=True)['valid'])
        return records[-1],checker
    def test_non_streamed_usage_and_finish_reach_result_and_journal(self):
        self.client.configure({**self.client.config,'stream_enabled':False})
        self.http.post.return_value=reported(reasoning=3,finish='length')
        value=self.client.group_chat('A','question')['usage']
        self.assertEqual(value['total_tokens'],28);self.assertEqual(value['reasoning_tokens'],3)
        self.assertEqual(value['calls'][0]['finish_reason'],'length');self.assertEqual(value['calls'][0]['transport'],'json')
        self.assertNotIn('stream_options',self.http.post.call_args.kwargs['json'])
        trace,_=self.check_trace();self.assertEqual(trace['usage'],value)
    def test_stream_usage_only_final_empty_choices_and_repeated_usage_are_not_added(self):
        usage={'prompt_tokens':10,'completion_tokens':8,'total_tokens':18,'completion_tokens_details':{'reasoning_tokens':5}}
        raw=event({'content':'answer'},'stop',usage)+('data: '+json.dumps({'choices':[],'usage':usage})+'\n\n').encode()+b'data: [DONE]\n\n'
        self.http.post.return_value=Response(raw=raw)
        value=self.client.group_chat('A','question')['usage']
        self.assertEqual(value['total_tokens'],18);self.assertEqual(value['reasoning_tokens'],5)
        self.assertEqual(value['calls'][0]['transport'],'sse');self.assertTrue(value['usage_complete'])
        self.assertEqual(self.http.post.call_args.kwargs['json']['stream_options'],{'include_usage':True})
        self.check_trace()
    def test_json_response_when_stream_requested_is_still_recorded(self):
        self.http.post.return_value=reported()
        value=self.client.group_chat('A','question')['usage']
        self.assertEqual(value['calls'][0]['transport'],'json');self.assertEqual(value['total_tokens'],28)
    def test_mixed_stage_usage_records_actual_model_counts_and_unknown_fields(self):
        self.client.configure({**self.client.config,'multi_agent_enabled':True,'intent_model':'intent','review_model':'review'})
        self.http.post.side_effect=[reported('answer',input=11,output=4,reasoning=0),fixture.response('organized')]
        result=self.client.group_chat('A','解释原理，不要联网');value=result['usage']
        self.assertEqual(result['model_calls'],2);self.assertEqual(value['stages']['answer']['total_tokens'],15)
        self.assertEqual(value['stages']['intent']['model_calls'],0)
        self.assertIsNone(value['total_tokens']);self.assertIsNone(result['reported_tokens'])
        self.assertEqual(value['known_tokens']['total_tokens'],15);self.assertFalse(result['usage_complete'])
        self.check_trace()
    def test_direct_search_counts_one_tool_and_only_the_organizing_model(self):
        self.client.configure({**self.client.config,'multi_agent_enabled':True,'review_model':'review'})
        self.http.post.return_value=reported('organized')
        result=self.client.group_chat('A','联网搜索资料');value=result['usage']
        self.assertEqual(value['model_calls'],1);self.assertEqual(value['tool_calls'],1)
        self.assertEqual(value['stages']['research']['tool_calls'],1)
        self.assertEqual(value['stages']['research']['model_calls'],0)
        self.assertEqual(value['stages']['research']['total_tokens'],0)
        self.check_trace()
    def test_budget_denial_before_transport_is_not_counted_as_model_call(self):
        self.client.agent.limits=RunLimits(total_input_chars=1)
        with self.assertRaises(LLMError):self.client.group_chat('A','question')
        value=self.client.runs()['recent'][-1]['usage']
        self.assertEqual(value['model_calls'],0);self.assertEqual(value['total_tokens'],0)
        self.http.post.assert_not_called();self.check_trace()
    def test_failed_http_attempt_is_counted_without_inventing_usage(self):
        self.http.post.side_effect=requests.Timeout()
        with self.assertRaises(LLMError):self.client.group_chat('A','question')
        value=self.client.runs()['recent'][-1]['usage']
        self.assertEqual(value['model_calls'],1);self.assertIsNone(value['total_tokens'])
        self.assertEqual(value['calls'][0]['status'],'failed');self.assertIsNone(value['calls'][0]['finish_reason'])
        self.http.post.assert_called_once();self.check_trace()
    def test_rejected_stream_usage_option_gives_guidance_without_automatic_retry(self):
        self.http.post.return_value=Response({},status=400)
        with self.assertRaisesRegex(LLMError,'流式响应'):self.client.group_chat('A','question')
        self.http.post.assert_called_once()
        value=self.client.runs()['recent'][-1]['usage']
        self.assertEqual(value['model_calls'],1);self.assertIsNone(value['total_tokens'])
        self.check_trace()
    def test_interrupted_stream_retains_observed_counts_as_partial(self):
        self.http.post.return_value=Response(raw=event({'content':'PRIVATE DRAFT'},usage={'prompt_tokens':10,'completion_tokens':8,'total_tokens':18}))
        with self.assertRaises(LLMError):self.client.group_chat('A','question')
        value=self.client.runs()['recent'][-1]['usage']
        self.assertFalse(value['usage_complete']);self.assertIsNone(value['total_tokens'])
        self.assertEqual(value['known_tokens']['total_tokens'],18)
        self.assertEqual(value['calls'][0]['usage_status'],'partial')
        self.assertNotIn('PRIVATE',json.dumps(value));self.check_trace()
    def test_received_usage_survives_late_cancellation(self):
        client=self.client
        class CancelAfterContent(Response):
            def iter_content(self,size):
                yield self.content
                client.cancel_group('A')
        self.http.post.return_value=CancelAfterContent(json.loads(reported().content))
        with self.assertRaises(LLMError):self.client.group_chat('A','question')
        value=self.client.runs()['recent'][-1]['usage']
        self.assertEqual(value['total_tokens'],28);self.assertTrue(value['usage_complete'])
        self.assertEqual(value['calls'][0]['status'],'failed');self.check_trace()
    def test_unknown_finish_and_extra_usage_fields_cannot_leak_provider_text(self):
        body=json.loads(reported(finish=fixture.KEY).content);body['usage']['private_field']=fixture.KEY
        self.http.post.return_value=Response(body);self.client.group_chat('A','question')
        value=self.client.runs()['recent'][-1]['usage']
        self.assertEqual(value['calls'][0]['finish_reason'],'unknown')
        self.assertNotIn(fixture.KEY,json.dumps(value));self.check_trace()
    def test_concurrent_owners_keep_usage_and_call_identifiers_separate(self):
        def respond(*args,**kwargs):
            question=kwargs['json']['messages'][-1]['content']
            return reported(input=10 if question=='first' else 20,output=5)
        self.http.post.side_effect=respond
        with ThreadPoolExecutor(2) as pool:
            one=pool.submit(self.client.group_chat,'A','first');two=pool.submit(self.client.group_chat,'B','second')
            self.assertEqual(one.result()['usage']['total_tokens'],15)
            self.assertEqual(two.result()['usage']['total_tokens'],25)
        records=self.client.runs()['requests']['recent']
        self.assertEqual(len({r['usage']['calls'][0]['call_id'] for r in records}),2)
        self.check_trace()
    def test_validator_rejects_inconsistent_summary_and_unknown_content_fields(self):
        self.http.post.return_value=reported();self.client.group_chat('A','question')
        trace,checker=self.check_trace()
        for change in ('total','secret','identity'):
            broken=copy.deepcopy(trace)
            if change=='total':broken['usage']['total_tokens']=29
            elif change=='secret':broken['usage']['calls'][0]['secret']='PRIVATE'
            else:broken['usage']['calls'][0]['call_id']='a'*32+':model:1'
            with self.assertRaises(ValueError):checker.validate([broken],require_usage=True)
    def test_old_timing_records_remain_valid_without_backfilling_usage(self):
        self.http.post.return_value=reported();self.client.group_chat('A','question')
        trace,checker=self.check_trace();old=copy.deepcopy(trace)
        old['trace_version']='1.1';old.pop('usage')
        self.assertFalse(checker.validate([old],require_timings=True)['records'][0]['usage_available'])
        with self.assertRaisesRegex(ValueError,'逐阶段用量'):checker.validate([old],require_usage=True)


if __name__=='__main__':unittest.main()
