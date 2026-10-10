"""Stage a clean compiled distribution, never copy an installed user's data."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import zipfile
from xml.sax.saxutils import escape

from genshin_assistant.features.cards.core import CARDS, WorkbookFile

REPO = Path(__file__).resolve().parents[1]
NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'


def blank_workbook(path: Path):
    """Fresh OOXML with no inherited names, UIDs, inventory, comments or metadata."""
    def string_cell(address, text):
        return f'<c r="{address}" t="inlineStr"><is><t>{escape(text)}</t></is></c>'
    rows = ['<row r="1">' + ''.join(string_cell(f'{col}1', label) for col, label in
            [('A', '圣牌'), ('B', '列1'), ('C', '列2'), ('D', '列3')]) + '</row>',
            '<row r="2">' + string_cell('A2', 'UID') + '</row>']
    rows += [f'<row r="{row}">{string_cell(f"A{row}", card)}</row>' for row, card in enumerate(CARDS, 3)]
    rows += ['<row r="25">' + string_cell('A25', '种类') + ''.join(
        f'<c r="{col}25"><f>COUNTIF({col}3:{col}24,"&gt;0")</f><v>0</v></c>' for col in 'BCD') + '</row>']
    parts = {
        '[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        '_rels/.rels': f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': f'<workbook xmlns="{NS}" xmlns:r="{REL}"><sheets>'
            '<sheet name="圣牌管理" sheetId="1" r:id="rId1"/></sheets><calcPr fullCalcOnLoad="1"/></workbook>',
        'xl/_rels/workbook.xml.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        'xl/worksheets/sheet1.xml': f'<worksheet xmlns="{NS}"><dimension ref="A1:D25"/>'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="2" topLeftCell="A3" state="frozen"/></sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="22"/><cols><col min="1" max="1" width="20" customWidth="1"/>'
            '<col min="2" max="4" width="24" customWidth="1"/></cols><sheetData>' + ''.join(rows) + '</sheetData></worksheet>',
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + content)
    book = WorkbookFile(path)
    layout = book.layout('圣牌管理')
    assert len(layout['rows']) == 22 and layout['uid_row'] == 2 and layout['total'] == 25
    assert list(layout['headers']) == ['列1', '列2', '列3']
    assert all(value is None for label in layout['headers'] for value in book.inventory('圣牌管理', label).values())


def stage(ui: Path, compiled: Path, output: Path, version: str):
    ui, compiled, output = (path.resolve() for path in (ui, compiled, output))
    if output.drive.upper() != 'D:' or output.exists() and any(output.iterdir()):
        raise ValueError('Use a new empty staging folder on D:; existing distributions are never overwritten.')
    if output == ui or output == compiled or ui in output.parents or compiled in output.parents:
        raise ValueError('Staging must be separate from compiled inputs.')
    for folder in (ui, compiled / 'backend', compiled / 'injector', compiled / 'Plugins'):
        if not folder.is_dir():
            raise ValueError(f'Missing compiled folder: {folder}')
    excluded = shutil.ignore_patterns('*.pdb', '__pycache__', '*.pyc', '数据', '用户数据',
        'runtime.json', '版本信息.json', '*.log', '塔罗牌*.xlsx', '使用说明.md', 'CHANGELOG.md')
    shutil.copytree(ui, output, ignore=excluded, dirs_exist_ok=True)
    for name in ('backend', 'injector', 'Plugins'):
        shutil.copytree(compiled / name, output / name, ignore=excluded, dirs_exist_ok=True)
    blank_workbook(output / '模板' / '塔罗牌.xlsx')
    for name in ('塔罗牌.xlsx', '塔罗牌_UID模板.xlsx'):
        shutil.copyfile(output / '模板' / '塔罗牌.xlsx', output / 'backend' / '_internal' / 'assets' / name)
    runtime = dict(data_scope='windows-user', data_dir='用户数据', workbook_template='模板/塔罗牌.xlsx')
    (output / 'runtime.json').write_text(json.dumps(runtime, ensure_ascii=False, indent=2), encoding='utf-8')
    shutil.copyfile(REPO / 'docs' / '用户安装版说明.md', output / '使用说明.md')
    # Ship app-local C++ dependencies with WinUI as well as Python's existing copies.
    for name in ('msvcp140.dll', 'msvcp140_1.dll', 'vcruntime140.dll', 'vcruntime140_1.dll'):
        source = output / 'backend' / '_internal' / name
        if source.exists() and not (output / name).exists():
            shutil.copyfile(source, output / name)
    # Translation text must describe this distribution's actual data location.
    faq = output / 'Assets' / 'faq.json'
    if faq.exists():
        text = faq.read_text(encoding='utf-8').replace('存放在程序旁的“数据”目录', '存放在安装目录的“用户数据”中，按 Windows 账户分别保存；设置页面可查看路径')
        faq.write_text(text, encoding='utf-8')
    forbidden = ('米游社授权', '腾讯文档授权', '机器人授权', 'WinUI设置', 'uids.json', 'config.ini', '诊断', '会话记录')
    files = [file for file in output.rglob('*') if file.is_file()]
    for file in files:
        relative = file.relative_to(output).as_posix()
        dependency_loader = relative.startswith('backend/_internal/cv2/') and file.suffix.lower() == '.py'
        if file.suffix.lower() in ('.pdb', '.py', '.pyc') and not dependency_loader:
            raise ValueError(f'Unexpected development file: {file.relative_to(output)}')
        if any(word in file.name for word in forbidden):
            raise ValueError(f'Unexpected user data: {file.relative_to(output)}')
    (output / '发行版本.json').write_text(json.dumps(dict(version=version, edition='用户安装版',
        platform='Windows x64', initial_accounts=0, initial_api_keys=0,
        data_scope='windows-user', plugin_injection_default=False), ensure_ascii=False, indent=2), encoding='utf-8')
    manifest = {str(file.relative_to(output)).replace('\\', '/'): hashlib.sha256(file.read_bytes()).hexdigest()
                for file in sorted(output.rglob('*')) if file.is_file()}
    (output / '文件校验清单.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(payload=str(output), files=len(manifest), bytes=sum(file.stat().st_size for file in output.rglob('*') if file.is_file()),
                         fresh_workbook=True, no_user_configuration=True), ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ui', required=True, type=Path)
    parser.add_argument('--compiled', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--version', required=True)
    stage(**vars(parser.parse_args()))
