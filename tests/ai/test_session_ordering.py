"""Conversation ordering through real bot workers and the LLM client, with fake I/O."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock,patch
import copy,tempfile,threading,time,unittest
import requests
from genshin_assistant.ai.client import LLMClient
from genshin_assistant.ai.context import RunCancelled
from genshin_assistant.ai.sessions import Conversations
from genshin_assistant.bot.qq_bot import QQBot,key_for
from tests.ai.test_llm_api import CONFIG,response
from tests.bot.test_bot_concurrency import ThreadApi
from tests.bot.test_qq_bot import event
from genshin_assistant.ai.vision import prepare_image,messages_cost
from tests.ai.test_llm_vision import picture


class ActiveConversationTests(unittest.TestCase):
    def exercise_retention(self,*,expiry):
        entered=threading.Event();release=threading.Event();calls=[];clock=[0]
        def ask(messages):
            calls.append(copy.deepcopy(messages))
            if messages[-1]['content']=='first':entered.set();release.wait(4)
            return {'text':'answer-'+messages[-1]['content']}
        store=Conversations(ask,max_sessions=2,ttl=10,clock=lambda:clock[0])
        with ThreadPoolExecutor(1) as pool:
            first=pool.submit(store.converse,'a','first')
            try:
                self.assertTrue(entered.wait(2));session=store.entries['a']['id']
                if expiry:clock[0]=11
                store.info('b')
                if not expiry:store.info('c')
                self.assertIn('a',store.entries);self.assertEqual(store.entries['a']['id'],session)
            finally:release.set()
            result=first.result(3)
        again=store.converse('a','next')
        self.assertEqual(result['session_id'],again['session_id'])
        self.assertEqual([m['content'] for m in calls[-1]],['first','answer-first','next'])
        self.assertFalse(store.busy);self.assertFalse(store.locks.entries)
    def test_active_conversation_survives_idle_expiry(self):self.exercise_retention(expiry=True)
    def test_lru_evicts_idle_entry_instead_of_active_conversation(self):self.exercise_retention(expiry=False)
    def test_image_budget_keeps_executing_history_and_stays_bounded(self):
        entered=threading.Event();release=threading.Event();image=prepare_image(picture());store=Conversations(lambda _: {'text':'answer'})
        store.converse('a','old-image',images=[image]);old_id=store.info('a')['session_id']
        size=messages_cost(store.entries['a']['messages'])[1]
        def slow(_):entered.set();release.wait(4);return {'text':'continued'}
        with patch('genshin_assistant.ai.sessions.MAX_TOTAL_IMAGE_CHARS',size+10),ThreadPoolExecutor(1) as pool:
            first=pool.submit(store.converse,'a','continue',ask=slow)
            try:
                self.assertTrue(entered.wait(2));result=store.converse('b','other-image',images=[image])
                self.assertEqual(result['text'],'answer');self.assertIn('a',store.entries)
                self.assertEqual(store.entries['a']['id'],old_id)
                self.assertLessEqual(sum(messages_cost(entry['messages'])[1] for entry in store.entries.values()),size+10)
            finally:release.set()
            first.result(3)
        self.assertEqual(store.info('a'),{'session_id':old_id,'turns':2});self.assertFalse(store.busy)
    def test_full_active_store_rejects_new_session_without_displacing_history(self):
        entered=threading.Event();release=threading.Event()
        def ask(messages):entered.set();release.wait(4);return {'text':'answer'}
        store=Conversations(ask,max_sessions=1)
        with ThreadPoolExecutor(1) as pool:
            first=pool.submit(store.converse,'a','first')
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaisesRegex(ValueError,'会话较多'):store.info('b')
                self.assertEqual(set(store.entries),{'a'});self.assertEqual(store.entries['a']['messages'],[])
            finally:release.set()
            result=first.result(3)
        self.assertEqual(store.info('a')['session_id'],result['session_id'])
        self.assertEqual(store.info('a')['turns'],1)
        store.info('b');self.assertEqual(set(store.entries),{'b'});self.assertFalse(store.busy)
    def test_timeout_and_cancellation_release_session_without_committing_failed_turn(self):
        for error in (TimeoutError('fixture timeout'),RunCancelled('fixture cancellation')):
            with self.subTest(error=type(error).__name__):
                store=Conversations(lambda _: {'text':'answer'},max_sessions=1)
                first=store.converse('a','good')
                def fail(_):raise error
                with self.assertRaises(type(error)):store.converse('a','failed',ask=fail)
                self.assertFalse(store.busy);self.assertFalse(store.locks.entries)
                self.assertEqual(store.info('a'),{'session_id':first['session_id'],'turns':1})
                store.info('b');self.assertEqual(set(store.entries),{'b'})
    def test_noncommittable_answer_releases_capacity_and_preserves_prior_history(self):
        store=Conversations(lambda _: {'text':'good'},max_sessions=1)
        store.converse('a','first')
        store.converse('a','missing',ask=lambda _: {'text':'unavailable','commit_allowed':False})
        self.assertEqual(store.entries['a']['messages'],[{'role':'user','content':'first'},{'role':'assistant','content':'good'}])
        self.assertFalse(store.busy);store.info('b');self.assertEqual(set(store.entries),{'b'})
    def test_clear_during_execution_does_not_leak_occupancy_or_restore_old_entry(self):
        entered=threading.Event();release=threading.Event()
        def ask(_):entered.set();release.wait(4);return {'text':'old-answer'}
        store=Conversations(ask,max_sessions=1)
        with ThreadPoolExecutor(1) as pool:
            first=pool.submit(store.converse,'a','old-question')
            try:
                self.assertTrue(entered.wait(2));store.clear();fresh=store.info('b')
                self.assertEqual(set(store.entries),{'b'})
            finally:release.set()
            first.result(3)
        self.assertFalse(store.busy);self.assertFalse(store.locks.entries)
        self.assertEqual(store.info('b'),fresh);self.assertEqual(set(store.entries),{'b'})


class BotSessionOrderingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.condition=threading.Condition();self.calls=[];self.gates={};self.errors={}
        self.transport=Mock();self.transport.__enter__=Mock(return_value=self.transport);self.transport.__exit__=Mock(return_value=False)
        self.transport.post.side_effect=self.complete
        self.client=LLMClient(self.root,lambda:self.transport)
        self.client.configure({**CONFIG,'group_enabled':True,'stream_enabled':False})
        self.bot=QQBot(self.root,api_factory=ThreadApi);self.bot.features.llm=self.client
        self.bot.config.update(app_id='1234567890',secret='fixture-secret',groups=['groupA','groupB'])
        self.bot.api=ThreadApi();self.bot.online=True
        self.workers=[threading.Thread(target=self.bot._process,args=(i<2,),daemon=True) for i in range(8)]
        for worker in self.workers:worker.start()
    def tearDown(self):
        for _,release in self.gates.values():release.set()
        self.bot.stop_event.set()
        for worker in self.workers:worker.join(5)
        self.bot.stop();self.tmp.cleanup()
    def gate(self,question):
        entered,release=threading.Event(),threading.Event();self.gates[question]=(entered,release)
        return entered,release
    def complete(self,url,**kwargs):
        messages=copy.deepcopy(kwargs['json']['messages']);question=messages[-1]['content']
        with self.condition:self.calls.append(messages);self.condition.notify_all()
        if question in self.gates:
            entered,release=self.gates[question];entered.set()
            if not release.wait(5):raise TimeoutError('Test gate was not released')
        if question in self.errors:raise self.errors[question]
        return response('answer-'+question)
    def send(self,question,identity,member='a',group='groupA'):
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event('AI '+question,identity=identity,member=member,group=group))
    def questions(self):
        with self.condition:return [messages[-1]['content'] for messages in self.calls]
    def history(self,question):
        with self.condition:return [m['content'] for m in next(messages for messages in self.calls if messages[-1]['content']==question)]
    def drain(self,count):
        self.assertTrue(self.bot.api.wait_count(count,4))
        with self.bot.jobs.condition:
            self.assertTrue(self.bot.jobs.condition.wait_for(lambda:not self.bot.jobs.count and not self.bot.jobs.active,3))
        self.assertEqual(self.client.slots.running(),0);self.assertFalse(self.client.model_slots.counts)
        self.assertFalse(self.client.sessions.busy);self.assertFalse(self.client.sessions.locks.entries)
        self.assertFalse(self.client.agent.manager.active)
        traces=self.client.runs()['requests'];self.assertFalse(traces['active'])
        self.records={record['request_id']:record for record in traces['recent']}
        self.assertEqual(len(self.records),count)
        replies=self.bot.api.replies
        self.assertEqual(len({r[0]['_request_id'] for r in replies}),count)
        for m,text,*_ in replies:self.assertTrue(text.startswith('<qqbot-at-user id="'+m['member']+'" />'))
    def test_continuous_same_member_requests_are_fifo_while_other_member_finishes(self):
        entered,release=self.gate('A-first');self.send('A-first','a1');self.assertTrue(entered.wait(2))
        self.send('A-second','a2');self.send('A-third','a3');self.send('B-only','b1',member='b')
        self.assertTrue(self.bot.api.wait_member('b',2));self.assertEqual(self.questions(),['A-first','B-only'])
        release.set();self.drain(4)
        self.assertEqual([r[0]['id'] for r in self.bot.api.replies if r[0]['member']=='a'],['a1','a2','a3'])
        self.assertEqual(self.history('A-third'),['A-first','answer-A-first','A-second','answer-A-second','A-third'])
        self.assertEqual(self.history('B-only'),['B-only'])
    def test_same_member_in_different_groups_executes_in_parallel_with_separate_history(self):
        entered,release=self.gate('groupA-first');self.send('groupA-first','a1');self.assertTrue(entered.wait(2))
        self.send('groupB-first','b1',group='groupB');self.send('groupA-next','a2')
        with self.bot.api.condition:self.assertTrue(self.bot.api.condition.wait_for(lambda:any(r[0]['group']=='groupB' for r in self.bot.api.replies),2))
        self.assertEqual(self.history('groupB-first'),['groupB-first']);self.assertNotIn('groupA-next',self.questions())
        release.set();self.drain(3)
        self.assertEqual(self.history('groupA-next'),['groupA-first','answer-groupA-first','groupA-next'])
        ids=[self.client.group_session(key_for('1234567890',group,'a'))['session_id'] for group in ('groupA','groupB')]
        self.assertEqual(len(set(ids)),2)
    def test_next_request_waits_until_first_reply_has_finished_sending(self):
        entered,release=self.gate('send');original=self.bot.api.reply
        def send(m,text,sequence=1,image=None):
            if m['id']=='a1':entered.set();release.wait(4)
            original(m,text,sequence,image)
        self.bot.api.reply=send
        self.send('A-first','a1');self.assertTrue(entered.wait(2));self.send('A-next','a2');self.send('B-only','b1',member='b')
        self.assertTrue(self.bot.api.wait_member('b',2));self.assertNotIn('A-next',self.questions())
        release.set();self.drain(3)
        self.assertEqual([r[0]['id'] for r in self.bot.api.replies if r[0]['member']=='a'],['a1','a2'])
    def test_send_failure_cleans_up_before_following_request_and_does_not_repeat_model(self):
        original=self.bot.api.reply;attempts=[]
        def send(m,text,sequence=1,image=None):
            attempts.append(m['id'])
            if attempts==['a1']:raise OSError('fixture send failure')
            original(m,text,sequence,image)
        self.bot.api.reply=send;self.send('first','a1');self.send('next','a2');self.drain(2)
        self.assertEqual(attempts,['a1','a1','a2']);self.assertEqual(self.questions(),['first','next'])
    def test_model_timeout_releases_lane_and_does_not_commit_failed_question(self):
        entered,release=self.gate('failed');self.errors['failed']=requests.Timeout('fixture timeout')
        self.send('failed','a1');self.assertTrue(entered.wait(2));self.send('next','a2');self.send('other','b1',member='b')
        self.assertTrue(self.bot.api.wait_member('b',2));self.assertNotIn('next',self.questions())
        release.set();self.drain(3);self.assertEqual(self.history('next'),['next'])
    def test_cancel_does_not_release_lane_until_network_and_run_cleanup_finish(self):
        entered,release=self.gate('cancelled');self.send('cancelled','a1');self.assertTrue(entered.wait(2))
        self.send('next','a2');self.send('停止','stop');self.send('other','b1',member='b')
        with self.bot.api.condition:self.assertTrue(self.bot.api.condition.wait_for(lambda:any(r[0]['id']=='stop' for r in self.bot.api.replies),2))
        self.assertTrue(self.bot.api.wait_member('b',2));self.assertNotIn('next',self.questions())
        self.assertIn(('groupA','a'),self.bot.jobs.active);self.assertIn(key_for('1234567890','groupA','a'),self.client.sessions.busy)
        release.set();self.drain(4);self.assertEqual(self.history('next'),['next'])
    def test_reset_stays_between_old_answer_and_new_question_without_blocking_other_user(self):
        entered,release=self.gate('old');self.send('old','a1');self.assertTrue(entered.wait(2))
        old_id=self.client.sessions.entries[key_for('1234567890','groupA','a')]['id']
        self.send('新对话','reset');self.send('fresh','a2');self.send('other','b1',member='b')
        self.assertTrue(self.bot.api.wait_member('b',2));self.assertFalse(any(r[0]['id']=='reset' for r in self.bot.api.replies))
        release.set();self.drain(4);self.assertEqual(self.history('fresh'),['fresh'])
        self.assertEqual([r[0]['id'] for r in self.bot.api.replies if r[0]['member']=='a'],['a1','reset','a2'])
        self.assertNotEqual(self.client.group_session(key_for('1234567890','groupA','a'))['session_id'],old_id)
    def test_expired_queued_question_sends_hint_without_model_and_next_preserves_good_history(self):
        self.client.configure({**CONFIG,'group_enabled':True,'stream_enabled':False,'time_limits':{'queue':1}})
        entered,release=self.gate('good');self.send('good','a1');self.assertTrue(entered.wait(2))
        self.send('expired','a2')
        with self.bot.jobs.condition:self.bot.jobs.lanes[('groupA','a')][0]['received']=time.monotonic()-2
        self.send('next','a3');release.set();self.drain(3)
        self.assertEqual(self.questions(),['good','next']);self.assertEqual(self.history('next'),['good','answer-good','next'])
        self.assertIn('排队时间过长',self.bot.api.replies[1][1])
        trace=self.records[self.bot.api.replies[1][0]['_request_id']]
        self.assertEqual(trace['error_code'],'budget_exceeded');self.assertEqual(trace['usage']['model_calls'],0)
        self.assertEqual(trace['failures'][-1]['category'],'queue_timeout')


if __name__=='__main__':unittest.main()
