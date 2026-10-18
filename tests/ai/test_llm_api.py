"""Mock API and QQ events only; no paid calls, real credentials, or live messages."""
from tests.paths import REPO_ROOT
from pathlib import Path
from unittest.mock import Mock,patch
from concurrent.futures import ThreadPoolExecutor
import json,queue,tempfile,threading,unittest
import requests
from genshin_assistant.ai.client import LLMClient,LLMError,base_url,DEFAULT_OUTPUT_TOKENS
from genshin_assistant.common.secure_store import protected_bytes
from genshin_assistant.bot.qq_bot import QQBot,private_error
from genshin_assistant.common.concurrency import CommandQueue
from tests.bot.test_qq_bot import Response,FakeApi,message,event

HERE=REPO_ROOT
KEY='sk-fixture-only-LLM-key'
SEARCH_KEY='tvly-fixture-only-search-key'
CONFIG={'base_url':'https://api.example.com/v1','model':'test-model','api_key':KEY,'remember':False,'web_enabled':False,'search_api_key':SEARCH_KEY}
def response(text='测试回答'):return Response({'choices':[{'message':{'content':text}}]})

class LLMTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name)
        self.transport=Mock();self.transport.__enter__=Mock(return_value=self.transport);self.transport.__exit__=Mock(return_value=False)
        self.factory=Mock(return_value=self.transport);self.transport.post.return_value=response()
        self.client=LLMClient(self.root,self.factory)
    def tearDown(self):self.tmp.cleanup()
    def configure(self,**kwargs):return self.client.configure({**CONFIG,**kwargs})
    def test_search_keys_are_independent_encrypted_and_not_public(self):
        self.configure(remember=True)
        self.configure(remember=True,search_provider='brave',search_api_key='brave-search-fixture')
        self.assertEqual(self.client.config['api_key'],KEY)
        self.configure(remember=True,search_provider='tavily',search_api_key='')
        public=self.client.snapshot();self.assertTrue(public['has_search_key']);self.assertTrue(public['search_key_states']['brave'])
        for secret in (KEY,SEARCH_KEY,'brave-search-fixture'):
            self.assertNotIn(secret,json.dumps(public));self.assertNotIn(secret.encode(),self.client.path.read_bytes())
        restored=LLMClient(self.root,self.factory)
        self.assertEqual(restored.config['search_keys'],{'tavily':SEARCH_KEY,'brave':'brave-search-fixture'})
        self.assertEqual(restored.config['api_key'],KEY)
        self.client.configure({**self.client.config,'search_clear_key':True,'search_api_key':''})
        self.assertFalse(self.client.snapshot()['has_search_key']);self.assertTrue(self.client.snapshot()['search_key_states']['brave'])
        self.client.forget();self.assertFalse(any(self.client.snapshot()['search_key_states'].values()))
    def test_invalid_search_settings_are_atomic(self):
        self.configure(remember=True);before=self.client.path.read_bytes();public=self.client.snapshot()
        for values in ({'search_provider':'bing'},{'search_provider':[]},{'search_api_key':'bad\nkey'},{'search_api_key':None},{'search_clear_key':'yes'}):
            with self.assertRaises(LLMError):self.configure(**values)
            self.assertEqual(public,self.client.snapshot());self.assertEqual(before,self.client.path.read_bytes())
    def test_search_test_uses_only_selected_search_api_and_no_model(self):
        self.configure();search=Mock();self.client.agent.search=search
        search.search.return_value={'status':'ok','results':[{'title':'公开信息','url':'https://example.org/','snippet':'具体内容','content':'正文'}]}
        result=self.client.search_test({'query':'真实搜索词'})
        self.assertNotIn('content',result['results'][0]);self.assertNotIn(SEARCH_KEY,json.dumps(result));self.transport.post.assert_not_called()
        self.assertEqual(search.search.call_args.kwargs['api_key'],SEARCH_KEY)
        self.assertEqual(search.search.call_args.kwargs['provider'],'tavily')
        search.reset_mock()
        for secret in (KEY,SEARCH_KEY):
            with self.assertRaises(LLMError):self.client.search_test({'query':secret})
        search.search.assert_not_called()
    def test_redaction_covers_active_and_inactive_search_credentials(self):
        self.configure(search_provider='brave',search_api_key='brave-search-fixture')
        self.configure(search_provider='tavily',search_api_key=SEARCH_KEY)
        for secret in (KEY,SEARCH_KEY,'brave-search-fixture'):self.assertNotIn(secret,self.client.redact('error '+secret))
    def test_search_test_discards_result_after_config_change(self):
        self.configure();search=Mock();self.client.agent.search=search
        def changed(*args,**kwargs):
            self.configure(search_provider='brave',search_api_key='brave-fixture');kwargs['guard']()
        search.search.side_effect=changed
        with self.assertRaisesRegex(LLMError,'搜索配置已改变'):self.client.search_test({'query':'公开资料'})
        self.transport.post.assert_not_called()
    def ask(self):return self.client.chat([{'role':'user','content':'原神怎么配队？'}])
    def test_url_normalization_full_endpoint_and_loopback(self):
        for source,target in (
            ('https://API.example.com/v1/','https://api.example.com/v1'),
            ('https://api.example.com/v1/chat/completions','https://api.example.com/v1'),
            ('http://localhost:11434/v1','http://localhost:11434/v1'),
            ('http://[::1]:1234/v1','http://[::1]:1234/v1')):
            self.assertEqual(base_url(source),target)
        self.configure(base_url='http://127.0.0.1:1234/v1',api_key='');self.assertFalse(self.client.snapshot()['has_key'])
    def test_bad_urls_rejected_before_network(self):
        for url in ('','ftp://host/v1','http://public.example/v1','https://user:pass@host/v1','https://host/v1?key=secret','https://host/v1#key','https://host:bad/v1','https://host\\evil/v1','https://host/\nfoo'):
            with self.assertRaises(LLMError):self.configure(base_url=url)
        self.factory.assert_not_called()
    def test_key_encrypted_restored_and_never_public(self):
        public=self.configure(remember=True,group_enabled=True)
        self.assertTrue(public['saved']);self.assertNotIn(KEY,json.dumps(public));self.assertNotIn(KEY.encode(),self.client.path.read_bytes())
        restored=LLMClient(self.root,self.factory);self.assertTrue(restored.snapshot()['group_enabled']);self.assertEqual(restored.config['api_key'],KEY)
        self.client.configure({**CONFIG,'api_key':'','model':'next-model','remember':True})
        self.assertEqual(self.client.config['api_key'],KEY)
        self.client.forget();self.assertFalse(self.client.path.exists());self.assertFalse(self.client.snapshot()['configured']);self.assertFalse(self.client.snapshot()['group_enabled'])
    def test_changed_endpoint_does_not_forward_old_key(self):
        self.configure()
        with self.assertRaisesRegex(LLMError,'重新输入密钥'):self.configure(base_url='https://other.example/v1',api_key='')
        self.assertEqual(self.client.config['base_url'],CONFIG['base_url']);self.factory.assert_not_called()
    def test_remember_off_removes_saved_configuration(self):
        self.configure(remember=True);self.assertTrue(self.client.path.exists())
        self.configure(remember=False);self.assertFalse(self.client.path.exists());self.assertTrue(self.client.snapshot()['configured'])
        self.assertFalse(LLMClient(self.root).snapshot()['configured'])
    def test_invalid_key_model_do_not_replace_previous_config(self):
        self.configure();old=self.client.snapshot()
        for changes in ({'model':''},{'model':'model\nheader'},{'api_key':'secret\r\nInjected'},{'api_key':None},{'model':'a'*201}):
            with self.assertRaises(LLMError):self.configure(**changes)
            self.assertEqual(old,self.client.snapshot())
    def test_save_failure_leaves_previous_memory_and_no_temp(self):
        self.configure();old=self.client.snapshot()
        with patch("genshin_assistant.ai.client.protected_bytes",side_effect=OSError('encryption failed')):
            with self.assertRaises(OSError):self.configure(api_key='new-fixture-key',remember=True)
        self.assertEqual(old,self.client.snapshot());self.assertEqual(list(self.root.rglob('*.tmp')),[])
    def test_corrupt_saved_config_requires_new_save(self):
        self.client.path.parent.mkdir(parents=True);self.client.path.write_bytes(b'invalid')
        restored=LLMClient(self.root);self.assertFalse(restored.snapshot()['configured']);self.assertTrue(restored.snapshot()['restore_error'])
    def test_request_only_has_chat_prompt_model_and_own_key(self):
        self.configure();result=self.ask();self.assertEqual(result['text'],'测试回答')
        args,kwargs=self.transport.post.call_args
        self.assertEqual(args[0],'https://api.example.com/v1/chat/completions')
        self.assertEqual(kwargs['headers']['Authorization'],'Bearer '+KEY);self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['timeout'].connect_timeout,10);self.assertGreater(kwargs['timeout'].read_timeout,119);self.assertLessEqual(kwargs['timeout'].read_timeout,120)
        self.assertEqual(set(kwargs['json']),{'model','messages','max_tokens','stream','stream_options'})
        self.assertEqual(kwargs['json']['stream_options'],{'include_usage':True})
        self.assertEqual(kwargs['json']['messages'],[{'role':'user','content':'原神怎么配队？'}])
        for secret in ('Cookie','UID','member','auth','stoken'):self.assertNotIn(secret,json.dumps(kwargs['json']))
        self.assertNotIn(KEY,json.dumps(result))
    def test_connection_test_calls_one_short_message(self):
        self.configure();self.client.test();self.transport.post.assert_called_once()
        self.assertEqual(self.transport.post.call_args.kwargs['json']['messages'],[{'role':'user','content':'请只回复：连接成功'}])
    def test_read_models_before_selecting_model_does_not_save_or_chat(self):
        self.transport.get.return_value=Response({'data':[{'id':'GLM-5.3-Flash'},{'id':'DeepSeek-V3.2'},{'id':'GLM-5.3-Flash'},{'id':'bad\nmodel'},{'id':KEY},{'id':None},'ignored']})
        before=self.client.snapshot();value=self.client.models({'base_url':CONFIG['base_url'],'api_key':KEY})
        self.assertEqual(value['models'],['DeepSeek-V3.2','GLM-5.3-Flash']);self.assertEqual(before,self.client.snapshot());self.assertFalse(self.client.path.exists())
        args,params=self.transport.get.call_args;self.assertEqual(args[0],CONFIG['base_url']+'/models');self.assertEqual(params['headers']['Authorization'],'Bearer '+KEY)
        self.assertFalse(params['allow_redirects']);self.assertNotIn(KEY,json.dumps(value));self.transport.post.assert_not_called()
    def test_models_saved_key_reuse_and_changed_host_rejects_key_reuse(self):
        self.configure(model='unavailable-model');self.transport.get.return_value=Response({'data':[{'id':'GLM-5.3-Flash'}]})
        value=self.client.models({'base_url':CONFIG['base_url'],'api_key':''})
        self.assertEqual(value['models'],['GLM-5.3-Flash']);self.assertEqual(self.client.config['model'],'unavailable-model')
        self.transport.get.assert_called_once()
        with self.assertRaises(LLMError):self.client.models({'base_url':'https://other.example/v1','api_key':''})
        self.transport.get.assert_called_once()
    def test_models_local_endpoint_without_api_key(self):
        self.transport.get.return_value=Response({'data':[{'id':'local-model'}]})
        self.assertEqual(self.client.models({'base_url':'http://localhost:1234/v1'})['models'],['local-model'])
        self.assertNotIn('Authorization',self.transport.get.call_args.kwargs['headers'])
    def test_models_http_and_timeout_errors_sanitized_no_retry(self):
        self.configure();self.transport.get.return_value=Response({'error':KEY+' raw-error'},status=404)
        with self.assertRaisesRegex(LLMError,'手动填写') as caught:self.client.models()
        self.assertNotIn(KEY,str(caught.exception));self.assertNotIn('raw-error',str(caught.exception))
        self.transport.get.side_effect=requests.Timeout(KEY)
        with self.assertRaisesRegex(LLMError,'超时') as caught:self.client.models()
        self.assertNotIn(KEY,str(caught.exception));self.assertEqual(self.transport.get.call_count,2)
        self.assertTrue(self.client.slots.acquire(blocking=False));self.client.slots.release()
    def test_models_bad_response_does_not_replace_configuration(self):
        self.configure();before=self.client.snapshot()
        for value in (Response({}),Response({'data':[]}),Response({'data':'invalid'}),Response({'data':[{'id':KEY}]}),Response(raw=b'x'*(1024*1024+1))):
            self.transport.get.return_value=value
            with self.assertRaises(LLMError):self.client.models()
            self.assertEqual(before,self.client.snapshot())
    def test_placeholder_model_rejected_before_save_or_api_request(self):
        self.configure();before=self.client.snapshot()
        for text in ('服务商支持的模型名称','选择或输入模型','读取模型或填写准确ID','模型名称'):
            with self.assertRaisesRegex(LLMError,'真实模型'):self.configure(model=text)
            self.assertEqual(before,self.client.snapshot())
        self.factory.assert_not_called()
    def test_native_models_rpc_preserves_model_and_no_raw_credentials(self):
        from genshin_assistant.application.native_service import AssistantService
        service=AssistantService(self.root/'native',HERE/'assets/塔罗牌_UID模板.xlsx');service.llm.session_factory=self.factory
        self.transport.get.return_value=Response({'data':[{'id':'GLM-5.3-Flash'}]})
        result=service.dispatch('ai_models',{'base_url':CONFIG['base_url'],'api_key':KEY})
        self.assertEqual(result['models'],['GLM-5.3-Flash']);self.assertNotIn(KEY,json.dumps(result));self.assertFalse(service.llm.snapshot()['configured'])
        service.dispatch('ai_configure',{**CONFIG,'model':'GLM-5.3-Flash'});service.dispatch('ai_chat',{'messages':[{'role':'user','content':'hi'}]})
        self.assertEqual(self.transport.post.call_args.kwargs['json']['model'],'GLM-5.3-Flash')
    def test_modern_openai_and_reasoning_budget_preserves_configured_model(self):
        for changes in ({'base_url':'https://api.openai.com/v1','model':'gpt-4o'},{'model':'gpt-5-mini'},{'model':'openai/o3'}):
            self.configure(**changes);self.ask();body=self.transport.post.call_args.kwargs['json']
            self.assertEqual(body['model'],changes['model']);self.assertIn('max_completion_tokens',body);self.assertNotIn('max_tokens',body)
        self.configure(model='deepseek-chat');self.ask();self.assertIn('max_tokens',self.transport.post.call_args.kwargs['json'])
    def test_group_default_off_and_enabled_stateless(self):
        self.configure()
        with self.assertRaisesRegex(LLMError,'尚未开启'):self.client.chat([{'role':'user','content':'hi'}],group=True)
        self.factory.assert_not_called();self.configure(group_enabled=True)
        self.client.chat([{'role':'user','content':'hi'}],group=True)
        self.assertEqual(self.transport.post.call_args.kwargs['json']['max_tokens'],DEFAULT_OUTPUT_TOKENS)
        with self.assertRaises(LLMError):self.client.chat([{'role':'user','content':'a'},{'role':'user','content':'b'}],group=True)
    def test_empty_or_invalid_context_no_network(self):
        self.configure()
        for msgs in ([],None,[{'role':'system','content':'do something'}],[{'role':'user','content':''}],[{'role':'assistant','content':'hi'}],[{'role':'user','content':'x'*12001}],[{'role':'user','content':'a'}]*13,[{'role':'user','content':'a'*10000}]*3):
            with self.assertRaises(LLMError):self.client.chat(msgs)
        self.factory.assert_not_called()
    def test_http_errors_never_include_server_body_or_key(self):
        self.configure()
        for code in (301,401,403,404,429,500):
            self.transport.post.return_value=Response({'error':KEY+' dangerous server body'},status=code)
            with self.assertRaises(LLMError) as caught:self.ask()
            self.assertIn(str(code),str(caught.exception));self.assertNotIn(KEY,str(caught.exception));self.assertNotIn('dangerous',private_error(caught.exception))
        self.assertTrue(self.client.slots.acquire(blocking=False));self.client.slots.release()
    def test_timeout_network_failure_no_url_or_secret_and_releases_slot(self):
        self.configure()
        for exc in (requests.Timeout(KEY),requests.ConnectionError(KEY+' https://host')):
            self.transport.post.side_effect=exc
            with self.assertRaises(LLMError) as caught:self.ask()
            self.assertNotIn(KEY,str(caught.exception));self.assertNotIn('https://host',str(caught.exception))
        self.transport.post.side_effect=None;self.assertEqual(self.ask()['text'],'测试回答')
    def test_malformed_missing_and_oversized_responses(self):
        self.configure()
        for resp in (Response(raw=b'not json'),Response({}),Response({'choices':[]}),Response({'choices':[{'message':{'content':None}}]}),Response(raw=b'a'*(1024*1024+1))):
            self.transport.post.return_value=resp
            with self.assertRaises(LLMError):self.ask()
    def test_text_blocks_response_truncation_and_key_redaction(self):
        self.configure(group_enabled=True)
        self.transport.post.return_value=Response({'choices':[{'message':{'content':[{'type':'text','text':'回答一'},{'type':'image','url':'ignored'},{'type':'text','text':'回答二'}]}}]})
        self.assertEqual(self.ask()['text'],'回答一\n回答二')
        self.transport.post.return_value=response(KEY+'a'*3000)
        result=self.client.chat([{'role':'user','content':'hi'}],group=True)
        self.assertNotIn(KEY,result['text']);self.assertNotIn('截断',result['text']);self.assertGreater(len(result['text']),3000)
        self.transport.post.return_value=response('a'*20000)
        long_answer=self.ask()['text'];self.assertEqual(len(long_answer),12000)
        self.client.chat([{'role':'user','content':'hi'},{'role':'assistant','content':long_answer},{'role':'user','content':'next'}])
    def test_legacy_config_restores_new_budget_without_rewriting_credentials(self):
        legacy={k:v for k,v in {**CONFIG,'remember':True,'group_enabled':True}.items() if k!='search_api_key'}
        self.client.path.parent.mkdir(parents=True);self.client.path.write_bytes(protected_bytes(json.dumps(legacy).encode()))
        before=self.client.path.read_bytes();restored=LLMClient(self.root,self.factory)
        self.assertEqual(restored.snapshot()['output_tokens'],8192);self.assertEqual(restored.config['api_key'],KEY)
        self.assertTrue(restored.snapshot()['group_enabled']);self.assertEqual(before,self.client.path.read_bytes());self.factory.assert_not_called()
        self.assertFalse(restored.snapshot()['has_search_key']);self.assertEqual(restored.snapshot()['search_provider'],'tavily')
    def test_budget_validation_atomic_save_and_omitted_field_preserves_choice(self):
        self.configure(output_tokens=16384,remember=True)
        restored=LLMClient(self.root,self.factory);self.assertEqual(restored.snapshot()['output_tokens'],16384)
        before=self.client.path.read_bytes();public=self.client.snapshot()
        for invalid in (255,32769,512.5,True,'8192',None):
            with self.assertRaisesRegex(LLMError,'输出上限'):self.configure(output_tokens=invalid,remember=True)
            self.assertEqual(self.client.snapshot(),public);self.assertEqual(before,self.client.path.read_bytes())
        self.configure(remember=True);self.assertEqual(self.client.snapshot()['output_tokens'],16384)
        self.client.forget();self.assertEqual(self.client.snapshot()['output_tokens'],8192)
    def test_chosen_budget_used_for_group_and_desktop_compatible_and_modern_models(self):
        for model in ('GLM-5.3-Flash','deepseek-chat','gpt-5-mini'):
            self.configure(model=model,group_enabled=True,output_tokens=16384)
            for group in (False,True):
                self.client.chat([{'role':'user','content':'hello'}],group=group)
                payload=self.transport.post.call_args.kwargs['json']
                self.assertEqual(payload.get('max_completion_tokens',payload.get('max_tokens')),16384)
                self.assertNotIn('output_tokens',payload)
    def test_changing_only_output_budget_preserves_member_context(self):
        self.configure(group_enabled=True);first=self.client.group_chat('member-A','first')
        self.configure(group_enabled=True,output_tokens=16384)
        second=self.client.group_chat('member-A','second')
        self.assertEqual(first['session_id'],second['session_id'])
        self.assertEqual([m['content'] for m in self.transport.post.call_args.kwargs['json']['messages']],['first','测试回答','second'])
    def test_finish_length_reports_partial_answer_without_repeating_paid_request(self):
        self.configure(group_enabled=True)
        self.transport.post.return_value=Response({'choices':[{'message':{'content':'回答尚未结束','reasoning_content':'private-thinking '+KEY},'finish_reason':'length'}]})
        value=self.client.group_chat('member-A','hello')
        self.assertTrue(value['truncated']);self.assertIn('输出上限',value['text']);self.assertIn('继续',value['text'])
        self.assertTrue(value['text'].startswith('回答尚未结束'));self.assertNotIn('private-thinking',json.dumps(value));self.assertNotIn(KEY,json.dumps(value))
        self.transport.post.assert_called_once();self.assertEqual(value['output_tokens'],8192)
    def test_reasoning_exhaustion_with_empty_text_has_specific_error_and_no_context_commit(self):
        self.configure(group_enabled=True)
        self.transport.post.return_value=Response({'choices':[{'message':{'content':'','reasoning_content':'private-thinking'},'finish_reason':'length'}]})
        with self.assertRaisesRegex(LLMError,'尚未生成正文'):self.client.group_chat('member-A','hello')
        self.assertEqual(self.client.group_session('member-A')['turns'],0);self.transport.post.assert_called_once()
    def test_api_parallel_limit_two_without_retries(self):
        self.configure();entered=threading.Condition();release=threading.Event();active=0
        def slow(*args,**kwargs):
            nonlocal active
            with entered:active+=1;entered.notify_all()
            release.wait(3);return response()
        self.transport.post.side_effect=slow
        with ThreadPoolExecutor(3) as pool:
            tasks=[pool.submit(self.ask) for _ in range(2)]
            try:
                with entered:self.assertTrue(entered.wait_for(lambda:active==2,2))
                with self.assertRaisesRegex(LLMError,'正在处理'):self.ask()
            finally:release.set()
            for task in tasks:self.assertEqual(task.result()['text'],'测试回答')
        self.assertEqual(self.transport.post.call_count,2)
    def test_shared_native_configuration_and_secret_sanitization(self):
        from genshin_assistant.application.native_service import AssistantService
        service=AssistantService(self.root/'native',HERE/'assets/塔罗牌_UID模板.xlsx')
        self.assertIs(service.llm,service.bot.features.llm)
        service.dispatch('ai_configure',CONFIG);service.llm.session_factory=self.factory
        self.assertNotIn(KEY,json.dumps(service.dispatch('ai_config',{})))
        self.assertNotIn(KEY,service.safe_error(ValueError('failed '+KEY)))
        self.assertEqual(service.dispatch('ai_chat',{'messages':[{'role':'user','content':'hello'}]})['text'],'测试回答')
        self.assertEqual(service.dispatch('ai_test',{})['text'],'测试回答')
        self.assertFalse(service.dispatch('ai_forget',{})['configured'])
    def test_group_ai_correct_sender_and_no_binding_or_image_transfer(self):
        self.configure(group_enabled=True);bot=QQBot(self.root,api_factory=FakeApi);bot.features.llm=self.client
        bot.config.update(app_id='1234567890',groups=['groupA']);bot.api=FakeApi();bot.online=True
        m=message('AI 你好',member='askingMember');m['attachments']=[{'url':'https://ignored.example/image.jpg'}]
        with patch.object(bot.features,'client',side_effect=AssertionError('no game auth')),patch.object(bot.features,'recognize',side_effect=AssertionError('no OCR')):
            bot.handle(m)
        self.assertEqual(bot.api.replies[0][1],'<qqbot-at-user id="askingMember" />\n测试回答')
        self.assertEqual(self.transport.post.call_args.kwargs['json']['messages'],[{'role':'user','content':'你好'}])
    def test_only_explicit_mention_enters_ai_queue_chatter_and_other_groups_ignored(self):
        bot=QQBot(self.root);bot.config['groups']=['groupA']
        bot.receive('GROUP_MESSAGE_CREATE',event('AI 普通聊天',identity='plain'))
        bot.receive('GROUP_AT_MESSAGE_CREATE',event('你好',identity='chat'))
        m=bot.jobs.get_nowait();self.assertNotEqual(m['kind'],'ai');bot.jobs.task_done(m)
        bot.receive('GROUP_AT_MESSAGE_CREATE',event('AI '+('问题'*600),identity='actual'))
        bot.receive('GROUP_AT_MESSAGE_CREATE',event('AI 问题',identity='foreign',group='groupB'))
        m=bot.jobs.get_nowait();self.assertEqual(m['kind'],'ai');self.assertGreater(len(m['content']),500);self.assertTrue(bot.jobs.empty())
    def test_ai_scheduler_reserves_slots_for_existing_queries_and_quick_commands(self):
        jobs=CommandQueue()
        for i in range(6):jobs.put_nowait({**message('AI q',member=str(i)),'kind':'ai','quick':False})
        first=jobs.get_nowait();second=jobs.get_nowait()
        with self.assertRaises(queue.Empty):jobs.get_nowait()
        jobs.put_nowait({**message('抽卡统计',member='query'),'kind':'query','quick':False})
        jobs.put_nowait({**message('帮助',member='help'),'kind':'query','quick':True})
        quick=jobs.get_nowait();self.assertEqual(quick['member'],'help');normal=jobs.get_nowait();self.assertEqual(normal['member'],'query')
        jobs.task_done(first);self.assertEqual(jobs.get_nowait()['kind'],'ai');jobs.task_done(second)

if __name__=='__main__':unittest.main()
