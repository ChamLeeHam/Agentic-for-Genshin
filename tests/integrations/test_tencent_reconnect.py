"""Reconnect regression tests using isolated files and simulated Tencent HTTP.

No real authorization, DPAPI, OCR, or live network is needed on macOS.
Run: python -m unittest test_tencent_reconnect test_tencent -v
"""
from tests.paths import REPO_ROOT
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from genshin_assistant.application.native_service import AssistantService
from genshin_assistant.integrations.tencent_docs import Credentials, TencentClient
from tests.integrations.test_tencent import LINK, SimulatedSession


HERE = REPO_ROOT
CONNECTION = {
    'client_id': 'test-client', 'open_id': 'test-user',
    'access_token': 'test-secret', 'link': LINK, 'remember': False,
}
OTHER_LINK = 'https://docs.qq.com/sheet/DSecondFixture?tab=sheet1'


class TencentReconnectTests(unittest.TestCase):
    def setUp(self):
        (HERE / 'tmp').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=HERE / 'tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'cards.xlsx'
        self.path.write_bytes((HERE / 'assets' / '塔罗牌.xlsx').read_bytes())
        # Any accidentally unmocked HTTP call is a test failure.
        self.network = patch('requests.sessions.Session.request',
                             side_effect=AssertionError('live network forbidden'))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.service = AssistantService(self.root / 'data', self.path)
        self.old_client, self.old_http = self.make_client('fixture-old-file')
        self.connect(self.old_client)
        self.service.qq_load({'sheet': '工作表1'})
        self.old_book = self.service.book
        self.service.row_edit({'name': '恋人', 'quantity': '7'})
        self.service.uids = {'123456789'}
        self.service.result_roles = {self.service.role}
        self.service.warnings = ['fixture warning']
        self.service.images = [{'path': str(self.root / 'fixture.png'), 'start': '魔法师'}]
        self.preview = self.service.online_preview({'verified': True})
        self.new_client, self.new_http = self.make_client('fixture-new-file')

    @staticmethod
    def make_client(file_id):
        session = SimulatedSession()
        client = TencentClient(Credentials('test-client', 'test-user', 'test-secret'), session)
        client.resolve = Mock(return_value=(file_id, 'sheet1'))
        return client, session

    def connect(self, client, **changes):
        values = {**CONNECTION, **changes}
        with patch("genshin_assistant.application.native_service.TencentClient", return_value=client) as factory:
            state = self.service.dispatch('qq_connect', values)
        self.assertEqual(factory.call_args.args[0], Credentials(
            values['client_id'], values['open_id'], values['access_token']))
        return state

    def assert_stale_save_blocked(self):
        old_cells, new_cells = copy.deepcopy(self.old_http.cells), copy.deepcopy(self.new_http.cells)
        with self.assertRaises(ValueError):
            self.service.online_save({'token': self.preview['token']})
        self.assertEqual(self.old_http.writes, [])
        self.assertEqual(self.new_http.writes, [])
        self.assertEqual(self.old_http.cells, old_cells)
        self.assertEqual(self.new_http.cells, new_cells)

    def assert_old_connection_preserved(self, state, revision):
        self.assertEqual(self.service.state(), state)
        self.assertEqual(self.service.revision, revision)
        self.assertIs(self.service.book, self.old_book)
        self.assertIs(self.service.qq_client, self.old_client)
        self.assertFalse(getattr(self.old_book, 'revoked', False))
        self.assertEqual(self.service.preview[0], self.preview['token'])
        self.assertTrue(self.old_client.headers)
        self.assertEqual(self.old_http.writes, [])
        self.assertEqual(self.new_http.writes, [])

    def test_switch_document_blocks_old_preview_before_any_write(self):
        self.connect(self.new_client, link=OTHER_LINK)
        self.assert_stale_save_blocked()

    def test_success_clears_online_target_and_recognition_results(self):
        images = copy.deepcopy(self.service.images)
        revision = self.service.revision
        state = self.connect(self.new_client, link=OTHER_LINK)
        self.assertIsNone(self.service.book)
        self.assertIsNone(self.service.preview)
        self.assertEqual(self.service.valid_sheets, [])
        self.assertEqual((self.service.sheet, self.service.role), ('', ''))
        self.assertEqual(state['book'], '')
        self.assertEqual(state['headers'], [])
        self.assertEqual(state['sheets'], [])
        self.assertEqual(state['uid'], '')
        self.assertEqual(state['image_roles'], [])
        self.assertEqual(state['warnings'], [])
        self.assertTrue(all(row['old'] is None and row['new'] is None
                            and not row['apply'] and not row['evidence']
                            for row in self.service.rows.values()))
        self.assertGreater(self.service.revision, revision)
        self.assertEqual(self.service.images, images)
        self.assertIs(self.service.qq_client, self.new_client)
        self.assertEqual(self.service.qq_file, 'fixture-new-file')

    def test_detached_workbook_is_revoked_even_when_reference_is_retained(self):
        self.connect(self.new_client, link=OTHER_LINK)
        self.assertTrue(getattr(self.old_book, 'revoked', False))
        self.assertEqual(self.old_client.headers, {})
        with self.assertRaisesRegex(ValueError, '重新连接'):
            self.old_book.replace_online('工作表1', '零落', {'恋人': 7}, self.root / 'backup')
        with self.assertRaisesRegex(ValueError, '重新连接'):
            self.old_book.add_header_online('工作表1', '新角色', 'C', self.root / 'backup')
        self.assertEqual(self.old_http.writes, [])

    def test_same_document_reconnect_also_requires_fresh_read_and_preview(self):
        self.new_client.resolve.return_value = ('fixture-old-file', 'sheet1')
        self.connect(self.new_client)
        self.assert_stale_save_blocked()
        self.assertIsNone(self.service.book)

    def test_changing_each_authorization_field_invalidates_old_preview(self):
        for field in ('client_id', 'open_id', 'access_token'):
            with self.subTest(field=field):
                self.old_client, self.old_http = self.make_client('fixture-old-file')
                self.new_client, self.new_http = self.make_client('fixture-new-file')
                self.connect(self.old_client)
                self.service.qq_load({'sheet': '工作表1'})
                self.old_book = self.service.book
                self.service.row_edit({'name': '恋人', 'quantity': '7'})
                self.preview = self.service.online_preview({'verified': True})
                self.connect(self.new_client, **{field: 'changed-fixture-value'})
                self.assert_stale_save_blocked()

    def test_preview_and_header_write_require_loading_new_document(self):
        self.connect(self.new_client, link=OTHER_LINK)
        for operation, params in (
            ('online_preview', {'verified': True}),
            ('header_targets', {}),
            ('header_add', {'name': '新角色', 'column': 'C'}),
            ('recheck', {}),
            ('total_formula', {}),
        ):
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                self.service.dispatch(operation, params)
        self.assertEqual(self.old_http.writes, [])
        self.assertEqual(self.new_http.writes, [])

    def test_fresh_read_edit_preview_save_writes_only_new_document_once(self):
        self.connect(self.new_client, link=OTHER_LINK)
        self.service.qq_load({'sheet': '工作表1'})
        self.assertEqual(self.service.book.file_id, 'fixture-new-file')
        self.assertIs(self.service.book.client, self.new_client)
        self.assertTrue(all(not row['apply'] for row in self.service.rows.values()))
        self.service.row_edit({'name': '恋人', 'quantity': '9'})
        fresh = self.service.online_preview({'verified': True})
        self.assertNotEqual(fresh['token'], self.preview['token'])
        self.assert_stale_save_blocked()
        result = self.service.online_save({'token': fresh['token']})
        self.assertFalse(result['pending'])
        self.assertEqual(self.old_http.writes, [])
        self.assertEqual(len(self.new_http.writes), 1)
        self.assertEqual(self.new_http.cells['B7']['cellValue'], {'number': 9})
        writes = [(method, url) for method, url, _ in self.new_http.calls if method != 'GET']
        self.assertTrue(all('fixture-new-file' in url for _, url in writes))
        with self.assertRaises(ValueError):
            self.service.online_save({'token': fresh['token']})
        self.assertEqual(len(self.new_http.writes), 1)

    def test_failed_new_sheet_read_cannot_restore_old_target_or_preview(self):
        self.connect(self.new_client, link=OTHER_LINK)
        with patch.object(self.new_client, 'read', side_effect=RuntimeError('fixture read failure')):
            with self.assertRaises(RuntimeError):
                self.service.qq_load({'sheet': '工作表1'})
        self.assertIsNone(self.service.book)
        self.assert_stale_save_blocked()

    def test_failed_resolution_preserves_previous_connection_and_preview(self):
        state, revision = self.service.state(), self.service.revision
        self.new_client.resolve.side_effect = RuntimeError('fixture resolve failure')
        with self.assertRaises(RuntimeError):
            self.connect(self.new_client, link=OTHER_LINK)
        self.assert_old_connection_preserved(state, revision)

    def test_failed_sheet_listing_preserves_previous_connection_and_preview(self):
        state, revision = self.service.state(), self.service.revision
        with patch.object(self.new_client, 'sheets', side_effect=RuntimeError('fixture sheets failure')):
            with self.assertRaises(RuntimeError):
                self.connect(self.new_client, link=OTHER_LINK)
        self.assert_old_connection_preserved(state, revision)

    def test_invalid_sheet_listing_preserves_previous_connection_and_preview(self):
        state, revision = self.service.state(), self.service.revision
        entry = {'title': '重复', 'sheetID': 'sheet1', 'isVisible': True}
        for entries in ([], [entry, {**entry, 'sheetID': 'sheet2'}], [{**entry, 'isVisible': False}]):
            with self.subTest(entries=entries), patch.object(self.new_client, 'sheets', return_value=entries):
                with self.assertRaises(ValueError):
                    self.connect(self.new_client, link=OTHER_LINK)
                self.assert_old_connection_preserved(state, revision)

    def test_failed_encryption_preserves_previous_connection_and_saved_credentials(self):
        saved = self.service.data / '腾讯文档授权.bin'
        saved.write_bytes(b'fixture-existing-encrypted-data')
        state, revision = self.service.state(), self.service.revision
        with patch("genshin_assistant.application.native_service.protected_bytes", side_effect=OSError('fixture encryption failure')):
            with self.assertRaises(OSError):
                self.connect(self.new_client, link=OTHER_LINK, remember=True)
        self.assert_old_connection_preserved(state, revision)
        self.assertEqual(saved.read_bytes(), b'fixture-existing-encrypted-data')
        self.assertFalse(saved.with_suffix('.tmp').exists())

    def test_failed_credential_write_preserves_previous_connection_and_preview(self):
        state, revision = self.service.state(), self.service.revision
        with patch("genshin_assistant.application.native_service.protected_bytes", return_value=b'fixture-encrypted-data'), \
                patch("genshin_assistant.application.native_service.Path.write_bytes", side_effect=OSError('fixture disk failure')):
            with self.assertRaises(OSError):
                self.connect(self.new_client, link=OTHER_LINK, remember=True)
        self.assert_old_connection_preserved(state, revision)
        self.assertFalse((self.service.data / '腾讯文档授权.tmp').exists())

    def test_failed_credential_replace_preserves_saved_file_and_cleans_temp(self):
        saved = self.service.data / '腾讯文档授权.bin'
        saved.write_bytes(b'fixture-existing-encrypted-data')
        state, revision = self.service.state(), self.service.revision
        with patch("genshin_assistant.application.native_service.protected_bytes", return_value=b'fixture-encrypted-data'), \
                patch("genshin_assistant.application.native_service.Path.replace", side_effect=OSError('fixture replace failure')):
            with self.assertRaises(OSError):
                self.connect(self.new_client, link=OTHER_LINK, remember=True)
        self.assert_old_connection_preserved(state, revision)
        self.assertEqual(saved.read_bytes(), b'fixture-existing-encrypted-data')
        self.assertFalse(saved.with_suffix('.tmp').exists())

    def test_failed_forgetting_saved_credentials_preserves_previous_connection(self):
        saved = self.service.data / '腾讯文档授权.bin'
        saved.write_bytes(b'fixture-existing-encrypted-data')
        state, revision = self.service.state(), self.service.revision
        with patch("genshin_assistant.application.native_service.Path.unlink", side_effect=OSError('fixture unlink failure')):
            with self.assertRaises(OSError):
                self.connect(self.new_client, link=OTHER_LINK, remember=False)
        self.assert_old_connection_preserved(state, revision)
        self.assertEqual(saved.read_bytes(), b'fixture-existing-encrypted-data')

    def test_connection_failure_still_allows_original_verified_save(self):
        self.new_client.resolve.side_effect = RuntimeError('fixture resolve failure')
        with self.assertRaises(RuntimeError):
            self.connect(self.new_client, link=OTHER_LINK)
        self.service.online_save({'token': self.preview['token']})
        self.assertEqual(self.old_http.cells['B7']['cellValue'], {'number': 7})
        self.assertEqual(len(self.old_http.writes), 1)
        self.assertEqual(self.new_http.writes, [])

    def test_successful_unremembered_connection_removes_saved_credentials(self):
        saved = self.service.data / '腾讯文档授权.bin'
        saved.write_bytes(b'fixture-existing-encrypted-data')
        self.connect(self.new_client, link=OTHER_LINK, remember=False)
        self.assertFalse(saved.exists())
        self.assert_stale_save_blocked()

    def test_successful_remembered_connection_invalidates_old_preview(self):
        with patch("genshin_assistant.application.native_service.protected_bytes", return_value=b'fixture-encrypted-data'):
            self.connect(self.new_client, link=OTHER_LINK, remember=True)
        self.assertEqual((self.service.data / '腾讯文档授权.bin').read_bytes(), b'fixture-encrypted-data')
        self.assert_stale_save_blocked()

    def test_successful_connection_preserves_active_local_workbook_and_results(self):
        self.service.open_book({'path': str(self.path)})
        self.service.row_edit({'name': '恋人', 'quantity': '8'})
        local_book = self.service.book
        rows = copy.deepcopy(self.service.rows)
        target = (self.service.sheet, self.service.role, list(self.service.valid_sheets))
        before = self.path.read_bytes()
        self.connect(self.new_client, link=OTHER_LINK)
        self.assertIs(self.service.book, local_book)
        self.assertEqual(self.service.rows, rows)
        self.assertEqual((self.service.sheet, self.service.role, self.service.valid_sheets), target)
        self.assertEqual(self.path.read_bytes(), before)
        self.service.save_local({'verified': True})
        self.assertEqual(self.service.book.inventory(self.service.sheet, self.service.role)['恋人'], 8)
        self.assertEqual(self.old_http.writes, [])
        self.assertEqual(self.new_http.writes, [])


if __name__ == '__main__':
    unittest.main()
