"""Stream assembly and real model transport with local fixtures, no paid requests."""
import json,unittest,requests
from genshin_assistant.ai.stream import ChatStream,StreamError
from genshin_assistant.ai.client import LLMClient,LLMError
from tests.bot.test_qq_bot import Response
import tests.ai.test_llm_api as fixture
import tests.ai.test_agent_harness as harness_fixture

def event(delta=None,finish=None,usage=None):
    body={'choices':[{'index':0,'delta':delta or {},'finish_reason':finish}]}
    if usage:body['usage']=usage
    return ('data: '+json.dumps(body,ensure_ascii=False)+'\n\n').encode('utf-8')

class StreamTests(unittest.TestCase):
    def parse(self,raw,size=3):
        reader=ChatStream()
        for i in range(0,len(raw),size):reader.feed(raw[i:i+size])
        return reader.result()
    def test_unicode_fragments_and_private_reasoning(self):
        raw=b': heartbeat\n\n'+event({'reasoning_content':'PRIVATE THINK'})+event({'content':'中文第一段'})+event({'content':'，第二段。'},'stop')+b'data: [DONE]\n\n'
        result=self.parse(raw)
        self.assertEqual(result['choices'][0]['message']['content'],'中文第一段，第二段。');self.assertNotIn('PRIVATE',json.dumps(result))
    def test_tool_arguments_only_assembled_after_completion(self):
        raw=event({'tool_calls':[{'index':0,'id':'call_1','type':'function','function':{'name':'web_','arguments':'{"query":'}}]})
        raw+=event({'tool_calls':[{'index':0,'function':{'name':'search','arguments':'"公开资料"}'}}]},'tool_calls')+b'data: [DONE]\n\n'
        call=self.parse(raw)['choices'][0]['message']['tool_calls'][0]
        self.assertEqual(call['function']['name'],'web_search');self.assertEqual(json.loads(call['function']['arguments']),{'query':'公开资料'})
    def test_actual_usage_is_preserved_without_estimation(self):
        usage={'prompt_tokens':2,'completion_tokens':3,'total_tokens':5}
        raw=event({'content':'answer'},'stop')+('data: '+json.dumps({'choices':[],'usage':usage})+'\n\n').encode()+b'data: [DONE]\n\n'
        self.assertEqual(self.parse(raw)['usage'],usage)
    def test_plain_json_compatibility_when_server_ignores_stream(self):
        data={'choices':[{'message':{'content':'answer'},'finish_reason':'stop'}]}
        self.assertEqual(self.parse(json.dumps(data).encode()),data)
    def test_disconnected_stream_cannot_become_a_completed_answer(self):
        with self.assertRaises(StreamError):self.parse(event({'content':'partial'}))
    def test_server_error_or_abort_is_not_returned_as_an_answer(self):
        for raw in (b'data: {"error":{"message":"PRIVATE"}}\n\n',event({'content':'partial'},'aborted'),b'data: not-json\n\n'):
            with self.assertRaises(StreamError):self.parse(raw)
    def test_end_marker_without_finish_reason_and_crlf(self):
        raw=(event({'content':'answer'})+b'data: [DONE]\n\n').replace(b'\n',b'\r\n')
        self.assertEqual(self.parse(raw)['choices'][0]['message']['content'],'answer')
    def test_only_usage_can_follow_finished_content(self):
        with self.assertRaises(StreamError):self.parse(event({'content':'answer'},'stop')+event({'content':'injected'}))
    def test_bounds_on_tool_index_arguments_and_stream_bytes(self):
        for raw in (event({'tool_calls':[{'index':4}]}),event({'tool_calls':[{'index':0,'function':{'arguments':'x'*2001}}]}),b'x'*(1024*1024+1)):
            with self.assertRaises(StreamError):self.parse(raw,size=8192)
    def test_sse_metadata_overhead_does_not_cut_off_normal_text(self):
        reader=ChatStream()
        packet=('data: '+json.dumps({'model':'provider-specific-model-metadata'*10,
                'choices':[{'index':0,'delta':{'content':'word '},'finish_reason':None}]})+'\n\n').encode()
        for _ in range(4000):reader.feed(packet)
        self.assertGreater(reader.total,1024*1024)
        reader.feed(event({},'stop')+b'data: [DONE]\n\n')
        self.assertEqual(reader.result()['choices'][0]['message']['content'],'word '*4000)
    def test_sse_retained_text_and_unterminated_frame_remain_bounded(self):
        with self.assertRaises(StreamError):
            self.parse(event({'content':'x'*262145}),size=8192)
        with self.assertRaises(StreamError):
            self.parse(b'data: '+b'x'*(1024*1024+1),size=8192)

class TransportTests(unittest.TestCase):
    def setUp(self):harness_fixture.HarnessTests.setUp(self)
    def tearDown(self):harness_fixture.HarnessTests.tearDown(self)
    def test_streamed_answer_and_usage_reach_actual_graph(self):
        raw=event({'content':'完整回答'},'stop',{'prompt_tokens':2,'completion_tokens':3,'total_tokens':5})+b'data: [DONE]\n\n'
        self.http.post.return_value=Response(raw=raw)
        self.client.configure({**fixture.CONFIG,'group_enabled':True,'web_enabled':False})
        result=self.client.group_chat('A','你好')
        self.assertEqual(result['text'],'完整回答');self.assertEqual(result['reported_tokens'],5)
        self.assertTrue(self.http.post.call_args.kwargs['json']['stream'])
        self.assertTrue(any(e['kind']=='first_content' for e in self.client.runs()['recent'][-1]['events']))
    def test_partial_stream_never_commits_or_exposes_draft(self):
        self.http.post.return_value=Response(raw=event({'content':'PRIVATE PARTIAL'}))
        with self.assertRaises(LLMError) as caught:self.client.group_chat('A','你好')
        self.assertNotIn('PRIVATE',str(caught.exception));self.assertEqual(self.client.group_session('A')['turns'],0)
    def test_fast_mode_parameters_match_only_supported_model_families(self):
        for model,expected in (('DeepSeek-V4-Flash-0731',{'thinking':{'type':'disabled'}}),('deepseek-flash',{'thinking':{'type':'disabled'}}),('GLM-5.3-Flash',{'reasoning_effort':'low'}),('test-model',{})):
            self.client.configure({**fixture.CONFIG,'model':model,'fast_mode':True})
            self.http.post.return_value=fixture.response('answer');self.client.test()
            body=self.http.post.call_args.kwargs['json']
            self.assertEqual({k:body[k] for k in ('thinking','reasoning_effort') if k in body},expected)
    def test_legacy_and_fast_modes_can_be_disabled_without_retries(self):
        self.client.configure({**fixture.CONFIG,'model':'DeepSeek-V4-Flash','stream_enabled':False,'fast_mode':False,'remember':True})
        self.http.post.return_value=fixture.response('answer');self.client.test()
        body=self.http.post.call_args.kwargs['json'];self.assertFalse(body['stream']);self.assertNotIn('thinking',body)
        restored=LLMClient(self.root);self.assertFalse(restored.snapshot()['stream_enabled']);self.assertFalse(restored.snapshot()['fast_mode'])
    def test_unsupported_fast_parameter_returns_error_without_resubmission(self):
        self.client.configure({**fixture.CONFIG,'model':'DeepSeek-V4-Flash'})
        self.http.post.return_value=Response({},status=400)
        with self.assertRaises(LLMError):self.client.test()
        self.http.post.assert_called_once()

if __name__=='__main__':unittest.main()
