"""Own presets, bundled plugin validation and independent launch plans.

Only allowlisted Value lines are edited. The elevated helper creates and loads
the game; no external launcher executable or external authorization is used.
"""
from __future__ import annotations

import configparser
import hashlib
import json
import math
import sys
from pathlib import Path
import re
import shutil
import threading
import uuid
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    kind: str = "bool"
    default: bool | int | float = False
    minimum: float = 0
    maximum: float = 1
    depends_on: str = ""
    group: str = "画面与操作"
    description: str = ""


SETTINGS = (
    Setting("FpsUnlock", "解锁帧率限制"),
    Setting("TargetFps", "目标帧率", "int", 120, 1, 100000, "FpsUnlock"),
    Setting("PreventDetectionPopup", "高帧率保护", description="沿用插件帧率限制保护配置。"),
    Setting("LowRenderScale", "调整渲染精度"),
    Setting("RenderScaleValue", "目标渲染精度", "float", 1.0, .01, 10, "LowRenderScale"),
    Setting("VSync", "禁用垂直同步"),
    Setting("TouchScreen", "使用手机端 UI"),
    Setting("FovUnlock", "修改视野角度"),
    Setting("FovValue", "视野角度", "float", 90, 1, 179, "FovUnlock"),
    Setting("DisableCameraSmooth", "禁用视角输入平滑"),
    Setting("DisableCameraBlend", "禁用镜头平滑过渡"),
    Setting("DisableDamageText", "隐藏伤害跳字"),
    Setting("DisableCameraMove", "禁用大招镜头移动"),
    Setting("DisableFog", "禁用雾气效果"),
    Setting("DisableCharFade", "反角色虚化", description="禁用角色靠近镜头时的虚化、淡出效果。"),
    Setting("EnablePaimonFollow", "派蒙跟随"),
    Setting("ResinItem000106", "允许原粹树脂领取奖励", group="奖励领取选项"),
    Setting("ResinItem000201", "允许原石领取奖励", group="奖励领取选项"),
    Setting("ResinItem107009", "允许脆弱树脂领取奖励", group="奖励领取选项"),
    Setting("ResinItem107012", "允许须臾树脂领取奖励", group="奖励领取选项"),
    Setting("ResinItem220007", "允许浓缩树脂领取奖励", group="奖励领取选项"),
)
BY_KEY = {setting.key: setting for setting in SETTINGS}
DLL_NAME = "FufuLauncher.UnlockerIsland.dll"
# This pinned plugin already supports this section; older assistant INIs omitted it.
OPTIONAL_DEFAULTS = {"DisableCharFade": False}


def validate_values(values):
    if not isinstance(values, dict) or values.keys() - BY_KEY.keys():
        raise ValueError("插件配置包含不支持的选项。")
    result = {}
    for key, value in values.items():
        field = BY_KEY[key]
        if field.kind == "bool":
            if type(value) is not bool:
                raise ValueError(f"{field.label}必须是开关值。")
        else:
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"{field.label}需要有效数字。")
            if not field.minimum <= value <= field.maximum or (field.kind == "int" and int(value) != value):
                raise ValueError(f"{field.label}应在 {field.minimum:g}—{field.maximum:g} 范围内。")
            value = int(value) if field.kind == "int" else float(value)
        result[key] = value
    return result


class PluginIni:
    """Strict reader plus line patcher, preserving unknown sections and comments."""
    def __init__(self, raw: bytes):
        if len(raw) > 1_000_000:
            raise ValueError("插件配置文件过大。")
        self.raw = raw
        self.encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
        try:
            self.text = raw.decode(self.encoding)
        except UnicodeDecodeError:
            self.encoding = "gb18030"
            self.text = raw.decode(self.encoding)
        self.parser = configparser.ConfigParser(interpolation=None, strict=True)
        try:
            self.parser.read_string(self.text)
        except configparser.Error as exc:
            raise ValueError("插件 INI 格式有误，请恢复插件配置后重新读取。") from exc
        self.values = {}
        for field in SETTINGS:
            if not self.parser.has_option(field.key, "Value"):
                if field.key in OPTIONAL_DEFAULTS and not self.parser.has_section(field.key):
                    self.values[field.key] = OPTIONAL_DEFAULTS[field.key]
                continue
            text = self.parser.get(field.key, "Value").strip()
            try:
                value = {"0": False, "1": True}[text] if field.kind == "bool" else float(text)
                self.values.update(validate_values({field.key: value}))
            except (ValueError, KeyError) as exc:
                raise ValueError(f"插件配置中的{field.label}数值无效。") from exc

    @property
    def digest(self):
        return hashlib.sha256(self.raw).hexdigest()

    def patched(self, values):
        values = validate_values(values)
        section = ""
        seen = set()
        lines = []
        for line in self.text.splitlines(keepends=True):
            header = re.match(r"^\s*\[([^\]]+)\]", line)
            if header:
                section = header.group(1)
            match = re.match(r"^(\s*Value\s*=\s*)(.*?)(\r?\n)?$", line, re.I)
            if match and section in values:
                if section not in self.values:
                    raise ValueError("当前插件不支持所选选项，请重新读取。")
                value = values[section]
                formatted = str(int(value)) if type(value) is bool else f"{value:g}"
                line = match.group(1) + formatted + (match.group(3) or "")
                seen.add(section)
            lines.append(line)
        missing = values.keys() - seen
        if missing - OPTIONAL_DEFAULTS.keys():
            raise ValueError("部分插件配置项不存在，请重新读取。")
        newline = "\r\n" if "\r\n" in self.text else "\n"
        for key in sorted(missing):
            # New known sections are appended only on explicit apply, not on reads.
            if self.parser.has_section(key):raise ValueError("插件配置项不完整，请重新读取。")
            value = values[key]
            if lines and not lines[-1].endswith("\n"):lines.append(newline)
            lines.append(newline + f"[{key}]" + newline + "Value=" + str(int(value)) + newline)
        return "".join(lines).encode(self.encoding)


class PluginLauncher:
    def __init__(self, data: Path, *, discover=True, package=None, injector=None):
        self.folder = Path(data) / "游戏启动与插件"
        self.file = self.folder / "预设.json"
        self.lock = threading.RLock()
        from genshin_assistant.common.paths import PROJECT_ROOT
        runtime = Path(sys.executable).resolve().parent.parent if getattr(sys, "frozen", False) else PROJECT_ROOT
        self.package = Path(package) if package else runtime / "Plugins/FuFuPlugin"
        self.injector = Path(injector) if injector else runtime / "injector/GenshinAssistant.Injector.exe"
        self.config = {"game_path": "", "game_uid": "", "inject_enabled": False,
                       "selected": "default", "presets": [{"id": "default", "name": "默认预设", "values": {}}]}
        if self.file.exists():
            try:
                restored = json.loads(self.file.read_text("utf-8"))
                if type(restored["inject_enabled"]) is not bool or not 1 <= len(restored["presets"]) <= 30:
                    raise ValueError()
                ids = set()
                for preset in restored["presets"]:
                    self._name(preset["name"])
                    preset["values"] = validate_values(preset["values"])
                    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", preset["id"]) or preset["id"] in ids:
                        raise ValueError()
                    ids.add(preset["id"])
                if restored["selected"] not in ids:
                    raise ValueError()
                self.config = restored
            except (ValueError, TypeError, KeyError) as exc:
                raise ValueError("游戏插件预设损坏，请保留文件并检查。") from exc
        if "launcher_path" in self.config:
            self.config.pop("launcher_path", None)
            self.config["game_uid"] = ""
            self.config["inject_enabled"] = False
        self.config.setdefault("game_uid", "")
        if discover and not self.config.get("game_path"):
            game = Path("D:/Program Files/miHoYo Launcher/games/Genshin Impact Game/YuanShen.exe")
            if game.is_file():self.config["game_path"] = str(game)

    @staticmethod
    def _name(name):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40 or any(ord(c) < 32 for c in name):
            raise ValueError("预设名称需要 1—40 个字符。")
        return name.strip()

    def _preset(self, preset_id=None):
        selected = preset_id or self.config["selected"]
        for preset in self.config["presets"]:
            if preset["id"] == selected:
                return preset
        raise ValueError("预设不存在，请重新读取。")

    def _paths(self):
        manifest_path = self.package / "manifest.json"
        if not manifest_path.is_file():raise ValueError("独立插件包尚未安装，请使用完整运行包。")
        try:
            manifest = json.loads(manifest_path.read_text("utf-8"))
            expected = manifest["dll_sha256"]
            if not re.fullmatch(r"[a-f0-9]{64}", expected):raise ValueError()
        except (KeyError, ValueError, TypeError) as exc:raise ValueError("插件包清单无效。") from exc
        source = self.package / DLL_NAME
        if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != expected:
            raise ValueError("随包插件校验失败，请重新安装完整运行包。")
        folder = self.folder / "插件" / expected[:16]
        if folder.resolve().is_relative_to(self.folder.resolve()) is False:
            raise ValueError("插件目录不能指向小助手数据目录之外。")
        folder.mkdir(parents=True, exist_ok=True)
        dll, ini = folder / DLL_NAME, folder / "config.ini"
        if not dll.exists():
            temporary = dll.with_suffix(".tmp")
            shutil.copy2(source, temporary);temporary.replace(dll)
        if dll.resolve().parent != folder.resolve() or hashlib.sha256(dll.read_bytes()).hexdigest() != expected:
            raise ValueError("独立插件被替换或损坏，请重新安装。")
        if not ini.exists():
            text = "[General]\nName=FuFuPlugin（独立运行）\nVersion=" + str(manifest.get("version", "")) + "\nFile=" + DLL_NAME + "\n"
            for setting in SETTINGS:
                value = str(int(setting.default)) if setting.kind == "bool" else f"{setting.default:g}"
                text += f"\n[{setting.key}]\nValue={value}\n"
            ini.write_text(text, "utf-8")
        if ini.resolve().parent != folder.resolve():raise ValueError("插件配置路径无效。")
        return self.injector, ini, dll

    def view(self, params=None):
        with self.lock:
            if params and params.get("preset_id"):
                self._preset(params["preset_id"])
            preset = self._preset((params or {}).get("preset_id"))
            current, digest, message, info, plugin_path = {}, "", "请使用完整的独立运行包，并选择游戏程序。", {}, ""
            try:
                _, ini_path, dll = self._paths()
                plugin_path = str(dll.resolve())
                ini = PluginIni(ini_path.read_bytes())
                current, digest = ini.values, ini.digest
                info = {key: ini.parser.get("General", key, fallback="") for key in ("Name", "Version", "Description")}
                message = f"已读取主插件，支持 {len(current)} 项设置。独立运行，不需要芙芙启动器。"
            except (ValueError, OSError) as exc:
                message = str(exc)
            values = {s.key: s.default for s in SETTINGS}
            values.update(current)
            if not (params or {}).get("plugin_values"):
                values.update(preset["values"])
            return {**{k: self.config[k] for k in ("game_path", "game_uid", "inject_enabled")},
                    "preset_id": preset["id"], "preset_name": preset["name"],
                    "presets": [{"id": p["id"], "name": p["name"]} for p in self.config["presets"]],
                    "values": values, "fields": [{**asdict(s), "supported": s.key in current} for s in SETTINGS],
                    "config_hash": digest, "plugin": info, "plugin_ready": bool(digest), "injector_ready": self.injector.is_file(), "plugin_path": plugin_path, "message": message}

    def save(self, params):
        with self.lock:
            updated = json.loads(json.dumps(self.config))
            for key, name in (("game_path", "原神游戏程序"),):
                if key in params:
                    value = params[key]
                    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 32 for c in value):
                        raise ValueError(f"{name}路径无效。")
                    updated[key] = value.strip()
            if "game_uid" in params:
                uid = params["game_uid"]
                if not isinstance(uid, str) or (uid and not re.fullmatch(r"[1-9][0-9]{7,9}", uid)):
                    raise ValueError("请输入有效的原神游戏 UID。")
                updated["game_uid"] = uid
            if "inject_enabled" in params:
                if type(params["inject_enabled"]) is not bool:
                    raise ValueError("启用注入需要开关值。")
                updated["inject_enabled"] = params["inject_enabled"]
            selected = params.get("preset_id", updated["selected"])
            if params.get("new_preset"):
                if len(updated["presets"]) >= 30:
                    raise ValueError("最多保存 30 个预设。")
                selected = uuid.uuid4().hex
                updated["presets"].append({"id": selected, "name": self._name(params.get("preset_name")), "values": {}})
            preset = next((p for p in updated["presets"] if p["id"] == selected), None)
            if preset is None:
                raise ValueError("预设不存在。")
            if "values" in params:
                preset["values"] = validate_values(params["values"])
            if "preset_name" in params:
                preset["name"] = self._name(params["preset_name"])
            updated["selected"] = selected
            self._persist(updated)
            return self.view()

    def _persist(self, updated):
        self.folder.mkdir(parents=True, exist_ok=True)
        temp = self.file.with_suffix(".tmp")
        temp.write_text(json.dumps(updated, ensure_ascii=False, indent=2), "utf-8")
        temp.replace(self.file)
        self.config = updated

    def delete(self, params):
        with self.lock:
            preset = self._preset(params.get("preset_id"))
            if len(self.config["presets"]) == 1:
                raise ValueError("请至少保留一个预设。")
            updated = json.loads(json.dumps(self.config))
            updated["presets"] = [p for p in updated["presets"] if p["id"] != preset["id"]]
            updated["selected"] = updated["presets"][0]["id"]
            self._persist(updated)
            return self.view()

    def apply(self, params):
        with self.lock:
            _, path, _ = self._paths()
            ini = PluginIni(path.read_bytes())
            if params.get("config_hash") != ini.digest:
                raise ValueError("插件配置已发生变化，请点击“读取插件配置”后再应用。")
            preset = self._preset()
            values = {key: value for key, value in preset["values"].items() if key in ini.values}
            patched = ini.patched(values)
            if patched == ini.raw:
                return {**self.view(), "backup": "", "applied": True, "message": "插件配置已是当前预设。"}
            backups = self.folder / "配置备份"
            backups.mkdir(parents=True, exist_ok=True)
            backup = backups / (uuid.uuid4().hex + ".ini")
            backup.write_bytes(ini.raw)
            temporary = path.with_name("config." + uuid.uuid4().hex + ".tmp")
            try:
                temporary.write_bytes(patched)
                shutil.copystat(path, temporary)
                if hashlib.sha256(path.read_bytes()).hexdigest() != ini.digest:
                    raise ValueError("应用期间插件配置发生变化，请重新读取。")
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
            return {**self.view(), "backup": str(backup), "applied": True,
                    "message": "已应用预设，并保留原配置备份。修改在下次启动游戏时生效。"}

    def plan(self, params):
        """Return an executable plan; executing it belongs to the desktop UI."""
        with self.lock:
            game = Path(self.config["game_path"])
            if game.name.casefold() not in ("yuanshen.exe", "genshinimpact.exe") or not game.is_file():
                raise ValueError("请选择 YuanShen.exe 或 GenshinImpact.exe。")
            game = game.resolve()
            if not self.config["inject_enabled"]:
                return {"inject": False, "exe": str(game), "arguments": [], "working_directory": str(game.parent)}
            injector, ini, dll = self._paths()
            if not injector.is_file():raise ValueError("独立注入程序尚未安装，请使用完整运行包。")
            uid = self.config["game_uid"]
            if not re.fullmatch(r"[1-9][0-9]{7,9}", uid):raise ValueError("请先填写当前游戏 UID，保留插件原有的 UID 校验。")
            result = self.apply(params)
            uid_file = dll.parent / "uids.json"
            if uid_file.exists() and uid_file.resolve().parent != dll.parent.resolve():raise ValueError("UID 配置路径无效。")
            temporary = uid_file.with_suffix(".tmp")
            temporary.write_text(json.dumps({"accounts": [{"uid": uid}]}), "utf-8");temporary.replace(uid_file)
            dll_hash = hashlib.sha256(dll.read_bytes()).hexdigest()
            uid_hash = hashlib.sha256(uid_file.read_bytes()).hexdigest()
            return {"inject": True, "exe": str(injector.resolve()),
                    "arguments": ["--game", str(game), "--plugin", str(dll.resolve()),
                                  "--plugin-sha256", dll_hash, "--config-sha256", result["config_hash"], "--uid-sha256", uid_hash],
                    "working_directory": str(injector.resolve().parent), "plugin_path": str(dll.resolve()),
                    "plugin_hash": dll_hash, "uid_hash": uid_hash,
                    "backup": result["backup"], "config_hash": result["config_hash"]}
