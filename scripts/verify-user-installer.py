"""Exercise an installer only in a fresh D: test directory; never contact game/account APIs."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess


def hash_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_backend(root: Path, data: Path, rename=False):
    methods = [('state', {}), ('ai_config', {}), ('bot_status', {}), ('launcher_view', {})]
    if rename:
        methods += [('header_add', dict(name='安装测试', column='B')), ('state', {})]
    requests = ''.join(json.dumps(dict(id=i, method=method, params=params), ensure_ascii=False) + '\n'
                       for i, (method, params) in enumerate(methods, 1))
    result = subprocess.run([str(root / 'backend' / 'assistant_service.exe'), '--data-dir', str(data),
        '--workbook', str(data / '塔罗牌.xlsx')], input=requests, capture_output=True, text=True,
        encoding='utf-8', cwd=root, timeout=60)
    assert result.returncode == 0, result.stderr[-1200:]
    responses = {r['id']: r for r in map(json.loads, result.stdout.splitlines()) if 'id' in r}
    assert len(responses) == len(methods) and all(r['ok'] for r in responses.values()), result.stdout[-2000:]
    state, ai, bot, launcher = (responses[i]['result'] for i in range(1, 5))
    assert not state['account']['logged_in'] and not state['roles'] and not state['qq']['saved']
    assert not ai['configured'] and not ai['has_key'] and not ai['has_search_key'] and not ai['group_enabled']
    assert not bot['saved'] and not bot['running'] and not bot['app_id'] and not bot['groups']
    assert not launcher['inject_enabled'] and launcher['plugin_ready'] and launcher['injector_ready']
    assert len(launcher['fields']) == 21 and not launcher['values']['DisableCharFade']
    return state, responses[max(responses)]['result']


def verify(installer: Path, test_directory: Path):
    installer, test_directory = installer.resolve(), test_directory.resolve()
    allowed = Path('D:/Apps/GenshinAssistantTests').resolve()
    if not test_directory.is_relative_to(allowed) or test_directory.exists():
        raise ValueError('Choose a fresh directory strictly under D:/Apps/GenshinAssistantTests.')
    # The public edition has its own AppId and must not displace a previously installed public edition.
    import winreg
    key = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\{7DCB8DA9-7A5F-4B8D-9D5A-4D531EF55ECB}_is1'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key):
            raise RuntimeError('A user edition is already registered. Use a separate test account.')
    except FileNotFoundError:
        pass
    test_directory.mkdir(parents=True)
    os.environ['TEMP'] = os.environ['TMP'] = str(test_directory / 'temp')
    Path(os.environ['TEMP']).mkdir()
    root = test_directory / '安装目录'
    private_shortcut = Path('D:/360MoveData/Users/Administrator/Desktop/原神小助手.lnk')
    protected = [private_shortcut, Path('D:/Apps/圣牌识图/塔罗牌.xlsx')]
    personal_data = Path('D:/Apps/圣牌识图/数据')
    protected += list(personal_data.glob('*.bin'))
    before = {path: hash_file(path) for path in protected if path.is_file()}
    switches = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/NOICONS', '/TASKS=', f'/DIR={root}']
    def install(log):
        result = subprocess.run([str(installer), *switches, f'/LOG={test_directory / log}'], timeout=120)
        assert result.returncode == 0, f'Installer exit: {result.returncode}'
        assert (root / '原神小助手.exe').is_file() and (root / 'unins000.exe').is_file()
        release = json.loads((root / '发行版本.json').read_text(encoding='utf-8'))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as registry:
            assert winreg.QueryValueEx(registry, 'DisplayVersion')[0] == release['version']
    install('install.log')
    ui_report = test_directory / 'launcher-ui.json'
    ui = subprocess.Popen([str(root / '原神小助手.exe'), '--offline-preview', '--launcher-ui-probe', str(ui_report)], cwd=root)
    try:
        assert ui.wait(timeout=60) == 0 and ui_report.exists(), 'Installed UI failed to complete its offline probe.'
    finally:
        if ui.poll() is None:
            ui.kill()
            ui.wait()
    ui_checks = json.loads(ui_report.read_text(encoding='utf-8'))
    assert ui_checks['page_visible'] and ui_checks['character_fade_switch_available'] and ui_checks['master_default_off']
    assert ui_checks['field_count'] == 21 and ui_checks['independent_switches'] and ui_checks['numeric_fields']
    user_folders = [path for path in (root / '用户数据').iterdir() if path.is_dir()]
    assert len(user_folders) == 1
    data = user_folders[0]
    state, renamed = run_backend(root, data, rename=True)
    assert state['headers'] == ['列1', '列2', '列3']
    assert renamed['headers'][0] == '安装测试'
    workbook = data / '塔罗牌.xlsx'
    workbook_hash = hash_file(workbook)
    marker = data / '安装测试_用户配置.txt'
    marker.write_text('preserve-user-settings', encoding='utf-8')
    install('upgrade.log')
    state, _ = run_backend(root, data)
    assert state['headers'][0] == '安装测试' and hash_file(workbook) == workbook_hash
    assert marker.read_text(encoding='utf-8') == 'preserve-user-settings'
    # Check the exact uninstall target stays within the isolated test installation.
    uninstaller = (root / 'unins000.exe').resolve(strict=True)
    assert uninstaller.is_relative_to(test_directory) and root.is_relative_to(test_directory)
    result = subprocess.run([str(uninstaller), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
                             f'/LOG={test_directory / "uninstall.log"}'], timeout=120)
    assert result.returncode == 0 and not (root / '原神小助手.exe').exists()
    assert marker.exists() and hash_file(workbook) == workbook_hash
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key):
            raise AssertionError('Uninstall registration was not removed.')
    except FileNotFoundError:
        pass
    assert all(path.exists() and hash_file(path) == value for path, value in before.items()), 'Private data or shortcut changed.'
    report = dict(installer=str(installer), sha256=hash_file(installer), size=installer.stat().st_size,
        fresh_install=True, offline_winui_launch=True, frozen_backend=True, no_account_or_api_credentials=True,
        blank_workbook=True, fields=21, upgrade_preserves_workbook_and_settings=True,
        uninstall_removes_program=True, uninstall_preserves_user_data=True,
        personal_tool_and_credentials_unchanged=True, tested_on_current_windows_host=True,
        clean_vm_test=False, actual_game_launch=False, actual_injection=False)
    (test_directory / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installer', required=True, type=Path)
    parser.add_argument('--test-directory', required=True, type=Path)
    verify(**vars(parser.parse_args()))
