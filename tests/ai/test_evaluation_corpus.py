"""Verify coverage, portability and anonymity of the phase-one case corpus."""
from collections import Counter
import importlib.util
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from genshin_assistant.ai.evaluation.cases import load_case_document

ROOT = Path(__file__).resolve().parents[1] / 'fixtures' / 'ai_evaluation' / 'phase1'
CATEGORY_COUNTS = {'guides': 10, 'follow-ups': 8, 'accounts': 6, 'images': 6, 'errors': 4, 'concurrency': 6}


@unittest.skipUnless(importlib.util.find_spec('jsonschema'), 'install the optional evaluation dependency')
class EvaluationCorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
        cls.groups = {name: json.loads((ROOT / (name + '.json')).read_text(encoding='utf-8')) for name in CATEGORY_COUNTS}
        cls.cases = [case for cases in cls.groups.values() for case in cases]

    def test_all_forty_cases_validate_offline_with_existing_images(self):
        with patch('socket.create_connection', side_effect=AssertionError('network prohibited')):
            for name in CATEGORY_COUNTS:
                with self.subTest(category=name):
                    result = load_case_document(ROOT / (name + '.json'), check_files=True)
                    self.assertTrue(result.valid, result.issues)
        ids = [case['case_id'] for case in self.cases]
        self.assertEqual(len(ids), 40)
        self.assertEqual(len(set(ids)), 40)

    def test_manifest_matches_category_membership_and_distinguishes_origins(self):
        self.assertEqual(self.manifest['total'], 40)
        self.assertEqual(set(self.manifest['categories']), set(CATEGORY_COUNTS))
        for name, count in CATEGORY_COUNTS.items():
            self.assertEqual(len(self.groups[name]), count)
            self.assertEqual(self.manifest['categories'][name]['count'], count)
            self.assertEqual(self.manifest['categories'][name]['case_ids'], [c['case_id'] for c in self.groups[name]])
        provenance = {row['case_id']: row for row in self.manifest['provenance']}
        self.assertEqual(len(provenance), 40)
        self.assertEqual(set(provenance), {case['case_id'] for case in self.cases})
        self.assertEqual(Counter(row['source_kind'] for row in provenance.values()),
                         {'observed_rewrite': 15, 'regression_extension': 25})
        for name, cases in self.groups.items():
            for case in cases:
                item = provenance[case['case_id']]
                self.assertEqual(item['category'], name)
                self.assertTrue(item['basis'])
                expected = '已发生问题的脱敏改写' if item['source_kind'] == 'observed_rewrite' else '回归扩展'
                self.assertIn(expected, case['notes'])

    def test_fixture_links_and_account_arguments_are_synthetic(self):
        allowed_uids = {'900000000000000' + str(i) for i in range(1, 6)}
        for case in self.cases:
            with self.subTest(case=case['case_id']):
                raw = json.dumps(case, ensure_ascii=False)
                for uid in re.findall(r'https://space\.bilibili\.com/(\d+)', raw):
                    self.assertIn(uid, allowed_uids)
                for value in case['fixtures']['tools']:
                    self.assertIn(value['name'], {'web_search', 'bilibili_account'})
                    if value['name'] == 'bilibili_account':
                        self.assertIn(value['arguments']['uid'], allowed_uids)
                    if value['outcome']['type'] == 'response':
                        for row in value['outcome']['value'].get('results', []):
                            self.assertRegex(row['url'], r'^https://(?:example\.test/|space\.bilibili\.com/900000000000000[1-5]$)')
                self.assertNotRegex(raw, r'(?i)"(?:api_key|cookie|authorization|stoken|user_openid|group_openid)"\s*:')

    def test_followups_include_history_and_both_specific_and_ambiguous_targets(self):
        for case in self.groups['follow-ups']:
            self.assertIn('follow_up', case['scenario_tags'])
            roles = [turn['role'] for turn in case['request']['history']]
            self.assertIn('user', roles)
            self.assertIn('assistant', roles)
        account_cases = self.groups['accounts']
        self.assertTrue(any('clarification' == check.get('event') and check['count']['min'] == 1
                            for case in account_cases for check in case['expectations']))
        self.assertTrue(any(tool['name'] == 'bilibili_account' for case in account_cases for tool in case['fixtures']['tools']))

    def test_png_inputs_are_portable_and_include_one_and_three_image_requests(self):
        from PIL import Image
        paths = set()
        for case in self.groups['images']:
            self.assertIn('image', case['scenario_tags'])
            for fixture in case['fixtures']['images']:
                file = ROOT / fixture['path']
                self.assertTrue(file.resolve().is_relative_to(ROOT.resolve()))
                with Image.open(file) as im:
                    self.assertEqual(im.format, 'PNG')
                    self.assertEqual(im.size, (760, 440))
                    im.verify()
                self.assertIn('合成', fixture['description'])
                paths.add(fixture['path'])
        self.assertEqual(len(paths), 6)
        self.assertEqual(sorted(len(case['request']['image_fixture_ids']) for case in self.groups['images']), [1, 1, 1, 1, 1, 3])

    def test_failures_have_independent_classification_and_single_fallback(self):
        expected = {'timeout', 'budget_exceeded', 'rate_limit', 'model_not_found'}
        observed = set()
        for case in self.groups['errors']:
            outcomes = [f['outcome'] for category in ('models', 'tools') for f in case['fixtures'][category]]
            failures = {o['code'] for o in outcomes if o['type'] == 'error'}
            checked = {c['error_code'] for c in case['expectations'] if c['kind'] == 'failure'}
            self.assertEqual(checked, failures)
            observed.update(failures)
            self.assertTrue(any(c.get('event') == 'reply' and c.get('count') == {'min': 1, 'max': 1} for c in case['expectations']))
            self.assertTrue(any(c.get('stage') == 'format' and c.get('count') == {'min': 0, 'max': 0} for c in case['expectations']))
        self.assertEqual(observed, expected)

    def test_concurrency_documents_order_and_separates_owners(self):
        cross_group = cross_origin = same_session = failure = False
        for case in self.groups['concurrency']:
            a = case['identity']; extra = case['concurrent_requests'][0]; b = extra['identity']
            self.assertTrue(extra['start_after_ms'] > 0)
            self.assertIn('t=0', case['notes'])
            ma = next(m for m in case['fixtures']['models'] if m['id'] in case['request']['model_fixture_ids'])
            if a['session_alias'] == b['session_alias']:
                self.assertEqual(a, b)
                self.assertGreater(extra['start_after_ms'], ma['delay_ms'])
                same_session = True
            else:
                self.assertLess(extra['start_after_ms'], ma['delay_ms'])
                self.assertTrue(any(b['session_alias'] in c.get('forbidden_aliases', []) for c in case['expectations']))
            cross_group |= a['group_alias'] != b['group_alias'] and b['origin'] == 'qq_group'
            cross_origin |= a['origin'] != b['origin']
            failure |= ma['outcome']['type'] == 'error'
        self.assertTrue(all((cross_group, cross_origin, same_session, failure)))

    def test_calculation_fixture_keeps_expected_math_and_explicit_assumptions(self):
        code_case = next(c for c in self.cases if c['case_id'] == 'p1_guide_04')
        text = code_case['fixtures']['models'][0]['outcome']['value']['text']
        self.assertIn('```python', text)
        code = text.split('```python\n', 1)[1].split('```', 1)[0]
        # This is our checked-in, short synthetic example, not generated model code.
        namespace = {}; exec(code, namespace)
        result = namespace['skill_damage'](8, {'attack': 2000, 'damage_bonus': .5, 'crit_rate': .7, 'crit_damage': 1.4}, {8: 3.0})
        self.assertAlmostEqual(result['non_crit'], 4500)
        self.assertAlmostEqual(result['expected'], 8910)
        with self.assertRaises(ValueError):
            namespace['skill_damage'](7, {'crit_rate': .7}, {8: 3.0})
        self.assertIn('防御', code_case['expectations'][0]['criterion'])


if __name__ == '__main__':
    unittest.main()
