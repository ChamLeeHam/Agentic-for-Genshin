"""Failures through the real transport, graph and QQ queue, without remote calls."""
import copy,importlib.util,json,time,unittest
from pathlib import Path
from unittest.mock import patch
import requests
from urllib3.exceptions import ReadTimeoutError
from genshin_assistant.ai.client import LLMError
from genshin_assistant.ai.context import ACTIVE_RUN,owner_key
from genshin_assistant.ai.failures import failure_record,public_hint
from genshin_assistant.ai.harness import RunLimits
from genshin_assistant.ai.telemetry import TraceStore
from genshin_assistant.tools.providers.search import SearchError
from genshin_assistant.bot.qq_bot import private_error
from tests.bot.test_qq_bot import Response
import tests.bot.test_qq_bot as bot_fixture
import tests.ai.test_agent_harness as fixture
import tests.ai.test_llm_api as api_fixture


def checker():
    spec=importlib.util.spec_from_file_location('failure_validator',Path(__file__).resolve().parents[2]/'scripts/validate-ai-request-traces.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


class FailureTests(unittest.TestCase):
    def setUp(self):fixture.HarnessTests.setUp(self)
    def tearDown(self):fixture.HarnessTests.tearDown(self)
    def assert_failure(self,value,stage='answer',status='failed'):
        requests_record=self.client.runs()['requests']['recent'][-1]
        run=self.client.runs()['recent'][-1]
        self.assertEqual(requests_record['status'],status)
        row=requests_record['failures'][-1]
        self.assertEqual(row['category'],value);self.assertEqual(row['stage'],stage)
        self.assertEqual(row['retry_count'],0);self.assertEqual(run['failures'],requests_record['failures'])
        self.assertEqual(len(requests_record['failures']),1)
        self.assertTrue(checker().validate([requests_record],True,True,True)['valid'])
        raw=json.dumps(requests_record)+json.dumps(run)
        for secret in ('PRIVATE',api_fixture.KEY,'sk-error-secret'):self.assertNotIn(secret,raw)
        self.assertEqual(self.client.group_session('A')['turns'],0)
        self.assertFalse(self.client.runs()['active']);return row
    def transport_error(self,error,cause):
        self.http.post.side_effect=error
        with self.assertRaises(LLMError) as caught:self.client.group_chat('A','PRIVATE question')
        self.assertEqual(caught.exception.failure_category,cause)
        self.assertEqual(private_error(caught.exception),public_hint(cause))
        self.http.post.assert_called_once();self.assert_failure(cause)
    def test_connect_timeout(self):self.transport_error(requests.ConnectTimeout('PRIVATE'), 'connect_timeout')
    def test_read_timeout(self):self.transport_error(requests.ReadTimeout('PRIVATE'), 'read_timeout')
    def test_connection_failure(self):self.transport_error(requests.ConnectionError('PRIVATE sk-error-secret'), 'connection_failed')
    def test_unspecified_timeout_is_not_guessed_as_connect(self):self.transport_error(requests.Timeout('PRIVATE'), 'model_timeout')
    def test_wrapped_stream_read_timeout(self):
        response=Response(raw=b'')
        response.iter_content=lambda size:(_ for _ in ()).throw(requests.ConnectionError(ReadTimeoutError(None,'PRIVATE','sk-error-secret')))
        self.http.post.return_value=response
        with self.assertRaises(LLMError) as caught:self.client.group_chat('A','PRIVATE')
        self.assertEqual(caught.exception.failure_category,'read_timeout');self.assert_failure('read_timeout')
    def http_failure(self,status,cause):
        self.http.post.return_value=Response({'error':{'message':'PRIVATE sk-error-secret'}},status=status)
        with self.assertRaises(LLMError) as caught:self.client.group_chat('A','PRIVATE')
        self.assertEqual(caught.exception.code,'http_error');self.assertEqual(private_error(caught.exception),public_hint(cause))
        self.assertEqual(self.assert_failure(cause)['http_status'],status);self.http.post.assert_called_once()
    def test_model_or_endpoint_404(self):self.http_failure(404,'model_not_found')
    def test_rate_limit_429(self):self.http_failure(429,'rate_limit')
    def test_auth_401(self):self.http_failure(401,'authentication')
    def test_server_503(self):self.http_failure(503,'http_error')
    def test_invalid_json(self):
        self.http.post.return_value=Response(raw=b'{ PRIVATE')
        with self.assertRaises(LLMError):self.client.group_chat('A','PRIVATE')
        self.assert_failure('invalid_response')
    def test_invalid_tool_json(self):
        self.http.post.return_value=Response({'choices':[{'message':{'content':None,'tool_calls':[{'id':'call','function':{'name':'web_search','arguments':'PRIVATE'}}]},'finish_reason':'tool_calls'}]})
        with self.assertRaises(LLMError):self.client.group_chat('A','PRIVATE')
        self.assert_failure('invalid_response');self.search.search.assert_not_called()
    def test_deadline_expires_during_read(self):
        response=api_fixture.response('answer')
        def chunks(size):
            ACTIVE_RUN.get().budget.deadline=time.monotonic()-1
            yield b'{}'
        response.iter_content=chunks;self.http.post.return_value=response
        with self.assertRaises(LLMError) as caught:self.client.group_chat('A','PRIVATE')
        self.assertEqual(caught.exception.code,'budget_exceeded')
        self.assertEqual(self.assert_failure('total_budget')['remaining_budget']['time_ms'],0)
    def test_expired_deadline_wins_over_socket_timeout(self):
        clock=time.monotonic;offset=[0]
        def timeout(*a,**kw):
            offset[0]=1000
            raise requests.ReadTimeout('PRIVATE')
        self.http.post.side_effect=timeout
        with patch('genshin_assistant.ai.client.time.monotonic',side_effect=lambda:clock()+offset[0]):
            with self.assertRaises(LLMError):self.client.group_chat('A','PRIVATE')
        self.http.post.assert_called_once()
        self.assert_failure('total_budget')
    def test_input_budget_before_http(self):
        self.client.agent.limits=RunLimits(total_input_chars=1)
        with self.assertRaises(LLMError):self.client.group_chat('A','PRIVATE')
        self.assert_failure('context_budget');self.http.post.assert_not_called()
    def test_call_budget_before_http(self):
        self.client.agent.limits=RunLimits(model_calls=0)
        with self.assertRaises(LLMError):self.client.group_chat('A','PRIVATE')
        self.assert_failure('call_budget');self.http.post.assert_not_called()
    def test_slow_search_skips_model_and_history(self):
        self.client.configure({**self.client.config,'multi_agent_enabled':True})
        self.search.search.side_effect=SearchError('PRIVATE sk-error-secret','search_timeout')
        value=self.client.group_chat('A','联网搜索 PRIVATE')
        self.assertIn('搜索',value['text']);self.assertIn('超时',value['text']);self.assertFalse(value['commit_allowed'])
        self.assert_failure('tool_timeout','research','fallback');self.http.post.assert_not_called()
    def test_empty_search_records_insufficient_evidence(self):
        self.client.configure({**self.client.config,'multi_agent_enabled':True})
        self.search.search.return_value={'status':'empty','results':[]}
        self.client.group_chat('A','联网搜索 PRIVATE');self.assert_failure('tool_insufficient','research','fallback')
        self.http.post.assert_not_called()
    def test_slow_organizer_has_correct_stage_and_specific_hint(self):
        self.client.configure({**self.client.config,'multi_agent_enabled':True})
        self.http.post.side_effect=requests.ReadTimeout('PRIVATE')
        value=self.client.group_chat('A','联网搜索 PRIVATE')
        self.assertEqual(value['text'],public_hint('read_timeout'));self.assert_failure('read_timeout','organize','fallback')
        self.assertEqual(self.http.post.call_count,1)
    def test_fallback_429_maps_public_hint(self):
        self.client.configure({**self.client.config,'multi_agent_enabled':True})
        self.http.post.return_value=Response({},status=429)
        value=self.client.group_chat('A','解释 PRIVATE，不要联网')
        self.assertEqual(value['text'],public_hint('rate_limit'));self.assert_failure('rate_limit','answer','fallback')
    def test_validator_rejects_sensitive_failure_fields_and_old_version_requirement(self):
        self.http.post.side_effect=requests.ReadTimeout('PRIVATE')
        with self.assertRaises(LLMError):self.client.group_chat('A','PRIVATE')
        records=self.client.runs()['requests']['recent'];changed=copy.deepcopy(records)
        changed[0]['failures'][0]['message']='PRIVATE'
        with self.assertRaises(ValueError):checker().validate(changed)
        changed=copy.deepcopy(records);changed[0]['trace_version']='1.2';changed[0].pop('failures')
        self.assertTrue(checker().validate(changed)['valid'])
        with self.assertRaises(ValueError):checker().validate(changed,require_failures=True)
    def test_failure_retention_and_no_arbitrary_fields(self):
        store=TraceStore();trace=store.begin('desktop',owner_key('A'))
        for _ in range(20):trace.record_failure({'category':'PRIVATE','stage':'PRIVATE','http_status':'PRIVATE','message':'PRIVATE','remaining_budget':{'time_ms':'PRIVATE'}})
        trace.finish();row=store.snapshot()['recent'][-1]
        self.assertEqual(len(row['failures']),16);self.assertNotIn('PRIVATE',json.dumps(row));checker().validate([row])
    def test_send_failure_keeps_original_model_stage_and_adds_send_stage(self):
        store=TraceStore();trace=store.begin('desktop',owner_key('A'))
        trace.record_failure(failure_record('read_timeout','organize'));trace.fail('model_timeout')
        trace.fail('send_failed');trace.finish()
        value=store.snapshot()['recent'][-1]
        self.assertEqual([f['stage'] for f in value['failures']],['organize','send'])
        self.assertEqual(value['error_code'],'model_timeout');checker().validate([value])


class QueueFailureTests(unittest.TestCase):
    def setUp(self):bot_fixture.BotTests.setUp(self)
    def tearDown(self):bot_fixture.BotTests.tearDown(self)
    def test_expired_queued_request_does_not_execute_feature(self):
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',bot_fixture.event(text='帮助'))
        message=self.bot.jobs.get_nowait();message['received']=time.monotonic()-220
        with patch.object(self.bot.features,'ai') as call:self.bot.handle(message)
        call.assert_not_called();record=self.bot.features.llm.runs()['requests']['recent'][-1]
        self.assertEqual(record['failures'][-1]['category'],'queue_timeout')
        self.assertEqual(record['failures'][-1]['stage'],'queue');checker().validate([record],require_failures=True)
        self.assertIn('排队时间过长',str(self.bot.api.replies))


if __name__=='__main__':unittest.main()
