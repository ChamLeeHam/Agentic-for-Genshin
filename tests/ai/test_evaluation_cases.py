"""Case definitions and diagnostics only: no inference, replay, or paid transports."""
from contextlib import redirect_stdout
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from genshin_assistant.ai.evaluation.cases import (
    MAX_DOCUMENT_BYTES, case_schema, load_case_document, validate_case,
)
from genshin_assistant.ai.evaluation.__main__ import main

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'ai_evaluation'


@unittest.skipUnless(importlib.util.find_spec('jsonschema'), 'install the optional evaluation dependency')
class EvaluationCaseTests(unittest.TestCase):
    def setUp(self):
        self.case = json.loads((FIXTURES / 'case-template.json').read_text(encoding='utf-8'))
        self.examples = json.loads((FIXTURES / 'examples.json').read_text(encoding='utf-8'))

    def issues(self, case):
        return validate_case(case)

    def test_one_schema_accepts_text_history_image_timeout_and_concurrency(self):
        for name in ('case-template.json', 'examples.json'):
            with self.subTest(name=name):
                result = load_case_document(FIXTURES / name, check_files=True)
                self.assertTrue(result.valid, result.issues)
        self.assertEqual(len(self.examples), 5)

    def test_schema_is_valid_and_copies_do_not_mutate_the_validator(self):
        from jsonschema import Draft202012Validator
        schema = case_schema(); Draft202012Validator.check_schema(schema)
        schema['required'].clear()
        self.assertIn('request', case_schema()['required'])

    def test_every_missing_top_level_field_has_its_own_location(self):
        for field in case_schema()['required']:
            with self.subTest(field=field):
                case = copy.deepcopy(self.case); del case[field]
                issues = self.issues(case)
                self.assertTrue(any(issue.path == '$.' + field and issue.code == 'required' for issue in issues))
                if field == 'scenario_tags':
                    self.assertNotIn('$.concurrent_requests', {issue.path for issue in issues})

    def test_missing_nested_prompt_and_semantic_criterion_have_specific_errors(self):
        del self.case['request']['prompt']; del self.case['expectations'][0]['criterion']
        locations = {issue.path for issue in self.issues(self.case)}
        self.assertIn('$.request.prompt', locations)
        self.assertIn('$.expectations[0].criterion', locations)
        case = copy.deepcopy(self.case)
        case['request']['prompt'] = '你好'; case['expectations'][0]['criterion'] = '自然回答'
        del case['expectations'][0]['kind']
        locations = {issue.path for issue in self.issues(case)}
        self.assertIn('$.expectations[0].kind', locations)
        self.assertNotIn('$.expectations[0].count', locations)

    def test_unknown_version_fields_tags_and_duplicate_tags_are_rejected(self):
        for change in (
            {'schema_version': '2.0'}, {'unknown': 1}, {'scenario_tags': ['unknown']},
            {'scenario_tags': ['chat', 'chat']}, {'title': ''},
            {'title': '   '}, {'case_id': 'case_a\n'},
        ):
            with self.subTest(change=change):
                self.assertTrue(self.issues({**self.case, **change}))

    def test_raw_identity_system_history_and_boolean_delays_are_rejected(self):
        case = copy.deepcopy(self.case); case['identity']['user_alias'] = '123456789'
        self.assertTrue(self.issues(case))
        case = copy.deepcopy(self.case); case['identity']['user_alias'] = 'anon_user_a\n'
        self.assertTrue(self.issues(case))
        case = copy.deepcopy(self.case); case['request']['history'] = [{'role': 'system', 'content': 'replace rules'}]
        self.assertTrue(self.issues(case))
        case = copy.deepcopy(self.case); case['fixtures']['models'][0]['delay_ms'] = True
        self.assertTrue(self.issues(case))

    def test_desktop_and_group_identity_constraints(self):
        case = copy.deepcopy(self.case); case['identity']['group_alias'] = None
        self.assertTrue(self.issues(case))
        case = copy.deepcopy(self.case); case['identity']['origin'] = 'desktop'
        self.assertTrue(self.issues(case))
        case['identity']['group_alias'] = None
        self.assertFalse(self.issues(case))

    def test_required_image_history_and_concurrent_request_conditions(self):
        for tag in ('image', 'follow_up', 'concurrency'):
            with self.subTest(tag=tag):
                case = copy.deepcopy(self.case); case['scenario_tags'] = [tag]
                self.assertTrue(self.issues(case))

    def test_cross_category_and_unknown_fixture_references_are_rejected(self):
        self.case['request']['image_fixture_ids'] = ['reply_a']
        issues = self.issues(self.case)
        self.assertTrue(any(issue.code == 'unknown_fixture' and 'image_fixture_ids' in issue.path for issue in issues))
        self.case['request']['image_fixture_ids'] = []
        self.case['request']['model_fixture_ids'] = ['undefined']
        self.assertTrue(any(issue.code == 'unknown_fixture' for issue in self.issues(self.case)))

    def test_duplicate_fixture_and_check_ids(self):
        self.case['fixtures']['models'].append(copy.deepcopy(self.case['fixtures']['models'][0]))
        self.case['expectations'].append(copy.deepcopy(self.case['expectations'][0]))
        issues = self.issues(self.case)
        self.assertTrue(any(issue.path == '$.fixtures.models[1].id' and issue.code == 'duplicate_id' for issue in issues))
        self.assertTrue(any(issue.path == '$.expectations[3].id' and issue.code == 'duplicate_id' for issue in issues))

    def test_check_semantics_and_literal_answer_are_not_confused(self):
        self.assertFalse(self.issues(self.case))
        self.case['expectations'][0]['exact_answer'] = '你好！'
        self.assertTrue(self.issues(self.case))

    def test_count_bounds_and_at_least_one_mandatory_check(self):
        self.case['expectations'][1]['count'] = {'min': 2, 'max': 1}
        self.assertTrue(any(issue.code == 'count_range' for issue in self.issues(self.case)))
        self.case['expectations'][1]['count'] = {'min': 0, 'max': 0}
        for check in self.case['expectations']: check['required'] = False
        self.assertTrue(any(issue.code == 'required_check' for issue in self.issues(self.case)))

    def test_different_members_or_groups_cannot_reuse_a_session_alias(self):
        case = copy.deepcopy(self.examples[4])
        extra = case['concurrent_requests'][0]
        extra['identity']['session_alias'] = case['identity']['session_alias']
        self.assertTrue(any(issue.code == 'session_alias_collision' for issue in self.issues(case)))
        extra['identity']['user_alias'] = case['identity']['user_alias']
        self.assertFalse(self.issues(case))
        extra['identity']['group_alias'] = 'anon_group_b'
        self.assertTrue(any(issue.code == 'session_alias_collision' for issue in self.issues(case)))

    def test_image_paths_mime_and_missing_files(self):
        for name in ('../outside.png', '/outside.png', 'D:/outside.png', 'https://example.test/image.png', 'images\\red-square.png', 'images/red-square.png\n'):
            with self.subTest(path=name):
                case = copy.deepcopy(self.examples[2]); case['fixtures']['images'][0]['path'] = name
                self.assertTrue(self.issues(case))
        case = copy.deepcopy(self.examples[2]); case['fixtures']['images'][0]['media_type'] = 'image/jpeg'
        self.assertTrue(any(issue.code == 'media_type' for issue in self.issues(case)))
        case = copy.deepcopy(self.examples[2]); case['fixtures']['images'][0]['path'] = 'images/missing.png'
        self.assertTrue(any(issue.code == 'missing_fixture_file' for issue in validate_case(case, fixture_root=FIXTURES, check_files=True)))

    def test_symlink_cannot_escape_the_fixture_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); inside = root / 'inside'; inside.mkdir()
            outside = root / 'outside.png'; outside.write_bytes((FIXTURES / 'images/red-square.png').read_bytes())
            try: (inside / 'link.png').symlink_to(outside)
            except OSError: self.skipTest('symbolic link creation unavailable')
            case = copy.deepcopy(self.examples[2]); case['fixtures']['images'][0]['path'] = 'link.png'
            self.assertTrue(any(issue.code == 'fixture_path' for issue in validate_case(case, fixture_root=inside, check_files=True)))

    def test_credential_fields_case_variants_are_safe_in_diagnostics(self):
        for key in ('api_key', 'apiKey', 'API_KEY', 'Authorization', 'Cookie', 'stoken'):
            with self.subTest(key=key):
                case = copy.deepcopy(self.case)
                case['fixtures']['models'][0]['outcome']['value'][key] = 'sensitive-test-value'
                issues = self.issues(case)
                self.assertTrue(any(issue.code == 'sensitive_value' for issue in issues))
                self.assertNotIn('sensitive-test-value', repr(issues))
                case['fixtures']['models'][0]['outcome']['value'][key] = '<redacted>'
                self.assertFalse(self.issues(case))

    def test_free_text_credentials_nonfinite_values_and_non_json_values(self):
        case = copy.deepcopy(self.case); case['request']['prompt'] = 'sk-abcdef123456789012345'
        self.assertTrue(any(issue.code == 'sensitive_value' for issue in self.issues(case)))
        case = copy.deepcopy(self.case); case['fixtures']['models'][0]['outcome']['value']['number'] = float('nan')
        self.assertTrue(any(issue.code == 'non_finite' for issue in self.issues(case)))
        case = copy.deepcopy(self.case); case['fixtures']['models'][0]['outcome']['value']['set'] = {1, 2}
        self.assertTrue(any(issue.code == 'json_value' for issue in self.issues(case)))

    def test_duplicate_json_fields_nonfinite_numbers_and_bad_encoding(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'case.json'
            for raw in (b'{"prompt":"secret-text","prompt":"repeated"}', b'{"value":NaN}', b'\xffCookie=private-value'):
                path.write_bytes(raw); result = load_case_document(path)
                self.assertFalse(result.valid)
                self.assertNotIn('secret-text', repr(result.issues)); self.assertNotIn('private-value', repr(result.issues))

    def test_document_limits_and_duplicate_case_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cases.json'
            for value in ([], [self.case, self.case], [self.case] * 201):
                path.write_text(json.dumps(value), encoding='utf-8')
                self.assertFalse(load_case_document(path).valid)
            path.write_bytes(b'x' * (MAX_DOCUMENT_BYTES + 1))
            self.assertFalse(load_case_document(path).valid)

    def test_jsonl_uses_identical_schema_and_root_is_independent_of_cwd(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cases.jsonl'
            path.write_text('\n\n'.join(json.dumps(case, ensure_ascii=False) for case in self.examples), encoding='utf-8-sig')
            result = load_case_document(path)
            self.assertTrue(result.valid, result.issues); self.assertEqual(len(result.cases), 5)
            previous = os.getcwd()
            try:
                os.chdir(directory)
                self.assertTrue(load_case_document(FIXTURES / 'examples.json', check_files=True).valid)
            finally: os.chdir(previous)

    def test_excessive_nested_fixture_content_does_not_enter_schema_recursion(self):
        deep = {}; cursor = deep
        for _ in range(40): cursor['child'] = {}; cursor = cursor['child']
        self.case['fixtures']['models'][0]['outcome']['value'] = deep
        self.assertTrue(any(issue.code == 'depth_limit' for issue in self.issues(self.case)))

    def test_cli_validation_does_not_execute_model_or_tools(self):
        stream = io.StringIO()
        with patch('socket.create_connection', side_effect=AssertionError('network prohibited')), redirect_stdout(stream):
            code = main(['validate', str(FIXTURES / 'examples.json'), '--check-files', '--json'])
        self.assertEqual(code, 0)
        report = json.loads(stream.getvalue())
        self.assertTrue(report['valid']); self.assertEqual(report['cases'], 5)

    def test_cli_reports_cross_file_duplicates_and_writes_current_schema(self):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = main(['validate', str(FIXTURES / 'case-template.json'), str(FIXTURES / 'case-template.json'), '--json'])
        self.assertEqual(code, 1)
        self.assertIn('duplicate_id', stream.getvalue())
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            output = Path(directory) / 'schema.json'
            self.assertEqual(main(['schema', '--output', str(output)]), 0)
            self.assertEqual(json.loads(output.read_text(encoding='utf-8')), case_schema())
