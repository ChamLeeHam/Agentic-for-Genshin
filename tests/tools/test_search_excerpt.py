import unittest
from genshin_assistant.tools.providers.search_excerpt import excerpt


class ExcerptTests(unittest.TestCase):
    def test_relevant_tail_and_neighbouring_exception_survive(self):
        text='网页导航\n'+'无关索引条目。\n'*600+'\n激化：使用四星武器搭配建议。\n注意：只在对应元素附着成立时生效，无附着时无效。\n'+'其他资料\n'*500
        result=excerpt(text,'原神 合成甲 激化 四星 武器 中文攻略')
        self.assertLessEqual(len(result),3500)
        self.assertIn('激化：使用四星武器搭配建议。',result)
        self.assertIn('无附着时无效',result)
        self.assertIn('[中间网页内容省略]',result)

    def test_short_code_and_unmatched_raw_text_keep_original_content(self):
        text='```python\nif a < b:\n    return 1\n```'
        self.assertEqual(excerpt(text,'程序'),text)
        self.assertEqual(excerpt('x'*5000,'原神攻略'),'x'*3500)


if __name__=='__main__':unittest.main()
