"""Real graph with TypeSafe/ZZZ-shaped fakes; no live Jev calls or credentials."""
from concurrent.futures import ThreadPoolExecutor
import copy,json,threading,unittest
from unittest.mock import patch
from requests import Request,ReadTimeout
from genshin_assistant.ai.client import LLMClient,LLMError
from genshin_assistant.ai.jev import CRITERIA,decision
from genshin_assistant.ai.journal import validate
from genshin_assistant.ai.pipeline import StageOutputError
from genshin_assistant.ai.context import ACTIVE_RUN
import tests.ai.test_agent_harness as fixture
import tests.ai.test_llm_api as api
from tests.ai.test_agent_pipeline import intent
from tests.bot.test_qq_bot import Response

JEV_KEY='fixture-jev-secret'
def jev(label='answer',confidence=.95,*,counts=True):
    body={'answers':{'intent':{'type':'choice','choice':label,'confidence':confidence,
          'probabilities':{k:1.0 if k==label else 0.0 for k in CRITERIA}}},'model':'jev-latest'}
    if counts:body['usage']={'input_tokens':50,'output_tokens':6}
    return Response(body)


class JevIntentTests(unittest.TestCase):
    def setUp(self):
        fixture.HarnessTests.setUp(self)
        self.client.configure({**self.client.config,'multi_agent_enabled':True,'intent_provider':'jev','jev_api_key':JEV_KEY,'intent_model':'previous-intent'})
        self.http.post.side_effect=[jev(),api.response('draft'),api.response('organized')]
    def tearDown(self):fixture.HarnessTests.tearDown(self)
    def record(self):
        row=self.client.runs()['requests']['recent'][-1];validate([row],True,True,True)
        for secret in (JEV_KEY,api.KEY,'PRIVATE'):self.assertNotIn(secret,json.dumps(row))
        self.assertFalse(self.client.runs()['active']);return row
    def test_jev_uses_zzz_systemone_and_main_models_keep_original_endpoint_and_key(self):
        result=self.client.group_chat('A','解释 PRIVATE 原理')
        calls=self.http.post.call_args_list;self.assertEqual(calls[0].args[0],'https://api.zhizengzeng.com/v1/systemone')
        options=calls[0].kwargs
        request=options['auth'](Request('POST',calls[0].args[0],headers={'Cookie':'cookie','Authorization':'wrong'}).prepare())
        self.assertEqual(request.headers['Authorization'],'Bearer '+JEV_KEY);self.assertNotIn('Cookie',request.headers)
        self.assertFalse(options['allow_redirects']);self.assertEqual(options['json']['model'],'jev-latest')
        self.assertEqual(set(options['json']),{'state','model','questions'})
        self.assertEqual(set(options['json']['questions']['intent']['criteria']),set(CRITERIA))
        self.assertNotIn(api.KEY,json.dumps(options['json']))
        for call in calls[1:]:
            self.assertEqual(call.args[0],self.client.config['base_url']+'/chat/completions')
            self.assertEqual(call.kwargs['headers']['Authorization'],'Bearer '+api.KEY)
            self.assertNotIn(JEV_KEY,json.dumps(call.kwargs['json']))
        row=self.record();self.assertEqual(result['model_calls'],3)
        first=row['usage']['calls'][0];self.assertEqual(first['stage'],'intent');self.assertEqual(first['total_tokens'],56)
        self.assertEqual(first['usage_status'],'reported');self.assertIn('jev_intent',[e['kind'] for e in row['events']])
    def test_switch_back_uses_previous_intent_model_and_preserves_jev_key(self):
        self.client.configure({**self.client.config,'intent_provider':'chat'})
        self.http.post.side_effect=[intent('answer'),api.response('draft'),api.response('organized')]
        self.client.group_chat('A','解释 PRIVATE 原理')
        self.assertEqual(self.http.post.call_args_list[0].kwargs['json']['model'],'previous-intent')
        self.assertNotIn('jev_intent',[e['kind'] for e in self.record()['events']]);self.assertTrue(self.client.snapshot()['has_jev_key'])
    def test_chat_and_explicit_search_keep_rule_shortcuts(self):
        self.http.post.side_effect=None;self.http.post.return_value=api.response('normal')
        self.client.group_chat('A','你好');self.client.group_chat('B','联网搜索 PRIVATE')
        self.assertEqual(self.http.post.call_count,2)
        self.assertFalse(any(c.args[0].endswith('systemone') for c in self.http.post.call_args_list));self.record()
    def test_disabled_pipeline_does_not_use_jev(self):
        self.client.configure({**self.client.config,'multi_agent_enabled':False})
        self.http.post.side_effect=None;self.http.post.return_value=api.response('normal')
        self.client.group_chat('A','解释 PRIVATE 原理');self.http.post.assert_called_once()
        self.assertTrue(self.http.post.call_args.args[0].endswith('/chat/completions'));self.record()
    def test_jev_research_decision_searches_once_then_organizes(self):
        self.http.post.side_effect=[jev('research'),api.response('organized')]
        result=self.client.group_chat('A','比较 PRIVATE 方案的优缺点')
        self.search.search.assert_called_once();self.assertEqual(result['intent'],'research')
        self.assertEqual(self.record()['usage']['model_calls'],2)
    def test_business_classification_never_executes_account_mutations(self):
        self.http.post.side_effect=[jev('business')]
        result=self.client.group_chat('A','分析 PRIVATE 业务诉求')
        self.assertIn('明确群指令',result['text']);self.search.search.assert_not_called();self.http.post.assert_called_once();self.record()
    def test_malformed_or_low_confidence_result_falls_back_to_bounded_answer(self):
        for response in (Response({'answers':{}}),jev(confidence=.1)):
            with self.subTest(response=response.data):
                self.http.post.reset_mock();self.http.post.side_effect=[response,api.response('draft'),api.response('organized')]
                result=self.client.group_chat('A','解释 PRIVATE 原理')
                self.assertEqual(result['intent'],'answer');self.assertEqual(result['model_calls'],3);self.record()
    def test_authentication_failure_falls_back_without_repeating_classifier(self):
        self.http.post.side_effect=[Response({'error':'PRIVATE'},401),api.response('draft'),api.response('organized')]
        result=self.client.group_chat('A','解释 PRIVATE 原理')
        self.assertEqual(result['intent'],'answer');row=self.record()
        self.assertEqual(row['failures'][0]['category'],'authentication');self.assertEqual(row['failures'][0]['http_status'],401)
        self.assertEqual(sum(c.args[0].endswith('/systemone') for c in self.http.post.call_args_list),1)
    def test_read_timeout_falls_back_without_retry(self):
        self.http.post.side_effect=[ReadTimeout('PRIVATE '+JEV_KEY),api.response('draft'),api.response('organized')]
        self.client.group_chat('A','解释 PRIVATE 原理');row=self.record()
        self.assertEqual(row['failures'][0]['category'],'read_timeout')
        self.assertEqual(sum(e['kind']=='retry_started' for e in row['events']),0)
    def test_429_falls_back_without_repeating_classifier(self):
        rate=Response({},429);rate.headers={'Retry-After':'0'}
        self.http.post.side_effect=[rate,api.response('draft'),api.response('organized')]
        result=self.client.group_chat('A','解释 PRIVATE 原理');row=self.record()
        self.assertEqual(result['model_calls'],3)
        self.assertEqual(row['failures'][0]['category'],'rate_limit')
        self.assertEqual(row['failures'][0]['http_status'],429)
        self.assertEqual(sum(c.args[0].endswith('/systemone') for c in self.http.post.call_args_list),1)
        self.assertEqual([c['stage'] for c in row['usage']['calls']],['intent','answer','organize'])
    def test_context_contains_only_current_owners_bounded_text_history(self):
        self.http.post.side_effect=None;self.http.post.return_value=api.response('first answer')
        self.client.group_chat('A','记住甲的暗号青竹');self.client.group_chat('B','记住乙的暗号白帆')
        self.http.post.reset_mock();self.http.post.side_effect=[jev(),api.response('draft'),api.response('organized')]
        self.client.group_chat('A','解释这个 PRIVATE 原理')
        state=self.http.post.call_args_list[0].kwargs['json']['state']
        self.assertIn('记住甲的暗号青竹',state);self.assertNotIn('记住乙的暗号白帆',state);self.assertNotIn('data:image',state);self.record()
    def test_cancel_or_config_change_during_jev_never_sends_main_model(self):
        for change in ('cancel','config'):
            with self.subTest(change=change):
                def answer(*args,**kwargs):
                    if change=='cancel':self.client.cancel_group('A')
                    else:self.client.configure({**self.client.config,'intent_provider':'chat'})
                    return jev()
                self.http.post.reset_mock();self.http.post.side_effect=answer
                with self.assertRaises(LLMError):self.client.group_chat('A','解释 PRIVATE 原理')
                self.http.post.assert_called_once();self.record()
    def test_encrypted_restart_and_blank_key_preserve_switch_and_credential(self):
        self.client.configure({**self.client.config,'remember':True})
        config=self.client.snapshot();self.assertNotIn(JEV_KEY,json.dumps(config));self.assertNotIn(JEV_KEY.encode(),self.client.path.read_bytes())
        fresh=LLMClient(self.root);self.assertEqual(fresh.snapshot()['intent_provider'],'jev')
        self.assertTrue(fresh.snapshot()['has_jev_key'])
        fresh.configure({**fresh.config,'jev_api_key':''});self.assertEqual(fresh.config['jev_api_key'],JEV_KEY)
        self.assertEqual(fresh.redact(JEV_KEY),'[密钥已隐藏]')
    def test_clear_key_requires_switching_back_and_never_changes_main_key(self):
        self.client.configure({**self.client.config,'intent_provider':'chat','jev_clear_key':True})
        self.assertFalse(self.client.snapshot()['has_jev_key']);self.assertEqual(self.client.config['api_key'],api.KEY)
    def test_missing_key_invalid_switch_and_host_change_are_atomic(self):
        before=copy.deepcopy(self.client.config)
        for changes in ({'intent_provider':'bad'},{'intent_provider':[]},{'jev_clear_key':True},{'jev_api_key':'bad\nkey'},{'jev_base_url':'https://other.example/v1','jev_api_key':''},{'jev_base_url':'http://remote.example/v1'}):
            with self.subTest(changes=changes):
                with self.assertRaises(LLMError):self.client.configure({**before,**changes})
                self.assertEqual(self.client.config,before)
        self.http.post.assert_not_called()
    def test_root_v1_and_full_endpoint_normalize_without_double_v1(self):
        for endpoint in ('https://api.zhizengzeng.com','https://api.zhizengzeng.com/v1/','https://api.zhizengzeng.com/v1/systemone'):
            result=self.client.configure({**self.client.config,'jev_base_url':endpoint,'jev_api_key':''})
            self.assertEqual(result['jev_base_url'],'https://api.zhizengzeng.com/v1');self.assertTrue(result['has_jev_key'])
    def test_invalid_probabilities_cannot_control_routing(self):
        for bad in ('unknown','nan','missing','wrong_choice'):
            body=jev().data
            if bad=='unknown':body['answers']['intent']['choice']='run_shell'
            elif bad=='nan':body['answers']['intent']['confidence']=float('nan')
            elif bad=='missing':body['answers']['intent']['probabilities'].pop('chat')
            else:body['answers']['intent']['choice']='research'
            with self.subTest(bad=bad),self.assertRaises(StageOutputError):decision(body)


if __name__=='__main__':unittest.main()
