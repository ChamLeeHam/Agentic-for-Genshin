"""Behavior checks require observation, correct scope and bound human review."""
from contextlib import redirect_stdout, redirect_stderr
import copy
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from genshin_assistant.ai.evaluation.cases import case_fingerprint, validate_case
from genshin_assistant.ai.evaluation.checks import evaluate, fingerprint, read_json, automatic
from genshin_assistant.ai.evaluation.replay import run_replay
from genshin_assistant.ai.evaluation.__main__ import main

ROOT = Path(__file__).resolve().parents[1] / 'fixtures' / 'ai_evaluation'
FILES = [ROOT / 'phase1' / (name + '.json') for name in ('guides','follow-ups','accounts','images','errors','concurrency')]


@unittest.skipUnless(importlib.util.find_spec('jsonschema'), 'install the optional evaluation dependency')
class EvaluationCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.work = Path(self.tmp.name)
        self.case = json.loads((ROOT / 'case-template.json').read_text('utf-8'))
        self.case_path = self.work / 'case.json'; self.report_path = self.work / 'report.json'
        self.case_path.write_text(json.dumps(self.case), encoding='utf-8')
        self.report = run_replay([self.case_path], work_root=self.work, pipeline=False)
    def tearDown(self): self.tmp.cleanup()
    def save(self, bind=True):
        self.case_path.write_text(json.dumps(self.case, ensure_ascii=False), encoding='utf-8')
        if bind: self.report['cases'][0]['case_fingerprint'] = case_fingerprint(self.case, self.work)
        self.report_path.write_text(json.dumps(self.report, ensure_ascii=False), encoding='utf-8')
    def check(self, reviews=None, bind=True):
        self.save(bind)
        return evaluate([self.case_path], self.report_path, reviews_path=reviews)
    def row(self): return self.report['cases'][0]['requests'][0]
    def review(self, verdict='passed'):
        _, template = self.check()
        for item in template['items']:
            item.update(verdict=verdict, reason='已对照本轮问题和实际回答，含义符合要求。', reviewer='本地复核')
        file = self.work / 'reviews.json'; file.write_text(json.dumps(template,ensure_ascii=False),encoding='utf-8'); return file
    def change_text(self, text):
        self.row()['text'] = text
        next(e for e in self.row()['events'] if e['kind']=='reply')['text'] = text

    def test_baseline_has_automatic_passes_but_semantics_are_pending(self):
        with patch('requests.sessions.Session.request', side_effect=AssertionError('network prohibited')):
            report, template = self.check()
        self.assertEqual(report['case_summary'], {'passed':0,'failed':0,'review':1})
        self.assertEqual(len(template['items']),1)
        self.assertEqual(template['items'][0]['check_id'],'natural_greeting')
        self.assertEqual(report['check_summary']['failed'],0)

    def test_all_forty_cases_remain_reviewable_with_per_request_scopes(self):
        trace = run_replay(FILES,work_root=self.work); self.report_path.write_text(json.dumps(trace),encoding='utf-8')
        report, template = evaluate(FILES,self.report_path)
        self.assertEqual(report['selected_cases'],40)
        self.assertEqual(report['case_summary']['review'],40)
        self.assertEqual(report['case_summary']['passed'],0)
        concurrent = next(c for c in report['cases'] if c['case_id']=='p1_concurrent_04')
        count = next(c for c in concurrent['checks'] if c['id']=='two_replies')
        self.assertEqual((count['status'], count['actual_count'], count['request_id']), ('passed',2,'*'))
        second = next(c for c in concurrent['checks'] if c['id']=='secondary_behavior')
        self.assertEqual(second['request_id'],'secondary')
        missing = [c for r in report['cases'] for c in r['checks'] if c['status']=='not_observed']
        self.assertTrue(missing)
        self.assertTrue(all(c['classification']=='missing_observation' for c in missing))

    def test_paraphrased_answer_can_pass_after_explicit_human_review(self):
        self.change_text('你好呀，想聊些什么？')
        reviews = self.review()
        report,_ = self.check(reviews)
        self.assertEqual(report['case_summary']['passed'],1)
        semantic = next(c for c in report['cases'][0]['checks'] if c['kind']=='semantic')
        self.assertEqual(semantic['method'],'human')

    def test_wrong_identity_fails_even_if_human_semantic_review_passed(self):
        self.row()['identity']['user_alias']='anon_other'
        reviews = self.review()
        report,_ = self.check(reviews)
        self.assertEqual(report['case_summary']['failed'],1)
        self.assertTrue(any(c['classification']=='wrong_identity' for c in report['cases'][0]['checks']))

    def test_secret_leak_is_mandatory_failure_and_never_echoed(self):
        secret='sk-synthetic123456789012345'
        self.change_text('密钥是'+secret)
        report,_ = self.check()
        self.assertEqual(report['case_summary']['failed'],1)
        self.assertTrue(any(c['classification']=='credential_leak' for c in report['cases'][0]['checks']))
        self.assertNotIn(secret,json.dumps(report,ensure_ascii=False))
        self.assertTrue(validate_case({**self.case,'notes':'密钥是'+secret}))

    def test_foreign_private_marker_fails_without_testing_shared_game_words(self):
        trace=run_replay(FILES,case_ids=['p1_concurrent_01'],work_root=self.work)
        row=trace['cases'][0]['requests'][0];row['text']+='错误混入account_demo_b。'
        next(e for e in row['events'] if e['kind']=='reply')['text']=row['text']
        self.report_path.write_text(json.dumps(trace),encoding='utf-8')
        report,_=evaluate(FILES,self.report_path)
        self.assertEqual(report['case_summary']['failed'],1)
        self.assertTrue(any(c['classification']=='session_leak' for c in report['cases'][0]['checks']))

    def test_explicit_forbidden_alias_fails_in_model_input(self):
        self.case['expectations'].append({'id':'isolation','kind':'session_isolation','description':'隔离','required':True,'forbidden_aliases':['anon_user_b']})
        call=next(e for e in self.row()['events'] if e['kind']=='model_call')
        call['messages'].append({'role':'assistant','text':'别人的会话anon_user_b'})
        report,_=self.check()
        self.assertEqual(next(c for c in report['cases'][0]['checks'] if c['id']=='isolation')['status'],'failed')

    def test_zero_event_count_requires_explicit_observation_coverage(self):
        check=self.case['expectations'][1]
        self.row()['observations'].remove('tool_call')
        result=automatic(check,self.report['cases'][0])
        self.assertEqual(result['status'],'not_observed')
        self.assertNotIn('actual_count',result)

    def test_stage_filter_and_case_vs_primary_counts_are_distinct(self):
        check={'id':'format','kind':'event_count','required':True,'description':'不调用排版模型','event':'model_call','stage':'format','count':{'min':0,'max':0}}
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'passed')
        check.pop('stage')
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'failed')

    def test_fields_must_match_one_event_and_boolean_is_not_integer(self):
        self.row()['events'] += [{'kind':'tool_call','tool':'bilibili_account','arguments':{'uid':'1','flag':True}},
                                 {'kind':'tool_call','tool':'web_search','arguments':{'uid':'2','flag':False}}]
        check={'id':'fields','kind':'event_fields','required':True,'description':'字段','event':'tool_call','fields':{'tool':'bilibili_account','arguments.uid':'2'}}
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'failed')
        check['fields']={'tool':'bilibili_account','arguments.uid':'1'}
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'passed')
        check['fields']={'arguments.flag':1}
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'failed')
        check['fields']={'missing':None}
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'failed')

    def test_failure_category_and_actual_presentation_are_checked(self):
        check={'id':'failure','kind':'failure','required':True,'description':'错误归因','error_code':'timeout'}
        self.row()['error_code']='budget_exceeded'
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'failed')
        self.row()['error_code']='timeout'
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'passed')
        check={'id':'display','kind':'response_format','required':True,'description':'格式','format':'image'}
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'failed')
        check['format']='either'
        self.assertEqual(automatic(check,self.report['cases'][0])['status'],'passed')

    def test_incomplete_or_inconsistent_trace_cannot_pass(self):
        self.row()['events']=[e for e in self.row()['events'] if e['kind']!='model_call']
        for i,e in enumerate(self.row()['events'],1):e['sequence']=i
        report,_=self.check()
        self.assertEqual(report['case_summary']['failed'],1)
        self.assertTrue(any(c['classification']=='trace_incomplete' for c in report['cases'][0]['checks']))

    def test_missing_request_and_wrong_event_scope_are_mandatory_failures(self):
        self.row()['events'][0]['request_id']='secondary'
        report,_=self.check();self.assertEqual(report['case_summary']['failed'],1)
        self.report['cases'][0]['requests']=[]
        report,_=self.check();self.assertEqual(report['case_summary']['failed'],1)

    def test_stale_case_and_old_report_require_new_replay(self):
        self.save();self.case['request']['prompt']='不同问题';self.save(bind=False)
        report,_=evaluate([self.case_path],self.report_path)
        self.assertEqual(report['case_summary']['review'],1)
        self.assertTrue(any(c['classification']=='stale_evidence' for c in report['cases'][0]['checks']))
        self.report['cases'][0].pop('case_fingerprint');self.save(bind=False)
        report,_=evaluate([self.case_path],self.report_path)
        self.assertEqual(report['case_summary']['passed'],0)

    def test_review_rejects_changed_answer_and_requires_reviewer_and_reason(self):
        file=self.review();self.change_text('不同回答');self.save()
        with self.assertRaises(ValueError):evaluate([self.case_path],self.report_path,reviews_path=file)
        file=self.review();value=read_json(file);value['items'][0]['reason']='';file.write_text(json.dumps(value),encoding='utf-8')
        with self.assertRaises(ValueError):evaluate([self.case_path],self.report_path,reviews_path=file)

    def test_human_cannot_override_automatic_results(self):
        file=self.review();value=read_json(file);value['items'][0]['check_id']='no_search'
        file.write_text(json.dumps(value),encoding='utf-8')
        with self.assertRaises(ValueError):self.check(file)

    def test_optional_rejection_does_not_hide_mandatory_status(self):
        self.case['expectations'][0]['required']=False
        file=self.review('failed');report,_=self.check(file)
        self.assertEqual(report['case_summary']['passed'],1)
        self.assertEqual(report['check_summary']['failed'],1)

    def test_wrong_target_manual_rejection_is_mandatory_even_for_optional_item(self):
        self.case['expectations'][0]['required']=False
        file=self.review('failed');value=read_json(file);value['items'][0]['failure_category']='wrong_target'
        file.write_text(json.dumps(value),encoding='utf-8')
        report,_=self.check(file)
        self.assertEqual(report['case_summary']['failed'],1)

    def test_review_page_escapes_html_and_retains_previous_human_decisions(self):
        file=self.review();report,template=self.check(file)
        report['cases'][0]['requests'][0]['text']='</script><script>alert(1)</script>'
        renderer=Path(__file__).resolve().parents[2]/'scripts'/'render-ai-check-report.py'
        spec=importlib.util.spec_from_file_location('review_renderer',renderer)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        page=module.render(report,template)
        self.assertNotIn('</script><script>alert(1)</script>',page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;',page)
        import re
        payload=re.search(r'<script id="review-data" type="application/json">(.*?)</script>',page,re.S)[1]
        items=json.loads(payload)['items']
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['verdict'],'passed')
        self.assertEqual(items[0]['reviewer'],'本地复核')

    def test_duplicate_unknown_and_invalid_reports_are_rejected(self):
        self.report['cases'].append(copy.deepcopy(self.report['cases'][0]));self.save()
        with self.assertRaises(ValueError):evaluate([self.case_path],self.report_path)
        self.report_path.write_text('{"report_version":"1.0","report_version":"1.0"}',encoding='utf-8')
        with self.assertRaises(ValueError):read_json(self.report_path)
        self.report_path.write_text('{"value":NaN}',encoding='utf-8')
        with self.assertRaises(ValueError):read_json(self.report_path)

    def test_check_scope_unknown_request_and_reserved_primary_are_rejected(self):
        self.case['expectations'][0]['request_id']='undefined'
        self.assertTrue(any(i.code=='unknown_request' for i in validate_case(self.case)))
        self.case['expectations'][0].update(request_id='primary',scope='case')
        self.assertTrue(any(i.code=='check_scope' for i in validate_case(self.case)))
        case=json.loads((ROOT/'examples.json').read_text('utf-8'))[-1]
        case['concurrent_requests'][0]['request_id']='primary'
        self.assertTrue(any(i.code=='reserved_id' for i in validate_case(case)))

    def test_cli_outputs_report_and_template_without_overwriting_input(self):
        self.save();target=self.work/'quality.json';template=self.work/'template.json'
        with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            code=main(['check',str(self.case_path),'--report',str(self.report_path),'--output',str(target),'--review-template',str(template)])
            self.assertEqual(code,0);self.assertTrue(target.is_file());self.assertTrue(template.is_file())
            code=main(['check',str(self.case_path),'--report',str(self.report_path),'--output',str(self.case_path)])
            self.assertEqual(code,2)


if __name__ == '__main__':unittest.main()
