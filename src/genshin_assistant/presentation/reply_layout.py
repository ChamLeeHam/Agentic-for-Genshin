"""Render AI Markdown locally, without loading anything named in the reply.

The public interface is wants_image(str), plain_reply(str), render_reply(str).
Only Pillow and fixed Windows system font files are used. Reply content lives
only in the call's memory; returned images contain no source-text metadata.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from io import BytesIO
import os
import re
from threading import local
import unicodedata

from PIL import Image, ImageDraw, ImageFont


MAX_TEXT_CHARS = 12_000
MAX_PAGES = 3
MAX_IMAGE_BYTES = 6_000_000
IMAGE_WIDTH = 1080
MAX_IMAGE_HEIGHT = 6000
_LEFT = 70
_CONTENT_WIDTH = IMAGE_WIDTH - _LEFT * 2
_TOP = 150
_FOOTER = 142  # Reserve enough room for an explicit overflow notice.
_CAPACITY = MAX_IMAGE_HEIGHT - _TOP - _FOOTER
_INK = '#283447'
_MUTED = '#728095'
_ACCENT = '#416E63'
_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
_HEADING = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*$')
_LIST = re.compile(r'^(\s*)([-+*]|\d+[.)])\s+(.*)$')
_RULE = re.compile(r'^ {0,3}(?:\*\s*){3,}$|^ {0,3}(?:-\s*){3,}$|^ {0,3}(?:_\s*){3,}$')
_NOTICE = '仍有内容未展示，可发送“继续”查看后续。'
_FOOTER_BRAND = '原神小助手 · Ricardo.CHEN'
_THREAD_FONTS = local()


@dataclass(frozen=True)
class _Run:
    text: str
    style: str = 'normal'


@dataclass
class _Block:
    kind: str
    text: str = ''
    level: int = 0
    indent: int = 0
    marker: str = ''
    language: str = ''
    cells: list[list[str]] = field(default_factory=list)


@dataclass
class _Row:
    kind: str
    runs: list[_Run] = field(default_factory=list)
    height: int = 46
    size: int = 28
    indent: int = 0
    keep: bool = False
    continued: bool = False
    cells: list[list[_Run]] = field(default_factory=list)
    widths: list[int] = field(default_factory=list)
    header: bool = False
    row_end: bool = False


def _normalise(text: str) -> tuple[str, bool]:
    if not isinstance(text, str):
        raise TypeError('AI reply must be a string')
    # A Windows newline is a single line break; do not interpret HTML or escapes.
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    return text[:MAX_TEXT_CHARS], len(text) > MAX_TEXT_CHARS


def _table_cells(line: str) -> list[str]:
    """Split unescaped pipes outside inline code, retaining escaped literals."""
    line = line.strip()
    cells, buf = [], []
    tick_count = 0
    i = 0
    while i < len(line):
        char = line[i]
        if char == '\\' and i + 1 < len(line):
            buf.extend(line[i:i + 2])
            i += 2
            continue
        if char == '`':
            end = i + 1
            while end < len(line) and line[end] == '`':
                end += 1
            count = end - i
            tick_count = 0 if tick_count == count else (count if not tick_count else tick_count)
            buf.extend(line[i:end])
            i = end
            continue
        if char == '|' and not tick_count:
            cells.append(''.join(buf).strip())
            buf = []
        else:
            buf.append(char)
        i += 1
    cells.append(''.join(buf).strip())
    if line.startswith('|') and cells and not cells[0]:
        cells.pop(0)
    if line.endswith('|') and not line.endswith('\\|') and cells and not cells[-1]:
        cells.pop()
    return cells


def _table_separator(line: str) -> bool:
    cells = _table_cells(line)
    return len(cells) >= 2 and all(re.fullmatch(r':?-{3,}:?', item) for item in cells)


def wants_image(text: str) -> bool:
    """Use images for >900 characters, fenced code, or a Markdown table."""
    source, overflow = _normalise(text)
    if overflow or len(source.strip()) > 900:
        return True
    lines = source.split('\n')
    return any(_FENCE.match(line) for line in lines) or any(
        i and _table_separator(line) and len(_table_cells(lines[i - 1])) >= 2
        for i, line in enumerate(lines)
    )


def _inline(text: str, style: str = 'normal', depth: int = 0) -> list[_Run]:
    """A conservative inline reader; angle brackets and unmatched syntax survive."""
    if depth > 6:
        return [_Run(text, style)]
    runs: list[_Run] = []
    buf: list[str] = []

    def flush():
        if buf:
            runs.append(_Run(''.join(buf), style))
            buf.clear()

    i = 0
    while i < len(text):
        char = text[i]
        if (char.isascii() and char.isalpha() and text[i + 1:i + 3] in (':\\', ':/')) or text.startswith('\\\\', i):
            # Windows paths are ordinary text; Markdown escapes must not
            # consume a directory separator in D:\\notes\\#draft or a UNC path.
            end = i + 1
            while end < len(text) and not text[end].isspace():
                end += 1
            flush()
            runs.append(_Run(text[i:end], style))
            i = end
            continue
        if char == '\\' and i + 1 < len(text) and text[i + 1] in '\\`*_{}[]()#+-.!|>~':
            buf.append(text[i + 1])
            i += 2
            continue
        if char == '`':
            end = i + 1
            while end < len(text) and text[end] == '`':
                end += 1
            marker = text[i:end]
            close = text.find(marker, end)
            if close >= 0:
                flush()
                runs.append(_Run(text[end:close], 'code'))
                i = close + len(marker)
                continue
        citation = re.match(r'\[S\d{1,3}\]', text[i:]) if char == '[' else None
        if citation:
            flush()
            runs.append(_Run(citation[0], 'citation'))
            i += len(citation[0])
            continue
        # Links and image sources remain visible text. Nothing is fetched.
        link_start = i + 1 if text.startswith('![', i) else i
        if text.startswith('[', link_start):
            label_end = text.find('](', link_start + 1)
            if label_end >= 0:
                pos, nesting = label_end + 2, 1
                while pos < len(text) and nesting:
                    if text[pos] == '(':
                        nesting += 1
                    elif text[pos] == ')':
                        nesting -= 1
                    pos += 1
                if not nesting:
                    flush()
                    runs.extend(_inline(text[link_start + 1:label_end], style, depth + 1))
                    runs.append(_Run('（' + text[label_end + 2:pos - 1] + '）', style))
                    i = pos
                    continue
        found = False
        for marker in ('**', '__', '~~', '*', '_'):
            if not text.startswith(marker, i):
                continue
            # An underscore inside an identifier is data, not emphasis.
            if marker.startswith('_') and i and text[i - 1].isalnum():
                continue
            if marker.startswith('*') and i and text[i - 1].isascii() and (text[i - 1].isalnum() or text[i - 1] in '_*'):
                # Keep multiplication/exponentiation expressions such as
                # 2*3*4 and x**2**3 intact outside fenced code, too.
                continue
            start = i + len(marker)
            close = text.find(marker, start)
            if close <= start or text[start].isspace() or text[close - 1].isspace():
                continue
            if marker.startswith('_') and close + len(marker) < len(text) and text[close + len(marker)].isalnum():
                continue
            if marker.startswith('*') and close + len(marker) < len(text):
                after = text[close + len(marker)]
                if after.isascii() and (after.isalnum() or after == '_'):
                    continue
            flush()
            runs.extend(_inline(text[start:close], 'bold' if marker in ('**', '__') else style, depth + 1))
            i = close + len(marker)
            found = True
            break
        if not found:
            buf.append(char)
            i += 1
    flush()
    return runs


def _parse(source: str) -> list[_Block]:
    lines = source.split('\n')
    blocks: list[_Block] = []
    i = 0
    references = False
    while i < len(lines):
        line = lines[i]
        fence = _FENCE.match(line)
        if fence:
            marker, suffix = fence.groups()
            content = []
            i += 1
            closing = re.compile(r'^ {0,3}' + re.escape(marker[0]) + '{' + str(len(marker)) + r',}\s*$')
            while i < len(lines) and not closing.fullmatch(lines[i]):
                content.append(lines[i])
                i += 1
            # Only simple language labels become a caption; other fence info
            # stays visible as text, rather than being interpreted or executed.
            blocks.append(_Block('code', '\n'.join(content), language=suffix.strip()))
            i += 1
            continue
        if i + 1 < len(lines) and _table_separator(lines[i + 1]) and len(_table_cells(line)) >= 2:
            cells = [_table_cells(line)]
            i += 2
            while i < len(lines) and lines[i].strip() and '|' in lines[i]:
                cells.append(_table_cells(lines[i]))
                i += 1
            blocks.append(_Block('table', cells=cells))
            continue
        heading = _HEADING.match(line)
        listed = _LIST.match(line)
        if not line.strip():
            if blocks and blocks[-1].kind != 'gap':
                blocks.append(_Block('gap'))
        elif re.fullmatch(r'(?:#{1,6}\s+)?参考来源[：:]?', line.strip()):
            blocks.append(_Block('sources_heading', line.strip().lstrip('#').strip()))
            references = True
        elif references and re.match(r'^\[S\d{1,3}\]\s', line):
            blocks.append(_Block('source', line))
        elif references and re.fullmatch(r'https?://\S+', line.strip()):
            blocks.append(_Block('source_url', line.strip()))
        elif heading:
            title = re.sub(r'[ \t]+#+[ \t]*$', '', heading[2])
            blocks.append(_Block('heading', title, level=len(heading[1])))
            references = False
        elif re.fullmatch(r'[一二三四五六七八九十]{1,3}、[^。！？\n]{1,24}', line.strip()):
            blocks.append(_Block('heading', line.strip(), level=2))
            references = False
        elif i + 1 < len(lines) and re.fullmatch(r' {0,3}(?:={3,}|-{3,})\s*', lines[i + 1]):
            blocks.append(_Block('heading', line.strip(), level=1 if '=' in lines[i + 1] else 2))
            i += 1
        elif _RULE.fullmatch(line):
            blocks.append(_Block('rule'))
        elif line.lstrip().startswith('> '):
            blocks.append(_Block('quote', re.sub(r'^\s*> ?', '', line)))
        elif listed:
            leading, marker, content = listed.groups()
            blocks.append(_Block('list', content, indent=min(len(leading.expandtabs(4)) // 2, 4),
                                 marker='•' if marker in ('-', '+', '*') else marker))
        else:
            blocks.append(_Block('paragraph', line))
        i += 1
    while blocks and blocks[-1].kind == 'gap':
        blocks.pop()
    return blocks


def plain_reply(text: str) -> str:
    """Remove display Markdown, preserving code, URLs, comparisons and wording."""
    source, overflow = _normalise(text)
    lines = []
    for block in _parse(source):
        if block.kind == 'code':
            lines.append(block.text)
        elif block.kind == 'table':
            lines.extend(' | '.join(''.join(run.text for run in _inline(cell)) for cell in row)
                         for row in block.cells)
        elif block.kind in ('gap', 'rule'):
            lines.append('')
        else:
            content = ''.join(run.text for run in _inline(block.text))
            if block.kind == 'list':
                content = '  ' * block.indent + block.marker + ' ' + content
            lines.append(content)
    result = '\n'.join(lines).strip('\n')
    if overflow:
        result += '\n\n' + _NOTICE
    return result


def _font(size: int, style: str = 'normal'):
    # A font's underlying FreeType face is mutable. QQ workers render in
    # parallel, so each thread owns its bounded cache instead of sharing faces.
    cache = getattr(_THREAD_FONTS, 'fonts', None)
    if cache is None:
        cache = _THREAD_FONTS.fonts = OrderedDict()
    key = (size, style)
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    # Fixed font names only; never form a path from reply content.
    font_root = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
    names = ('consola.ttf', 'msyh.ttc') if style == 'code' else (
        ('msyhbd.ttc', 'msyh.ttc') if style == 'bold' else ('msyh.ttc', 'msyhl.ttc'))
    for name in names:
        try:
            font = ImageFont.truetype(os.path.join(font_root, name), size)
        except OSError:
            continue
        cache[key] = font
        if len(cache) > 32:
            cache.popitem(last=False)
        return font
    # A missing Chinese font must not silently produce unreadable square glyphs.
    raise OSError('缺少 Windows 微软雅黑字体，无法生成中文阅读图片')


def _clusters(text: str):
    cluster = ''
    for char in text:
        if cluster and not (unicodedata.combining(char) or char in ('\ufe0e', '\ufe0f', '\u200d') or cluster.endswith('\u200d')):
            yield cluster
            cluster = ''
        cluster += char
    if cluster:
        yield cluster


class _Layout:
    def __init__(self):
        self._widths = {}  # Per-call only; no reply text retained in a global cache.

    def width(self, text: str, size: int, style: str):
        key = (text, size, style)
        if key not in self._widths:
            self._widths[key] = _font(size, style).getlength(text)
        return self._widths[key]

    def wrap(self, runs: list[_Run], width: int, size: int) -> list[list[_Run]]:
        lines: list[list[_Run]] = [[]]
        used = 0.0
        for run in runs:
            for char in _clusters(run.text):
                if char == '\n':
                    lines.append([])
                    used = 0.0
                    continue
                if char == '\t':
                    char = '    '
                style = run.style
                if style == 'code' and not char.isascii():
                    style = 'code_cjk'
                font_style = 'normal' if style == 'code_cjk' else style
                advance = self.width(char, size, font_style)
                if used + advance > width and lines[-1]:
                    lines.append([])
                    used = 0.0
                if lines[-1] and lines[-1][-1].style == style:
                    last = lines[-1][-1]
                    lines[-1][-1] = _Run(last.text + char, style)
                else:
                    lines[-1].append(_Run(char, style))
                used += advance
        return lines

    def rows(self, blocks: list[_Block]) -> list[_Row]:
        rows: list[_Row] = []
        for block in blocks:
            if block.kind == 'gap':
                rows.append(_Row('gap', height=18))
            elif block.kind == 'rule':
                rows.append(_Row('rule', height=30))
            elif block.kind == 'code':
                caption = block.language or '代码'
                for line in self.wrap([_Run(caption)], _CONTENT_WIDTH - 44, 20):
                    rows.append(_Row('code_caption', line, height=36, size=20, keep=True))
                for source_line in block.text.split('\n'):
                    expanded = source_line.expandtabs(4)
                    wrapped = self.wrap([_Run(expanded, 'code')], _CONTENT_WIDTH - 78, 25)
                    for i, line in enumerate(wrapped):
                        rows.append(_Row('code', line, height=38, size=25, continued=i > 0))
                rows.append(_Row('code_end', height=16))
                rows.append(_Row('gap', height=14))
            elif block.kind == 'table':
                rows.extend(self.table(block.cells))
                rows.append(_Row('gap', height=14))
            elif block.kind in ('sources_heading', 'source', 'source_url'):
                size = 25 if block.kind == 'sources_heading' else 23 if block.kind == 'source' else 21
                if block.kind in ('sources_heading', 'source'):
                    rows.append(_Row('gap', height=20 if block.kind == 'sources_heading' else 10))
                for line in self.wrap(_inline(block.text, 'bold' if block.kind == 'sources_heading' else 'normal'), _CONTENT_WIDTH - 32, size):
                    rows.append(_Row(block.kind, line, height=size + 14, size=size, indent=16,
                                     keep=block.kind in ('sources_heading', 'source')))
            else:
                heading = block.kind == 'heading'
                size = (38 if block.level == 1 else 33 if block.level == 2 else 30) if heading else 28
                indent = 28 * block.indent + 30 if block.kind == 'list' else (24 if block.kind == 'quote' else 0)
                runs = _inline(block.text, 'bold' if heading else 'normal')
                if block.kind == 'list':
                    indent = 28 * block.indent
                    prefix = block.marker + ' '
                    hanging = int(self.width(prefix, size, 'normal')) + 1
                    wrapped = self.wrap(runs, _CONTENT_WIDTH - indent - hanging, size)
                    for index, line in enumerate(wrapped):
                        rows.append(_Row('list', ([_Run(prefix)] + line) if index == 0 else line,
                                         height=size + 18, size=size, indent=indent if index == 0 else indent + hanging))
                    continue
                if heading and rows and rows[-1].kind != 'gap':
                    rows.append(_Row('gap', height=14))
                for line in self.wrap(runs, _CONTENT_WIDTH - indent, size):
                    rows.append(_Row(block.kind, line, height=size + 18, size=size,
                                     indent=indent, keep=heading))
                if heading:
                    rows.append(_Row('gap', height=8, keep=True))
        return rows

    def table(self, source: list[list[str]]) -> list[_Row]:
        columns = max(len(row) for row in source)
        cells = [row + [''] * (columns - len(row)) for row in source]
        if columns > 4:
            # Narrow columns destroy Chinese readability: wide tables become
            # complete label/value records, with every cell retained.
            rows = [_Row('table_label', [_Run('表格 · 按条目阅读', 'bold')], height=44, size=25, keep=True)]
            for index, data in enumerate(cells[1:] or [cells[0]], 1):
                rows.append(_Row('table_label', [_Run(str(index).zfill(2), 'bold')], height=38, size=23, keep=True))
                for col, value in enumerate(data):
                    label = cells[0][col] or f'第 {col + 1} 列'
                    content = _inline(label, 'bold') + [_Run('：')] + _inline(value)
                    for line in self.wrap(content, _CONTENT_WIDTH - 32, 26):
                        rows.append(_Row('table_label', line, height=42, size=26, indent=16))
                rows.append(_Row('gap', height=10))
            return rows
        # Each column receives a readable minimum, then grows with content.
        weights = [min(32, max(6, max(len(row[col]) for row in cells))) for col in range(columns)]
        minimum = 160
        spare = _CONTENT_WIDTH - minimum * columns
        widths = [minimum + int(spare * weight / sum(weights)) for weight in weights]
        widths[-1] += _CONTENT_WIDTH - sum(widths)
        rows = []
        for number, data in enumerate(cells):
            wrapped = [self.wrap(_inline(value, 'bold' if number == 0 else 'normal'), widths[col] - 26, 25)
                       for col, value in enumerate(data)]
            line_count = max(len(lines) for lines in wrapped)
            for line_index in range(line_count):
                rows.append(_Row('table', height=42, size=25, widths=widths, header=number == 0,
                                 keep=number == 0, row_end=line_index == line_count - 1,
                                 cells=[lines[line_index] if line_index < len(lines) else [] for lines in wrapped]))
        return rows


def _paginate(rows: list[_Row]) -> tuple[list[list[_Row]], bool]:
    pages: list[list[_Row]] = [[]]
    used = 0
    for index, row in enumerate(rows):
        needed = row.height
        if row.keep:
            for after in rows[index + 1:]:
                needed += after.height
                if not after.keep and after.kind != 'gap':
                    break
                if needed > _CAPACITY:
                    break
        # Keep headings/captions with at least the first content row when this
        # group fits a page. Very long headings may themselves span pages.
        move = used + row.height > _CAPACITY or (needed <= _CAPACITY and used + needed > _CAPACITY)
        if move and pages[-1]:
            if len(pages) >= MAX_PAGES:
                # At the final page, use remaining space unless a heading would
                # be orphaned. The explicit notice accounts for omitted rows.
                return pages, True
            pages.append([])
            used = 0
        if not pages[-1] and row.kind == 'gap':
            continue
        pages[-1].append(row)
        used += row.height
    while pages[-1] and pages[-1][-1].kind == 'gap':
        pages[-1].pop()
    return pages, False


def _draw_runs(draw, runs: list[_Run], x: float, y: int, size: int, color=_INK, inline_background=True):
    baseline = y + size + 3
    for run in runs:
        style = 'normal' if run.style in ('code_cjk', 'citation') else run.style
        font = _font(size, style)
        width = font.getlength(run.text)
        is_code = run.style in ('code', 'code_cjk')
        if is_code and inline_background:
            draw.rounded_rectangle((x - 1, y + 2, x + width + 1, y + size + 10), radius=4, fill='#EEF2F5')
        draw.text((x, baseline), run.text, font=font, fill=_MUTED if run.style == 'citation' else color, anchor='ls')
        x += width


def _draw_page(rows: list[_Row], index: int, count: int, overflow: bool) -> Image.Image:
    content_height = sum(row.height for row in rows)
    height = min(MAX_IMAGE_HEIGHT, max(330, _TOP + content_height + _FOOTER))
    image = Image.new('RGB', (IMAGE_WIDTH, height), '#EDF1F4')
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((24, 24, IMAGE_WIDTH - 24, height - 24), radius=26, fill='white')
    draw.rounded_rectangle((_LEFT, 59, _LEFT + 7, 98), radius=3, fill=_ACCENT)
    draw.text((_LEFT + 25, 57), 'AI 回答', font=_font(30, 'bold'), fill=_INK)
    draw.text((IMAGE_WIDTH - _LEFT - 82, 65), '阅读版', font=_font(22), fill=_MUTED)
    draw.line((_LEFT, 122, IMAGE_WIDTH - _LEFT, 122), fill='#E8EDF1', width=2)
    y = _TOP
    for row in rows:
        if row.kind == 'gap':
            pass
        elif row.kind == 'rule':
            draw.line((_LEFT, y + 14, IMAGE_WIDTH - _LEFT, y + 14), fill='#DFE6EC', width=2)
        elif row.kind in ('code', 'code_caption', 'code_end'):
            draw.rectangle((_LEFT, y, IMAGE_WIDTH - _LEFT, y + row.height), fill='#F2F5F8')
            if row.kind == 'code_caption':
                _draw_runs(draw, row.runs, _LEFT + 22, y + 2, row.size, _MUTED, False)
            elif row.kind == 'code':
                if row.continued:
                    # Draw the continuation mark, avoiding font-dependent
                    # missing-glyph squares for Unicode arrow characters.
                    draw.line(((_LEFT + 14, y + 12), (_LEFT + 14, y + 24), (_LEFT + 29, y + 24)), fill='#92A2B3', width=2)
                    draw.polygon(((_LEFT + 29, y + 24), (_LEFT + 23, y + 19), (_LEFT + 23, y + 29)), fill='#92A2B3')
                _draw_runs(draw, row.runs, _LEFT + 44, y + 1, row.size, '#34465A', False)
        elif row.kind == 'table':
            x = _LEFT
            for cell, width in zip(row.cells, row.widths):
                draw.rectangle((x, y, x + width, y + row.height), fill='#EAF2EE' if row.header else '#F9FBFC')
                draw.line((x, y, x, y + row.height), fill='#D9E3E4', width=1)
                _draw_runs(draw, cell, x + 13, y + 1, row.size, _ACCENT if row.header else _INK)
                x += width
            draw.line((x, y, x, y + row.height), fill='#D9E3E4', width=1)
            if row.row_end:
                draw.line((_LEFT, y + row.height, x, y + row.height), fill='#D9E3E4', width=1)
        else:
            if row.kind in ('sources_heading', 'source', 'source_url'):
                draw.rectangle((_LEFT, y, IMAGE_WIDTH - _LEFT, y + row.height), fill='#F5F7FA')
            if row.kind == 'heading':
                draw.rounded_rectangle((_LEFT - 10, y, IMAGE_WIDTH - _LEFT + 10, y + row.height), radius=9, fill='#EDF5F1')
            if row.kind == 'quote':
                draw.rectangle((_LEFT, y, IMAGE_WIDTH - _LEFT, y + row.height), fill='#F3F7F5')
                draw.rectangle((_LEFT, y, _LEFT + 4, y + row.height), fill='#97B5A8')
            if row.kind == 'table_label':
                draw.rectangle((_LEFT, y, IMAGE_WIDTH - _LEFT, y + row.height), fill='#F5F8F7')
            _draw_runs(draw, row.runs, _LEFT + row.indent, y, row.size,
                       _ACCENT if row.kind in ('heading', 'sources_heading') else _MUTED if row.kind == 'source_url' else _INK)
        y += row.height
    footer_y = height - 120
    if overflow and index == count:
        draw.rounded_rectangle((_LEFT, footer_y - 4, IMAGE_WIDTH - _LEFT, footer_y + 44), radius=10, fill='#FFF4DE')
        draw.text((_LEFT + 16, footer_y + 3), _NOTICE, font=_font(24), fill='#8B6328')
    elif index < count:
        draw.text((_LEFT, footer_y + 3), '接下页', font=_font(22), fill=_MUTED)
    draw.text((_LEFT, height - 42), _FOOTER_BRAND, font=_font(20), fill=_MUTED, anchor='ls')
    draw.text((IMAGE_WIDTH - _LEFT, height - 42), f'{index} / {count}', font=_font(20), fill=_MUTED, anchor='rs')
    return image


def _encode(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, format='PNG', optimize=True)
    data = output.getvalue()
    if len(data) < MAX_IMAGE_BYTES:
        return data
    for quality in (90, 82, 72):
        output = BytesIO()
        image.save(output, format='JPEG', quality=quality, optimize=True)
        data = output.getvalue()
        if len(data) < MAX_IMAGE_BYTES:
            return data
    raise ValueError('排版图片超过上传大小限制')


def render_reply(text: str) -> list[bytes]:
    """Return 1–3 PNG/JPEG images, each 1080px wide, <=6000px, and <6MB.

    The first 12,000 characters are eligible for display. If that limit or the
    three-page limit is exceeded, the last image explicitly offers continuation.
    No files, browser, network, HTML renderer or code execution are involved.
    """
    source, text_overflow = _normalise(text)
    layout = _Layout()
    rows = layout.rows(_parse(source))
    if not rows:
        rows = [_Row('paragraph', [_Run('（空回复）')])]
    pages, page_overflow = _paginate(rows)
    result = []
    for index, rows in enumerate(pages, 1):
        image = _draw_page(rows, index, len(pages), text_overflow or page_overflow)
        try:
            result.append(_encode(image))
        finally:
            image.close()
    return result
