"""Real graphs with fake transports, virtual delay, images and actual sessions."""
from contextlib import redirect_stdout, redirect_stderr
import copy
import importlib.util
import io
import json
from pathlib import Path
import socket
import tempfile
import time
import unittest

import requests

from genshin_assistant.ai.evaluation.replay import run_replay, offline_network, FixtureFault
from genshin_assistant.ai.evaluation.__main__ import main

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'ai_evaluation'
ROOT = FIXTURES / 'phase1'
FILES = [ROOT / (name + '.json') for name in ('guides', 'follow-ups', 'accounts', 'images', 'errors', 'concurrency')]


@unittest.skipUnless(importlib.util.find_spec('jsonschema'), 'install the optional evaluation dependency')
class EvaluationReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def replay(self, *ids): return run_replay(FILES, case_ids=ids, work_root=self.work)
    def write_case(self, case):
        path = self.work / 'case.json'; path.write_text(json.dumps(case, ensure_ascii=False), encoding='utf-8'); return path
    def simple(self): return json.loads((FIXTURES / 'case-template.json').read_text('utf-8'))

    def test_real_pipeline_replays_all_forty_and_records_faults_without_scoring(self):
        report = self.replay()
        self.assertEqual(report['selected_cases'], 40)
        self.assertEqual(report['completed_cases'], 40)
        self.assertEqual(report['fixture_errors'], 0)
        self.assertFalse(report['quality_checks_executed'])
        failures = {row['error_code'] for c in report['cases'] for row in c['requests'] if row['error_code']}
        self.assertTrue({'timeout', 'budget_exceeded', 'rate_limit', 'model_not_found'} <= failures)
        self.assertFalse(list(self.work.iterdir()), 'ephemeral client data was not cleaned')

    def test_repeated_replay_is_structurally_identical_and_does_not_consult_expectations(self):
        one = self.replay('p1_concurrent_04', 'p1_follow_02', 'p1_error_01')
        two = self.replay('p1_concurrent_04', 'p1_follow_02', 'p1_error_01')
        self.assertEqual(one, two)
        case = self.simple(); case['expectations'][0]['criterion'] = '这是故意不可能满足的检查，回放器不能用它来生成答案。'
        report = run_replay([self.write_case(case)], work_root=self.work, pipeline=False)
        self.assertEqual(report['cases'][0]['requests'][0]['text'], '你好，有什么想聊的吗？')
        self.assertNotIn('pass', report['cases'][0])

    def test_single_agent_uses_actual_create_agent_and_tool_messages(self):
        case = self.simple()
        case['request']['model_fixture_ids'].append('after_tool')
        case['request']['tool_fixture_ids'] = ['search']
        case['fixtures']['models'][0]['outcome']['value'] = {'message': {'content': '', 'tool_calls': [
            {'id': 'call_search', 'type': 'function', 'function': {'name': 'web_search', 'arguments': '{"query":"测试","max_results":1}'}}]}}
        case['fixtures']['models'].append({'id': 'after_tool', 'stage': 'answer', 'delay_ms': 0, 'outcome': {'type': 'response', 'value': {'text': '已读取测试资料。'}}})
        case['fixtures']['tools'] = [{'id': 'search', 'name': 'web_search', 'arguments': {'query': '测试', 'max_results': 1}, 'delay_ms': 0,
                                    'outcome': {'type': 'response', 'value': {'status': 'ok', 'results': [{'title': '测试资料', 'url': 'https://example.test/fixed', 'snippet': '测试结论。'}]}}}]
        result = run_replay([self.write_case(case)], work_root=self.work, pipeline=False)['cases'][0]['requests'][0]
        self.assertEqual(result['replay_status'], 'completed')
        calls = [e for e in result['events'] if e['kind'] == 'model_call']
        self.assertEqual(len(calls), 2)
        self.assertTrue(any(row['role'] == 'tool' and '测试结论' in row['text'] for row in calls[1]['messages']))
        self.assertEqual(sum(e['kind'] == 'tool_call' for e in result['events']), 1)

    def test_three_images_reach_answer_stage_and_skip_text_organizer(self):
        row = self.replay('p1_image_04')['cases'][0]['requests'][0]
        calls = {e['stage']: e for e in row['events'] if e['kind'] == 'model_call'}
        self.assertEqual(calls['answer']['image_count'], 3)
        self.assertEqual(calls['intent']['image_count'], 0)
        self.assertNotIn('organize', calls)
        self.assertNotIn('data:image', json.dumps(row))

    def test_followup_uses_declared_history_and_confirmed_account(self):
        row = self.replay('p1_follow_02')['cases'][0]['requests'][0]
        call = next(e for e in row['events'] if e['kind'] == 'tool_call' and e['tool'] == 'bilibili_account')
        self.assertEqual(call['arguments']['uid'], '9000000000000001')
        self.assertIn('当前直播标题', row['text'])
        text = json.dumps([e for e in row['events'] if e['kind'] == 'model_call'], ensure_ascii=False)
        self.assertIn('他一般直播什么', text)

    def test_concurrency_finishes_fast_request_first_and_keeps_inputs_isolated(self):
        for cid in ('p1_concurrent_01', 'p1_concurrent_02', 'p1_concurrent_03', 'p1_concurrent_04'):
            rows = self.replay(cid)['cases'][0]['requests']
            self.assertLess(rows[1]['finished_at_ms'], rows[0]['finished_at_ms'])
            self.assertNotEqual(rows[0]['identity']['session_alias'], rows[1]['identity']['session_alias'])
        rows = self.replay('p1_concurrent_01')['cases'][0]['requests']
        first = json.dumps(rows[0]['events'], ensure_ascii=False); second = json.dumps(rows[1]['events'], ensure_ascii=False)
        self.assertNotIn('account_demo_b', first); self.assertNotIn('account_demo_a', second)

    def test_same_session_followup_reads_newly_committed_real_history(self):
        rows = self.replay('p1_concurrent_05')['cases'][0]['requests']
        self.assertLess(rows[0]['finished_at_ms'], rows[1]['finished_at_ms'])
        self.assertEqual(rows[0]['identity'], rows[1]['identity'])
        answer = next(e for e in rows[1]['events'] if e['kind'] == 'model_call' and e['stage'] == 'answer')
        self.assertTrue(any(r['role'] == 'assistant' and '已在这个会话记住' in r['text'] for r in answer['messages']))

    def test_missing_model_fixture_is_not_replaced_with_a_fabricated_answer(self):
        case = self.simple()
        case['request']['model_fixture_ids'] = []
        row = run_replay([self.write_case(case)], work_root=self.work)['cases'][0]['requests'][0]
        self.assertEqual(row['fixture_error'], 'missing_model_fixture')
        self.assertEqual(row['text'], '')
        self.assertTrue(any(e['kind'] == 'fixture_missing' and e['stage'] == 'answer' for e in row['events']))

    def test_virtual_long_delay_triggers_real_harness_budget_without_sleeping(self):
        case = self.simple(); case['fixtures']['models'][0]['delay_ms'] = 300000
        start = time.monotonic()
        report = run_replay([self.write_case(case)], work_root=self.work, pipeline=False)
        self.assertLess(time.monotonic() - start, 5)
        row = report['cases'][0]['requests'][0]
        self.assertEqual(row['error_code'], 'budget_exceeded')
        self.assertEqual(report['cases'][0]['virtual_elapsed_ms'], 300000)

    def test_network_guard_denies_http_socket_and_dns_then_restores_them(self):
        original = socket.create_connection
        with offline_network():
            for action in (lambda: requests.get('https://example.test/'), lambda: socket.create_connection(('example.test', 443)), lambda: socket.getaddrinfo('example.test', 443)):
                with self.assertRaises(FixtureFault) as raised: action()
                self.assertEqual(raised.exception.code, 'network_prohibited')
        self.assertIs(socket.create_connection, original)

    def test_failed_only_replay_filters_ids_and_rejects_invalid_or_unknown_reports(self):
        report = self.replay('p1_guide_01', 'p1_error_01')
        previous = self.work / 'previous.json'; previous.write_text(json.dumps(report), encoding='utf-8')
        retry = run_replay(FILES, previous=previous, work_root=self.work)
        self.assertEqual([r['case_id'] for r in retry['cases']], ['p1_error_01'])
        report['cases'][0]['case_id'] = 'unknown'; report['cases'][0]['retryable'] = True
        previous.write_text(json.dumps(report), encoding='utf-8')
        with self.assertRaises(ValueError): run_replay(FILES, previous=previous, work_root=self.work)
        previous.write_text('{"report_version":"1.0","cases":[{}]}', encoding='utf-8')
        with self.assertRaises(ValueError): run_replay(FILES, previous=previous, work_root=self.work)

    def test_cli_exports_report_and_refuses_overwriting_cases(self):
        path = self.write_case(self.simple()); output = self.work / 'report.json'
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(['replay', str(path), '--single-agent', '--output', str(output), '--work-dir', str(self.work)]), 0)
            before = path.read_bytes()
            self.assertEqual(main(['replay', str(path), '--output', str(path), '--work-dir', str(self.work)]), 2)
            self.assertEqual(path.read_bytes(), before)
        self.assertEqual(json.loads(output.read_text('utf-8'))['completed_cases'], 1)


if __name__ == '__main__': unittest.main()
