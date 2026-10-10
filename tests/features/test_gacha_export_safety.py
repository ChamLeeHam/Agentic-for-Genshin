"""Export path/atomicity regression tests; only synthetic local archives."""
from tests.paths import REPO_ROOT
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from genshin_assistant.features.gacha import ArchiveStore, GachaError
from tests.features.test_gacha import row

HERE = REPO_ROOT
UID, OTHER = '123456789', '987654321'


class GachaExportSafetyTests(unittest.TestCase):
    def setUp(self):
        (HERE / 'tmp').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=HERE / 'tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ArchiveStore(self.root / 'records')
        self.store.save_many([(UID, 'cn_gf01', [row(1, uid=UID)]),
                              (OTHER, 'cn_gf01', [row(2, uid=OTHER)])])
        # Generate a real backup as well as both current account archives.
        self.store.save_many([(OTHER, 'cn_gf01', [row(3, uid=OTHER)])])
        self.before = self.internal_files()

    def internal_files(self):
        return {str(p.relative_to(self.store.directory)): p.read_bytes()
                for p in self.store.directory.rglob('*') if p.is_file()}

    def assert_protected(self, target):
        with self.assertRaises(GachaError):
            self.store.export(UID, target)
        self.assertEqual(self.internal_files(), self.before)
        self.assertEqual(len(self.store.load(OTHER)['list']), 2)

    def test_cannot_overwrite_own_archive(self):
        self.assert_protected(self.store.directory / (UID + '.json'))

    def test_cannot_overwrite_other_account_archive(self):
        self.assert_protected(self.store.directory / (OTHER + '.json'))

    def test_cannot_overwrite_existing_backup(self):
        self.assert_protected(next((self.store.directory / '备份').glob('*.json')))

    def test_cannot_create_new_file_or_subdirectory_inside_archives(self):
        target = self.store.directory / 'nested' / 'export.json'
        self.assert_protected(target)
        self.assertFalse(target.parent.exists())

    def test_parent_traversal_cannot_enter_archives(self):
        outside = self.root / 'outside'
        outside.mkdir()
        self.assert_protected(outside / '..' / 'records' / (OTHER + '.json'))

    def test_directory_symlink_cannot_enter_archives(self):
        alias = self.root / 'alias'
        try: alias.symlink_to(self.store.directory, target_is_directory=True)
        except OSError as exc: self.skipTest('Directory symlinks unavailable: ' + str(exc))
        self.assert_protected(alias / (OTHER + '.json'))

    def test_file_symlink_cannot_target_internal_backup(self):
        alias = self.root / 'export.json'
        try: alias.symlink_to(next((self.store.directory / '备份').glob('*.json')))
        except OSError as exc: self.skipTest('File symlinks unavailable: ' + str(exc))
        self.assert_protected(alias)

    def test_sibling_with_shared_name_prefix_is_valid(self):
        target = self.root / 'records-export' / 'export.json'
        result = self.store.export(UID, target)
        self.assertEqual(result['count'], 1)
        self.assertEqual(json.loads(target.read_text(encoding='utf-8'))['hk4e'][0]['uid'], UID)
        self.assertEqual(self.internal_files(), self.before)

    def test_external_export_roundtrip_and_existing_target_replacement(self):
        target = self.root / 'export.json'
        target.write_text('old external export')
        self.store.export(UID, target)
        imported = ArchiveStore(self.root / 'imported')
        self.assertEqual(imported.import_file(target)[0]['added'], 1)
        self.assertEqual(imported.load(UID)['list'], self.store.load(UID)['list'])
        self.assertEqual(len(self.store.load(UID)['list']), 1)
        self.assertEqual(self.store.load(OTHER)['uid'], OTHER)
        self.assertEqual(self.internal_files(), self.before)

    def test_export_does_not_reuse_preexisting_temp_file(self):
        target = self.root / 'export.json'
        temporary = target.with_suffix('.tmp')
        temporary.write_bytes(b'other operation temporary data')
        self.store.export(UID, target)
        self.assertTrue(temporary.exists())
        self.assertEqual(temporary.read_bytes(), b'other operation temporary data')
        self.assertEqual(self.internal_files(), self.before)

    def test_temp_symlink_cannot_corrupt_other_account(self):
        target = self.root / 'export.json'
        alias = target.with_suffix('.tmp')
        try: alias.symlink_to(self.store.directory / (OTHER + '.json'))
        except OSError as exc: self.skipTest('File symlinks unavailable: ' + str(exc))
        self.store.export(UID, target)
        self.assertEqual(self.internal_files(), self.before)
        self.assertEqual(len(self.store.load(OTHER)['list']), 2)
        self.assertFalse(target.is_symlink())

    def test_failed_replace_preserves_existing_target_and_cleans_temp(self):
        target = self.root / 'export.json'
        target.write_bytes(b'previous external data')
        before = set(self.root.iterdir())
        with patch("genshin_assistant.features.gacha.Path.replace", side_effect=OSError('fixture replace failure')):
            with self.assertRaises(OSError): self.store.export(UID, target)
        self.assertEqual(target.read_bytes(), b'previous external data')
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(self.internal_files(), self.before)

    def test_failed_encoding_preserves_existing_target_and_cleans_temp(self):
        target = self.root / 'export.json'
        target.write_bytes(b'previous external data')
        before = set(self.root.iterdir())
        with patch("genshin_assistant.features.gacha.json.dumps", side_effect=ValueError('fixture encoding failure')):
            with self.assertRaises(ValueError): self.store.export(UID, target)
        self.assertEqual(target.read_bytes(), b'previous external data')
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(self.internal_files(), self.before)


if __name__ == '__main__': unittest.main()
