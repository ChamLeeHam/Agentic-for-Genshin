"""Baseline bindings, frozen files, honest usage and comparable quality transitions."""
import copy
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from genshin_assistant.ai.evaluation.baseline import snapshot, write_snapshot, compare, request_metrics, load_snapshot
from genshin_assistant.ai.evaluation.checks import evaluate, fingerprint
from genshin_assistant.ai.evaluation.replay import run_replay
from genshin_assistant.ai.evaluation.__main__ import main

FIXTURES = Path(__file__).resolve().parents[1]/'fixtures'/'ai_evaluation'

@unittest.skipUnless(importlib.util.find_spec('jsonschema'), 'install evaluation extra')
class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.case=json.loads((FIXTURES/'case-template.json').read_text('utf-8'))
    def tearDown(self):self.tmp.cleanup()
    def save(self,name,value):
        path=self.root/name;path.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');return path
    def reports(self,usage=None):
        if usage is not None:self.case['fixtures']['models'][0]['outcome']['value']['usage']=usage
        path=self.save('cases.json',self.case)
        replay=run_replay([path],work_root=self.root,pipeline=False)
        replay_path=self.save('replay.json',replay)
        quality,_=evaluate([path],replay_path)
        return replay_path,self.save('quality.json',quality),replay,quality
    def frozen(self,name,replay,quality):
        value=snapshot(replay,quality,label=name);path=self.root/name;write_snapshot(path,value);return path,value
    def test_freeze_records_versions_fixed_models_and_unknown_tokens(self):
        replay,quality,_,_=self.reports()
        path,value=self.frozen('baseline.json',replay,quality)
        self.assertEqual(load_snapshot(path),value)
        self.assertEqual(value['cases'][0]['status'],'review')
        metrics=value['cases'][0]['requests'][0]['metrics']
        self.assertIsNone(metrics['reported_tokens']);self.assertFalse(metrics['usage_complete'])
        self.assertEqual(metrics['model_calls'],1)
        self.assertEqual(value['metadata']['model_configuration']['answer'],'replay-answer')
        self.assertEqual(len(value['metadata']['implementation_sha256']),64)
        self.assertNotIn('base_url',json.dumps(value));self.assertNotIn('api_key',json.dumps(value))
    def test_frozen_file_cannot_be_overwritten(self):
        replay,quality,_,_=self.reports();path,value=self.frozen('base.json',replay,quality)
        before=path.read_bytes()
        with self.assertRaises(FileExistsError):write_snapshot(path,value)
        self.assertEqual(path.read_bytes(),before)
    def test_quality_must_match_exact_recorded_answer(self):
        replay_path,quality_path,replay,_=self.reports()
        replay['cases'][0]['requests'][0]['text']='换了回答'
        self.save('replay.json',replay)
        with self.assertRaisesRegex(ValueError,'版本不一致'):snapshot(replay_path,quality_path,label='stale')
    def test_identical_baselines_do_not_mark_pending_quality_passed(self):
        replay,quality,_,_=self.reports();a,_=self.frozen('a.json',replay,quality);b,_=self.frozen('b.json',replay,quality)
        result=compare(a,b)
        self.assertEqual(result['summary']['new_failed_checks'],0)
        self.assertEqual(result['summary']['after_quality'],{'review':1})
        tokens=result['cases'][0]['requests'][0]['metrics']['reported_tokens']
        self.assertEqual(tokens,{'before':None,'after':None,'delta':None})
    def test_usage_from_wire_fixture_is_counted_and_invalid_usage_unknown(self):
        replay,quality,_,_=self.reports({'prompt_tokens':20,'completion_tokens':5,'total_tokens':25})
        _,value=self.frozen('usage.json',replay,quality)
        self.assertEqual(value['cases'][0]['requests'][0]['metrics']['reported_tokens'],25)
        self.assertTrue(value['cases'][0]['requests'][0]['metrics']['usage_complete'])
        for bad in ({'prompt_tokens':True,'completion_tokens':0,'total_tokens':1}, {'prompt_tokens':20,'completion_tokens':5,'total_tokens':100}):
            replay,quality,_,_=self.reports(bad)
            value=snapshot(replay,quality,label='invalid usage')
            self.assertIsNone(value['cases'][0]['requests'][0]['metrics']['reported_tokens'])
    def test_partial_usage_is_not_a_complete_total_and_delayed_start_not_elapsed(self):
        row={'observations':['model_call','tool_call'],'finished_at_ms':350,'events':[
            {'kind':'request_started','at_ms':250},
            {'kind':'model_call','stage':'answer','fixture_id':'a'},
            {'kind':'model_call','stage':'organize','fixture_id':'b'},
            {'kind':'model_usage','stage':'answer','fixture_id':'a','usage':{'prompt_tokens':2,'completion_tokens':3,'total_tokens':5}}]}
        metrics=request_metrics(row)
        self.assertEqual(metrics['elapsed_ms'],100);self.assertIsNone(metrics['reported_tokens'])
        self.assertEqual(metrics['partial_reported_tokens'],5)
        row['events'].append(copy.deepcopy(row['events'][-1]))
        self.assertIsNone(request_metrics(row)['reported_tokens'])
    def test_missing_observations_or_mismatched_harness_counts_not_zero(self):
        row={'events':[],'finished_at_ms':0}
        self.assertIsNone(request_metrics(row)['model_calls'])
        row={'observations':['model_call','tool_call'],'finished_at_ms':0,'events':[{'kind':'harness_summary','model_calls':2,'tool_calls':0}]}
        self.assertIsNone(request_metrics(row)['model_calls']);self.assertIsNone(request_metrics(row)['reported_tokens'])
    def test_new_quality_failure_and_improvement_list_exact_check(self):
        replay,quality_path,_,quality=self.reports()
        check=next(c for c in quality['cases'][0]['checks'] if c['kind']=='semantic')
        check.update(status='passed',reason='回答满足要求')
        quality['cases'][0]['status']='passed';self.save('quality.json',quality)
        a,_=self.frozen('good.json',replay,quality_path)
        check.update(status='failed',classification='wrong_target',reason='对象不符')
        quality['cases'][0]['status']='failed';self.save('quality.json',quality)
        b,_=self.frozen('bad.json',replay,quality_path)
        result=compare(a,b)
        self.assertEqual(result['summary']['new_failed_checks'],1)
        self.assertEqual(result['new_failures'][0]['check_id'],check['id'])
        self.assertEqual(compare(b,a)['summary']['improved_checks'],1)
    def test_changed_cases_removed_requests_and_lost_reviews_are_visible(self):
        replay,quality,_,_=self.reports();a,value=self.frozen('a.json',replay,quality)
        def altered(name,mutate):
            changed=copy.deepcopy(value);mutate(changed)
            changed['snapshot_sha256']=fingerprint({k:v for k,v in changed.items() if k!='snapshot_sha256'})
            return self.save(name,changed)
        b=altered('changed.json',lambda v:v['cases'][0].update(case_fingerprint='a'*64))
        self.assertEqual(compare(a,b)['cases'][0]['reason'],'case_changed')
        b=altered('removed.json',lambda v:v.update(cases=[]))
        self.assertEqual(compare(a,b)['cases'][0]['reason'],'removed_case')
        b=altered('requests.json',lambda v:v['cases'][0].update(requests=[]))
        self.assertEqual(compare(a,b)['cases'][0]['reason'],'requests_changed')
        def passed(v):
            next(c for c in v['cases'][0]['checks'] if c['kind']=='semantic').update(status='passed')
            v['cases'][0]['status']='passed'
        b=altered('passed.json',passed)
        self.assertTrue(any(i['reason']=='review_lost' for i in compare(b,a)['incomplete']))
    def test_tamper_malformed_and_sensitive_input_rejected(self):
        replay,quality,_,_=self.reports();a,value=self.frozen('a.json',replay,quality)
        value['label']='changed';self.save('a.json',value)
        with self.assertRaisesRegex(ValueError,'指纹'):load_snapshot(a)
        self.save('a.json',{'baseline_version':'1.0','mode':'offline','cases':[],'api_key':'secret-value'})
        with self.assertRaises(ValueError):load_snapshot(a)
    def test_new_execution_failure_and_missing_usage_totals_are_explicit(self):
        replay,quality,_,_=self.reports();a,value=self.frozen('a.json',replay,quality)
        changed=copy.deepcopy(value)
        changed['cases'][0]['requests'][0].update(outcome='fallback',error_code='timeout')
        changed['snapshot_sha256']=fingerprint({k:v for k,v in changed.items() if k!='snapshot_sha256'})
        b=self.save('failure.json',changed)
        result=compare(a,b)
        self.assertEqual(result['summary']['new_execution_failures'],1)
        self.assertEqual(result['execution_regressions'][0]['error_code'],'timeout')
        totals=result['summary']['metrics']['reported_tokens']
        self.assertIsNone(totals['before']);self.assertIsNone(totals['delta'])
        self.assertEqual(totals['before_unknown_requests'],1)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(['compare','--baseline',str(a),'--candidate',str(b),'--output',str(self.root/'compare.json')]),1)
    def test_inconsistent_signed_quality_or_metric_modes_are_rejected(self):
        replay,quality,_,_=self.reports();a,value=self.frozen('a.json',replay,quality)
        for mutate in (lambda v:v['cases'][0].update(status='passed'),
                       lambda v:v['cases'][0]['requests'][0]['metrics'].update(timing_kind='real')):
            changed=copy.deepcopy(value);mutate(changed)
            changed['snapshot_sha256']=fingerprint({k:v for k,v in changed.items() if k!='snapshot_sha256'})
            self.save('invalid.json',changed)
            with self.assertRaises(ValueError):compare(a,self.root/'invalid.json')
        a.write_text('{"a":1,"a":2}',encoding='utf-8')
        with self.assertRaises(ValueError):load_snapshot(a)
    def test_cli_refuses_input_overwrite_and_existing_baseline(self):
        replay,quality,_,_=self.reports()
        args=['baseline','--report',str(replay),'--quality',str(quality),'--label','test','--output',str(self.root/'base.json')]
        with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            self.assertEqual(main(args),0);self.assertEqual(main(args),2)
            self.assertEqual(main(args[:-1]+[str(replay)]),2)
            self.assertEqual(main(['compare','--baseline',str(self.root/'base.json'),'--candidate',str(self.root/'base.json'),'--output',str(self.root/'comparison.json')]),0)
    def test_html_escapes_injected_labels_and_displays_unknown(self):
        replay,quality,_,_=self.reports();a,_=self.frozen('a.json',replay,quality)
        result=compare(a,a);result['before_label']='<script>alert(1)</script>'
        spec=importlib.util.spec_from_file_location('comparison_renderer',Path(__file__).resolve().parents[2]/'scripts'/'render-ai-comparison-report.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        page=module.render(result)
        self.assertIn('&lt;script&gt;',page);self.assertNotIn('<script>',page);self.assertIn('未知',page)

if __name__=='__main__':unittest.main()
