"""Control responsiveness and at-most-once writes through the real RPC dispatcher."""
import threading,time,unittest
from unittest.mock import Mock
from native_rpc import RpcServer

class RpcTests(unittest.TestCase):
    def setUp(self):
        self.entered=threading.Event();self.release=threading.Event();self.replies=[];self.condition=threading.Condition();self.calls=[]
        self.service=Mock();self.service.state.return_value={'version':0};self.service.safe_error.side_effect=lambda exc,extra:str(exc)
        def dispatch(method,p):
            self.calls.append(method)
            if method=='slow':self.entered.set();self.release.wait(3)
            if method=='fail':raise ValueError('fixture failure')
            return {'method':method}
        self.service.dispatch.side_effect=dispatch
        self.server=RpcServer(self.service,self.send)
    def tearDown(self):self.release.set();self.server.close()
    def send(self,body):
        with self.condition:self.replies.append(body);self.condition.notify_all()
    def reply(self,identity):
        deadline=time.monotonic()+2
        with self.condition:
            while not any(r.get('id')==identity for r in self.replies):
                remaining=deadline-time.monotonic()
                if remaining<=0:self.fail('RPC reply timed out')
                self.condition.wait(remaining)
            return next(r for r in self.replies if r.get('id')==identity)
    def submit(self,identity,method,**kwargs):self.server.submit({'id':identity,'method':method,'params':{},**kwargs})
    def test_controls_and_state_remain_responsive_during_business_request(self):
        self.submit(1,'slow');self.assertTrue(self.entered.wait(1))
        self.submit(2,'state');self.submit(3,'bot_stop');self.submit(4,'ai_cancel');self.submit(5,'request_status')
        for identity in (2,3,4):self.assertTrue(self.reply(identity)['ok'])
        self.assertEqual(self.reply(2)['result'],{'version':0})
        self.assertFalse(self.reply(5)['ok']) # missing request_id is rejected
        self.assertEqual(self.server.status(1)['status'],'running');self.assertFalse(self.release.is_set())
    def test_business_operations_remain_serial_and_cached_state_updates_after_completion(self):
        self.submit(1,'slow');self.assertTrue(self.entered.wait(1));self.submit(2,'next')
        self.assertEqual(self.server.status(2)['status'],'queued');self.assertNotIn('next',self.calls)
        self.service.state.return_value={'version':1};self.release.set()
        self.reply(1);self.reply(2);self.submit(3,'state')
        self.assertEqual(self.reply(3)['result'],{'version':1})
    def test_queued_write_expires_without_execution(self):
        self.submit(1,'slow');self.assertTrue(self.entered.wait(1));self.submit(2,'write',queue_timeout=.01)
        time.sleep(.03);self.release.set();result=self.reply(2)
        self.assertEqual(result['code'],'queue_timeout');self.assertNotIn('write',self.calls)
        self.assertEqual(self.server.status(2)['status'],'cancelled')
    def test_duplicate_write_id_returns_original_result_without_replaying(self):
        self.submit(1,'write');original=self.reply(1);self.submit(1,'write')
        self.assertEqual(self.server.status(1)['response'],original);self.assertEqual(self.calls.count('write'),1)
    def test_cache_eviction_never_allows_a_write_id_to_run_again(self):
        self.server.outcome_limit=1;self.submit(1,'write');self.reply(1);self.submit(2,'write');self.reply(2)
        self.assertEqual(self.server.status(1)['status'],'unknown')
        self.submit(1,'write');self.assertEqual(self.calls.count('write'),2)
        self.assertEqual(self.replies[-1]['code'],'expired_request_id')
    def test_queue_full_and_running_duplicate_never_execute_more_writes(self):
        self.server.jobs.maxsize=1;self.submit(1,'slow');self.assertTrue(self.entered.wait(1))
        self.submit(2,'write');self.submit(3,'write');self.submit(1,'slow')
        self.assertEqual(self.reply(3)['code'],'queue_full');self.assertEqual(self.calls,['slow'])
    def test_failed_operation_is_queryable_without_reexecution(self):
        self.submit(1,'fail');self.assertFalse(self.reply(1)['ok'])
        self.assertEqual(self.server.status(1)['status'],'failed');self.assertEqual(self.calls,['fail'])
    def test_outcome_size_and_ttl_are_bounded(self):
        self.server.outcome_bytes=1;self.submit(1,'write');self.reply(1)
        self.assertEqual(self.server.status(1)['status'],'unknown')
        self.server.outcome_bytes=10000;self.submit(2,'write');self.reply(2)
        self.server.clock=lambda:time.monotonic()+601
        self.assertEqual(self.server.status(2)['status'],'unknown')
    def test_progress_is_correlated_to_original_request(self):
        def dispatch(method,params):self.server.progress('fixture progress');return {'done':True}
        self.service.dispatch.side_effect=dispatch
        self.submit(1,'write');self.server.jobs.join()
        self.assertEqual(self.replies[0],{'event':'progress','id':1,'message':'fixture progress'})
        self.assertTrue(self.replies[1]['ok'])
    def test_state_snapshot_is_copied_and_status_queries_do_not_refresh_it(self):
        self.server.cached_state={'items':[]}
        self.submit(1,'state');body=self.reply(1);body['result']['items'].append('changed')
        self.assertEqual(self.server.cached_state,{'items':[]})
        self.assertEqual(self.service.state.call_count,1)
    def test_control_queue_is_bounded_even_if_control_workers_stall(self):
        started=threading.Condition();count=0
        def dispatch(method,params):
            nonlocal count
            with started:count+=1;started.notify_all()
            self.release.wait(3);return {}
        self.service.dispatch.side_effect=dispatch
        self.submit(1,'bot_status');self.submit(2,'bot_status')
        with started:self.assertTrue(started.wait_for(lambda:count==2,1))
        for i in range(3,20):self.submit(i,'bot_status')
        self.assertEqual(self.reply(19)['code'],'control_busy');self.assertEqual(self.server.controls.qsize(),16)
    def test_ai_cancel_only_targets_desktop_owner(self):
        from native_service import AssistantService
        service=object.__new__(AssistantService);service.llm=Mock();service.llm.desktop_owner='desktop fixture'
        service.llm.agent.manager.cancel.return_value=1
        result=service.ai_cancel({})
        self.assertEqual(result['cancelled'],1)
        service.llm.agent.manager.cancel.assert_called_once_with(origin='desktop',owner='desktop fixture')
    def test_malformed_requests_do_not_reach_dispatch(self):
        for body in (None,[],{'id':True,'method':'write'},{'id':1,'method':'write','params':[]},{'id':2,'method':'write','queue_timeout':float('nan')}):self.server.submit(body)
        self.assertFalse(self.calls);self.assertTrue(all(r['code']=='invalid_request' for r in self.replies))

if __name__=='__main__':unittest.main()
