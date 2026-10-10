"""Select the latest matching document/sheet/role backup; simulated reads only."""
from tests.paths import REPO_ROOT
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from genshin_assistant.application.native_service import AssistantService
from genshin_assistant.integrations.tencent_docs import Credentials, OnlineWorkbook, TencentClient, VerificationPending
from tests.integrations.test_tencent import LINK, SimulatedSession

HERE = REPO_ROOT


class TencentRecheckSelectionTests(unittest.TestCase):
    def setUp(self):
        (HERE / 'tmp').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=HERE / 'tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        network = patch('requests.sessions.Session.request', side_effect=AssertionError('live HTTP forbidden'))
        network.start(); self.addCleanup(network.stop)
        self.service = AssistantService(self.root / 'data', HERE / 'assets' / '塔罗牌.xlsx')
        self.http = SimulatedSession()
        self.client = TencentClient(Credentials('test-client', 'test-user', 'test-secret'), self.http)
        file_id, _ = self.client.resolve(LINK)
        self.client.sheets(file_id)
        snapshot = self.client.read(file_id, 'sheet1')
        self.service.book = OnlineWorkbook(self.client, file_id, LINK, {'工作表1': snapshot})
        self.service.valid_sheets = ['工作表1']; self.service.sheet = '工作表1'
        self.service.role = next(iter(snapshot.layout['headers']))
        self.service._reset_results()
        self.backups = self.service.data / '腾讯文档备份'
        self.backups.mkdir()
        self.before_cells = copy.deepcopy(self.http.cells)
        self.http.calls.clear()

    def record(self, name, modified, **changes):
        col = self.service.book.layout(self.service.sheet)['headers'][self.service.role]
        body = {'url': LINK, 'sheet': self.service.sheet, 'role': self.service.role,
                'plan': [{'address': col + '7', 'label': '恋人', 'after': '1', 'quantity': 1}],
                'status': '已提交，待复核', **changes}
        path = self.backups / ('腾讯文档_' + name + '.json')
        path.write_text(json.dumps(body, ensure_ascii=False), encoding='utf-8')
        os.utime(path, (modified, modified))
        return path

    def assert_selected(self, path):
        result = self.service.recheck()['outcome']
        self.assertEqual(result['backup'], str(path))
        self.assertEqual(result['role'], self.service.role)
        self.assertTrue(result['read_only'])
        self.assertEqual(self.http.writes, [])
        self.assertEqual(self.http.cells, self.before_cells)
        self.assertTrue(all(method == 'GET' for method, _, _ in self.http.calls))

    def test_newer_other_sheet_does_not_block_current_sheet(self):
        matching = self.record('current', 100)
        unrelated = self.record('other-sheet', 200, sheet='其他工作表')
        before = unrelated.read_bytes()
        self.assert_selected(matching)
        self.assertEqual(unrelated.read_bytes(), before)

    def test_newer_other_role_does_not_recheck_wrong_column(self):
        matching = self.record('current', 100)
        other_role = list(self.service.book.layout(self.service.sheet)['headers'])[1]
        self.record('other-role', 200, role=other_role,
                    plan=[{'address': 'C7', 'label': '恋人', 'after': '1', 'quantity': 1}])
        self.assert_selected(matching)

    def test_newer_other_document_is_ignored(self):
        matching = self.record('current', 100)
        self.record('other-document', 200, url='https://docs.qq.com/sheet/DAnotherFixture')
        self.assert_selected(matching)

    def test_document_identity_ignores_tab_and_other_query_parameters(self):
        matching = self.record('query-variant', 100,
                               url='https://docs.qq.com/sheet/DTestFixture?tab=oldTab&foo=bar')
        self.assert_selected(matching)

    def test_malformed_json_is_skipped(self):
        matching = self.record('current', 100)
        bad = self.record('broken', 200)
        bad.write_text('{broken JSON')
        self.assert_selected(matching)

    def test_json_array_is_skipped(self):
        matching = self.record('current', 100)
        bad = self.record('array', 200)
        bad.write_text('[]')
        self.assert_selected(matching)

    def test_invalid_url_record_is_skipped(self):
        matching = self.record('current', 100)
        self.record('invalid-url', 200, url='https://evil.example/sheet/DTestFixture')
        self.assert_selected(matching)

    def test_latest_matching_record_wins(self):
        old = self.record('old', 100)
        latest = self.record('latest', 200)
        before = old.read_bytes()
        self.assert_selected(latest)
        self.assertEqual(old.read_bytes(), before)

    def test_no_matching_context_reports_no_record_without_reading_or_writing(self):
        self.record('other-sheet', 100, sheet='其他工作表')
        with self.assertRaisesRegex(ValueError, '没有找到'):
            self.service.recheck()
        self.assertEqual(self.http.calls, [])
        self.assertEqual(self.http.writes, [])

    def test_latest_mismatch_is_reported_instead_of_falling_back_to_older_success(self):
        old = self.record('old', 100)
        latest = self.record('latest', 200,
                             plan=[{'address': 'B7', 'label': '恋人', 'after': '9', 'quantity': 9}])
        before = old.read_bytes()
        with self.assertRaises(VerificationPending) as error:
            self.service.recheck()
        self.assertEqual(error.exception.backup, str(latest))
        self.assertEqual(old.read_bytes(), before)
        self.assertEqual(self.http.writes, [])

    def test_matching_read_failure_is_not_hidden_by_older_record(self):
        self.record('old', 100); self.record('latest', 200)
        with patch.object(self.client, 'read', side_effect=RuntimeError('fixture read failure')) as read:
            with self.assertRaisesRegex(RuntimeError, 'fixture read failure'):
                self.service.recheck()
        read.assert_called_once()
        self.assertEqual(self.http.writes, [])

    def test_switching_role_selects_that_roles_record(self):
        self.record('first-role', 200)
        second = list(self.service.book.layout(self.service.sheet)['headers'])[1]
        self.service.context({'role': second})
        matching = self.record('second-role', 100)
        self.assert_selected(matching)


if __name__ == '__main__': unittest.main()
