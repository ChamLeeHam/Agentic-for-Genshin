"""Conversation isolation, retention, failure atomicity and concurrent simulated QQ commands."""
from tests.paths import REPO_ROOT
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock,patch
import copy,json,queue,tempfile,threading,unittest
from genshin_assistant.ai.sessions import Conversations
from genshin_assistant.ai.client import LLMClient,LLMError
from genshin_assistant.bot.qq_bot import QQBot,key_for
from tests.ai.test_llm_api import CONFIG,KEY,response
from tests.bot.test_qq_bot import FakeApi,message,event

HERE=REPO_ROOT

class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        def ask(messages):
            self.calls.append(copy.deepcopy(messages));return {'text':'回答：'+messages[-1]['content'],'model':'mock'}
        self.store=Conversations(ask)
    def test_members_and_groups_have_distinct_ids_and_private_context(self):
        a=key_for('123456','groupA','memberA');b=key_for('123456','groupA','memberB');other=key_for('123456','groupB','memberA')
        one=self.store.converse(a,'我叫甲');two=self.store.converse(b,'我叫乙');three=self.store.converse(other,'另一群')
        again=self.store.converse(a,'我叫什么？')
        self.assertEqual(one['session_id'],again['session_id']);self.assertEqual(len({one['session_id'],two['session_id'],three['session_id']}),3)
        self.assertEqual([m['content'] for m in self.calls[-1]],['我叫甲','回答：我叫甲','我叫什么？'])
        self.assertNotIn('我叫乙',json.dumps(self.calls[-1],ensure_ascii=False));self.assertNotIn(a,json.dumps(self.calls[-1]))
    def test_reset_creates_new_id_and_only_removes_own_context(self):
        a=self.store.converse('a','old-A');b=self.store.converse('b','old-B')
        fresh=self.store.info('a',reset=True);self.assertNotEqual(fresh['session_id'],a['session_id']);self.assertEqual(fresh['turns'],0)
        self.assertEqual(self.store.info('b')['session_id'],b['session_id']);self.assertEqual(self.store.info('b')['turns'],1)
        self.store.converse('a','new-A');self.assertEqual(self.calls[-1],[{'role':'user','content':'new-A'}])
    def test_failure_does_not_commit_user_prompt_or_destroy_previous_turn(self):
        first=self.store.converse('a','success')
        def fail(_):raise LLMError('simulated failure')
        with self.assertRaises(LLMError):self.store.converse('a','failed',fail)
        self.assertEqual(self.store.info('a')['session_id'],first['session_id']);self.assertEqual(self.store.info('a')['turns'],1)
        self.store.converse('a','next');self.assertNotIn('failed',json.dumps(self.calls[-1]));self.assertIn('success',json.dumps(self.calls[-1]))
    def test_same_member_serializes_without_blocking_other_members(self):
        entered=threading.Event();release=threading.Event()
        def slow(messages):
            if messages[-1]['content']=='first':entered.set();release.wait(3)
            self.calls.append(copy.deepcopy(messages));return {'text':'answer-'+messages[-1]['content']}
        store=Conversations(slow)
        with ThreadPoolExecutor(3) as pool:
            one=pool.submit(store.converse,'a','first');self.assertTrue(entered.wait(2))
            two=pool.submit(store.converse,'a','second');other=pool.submit(store.converse,'b','other')
            try:self.assertEqual(other.result(2)['text'],'answer-other');self.assertFalse(two.done())
            finally:release.set()
            self.assertEqual(one.result()['session_id'],two.result()['session_id'])
        second=next(m for m in self.calls if m[-1]['content']=='second');self.assertEqual([m['content'] for m in second],['first','answer-first','second'])
    def test_successful_history_keeps_five_complete_turns(self):
        for i in range(9):self.store.converse('a',str(i))
        self.assertEqual(self.store.info('a')['turns'],5);self.assertEqual(len(self.store.entries['a']['messages']),10)
        self.assertEqual(self.calls[-1][0]['content'],'3');self.assertEqual(self.calls[-1][-1]['content'],'8')
        for i,row in enumerate(self.store.entries['a']['messages']):self.assertEqual(row['role'],'user' if i%2==0 else 'assistant')
    def test_context_char_limit_removes_whole_pairs(self):
        store=Conversations(lambda messages:(self.calls.append(copy.deepcopy(messages)) or {'text':'a'*1500}))
        for i in range(8):store.converse('a',str(i)+'q'*4998)
        for messages in self.calls:
            self.assertLessEqual(sum(len(m['content']) for m in messages),24000);self.assertLessEqual(len(messages),11)
            self.assertEqual(messages[0]['role'],'user');self.assertEqual(messages[-1]['role'],'user')
        self.assertLessEqual(sum(len(m['content']) for m in store.entries['a']['messages']),24000)
    def test_idle_expiry_and_bounded_lru(self):
        clock=[0];store=Conversations(self.store.ask,max_sessions=2,ttl=10,clock=lambda:clock[0])
        a=store.info('a');b=store.info('b');store.info('a');store.info('c')
        self.assertEqual(set(store.entries),{'a','c'});self.assertNotEqual(store.info('b')['session_id'],b['session_id'])
        self.assertLessEqual(len(store.entries),2);clock[0]=11
        fresh=store.info('a');self.assertNotEqual(fresh['session_id'],a['session_id']);self.assertEqual(fresh['turns'],0)
    def test_clear_inflight_request_does_not_restore_old_history(self):
        entered=threading.Event();release=threading.Event()
        def ask(_):entered.set();release.wait(3);return {'text':'late-answer'}
        store=Conversations(ask)
        with ThreadPoolExecutor(1) as pool:
            task=pool.submit(store.converse,'a','old-question');self.assertTrue(entered.wait(2));store.clear();fresh=store.info('a')
            release.set();old=task.result();self.assertNotEqual(fresh['session_id'],old['session_id']);self.assertEqual(store.info('a')['turns'],0)
    def test_invalid_question_or_identity_does_not_create_context(self):
        for question in ('',None,'a'*5001):
            with self.assertRaises(ValueError):self.store.converse('a',question)
        for key in ('',None,[], 'a'*257):
            with self.assertRaises(ValueError):self.store.info(key)
            with self.assertRaises(ValueError):self.store.converse(key,'hello')
        self.assertFalse(self.store.entries);self.assertFalse(self.calls)

class GroupSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name)
        self.transport=Mock();self.transport.__enter__=Mock(return_value=self.transport);self.transport.__exit__=Mock(return_value=False)
        self.transport.post.return_value=response('好的');self.client=LLMClient(self.root,lambda:self.transport)
        self.client.configure({**CONFIG,'group_enabled':True})
        self.bot=QQBot(self.root,api_factory=FakeApi);self.bot.features.llm=self.client;self.bot.config.update(app_id='1234567890',groups=['groupA','groupB']);self.bot.online=True;self.bot.api=FakeApi()
    def tearDown(self):self.bot.stop();self.tmp.cleanup()
    def test_group_second_prompt_carries_only_same_sender_context(self):
        self.bot.handle(message('AI 我叫甲',member='a'));first=self.transport.post.call_args.kwargs['json']['messages']
        self.bot.handle(message('AI 我叫乙',member='b'));self.bot.handle(message('AI 我叫什么',member='a'))
        body=self.transport.post.call_args.kwargs['json'];self.assertEqual([v['content'] for v in body['messages']],['我叫甲','好的','我叫什么'])
        self.assertEqual(first,[{'role':'user','content':'我叫甲'}]);self.assertNotIn('我叫乙',json.dumps(body,ensure_ascii=False))
        self.assertTrue(self.bot.api.replies[-1][1].startswith('<qqbot-at-user id="a" />\n'))
    def test_own_session_info_and_reset_are_local_mention_replies(self):
        self.bot.handle(message('AI 第一轮',member='a'));self.bot.handle(message('AI 第二位',member='b'));calls=self.transport.post.call_count
        a=key_for('1234567890','groupA','a');b=key_for('1234567890','groupA','b');old=self.client.group_session(a)['session_id'];other=self.client.group_session(b)['session_id']
        for command in ('AI 会话','AI会话'):
            self.bot.handle(message(command,member='a'));self.assertIn(old,self.bot.api.replies[-1][1]);self.assertTrue(self.bot.api.replies[-1][1].startswith('<qqbot-at-user id="a" />'))
        for command in ('AI 新对话','AI清空','AI 清空'):
            self.bot.handle(message(command,member='a'));new=self.client.group_session(a)['session_id'];self.assertNotEqual(new,old);old=new
        self.assertEqual(self.transport.post.call_count,calls);self.assertEqual(self.client.group_session(b)['session_id'],other)
    def test_session_controls_are_fast_jobs_and_non_mentions_ignored(self):
        for i,text in enumerate(('AI 清空','AI 会话','AI新对话')):
            self.bot.receive('GROUP_AT_MESSAGE_CREATE',event(text,identity=str(i),member=str(i)))
            m=self.bot.jobs.get_nowait();self.assertTrue(m['quick']);self.assertEqual(m['kind'],'query');self.bot.jobs.task_done(m)
            self.bot.receive('GROUP_MESSAGE_CREATE',event(text,identity='plain'+str(i),member=str(i)))
        self.assertTrue(self.bot.jobs.empty())
    def test_same_settings_preserve_context_but_model_or_disable_clears_it(self):
        old=self.client.group_chat('a','hello')['session_id'];self.client.configure({**CONFIG,'group_enabled':True})
        self.assertEqual(old,self.client.group_session('a')['session_id'])
        self.client.configure({**CONFIG,'model':'new-model','group_enabled':True});self.assertNotEqual(old,self.client.group_session('a')['session_id'])
        self.client.configure({**CONFIG,'group_enabled':False});self.assertFalse(self.client.sessions.entries)
        with self.assertRaises(LLMError):self.client.group_session('a')
        with self.assertRaises(LLMError):self.client.group_chat('a','hello')
        self.client.forget();self.assertFalse(self.client.sessions.entries)
    def test_config_change_before_send_does_not_move_old_context_to_new_provider(self):
        original=self.client.sessions.converse
        def changed(key,question,ask):
            self.client.configure({**CONFIG,'base_url':'https://new.example/v1','group_enabled':True})
            return original(key,question,ask)
        with patch.object(self.client.sessions,'converse',side_effect=changed):
            with self.assertRaisesRegex(LLMError,'本次未发送'):self.client.group_chat('a','question')
        self.transport.post.assert_not_called()
    def test_group_context_never_saved_or_sent_with_identifiers(self):
        result=self.client.group_chat('opaque-member-key','private-question');self.client.group_chat('opaque-member-key','next')
        body=json.dumps(self.transport.post.call_args.kwargs['json']);self.assertNotIn(result['session_id'],body);self.assertNotIn('opaque-member-key',body);self.assertNotIn(KEY,body)
        # Other app features may initialize public metadata directories; conversation data must never be persisted.
        self.assertTrue((self.root/'大模型API'/'Harness'/'运行摘要.json').is_file())
        for file in self.root.rglob('*'):
            if file.is_file():
                raw=file.read_bytes();self.assertNotIn(b'private-question',raw);self.assertNotIn(result['session_id'].encode(),raw)
                self.assertNotIn(b'opaque-member-key',raw);self.assertNotIn(KEY.encode(),raw)

    def test_cancel_command_is_local_and_bypasses_busy_sender_lane(self):
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event('AI hello',identity='chat',member='a'))
        active=self.bot.jobs.get_nowait()
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event('AI 停止',identity='cancel',member='a'))
        control=self.bot.jobs.get(quick_only=True,timeout=.1)
        self.assertTrue(control['interrupt']);self.assertTrue(control['quick'])
        self.bot.handle(control)
        self.assertIn('没有正在执行',self.bot.api.replies[-1][1])
        self.assertTrue(self.bot.api.replies[-1][1].startswith('<qqbot-at-user id="a" />'))
        self.bot.jobs.task_done(control);self.assertEqual(self.bot.jobs.running(),1)
        self.bot.jobs.task_done(active);self.transport.post.assert_not_called()

if __name__=='__main__':unittest.main()
