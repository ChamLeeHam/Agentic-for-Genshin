"""Persistent, bounded diagnostics through real client journals, without API calls."""
import copy,json,time,unittest
from pathlib import Path
from unittest.mock import patch
from genshin_assistant.ai.context import owner_key
from genshin_assistant.ai.diagnostics import RunDiagnostics
from genshin_assistant.ai.harness import RunManager
from genshin_assistant.ai.telemetry import TraceStore
from genshin_assistant.ai.journal import validate
import tests.ai.test_agent_harness as fixture


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        fixture.HarnessTests.setUp(self)
        self.journal=self.root/'data/大模型API/Harness'
        self.client.agent.manager=RunManager(self.journal)
        result=self.client.group_chat('PRIVATE-member','PRIVATE-question')
        self.id=result['request_id'];self.diagnostic=self.client.diagnostics
        self.export_root=self.root/'exports';self.export_root.mkdir()
        self.target=self.export_root/'diagnostic.json'
    def tearDown(self):fixture.HarnessTests.tearDown(self)
    def test_restore_after_restart_preserves_complete_trace(self):
        manager=RunManager(self.journal);d=RunDiagnostics(manager)
        value=d.get({'request_id':self.id})['request'];validate([value],True,True,True)
        self.assertEqual(value,self.client.runs()['requests']['recent'][-1])
        self.assertEqual(value['status'],'completed');self.assertFalse(manager.snapshot()['active'])
    def test_query_prefix_and_exact_id_and_invalid_input(self):
        for query in ('',self.id[:4],self.id):self.assertEqual(self.diagnostic.list({'query':query})['records'][0]['request_id'],self.id)
        self.assertFalse(self.diagnostic.list({'query':'ffff'})['records'])
        for query in ('PRIVATE','a',None,'../',True):
            with self.assertRaises(ValueError):self.diagnostic.list({'query':query})
    def test_safe_export_is_single_request_with_no_prompt_key_url_or_identity(self):
        self.diagnostic.export({'request_id':self.id,'path':str(self.target)})
        raw=self.target.read_text('utf-8');value=json.loads(raw);validate([value['request']],True,True,True)
        self.assertIsNone(value['case_id']);self.assertEqual(value['request']['request_id'],self.id)
        for private in ('PRIVATE',self.client.config['api_key'],self.client.config['base_url']):self.assertNotIn(private,raw)
        self.assertEqual(set(value),{'diagnostic_version','exported_at','case_id','request'})
    def test_export_linked_known_case_and_association_survives_restart(self):
        case=self.diagnostic.catalog[0]['case_id']
        self.diagnostic.link({'request_id':self.id,'case_id':case})
        d=RunDiagnostics(RunManager(self.journal));self.assertEqual(d.get({'request_id':self.id})['case_id'],case)
        d.export({'request_id':self.id,'path':str(self.target)})
        self.assertEqual(json.loads(self.target.read_text('utf-8'))['case_id'],case)
        d.link({'request_id':self.id,'case_id':None});self.assertIsNone(d.get({'request_id':self.id})['case_id'])
    def test_unknown_case_or_sensitive_free_text_is_rejected(self):
        for case in ('sk-PRIVATE-secret','not_in_catalog',{},False):
            with self.assertRaises(ValueError):self.diagnostic.link({'request_id':self.id,'case_id':case})
        self.assertIsNone(self.diagnostic.get({'request_id':self.id})['case_id'])
    def test_export_never_overwrites_account_or_journal_data(self):
        paths=[self.journal/'请求链路.json',self.journal/'记录保留设置.json',self.root/'data/账号.json']
        # The Harness data root is the journal's grandparent; all these paths are protected.
        for path in paths:
            with self.assertRaises(ValueError):self.diagnostic.export({'request_id':self.id,'path':str(path)})
    def test_export_rejects_other_existing_json_and_can_replace_existing_diagnostic(self):
        self.target.write_text('{"PRIVATE":"account-data"}',encoding='utf-8')
        with self.assertRaises(ValueError):self.diagnostic.export({'request_id':self.id,'path':str(self.target)})
        self.assertIn('account-data',self.target.read_text('utf-8'))
        self.target.unlink();self.diagnostic.export({'request_id':self.id,'path':str(self.target)})
        self.diagnostic.export({'request_id':self.id,'path':str(self.target)})
        self.assertEqual(json.loads(self.target.read_text('utf-8'))['diagnostic_version'],'1.0')
    def test_missing_record_and_bad_path_do_not_create_export(self):
        for id in ('a'*32,'../PRIVATE',None):
            with self.assertRaises(ValueError):self.diagnostic.get({'request_id':id})
        for path in (str(self.export_root/'wrong.txt'),str(self.export_root/'missing/diag.json'),None):
            with self.assertRaises(ValueError):self.diagnostic.export({'request_id':self.id,'path':path})
        self.assertFalse(self.target.exists())
    def test_corrupted_in_memory_record_is_never_exported(self):
        self.client.agent.manager.traces.records[self.id]['PRIVATE']='secret'
        with self.assertRaises(ValueError):self.diagnostic.export({'request_id':self.id,'path':str(self.target)})
        self.assertFalse(self.diagnostic.list()['records']);self.assertFalse(self.target.exists())
    def test_restore_rejects_content_extra_fields_and_unknown_events_but_keeps_valid_record(self):
        row=self.client.runs()['requests']['recent'][-1];bad=copy.deepcopy(row);bad['request_id']='a'*32;bad['PRIVATE']='key'
        (self.journal/'请求链路.json').write_text(json.dumps([bad,row]),encoding='utf-8')
        d=RunDiagnostics(RunManager(self.journal))
        self.assertTrue(d.list()['warning']);self.assertEqual(len(d.list()['records']),1)
        row['events'][0]['kind']='private_secret'
        (self.journal/'请求链路.json').write_text(json.dumps([row]),encoding='utf-8')
        self.assertFalse(RunDiagnostics(RunManager(self.journal)).list()['records'])
    def test_corrupt_file_is_not_replayed_or_exported(self):
        (self.journal/'请求链路.json').write_text('PRIVATE invalid json',encoding='utf-8')
        manager=RunManager(self.journal);self.assertFalse(manager.traces.snapshot()['recent'])
        self.assertTrue(manager.traces.restore_warning)
        self.assertFalse(manager.snapshot()['active'])
    def test_legacy_record_time_uses_file_time_and_unknown_usage_remains_unknown(self):
        row=self.client.runs()['requests']['recent'][-1]
        row['trace_version']='1.0'
        for key in ('usage','timings','failures','recorded_at','recorded_at_source'):row.pop(key,None)
        (self.journal/'请求链路.json').write_text(json.dumps([row]),encoding='utf-8')
        d=RunDiagnostics(RunManager(self.journal));record=d.get({'request_id':self.id})['request']
        self.assertEqual(record['recorded_at_source'],'file_time');self.assertNotIn('usage',record)
        self.assertIsNone(d.list()['records'][0]['model_calls']);validate([record])
    def test_active_partial_trace_can_be_viewed_and_exported_without_waiting_or_calling_model(self):
        store=self.client.agent.manager.traces;trace=store.begin('group',owner_key('B'));trace.event('enqueued',stage='queue')
        row=self.diagnostic.get({'request_id':trace.request_id})['request'];self.assertEqual(row['status'],'active')
        before=self.http.post.call_count;self.diagnostic.export({'request_id':trace.request_id,'path':str(self.target)})
        self.assertEqual(self.http.post.call_count,before);trace.finish()
    def test_retention_setting_persists_and_expiry_removes_trace_and_case_link(self):
        self.diagnostic.link({'request_id':self.id,'case_id':self.diagnostic.catalog[0]['case_id']})
        row=self.client.agent.manager.traces.records[self.id];row['recorded_at']=int(time.time())-2*86400
        self.diagnostic.configure({'retention_days':1})
        self.assertFalse(self.diagnostic.list()['records']);self.assertFalse(self.diagnostic.links)
        self.assertEqual(TraceStore(self.journal).retention_days,1)
        self.assertEqual(json.loads((self.journal/'请求链路.json').read_text('utf-8')),[])
        self.assertEqual(json.loads((self.journal/'记录案例关联.json').read_text('utf-8')), {})
    def test_invalid_retention_never_changes_policy(self):
        for days in (0,91,True,1.5,'7',None):
            with self.assertRaises(ValueError):self.diagnostic.configure({'retention_days':days})
        self.assertEqual(self.diagnostic.list()['retention_days'],7)
    def test_expiry_during_read_and_restart_never_restores_stale_trace(self):
        row=self.client.agent.manager.traces.records[self.id];row['recorded_at']=int(time.time())-8*86400
        self.assertFalse(self.diagnostic.list()['records'])
        self.assertFalse(TraceStore(self.journal).snapshot()['recent'])
    def test_restore_active_records_is_not_resume_or_queue_replay(self):
        store=self.client.agent.manager.traces;trace=store.begin('group',owner_key('B'))
        path=self.journal/'请求链路.json';path.write_text(json.dumps([trace.snapshot()]),encoding='utf-8')
        restored=TraceStore(self.journal);self.assertFalse(restored.snapshot()['recent']);self.assertFalse(restored.active)
        self.assertTrue(restored.restore_warning);trace.finish()
    def test_atomic_export_failure_keeps_existing_file_and_cleans_temporary(self):
        self.diagnostic.export({'request_id':self.id,'path':str(self.target)});before=self.target.read_bytes()
        with patch.object(Path,'replace',side_effect=OSError('PRIVATE disk error')):
            with self.assertRaisesRegex(ValueError,'未能保存'):self.diagnostic.export({'request_id':self.id,'path':str(self.target)})
        self.assertEqual(self.target.read_bytes(),before);self.assertEqual(list(self.export_root.glob('*.tmp')),[])
    def test_snapshot_isolation_prevents_callers_mutating_retained_record(self):
        snapshot=self.client.agent.manager.traces.snapshot();snapshot['recent'][0]['PRIVATE']='secret'
        self.assertNotIn('PRIVATE',self.diagnostic.get({'request_id':self.id})['request'])
    def test_expired_duplicate_run_summaries_are_removed_on_startup(self):
        old={'request_id':self.id,'recorded_at':int(time.time())-8*86400}
        path=self.journal/'运行摘要.json';path.write_text(json.dumps([old]),encoding='utf-8')
        TraceStore(self.journal)
        self.assertEqual(json.loads(path.read_text('utf-8')),[])
    def test_case_associations_are_bounded_to_one_hundred(self):
        case=self.diagnostic.catalog[0]['case_id'];self.diagnostic.links={f'{n:032x}':case for n in range(100)}
        for n in range(100):
            row=copy.deepcopy(self.client.agent.manager.traces.records[self.id]);row['request_id']=f'{n:032x}'
            self.client.agent.manager.traces.records[row['request_id']]=row
        # Test the bounds independent of normal completed-record pruning.
        with patch.object(self.diagnostic,'_records',return_value=[{'request_id':k} for k in [*self.diagnostic.links,self.id]]),patch.object(self.diagnostic,'get',return_value={'request':{'request_id':self.id}}):
            self.diagnostic.link({'request_id':self.id,'case_id':case})
        self.assertEqual(len(self.diagnostic.links),100);self.assertIn(self.id,self.diagnostic.links)


if __name__=='__main__':unittest.main()
