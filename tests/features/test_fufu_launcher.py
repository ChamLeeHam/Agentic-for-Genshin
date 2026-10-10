import json
import hashlib
from pathlib import Path
import tempfile
import unittest
from genshin_assistant.features.launcher.configuration import PluginLauncher, PluginIni, SETTINGS, DLL_NAME, validate_values


def fixture_bytes():
    text = "; preserved comment\r\n[General]\r\nName=Test Main Plugin\r\nVersion=1.7\r\n"
    for setting in SETTINGS:
        value = str(int(setting.default)) if setting.kind == "bool" else f"{setting.default:g}"
        text += f"\r\n[{setting.key}]\r\nName=保留的名称\r\nType={'bool' if setting.kind == 'bool' else setting.kind}\r\nValue={value}\r\n"
    text += "\r\n[DEV]\r\nValue=secret-debug\r\n[UnknownFuture]\r\nValue=73\r\n"
    return b"\xef\xbb\xbf" + text.encode("utf-8")


class FufuTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.package = self.root / "bundled plugin"
        self.package.mkdir()
        payload = b"fake DLL: never load"
        (self.package / DLL_NAME).write_bytes(payload)
        (self.package / "manifest.json").write_text(json.dumps({"dll_sha256": hashlib.sha256(payload).hexdigest(), "version": "test"}), "utf-8")
        self.injector = self.root / "own injector/GenshinAssistant.Injector.exe"
        self.injector.parent.mkdir()
        self.injector.write_bytes(b"fake helper: never run")
        self.game = self.root / "game path/YuanShen.exe"
        self.game.parent.mkdir()
        self.game.write_bytes(b"fake game: never execute")
        self.service = PluginLauncher(self.root / "own data", discover=False, package=self.package, injector=self.injector)
        self.service.save({"game_path": str(self.game), "game_uid": "123456789"})
        self.plugin = Path(self.service.view()["plugin_path"]).parent
        self.ini = self.plugin / "config.ini"
        self.original = fixture_bytes()
        self.ini.write_bytes(self.original)

    def tearDown(self):
        self.temp.cleanup()

    def test_read_only_detection_and_default_off(self):
        snapshot = self.service.view()
        self.assertFalse(snapshot["inject_enabled"])
        self.assertTrue(snapshot["plugin_ready"])
        self.assertEqual(len(snapshot["fields"]), 21)
        self.assertEqual(self.ini.read_bytes(), self.original)
        self.assertFalse((self.service.folder / "配置备份").exists())

    def test_save_own_preset_without_applying_external_config(self):
        self.service.save({"values": {"FpsUnlock": True, "TargetFps": 144}})
        self.assertEqual(self.ini.read_bytes(), self.original)
        restored = PluginLauncher(self.root / "own data", discover=False, package=self.package, injector=self.injector)
        self.assertEqual(restored.view()["values"]["TargetFps"], 144)
        self.assertEqual(restored.view({"plugin_values": True})["values"]["TargetFps"], 120)

    def test_patch_preserves_bom_crlf_unknown_developer_and_names(self):
        before = PluginIni(self.original)
        patched = before.patched({"TargetFps": 144, "FpsUnlock": True})
        expected = self.original.replace(b"[TargetFps]\r\nName=" + "保留的名称".encode() + b"\r\nType=int\r\nValue=120", b"[TargetFps]\r\nName=" + "保留的名称".encode() + b"\r\nType=int\r\nValue=144").replace(b"[FpsUnlock]\r\nName=" + "保留的名称".encode() + b"\r\nType=bool\r\nValue=0", b"[FpsUnlock]\r\nName=" + "保留的名称".encode() + b"\r\nType=bool\r\nValue=1")
        self.assertEqual(patched, expected)

    def test_apply_backs_up_original_and_only_changes_allowlist(self):
        snapshot = self.service.view()
        self.service.save({"values": {"TargetFps": 144}})
        result = self.service.apply({"config_hash": snapshot["config_hash"]})
        self.assertEqual(Path(result["backup"]).read_bytes(), self.original)
        self.assertEqual(PluginIni(self.ini.read_bytes()).values["TargetFps"], 144)
        self.assertEqual(PluginIni(self.ini.read_bytes()).parser.get("DEV", "Value"), "secret-debug")
        second = self.service.apply({"config_hash": result["config_hash"]})
        self.assertEqual(second["backup"], "")

    def test_changed_ini_is_never_overwritten(self):
        snapshot = self.service.view()
        self.service.save({"values": {"TargetFps": 144}})
        changed = self.original.replace(b"Value=120", b"Value=165")
        self.ini.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "发生变化"):
            self.service.apply({"config_hash": snapshot["config_hash"]})
        self.assertEqual(self.ini.read_bytes(), changed)

    def test_save_does_not_advance_original_expected_hash(self):
        snapshot = self.service.view()
        self.ini.write_bytes(self.original + b"\r\n; external edit")
        self.service.save({"values": {"TargetFps": 144}})
        with self.assertRaises(ValueError):
            self.service.apply({"config_hash": snapshot["config_hash"]})

    def test_off_launch_has_no_injection_args_no_apply_and_needs_no_plugin(self):
        self.service.save({"values": {"FpsUnlock": True}})
        plan = self.service.plan({})
        self.assertFalse(plan["inject"])
        self.assertEqual(plan["arguments"], [])
        self.assertEqual(Path(plan["exe"]), self.game)
        self.assertEqual(self.ini.read_bytes(), self.original)

    def test_injection_plan_uses_own_helper_without_external_launcher(self):
        snapshot = self.service.view()
        self.service.save({"inject_enabled": True, "values": {"TargetFps": 144}})
        result = self.service.plan({"config_hash": snapshot["config_hash"]})
        self.assertTrue(result["inject"])
        self.assertEqual(Path(result["exe"]), self.injector)
        self.assertEqual(result["arguments"][:4], ["--game", str(self.game.resolve()), "--plugin", str((self.plugin / DLL_NAME).resolve())])
        self.assertNotIn("--elevated-inject", result["arguments"])
        self.assertEqual(json.loads((self.plugin / "uids.json").read_text())["accounts"][0]["uid"], "123456789")
        self.assertEqual(PluginIni(self.ini.read_bytes()).values["TargetFps"], 144)

    def test_tampered_bundle_or_owned_dll_blocks_before_apply(self):
        self.service.save({"inject_enabled": True, "values": {"TargetFps": 144}})
        old = self.service.view()["config_hash"]
        (self.plugin / DLL_NAME).write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "替换或损坏"):
            self.service.plan({"config_hash": old})
        self.assertEqual(self.ini.read_bytes(), self.original)

    def test_preset_create_switch_rename_delete(self):
        original_id = self.service.view()["preset_id"]
        new = self.service.save({"new_preset": True, "preset_name": "截图配置", "values": {"FovUnlock": True, "FovValue": 100}})
        self.assertNotEqual(new["preset_id"], original_id)
        self.assertEqual(self.service.view({"preset_id": original_id})["values"]["FovValue"], 90)
        renamed = self.service.save({"preset_name": "另一套"})
        self.assertEqual(renamed["preset_name"], "另一套")
        deleted = self.service.delete({"preset_id": new["preset_id"]})
        self.assertEqual(len(deleted["presets"]), 1)
        with self.assertRaises(ValueError):
            self.service.delete({"preset_id": original_id})

    def test_unsupported_sections_disabled_not_created(self):
        self.ini.write_bytes(b"[General]\nName=Old\n[FpsUnlock]\nValue=0\n")
        view = self.service.view()
        self.assertEqual(sum(f["supported"] for f in view["fields"]), 2)
        self.assertFalse(next(f for f in view["fields"] if f["key"] == "TouchScreen")["supported"])
        self.service.save({"values": {"FpsUnlock": True, "TouchScreen": True}})
        self.service.apply({"config_hash": view["config_hash"]})
        self.assertEqual(self.ini.read_bytes(), b"[General]\nName=Old\n[FpsUnlock]\nValue=1\n")

    def test_invalid_values_unknown_keys_and_paths(self):
        for values in ({"TargetFps": 0}, {"TargetFps": 144.5}, {"RenderScaleValue": .001}, {"FovValue": 200}, {"FovValue": float("nan")}, {"FpsUnlock": 1}, {"DEV": True}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.service.save({"values": values})
        with self.assertRaises(ValueError):
            self.service.save({"inject_enabled": "yes"})
        self.service.save({"game_path": str(self.injector)})
        with self.assertRaises(ValueError):
            self.service.plan({})

    def test_ini_duplicate_values_and_sections_rejected(self):
        for text in (b"[FpsUnlock]\nValue=0\nValue=1", b"[FpsUnlock]\nValue=0\n[FpsUnlock]\nValue=1"):
            with self.assertRaises(ValueError):
                PluginIni(text)

    def test_gb18030_encoding_and_no_final_newline_preserved(self):
        raw = "[General]\r\nName=测试\r\n[FpsUnlock]\r\nValue=0".encode("gb18030")
        self.assertEqual(PluginIni(raw).patched({"FpsUnlock": True}), raw[:-1] + b"1")

    def test_invalid_save_is_atomic_and_preserves_previous_profile(self):
        before = self.service.file.read_bytes()
        with self.assertRaises(ValueError):
            self.service.save({"new_preset": True, "preset_name": "bad", "values": {"TargetFps": -1}})
        self.assertEqual(before, self.service.file.read_bytes())
        self.assertEqual(len(self.service.view()["presets"]), 1)

    def test_character_fade_works_with_old_ini_without_resetting_other_settings(self):
        block = ("\r\n[DisableCharFade]\r\nName=保留的名称\r\nType=bool\r\nValue=0\r\n").encode("utf-8")
        old = self.original.replace(block, b"")
        self.assertNotEqual(old, self.original)
        self.ini.write_bytes(old)
        view = self.service.view()
        field = next(f for f in view["fields"] if f["key"] == "DisableCharFade")
        self.assertEqual(field["label"], "反角色虚化")
        self.assertTrue(field["supported"])
        self.assertFalse(view["values"]["DisableCharFade"])
        self.assertEqual(self.ini.read_bytes(), old)
        self.service.save({"values": {"DisableCharFade": True, "TargetFps": 144}})
        applied = self.service.apply({"config_hash": view["config_hash"]})
        self.assertEqual(Path(applied["backup"]).read_bytes(), old)
        ini = PluginIni(self.ini.read_bytes())
        self.assertTrue(ini.values["DisableCharFade"])
        self.assertEqual(ini.values["TargetFps"], 144)
        self.assertEqual(ini.parser.get("DEV", "Value"), "secret-debug")
        self.service.save({"values": {"DisableCharFade": False, "TargetFps": 144}})
        self.service.apply({"config_hash": applied["config_hash"]})
        restored = PluginLauncher(self.root / "own data", discover=False, package=self.package, injector=self.injector)
        self.assertFalse(restored.view()["values"]["DisableCharFade"])
        self.assertEqual(restored.view()["values"]["TargetFps"], 144)

    def test_injection_requires_uid_and_keeps_plugin_validation(self):
        before = self.ini.read_bytes()
        self.service.save({"inject_enabled": True, "game_uid": ""})
        with self.assertRaisesRegex(ValueError, "游戏 UID"):
            self.service.plan({"config_hash": self.service.view()["config_hash"]})
        self.assertEqual(before, self.ini.read_bytes())
        for uid in ("123", "abc", "0", 123456789):
            with self.assertRaises(ValueError):self.service.save({"game_uid": uid})

    def test_legacy_launcher_preset_migrates_without_external_dependency(self):
        old = self.service.config.copy()
        old.pop("game_uid")
        old["launcher_path"] = "Z:/missing/FufuLauncher.exe"
        old["inject_enabled"] = True
        old["presets"][0]["values"] = {"TargetFps": 144}
        self.service.file.write_text(json.dumps(old), "utf-8")
        migrated = PluginLauncher(self.root / "own data", discover=False, package=self.package, injector=self.injector)
        self.assertFalse(migrated.view()["inject_enabled"])
        self.assertNotIn("launcher_path", migrated.view())
        self.assertEqual(migrated.view()["values"]["TargetFps"], 144)

    def test_bundle_missing_source_launcher_is_never_fallback(self):
        (self.package / DLL_NAME).unlink()
        view = self.service.view()
        self.assertFalse(view["plugin_ready"])
        self.service.save({"inject_enabled": True})
        with self.assertRaisesRegex(ValueError, "随包插件"):
            self.service.plan({})

    def test_corrupt_stored_profile_is_not_silently_replaced(self):
        self.service.file.write_text('{"presets": []}', "utf-8")
        with self.assertRaises(ValueError):
            PluginLauncher(self.root / "own data", discover=False, package=self.package, injector=self.injector)
        self.assertEqual(self.service.file.read_text("utf-8"), '{"presets": []}')


if __name__ == "__main__":
    unittest.main()
