"""Local Markdown readability, fidelity, resource bounds and isolation checks."""
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
import builtins
from pathlib import Path
import socket
from threading import Barrier, Lock, get_ident
import unittest
from unittest.mock import patch

from PIL import Image

import genshin_assistant.presentation.reply_layout as layout


SAMPLE_REPLY = '''# 长对话怎样保留真正重要的信息？

可以采用 **滑动窗口 + 结构化摘要**：最近几轮保留原文，长期有效的约束放入独立摘要。每次回复前，把这两部分一起提供给模型。

## 1. 先分清需要保留的内容

- **固定要求**：语言、预算、文件保存位置，以及用户明确禁止的操作。
- **当前目标**：正在解决的问题、已经做出的决定和仍待确认的事项。
- **最近上下文**：保留原句，尤其是纠正、反例、数字和代码片段。

> 摘要不是越短越好。遗漏“不要安装到 C 盘”这类约束，会比少保留一句闲聊造成更大的影响。

## 2. 滑动窗口负责近期上下文

设窗口最多保存 8 条消息。当加入第 9 条时，将最早的消息移到待总结区。不要直接删掉：先检查其中是否包含尚未记录的重要信息。

```python
def keep_recent(messages, limit=8):
    # 保留顺序、缩进和比较符：<、>、<=、>=
    if limit <= 0:
        raise ValueError("limit must be > 0")
    older = messages[:-limit]
    recent = messages[-limit:]
    return older, recent

window = [{"role": "user", "content": "请保存到 D:/Projects，而不是 C:/Downloads"}] * 10
older, recent = keep_recent(window)
assert 0 < len(recent) <= 8
```

这段代码只负责拆分消息。实际使用时，应在摘要成功更新之后，再释放已经转入摘要的旧消息。

## 3. 关键信息用结构化摘要承接

| 信息类别 | 保留方式 | 更新规则 |
| --- | --- | --- |
| 长期偏好 | 简短、明确的事实 | 用户明确修改后再更新 |
| 已做决定 | 结论和必要理由 | 新决定覆盖旧决定，保留变更原因 |
| 待办事项 | 事项、状态、下一步 | 完成后移出活跃待办 |
| 代码与数字 | 保留关键原文 | 不凭印象改写路径、参数和公式 |

## 4. 每次更新摘要都做一次核对

1. 检查当前目标是否仍然准确，避免把旧问题当成新问题。
2. 对照原文核对金额、日期、单位、文件路径与代码中的运算符。
3. 把“已验证的事实”和“暂时的假设”分开记录。
4. 用户纠正内容时，优先更新摘要，并清除冲突的旧描述。

**示例摘要**：用户希望得到可直接使用的实现；生成物默认保存到 D 盘；当前采用最近 8 条消息加长期摘要的方式；尚待确认窗口长度是否需要根据上下文预算动态调整。

## 5. 窗口长度不等于总记忆容量

窗口只回答“近期原文保留多少”。当对话变长时，还要限制摘要体积，避免摘要本身不断增长。可为“当前目标、重要约束、已做决定、待办”分别设定容量，并优先保留对下一步行动有影响的信息。

| 常见问题 | 产生原因 | 可行处理 |
| --- | --- | --- |
| 忘记用户限制 | 旧消息被直接丢弃 | 将约束写入长期摘要 |
| 一直重复已完成工作 | 摘要没有更新状态 | 完成后同步更新待办 |
| 新旧结论冲突 | 只追加、不替换 | 以最近明确纠正为准 |

对于非常重要的原文，可以额外保存引用位置。这样需要核对时能回看依据，而不必完全依赖摘要。**先保证关键事实准确，再优化压缩率**。
'''


def visible_rows(rows):
    return '\n'.join(''.join(run.text for run in row.runs) +
                     ''.join(''.join(run.text for run in cell) for cell in row.cells)
                     for row in rows)


class ReplySelectionTests(unittest.TestCase):
    def test_short_bold_is_plain_but_long_reply_is_image(self):
        self.assertFalse(layout.wants_image('**请保留重点**，这是短回复。'))
        self.assertFalse(layout.wants_image('中' * 900))
        self.assertTrue(layout.wants_image('中' * 901))

    def test_code_fences_and_real_tables_request_images(self):
        self.assertTrue(layout.wants_image('```python\na < b\n```'))
        self.assertTrue(layout.wants_image('~~~\na > b\n~~~'))
        self.assertTrue(layout.wants_image('名称 | 内容\n--- | ---\nA | B'))
        self.assertFalse(layout.wants_image('a | b\n这是普通句子'))


class PlainReplyTests(unittest.TestCase):
    def test_chinese_markdown_preserves_sentences_and_identifier(self):
        source = '# 核心建议\n\n**保留最近 8 条**，变量 user_name 不变。\n- 记录关键事实\n1. 核对数字\n> 不要丢失约束\n`a < b && c > d`'
        plain = layout.plain_reply(source)
        for expected in ('核心建议', '保留最近 8 条，变量 user_name 不变。', '记录关键事实', '1. 核对数字', '不要丢失约束', 'a < b && c > d'):
            self.assertIn(expected, plain)
        self.assertNotIn('**', plain)
        self.assertNotIn('# 核心建议', plain)

    def test_code_comparison_indent_hash_and_stars_are_exact(self):
        code = 'def f(x):\n    # keep <tag> and **literal**\n    if 0 < x <= 10 and x >= 2:\n        return "a>b", x ** 2\n\treturn "# title"'
        self.assertEqual(layout.plain_reply('```python\n' + code + '\n```'), code)

    def test_unclosed_code_and_nested_fence_are_preserved(self):
        code = '    if x < 3:\n        value = "```"\n        # **raw**'
        self.assertEqual(layout.plain_reply('````python\n' + code), code)

    def test_heading_c_sharp_and_unmatched_markers_survive(self):
        self.assertEqual(layout.plain_reply('# 使用 C#\n## C++ ###\na < b > c\nx ** 2\n*未闭合'), '使用 C#\nC++\na < b > c\nx ** 2\n*未闭合')

    def test_unfenced_math_and_windows_paths_are_not_markdown_damage(self):
        source = r'计算 2*3*4 和 x**2**3；保存到 D:\notes\#draft 或 \\server\share。'
        self.assertEqual(layout.plain_reply(source), source)

    def test_links_and_images_keep_targets_as_text(self):
        source = '[文档](https://example.test/a(b))\n![附件](file:///D:/private/secret.png)\n<img src="https://example.test/pic.png">'
        plain = layout.plain_reply(source)
        self.assertIn('文档（https://example.test/a(b)）', plain)
        self.assertIn('附件（file:///D:/private/secret.png）', plain)
        self.assertIn('<img src="https://example.test/pic.png">', plain)

    def test_table_escaped_pipes_and_code_operators_keep_content(self):
        source = '| 条件 | 示例 |\n| --- | --- |\n| `a | b` | a \\| b |\n| 比较 | `x < 4 && y > 2` |'
        self.assertEqual(layout._table_cells('| `a | b` | a \\| b |'), ['`a | b`', 'a \\| b'])
        plain = layout.plain_reply(source)
        for expected in ('条件', '示例', 'a | b', 'x < 4 && y > 2'):
            self.assertIn(expected, plain)
        self.assertNotIn('---', plain)

    def test_input_limit_has_explicit_notice(self):
        source = '中' * layout.MAX_TEXT_CHARS + '未展示末尾'
        plain = layout.plain_reply(source)
        self.assertEqual(plain.count('中'), layout.MAX_TEXT_CHARS)
        self.assertIn('仍有内容未展示', plain)


class LayoutFidelityTests(unittest.TestCase):
    def test_long_code_wraps_without_deleting_any_source_character(self):
        code = '    result = "' + '用户输入 <tag> & limit >= 2; ' * 12 + '"'
        rows = layout._Layout().rows(layout._parse('```python\n' + code + '\n```'))
        code_rows = [row for row in rows if row.kind == 'code']
        self.assertGreater(len(code_rows), 1)
        self.assertFalse(code_rows[0].continued)
        self.assertTrue(all(row.continued for row in code_rows[1:]))
        self.assertEqual(''.join(run.text for row in code_rows for run in row.runs), code)

    def test_mixed_chinese_paragraph_and_inline_code_survive_wrapping(self):
        source = '关键原句：' + '**保持准确**，比较 `a < b`；英文 user_name，路径 D:/Projects。' * 18
        rows = layout._Layout().rows(layout._parse(source))
        self.assertEqual(''.join(run.text for row in rows for run in row.runs), layout.plain_reply(source))

    def test_regular_and_wide_tables_retain_every_cell(self):
        for width in (3, 6):
            header = [f'字段{number}' for number in range(width)]
            data = [[f'值{row}_{col}' for col in range(width)] for row in range(3)]
            source = '|'.join(header) + '\n' + '|'.join(['---'] * width) + '\n' + '\n'.join('|'.join(row) for row in data)
            rows = layout._Layout().rows(layout._parse(source))
            text = visible_rows(rows)
            for value in header + [cell for row in data for cell in row]:
                self.assertIn(value, text)

    def test_heading_moves_with_first_body_row(self):
        lead = layout._Row('paragraph', [layout._Run('上一段')], height=layout._CAPACITY - 80)
        heading = layout._Row('heading', [layout._Run('下一节')], height=55, keep=True)
        gap = layout._Row('gap', height=8, keep=True)
        body = layout._Row('paragraph', [layout._Run('正文')], height=46)
        pages, overflow = layout._paginate([lead, heading, gap, body])
        self.assertFalse(overflow)
        self.assertEqual(pages[0], [lead])
        self.assertEqual(pages[1], [heading, gap, body])

    def test_three_page_limit_reports_omitted_rows(self):
        rows = [layout._Row('paragraph', [layout._Run(str(i))], height=layout._CAPACITY) for i in range(4)]
        pages, overflow = layout._paginate(rows)
        self.assertEqual(len(pages), 3)
        self.assertTrue(overflow)
        self.assertEqual(visible_rows(pages[-1]), '2')


class RenderIntegrationTests(unittest.TestCase):
    def test_sources_remain_complete_in_compact_footer(self):
        source='# 养成方案\n\n结论保持原文[S12]。\n\n参考来源：\n[S12] 示例攻略\nhttps://example.org/guide/'+('long-path-'*15)
        blocks=layout._parse(source);rows=layout._Layout().rows(blocks)
        self.assertIn('sources_heading',[b.kind for b in blocks]);self.assertIn('source_url',[b.kind for b in blocks])
        url=''.join(run.text for row in rows if row.kind=='source_url' for run in row.runs)
        self.assertEqual(url,source.splitlines()[-1]);self.assertEqual(layout.plain_reply(source),source.replace('# ',''))
        self.check_images(layout.render_reply(source))

    def test_wrapped_list_aligns_continuation_and_preserves_text(self):
        text='123. '+('长条目的内容和数字42保持不变，'*20)
        rows=[r for r in layout._Layout().rows(layout._parse(text)) if r.kind=='list']
        self.assertGreater(len(rows),1);self.assertGreater(rows[1].indent,rows[0].indent)
        self.assertEqual(''.join(run.text for row in rows for run in row.runs),text)

    def test_citation_style_does_not_change_code_or_literal_text(self):
        runs=layout._inline('正文[S1]，`[S2]`，数组[12]。')
        self.assertEqual(''.join(r.text for r in runs),'正文[S1]，[S2]，数组[12]。')
        self.assertEqual([r.text for r in runs if r.style=='citation'],['[S1]'])
        self.assertEqual([r.text for r in runs if r.style=='code'],['[S2]'])

    def test_chinese_numbered_heading_is_recognized_outside_code(self):
        blocks=layout._parse('一、武器推荐\n正文\n```\n二、保持代码\n```')
        self.assertEqual(blocks[0].kind,'heading');self.assertEqual(blocks[-1].text,'二、保持代码')

    def check_images(self, images):
        self.assertGreaterEqual(len(images), 1)
        self.assertLessEqual(len(images), 3)
        for data in images:
            self.assertLess(len(data), layout.MAX_IMAGE_BYTES)
            with Image.open(BytesIO(data)) as image:
                self.assertIn(image.format, ('PNG', 'JPEG'))
                self.assertEqual(image.width, 1080)
                self.assertLessEqual(image.height, 6000)
                self.assertNotIn('comment', image.info)
                image.verify()

    def test_realistic_chinese_reply_produces_readable_image_payloads(self):
        self.check_images(layout.render_reply(SAMPLE_REPLY))

    def test_long_reply_paginates_with_bounded_image_dimensions(self):
        images = layout.render_reply(('持续保留用户要求，并准确记录关键信息。' * 25 + '\n\n') * 18)
        self.assertGreater(len(images), 1)
        self.check_images(images)

    def test_input_and_page_overflow_both_draw_explicit_notice(self):
        for source in ('字' * 12001, ('x\n' * 6010)):
            drawn = []
            original = layout.ImageDraw.ImageDraw.text

            def record(draw, xy, text, *args, **kwargs):
                drawn.append(text)
                return original(draw, xy, text, *args, **kwargs)

            with patch.object(layout.ImageDraw.ImageDraw, 'text', record):
                self.check_images(layout.render_reply(source))
            self.assertIn(layout._NOTICE, drawn)

    def test_empty_reply_is_a_valid_single_image(self):
        self.check_images(layout.render_reply(''))

    def test_two_workers_render_with_separate_fonts_and_intact_content(self):
        barrier = Barrier(2)
        lock = Lock()
        drawn = {}
        original = layout.ImageDraw.ImageDraw.text

        def record(draw, xy, text, *args, **kwargs):
            with lock:
                drawn.setdefault(get_ident(), []).append(text)
            return original(draw, xy, text, *args, **kwargs)

        def worker(label, condition):
            font = layout._font(28)
            barrier.wait(timeout=10)
            source = f'# {label}\n\n保留独立的**中文内容**。\n```python\n    if {condition}:\n        return "<原文>"\n```'
            images = layout.render_reply(source)
            return font, layout._font(28), images, drawn[get_ident()]

        with patch.object(layout.ImageDraw.ImageDraw, 'text', record), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(worker, '甲线程内容', '0 < x <= 8')
            second = pool.submit(worker, '乙线程内容', '2 <= y > 1')
            results = [first.result(timeout=30), second.result(timeout=30)]
        self.assertIsNot(results[0][0], results[1][0])
        for index, (font, cached_font, images, text) in enumerate(results):
            self.assertIs(font, cached_font)
            self.check_images(images)
            own, other, condition = ('甲线程内容', '乙线程内容', '0 < x <= 8') if index == 0 else ('乙线程内容', '甲线程内容', '2 <= y > 1')
            rendered = ''.join(text)
            self.assertIn(own, rendered)
            self.assertNotIn(other, rendered)
            self.assertIn(condition, rendered)
            self.assertIn('<原文>', rendered)
        self.assertNotEqual(results[0][2], results[1][2])

    def test_overflow_notice_does_not_overlap_footer_brand_or_page_number(self):
        drawn = []
        original = layout.ImageDraw.ImageDraw.text

        def record(draw, xy, text, *args, **kwargs):
            if text in (layout._NOTICE, layout._FOOTER_BRAND, '1 / 1'):
                drawn.append((text, draw.textbbox(xy, text, font=kwargs['font'], anchor=kwargs.get('anchor'))))
            return original(draw, xy, text, *args, **kwargs)

        with patch.object(layout.ImageDraw.ImageDraw, 'text', record):
            image = layout._draw_page([layout._Row('paragraph', [layout._Run('模拟超限内容')])], 1, 1, True)
            image.close()
        boxes = dict(drawn)
        self.assertLess(boxes[layout._NOTICE][3], boxes[layout._FOOTER_BRAND][1])
        self.assertLess(boxes[layout._NOTICE][3], boxes['1 / 1'][1])
        self.assertLess(boxes[layout._FOOTER_BRAND][2], boxes['1 / 1'][0])

    def test_reply_cannot_load_external_resources_or_write_source(self):
        source = '![私密](file:///D:/private/secret.png)\n![外链](https://example.test/track.png)\n<img src="http://127.0.0.1:8080/secret">\n```python\nopen("D:/private/secret.txt").read()\n```'
        original_open = builtins.open
        opened = []

        def guarded_open(file, mode='r', *args, **kwargs):
            name = str(file)
            opened.append(name)
            if any(flag in mode for flag in ('w', 'a', 'x', '+')):
                self.fail('Renderer attempted to write a file')
            if 'private' in name or 'example.test' in name:
                self.fail('Renderer attempted to open a reply-supplied path')
            return original_open(file, mode, *args, **kwargs)

        with patch('builtins.open', guarded_open), patch.object(socket, 'socket', side_effect=AssertionError('network')), patch.object(Image, 'open', side_effect=AssertionError('external image')):
            images = layout.render_reply(source)
        self.assertTrue(images)
        self.assertFalse(any('secret' in name for name in opened))


if __name__ == '__main__':
    unittest.main()
