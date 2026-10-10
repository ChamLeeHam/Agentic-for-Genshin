"""Bounded offline login polling; no account persistence or live messages."""
from pathlib import Path
from unittest.mock import patch,Mock
import tempfile,threading,time,unittest
from qq_bot import QQBot
from test_qq_bot import AUTH,ROLES,message

class LoginPollingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.bot=QQBot(Path(self.tmp.name))
        self.bot.config.update(app_id='1234567890',groups=['groupA'])
        self.threads=[];self.bot.reply=Mock();self.release=threading.Event();self.entered=threading.Event()
    def tearDown(self):
        self.release.set();self.bot.stop()
        for t in [*getattr(self.bot,'login_workers',[]),*self.threads]:t.join(2)
        self.tmp.cleanup()
    def pending(self,code,query=None,key=None):
        p=dict(key=key or code,group='groupA',stage='scan',next_poll=0,until=time.monotonic()+180,
               qr=Mock(),private=message('','','private'+code))
        p['qr'].query.side_effect=query or (lambda:('Confirmed',AUTH))
        self.bot.pending[code]=p;return p
    def slow(self):self.entered.set();self.release.wait(5);return 'Confirmed',AUTH
    def workers(self):
        self.bot.login_workers=[threading.Thread(target=self.bot._login_process) for _ in range(4)]
        for t in self.bot.login_workers:t.start()
    def wait(self,predicate):
        end=time.monotonic()+2
        while time.monotonic()<end:
            if predicate():return
            time.sleep(.005)
        self.fail('Timed out waiting for login worker')
    def test_slow_member_does_not_delay_other_member(self):
        a=self.pending('a',self.slow);b=self.pending('b')
        with patch('qq_bot.MiyousheClient') as client:
            client.return_value.roles.return_value=ROLES
            if hasattr(self.bot,'_login_process'):self.workers()
            self.bot.online=True
            scheduler=threading.Thread(target=self.bot._poll_loop);self.threads.append(scheduler);scheduler.start()
            self.assertTrue(self.entered.wait(2));self.wait(lambda:b['stage']=='confirm')
            self.assertEqual(a['stage'],'scan');self.release.set();self.wait(lambda:a['stage']=='confirm')
        self.assertEqual(self.bot.reply.call_count,2)
    def test_pool_and_queue_are_bounded_and_no_member_is_polled_twice(self):
        condition=threading.Condition();active=0;peak=0
        def query():
            nonlocal active,peak
            with condition:active+=1;peak=max(peak,active);condition.notify_all()
            self.release.wait(2)
            with condition:active-=1
            return 'Scanned',None
        for i in range(20):self.pending(str(i),query)
        self.workers();self.bot.poll_login(background=True)
        with condition:self.assertTrue(condition.wait_for(lambda:active==4,1))
        self.bot.poll_login(background=True);self.assertLessEqual(self.bot.login_jobs.qsize(),4)
        self.bot.poll_login(background=True);self.assertLessEqual(len(self.bot.login_active),8)
        self.release.set();self.bot.login_jobs.join();self.assertEqual(peak,4)
        self.assertFalse(self.bot.login_active)
    def test_cancel_expire_permission_change_and_stop_discard_late_confirmation(self):
        for change in ('cancel','expire','permission','stop','app'):
            with self.subTest(change=change):
                self.bot.stop_event.clear();self.bot.config.update(app_id='1234567890',groups=['groupA'])
                self.release.clear();self.entered.clear();self.bot.reply.reset_mock()
                p=self.pending(change,self.slow);p['app']='1234567890'
                with patch('qq_bot.MiyousheClient') as client:
                    t=threading.Thread(target=self.bot.poll_login);t.start()
                    self.assertTrue(self.entered.wait(1))
                    with self.bot.lock:
                        if change=='cancel':self.bot.pending.pop(change)
                        elif change=='expire':p['until']=0
                        elif change=='permission':self.bot.config['groups']=[]
                        elif change=='app':self.bot.config['app_id']='other'
                        else:self.bot.stop_event.set()
                    self.release.set();t.join(2);self.assertFalse(t.is_alive());client.assert_not_called()
                self.assertEqual(p['stage'],'scan');self.bot.reply.assert_not_called();self.bot.pending.clear()
    def test_same_member_replacement_waits_and_old_result_cannot_overwrite(self):
        old=self.pending('a',self.slow,key='member')
        with patch('qq_bot.MiyousheClient') as client:
            client.return_value.roles.return_value=ROLES
            self.workers();self.bot.poll_login(background=True);self.assertTrue(self.entered.wait(1))
            new=self.pending('a',key='member');self.bot.poll_login(background=True)
            new['qr'].query.assert_not_called();self.release.set();self.bot.login_jobs.join()
            self.assertIs(self.bot.pending['a'],new);self.assertEqual(old['stage'],'scan')
            self.bot.poll_login(background=True);self.bot.login_jobs.join();self.assertEqual(new['stage'],'confirm')
        self.assertEqual(self.bot.reply.call_count,1)
    def test_expired_queued_job_is_not_sent_to_network(self):
        p=self.pending('a');self.bot.poll_login(background=True);p['until']=0
        self.workers();self.bot.login_jobs.join();p['qr'].query.assert_not_called()
    def test_stop_discards_queued_jobs_and_releases_reservations(self):
        p=self.pending('a');self.bot.poll_login(background=True);self.bot.stop()
        self.assertEqual(self.bot.login_jobs.unfinished_tasks,0);self.assertFalse(self.bot.login_active)
        self.assertFalse(p['polling']);p['qr'].query.assert_not_called()
        self.pending('after-stop');self.bot.poll_login(background=True)
        self.assertTrue(self.bot.login_jobs.empty());self.assertFalse(self.bot.login_active)
    def test_panel_auth_checks_permission_before_persisting(self):
        p=self.pending('a');p.update(kind='panel-auth',panel_auth=AUTH,nonce='fixture')
        def auth_poll(key,auth,nonce,permission):
            self.entered.set();self.release.wait(2);permission();return 'Confirmed'
        with patch.object(self.bot.features.member_panels,'auth_poll',side_effect=auth_poll):
            t=threading.Thread(target=self.bot.poll_login);t.start();self.assertTrue(self.entered.wait(1))
            self.bot.pending.pop('a');self.release.set();t.join(2)
        self.bot.reply.assert_not_called();self.assertFalse(self.bot.login_active)
    def test_network_failure_does_not_stop_other_members(self):
        self.pending('a',lambda:(_ for _ in ()).throw(RuntimeError('offline')));b=self.pending('b')
        with patch('qq_bot.MiyousheClient') as client:
            client.return_value.roles.return_value=ROLES
            self.workers();self.bot.poll_login(background=True);self.bot.login_jobs.join()
        self.assertNotIn('a',self.bot.pending);self.assertEqual(b['stage'],'confirm')

if __name__=='__main__':unittest.main()
