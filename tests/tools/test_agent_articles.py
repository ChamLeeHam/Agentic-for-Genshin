"""Public article extraction limits, credentials, cache and failure isolation; offline."""
import unittest,time
from unittest.mock import Mock
import requests
from genshin_assistant.tools.providers.articles import ArticleReader,ArticleHTML,article_target,CONTENT_LIMIT
from genshin_assistant.ai.context import RunCancelled
from tests.bot.test_qq_bot import Response

URL='https://www.gamersky.com/handbook/202610/1234567.shtml'
TEXT='示例资料中推荐武器甲，条件乙下可替换武器丙；主词条为攻击、冰伤和暴击。'*6

class ArticleTests(unittest.TestCase):
    def setUp(self):
        self.http=Mock();self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.reader=ArticleReader(lambda:self.http)
    def test_api_content_is_preserved_without_duplicate_fetch(self):
        row={'id':'S1','url':URL,'content':'搜索 API 返回的具体方案','content_notice':'API 文字节选'}
        result=self.reader.enrich([row],deadline=time.monotonic()+7,guard=lambda:None)
        self.assertEqual(result,[row]);self.http.get.assert_not_called()
    def reply(self,text,status=200,kind='text/html'):
        response=Response(raw=text.encode('utf-8'),status=status);response.headers={'Content-Type':kind};response.encoding='utf-8'
        self.http.get.return_value=response
    def test_only_known_article_paths_have_targets(self):
        for url in ('http://www.gamersky.com/handbook/202610/1.shtml','https://www.gamersky.com:444/handbook/202610/1.shtml',
                    'https://user:pass@www.gamersky.com/handbook/202610/1.shtml',URL+'?token=private',
                    'https://www.gamersky.com.attacker.example/handbook/202610/1.shtml','http://127.0.0.1/',
                    'https://www.gamersky.com/../private','https://unknown.example/article'):
            self.assertIsNone(article_target(url),url)
        self.assertEqual(article_target(URL)[1],URL)
    def test_extracts_body_without_navigation_scripts_images_or_footer(self):
        parser=ArticleHTML();parser.feed('<nav>PRIVATE_NAV</nav><div class="Mid2L_con"><p>'+TEXT+'</p><script>PRIVATE_SCRIPT</script><img alt="PRIVATE_IMAGE"/><aside>PRIVATE_AD</aside></div><footer>PRIVATE_FOOTER</footer>')
        self.assertIn('武器甲',parser.text());self.assertNotIn('PRIVATE',parser.text())
    def test_table_and_main_text_are_kept(self):
        parser=ArticleHTML();parser.feed('<main><h2>示例建议</h2><table><tr><td>武器</td><td>方案甲</td></tr></table><p>条件乙</p></main>')
        self.assertIn('武器 | 方案甲',parser.text());self.assertIn('条件乙',parser.text())
    def test_requests_without_credentials_redirects_or_environment_auth(self):
        self.reply('<article>'+TEXT+'</article>');result=self.reader.read(URL,time.monotonic()+7,lambda:None)
        self.assertIn('主词条',result)
        args,kw=self.http.get.call_args;self.assertEqual(args[0],URL);self.assertFalse(kw['allow_redirects']);self.assertTrue(self.http.trust_env)
        self.assertNotIn('Authorization',kw['headers']);self.assertNotIn('Cookie',kw['headers'])
        self.http.cookies.clear.assert_called_once()
        prepared=requests.Request('GET',URL,headers={'Authorization':'PRIVATE','Cookie':'PRIVATE'}).prepare();kw['auth'](prepared)
        self.assertNotIn('Authorization',prepared.headers);self.assertNotIn('Cookie',prepared.headers)
    def test_body_cap_and_public_cache(self):
        self.reply('<article>'+TEXT*50+'</article>')
        first=self.reader.read(URL,time.monotonic()+7,lambda:None);second=self.reader.read(URL,time.monotonic()+7,lambda:None)
        self.assertEqual(first,second);self.assertEqual(len(first),CONTENT_LIMIT);self.http.get.assert_called_once()
    def test_redirect_challenge_non_html_and_oversize_do_not_get_followed(self):
        for status,kind,text in ((302,'text/html',TEXT),(403,'text/html',TEXT),(200,'application/json',TEXT),(200,'text/html','x'*(1024*1024+1))):
            self.reply(text,status,kind);self.assertEqual(self.reader.read(URL,time.monotonic()+7,lambda:None),'')
        self.assertEqual(self.http.get.call_count,4)
    def test_javascript_or_image_only_page_does_not_claim_body_available(self):
        self.reply('<article><img src="guide.png"/></article><script>'+TEXT+'</script>')
        self.assertEqual(self.reader.read(URL,time.monotonic()+7,lambda:None),'')
    def test_network_failure_preserves_original_search_results(self):
        self.http.get.side_effect=requests.ReadTimeout('private network error')
        rows=[{'id':'S1','title':'title','url':URL,'snippet':'已有摘要'}]
        self.assertEqual(self.reader.enrich(rows,deadline=time.monotonic()+7,guard=lambda:None),rows)
    def test_cancel_guard_prevents_network_and_is_not_swallowed(self):
        def cancelled():raise RunCancelled('取消')
        with self.assertRaises(RunCancelled):self.reader.read(URL,time.monotonic()+7,cancelled)
        self.http.get.assert_not_called()
    def test_sensitive_body_is_not_added_and_input_rows_are_immutable(self):
        self.reply('<article>'+TEXT+'private_fixture_secret</article>')
        rows=[{'id':'S1','title':'title','url':URL,'snippet':'已有摘要'}]
        result=self.reader.enrich(rows,deadline=time.monotonic()+7,guard=lambda:None,secret='private_fixture_secret')
        self.assertEqual(result,rows);self.assertNotIn('content',rows[0])
    def test_success_enrichment_is_explicitly_a_text_excerpt(self):
        self.reply('<article>'+TEXT+'</article>');rows=[{'id':'S1','title':'title','url':URL,'snippet':'已有摘要'}]
        result=self.reader.enrich(rows,deadline=time.monotonic()+7,guard=lambda:None)
        self.assertIn('武器甲',result[0]['content']);self.assertIn('图片、视频',result[0]['content_notice']);self.assertNotIn('content',rows[0])
    def test_no_more_than_two_article_reads_and_no_arbitrary_hosts(self):
        self.reader.read=Mock(return_value=TEXT)
        rows=[{'id':'S1','url':'https://unknown.example/article'},
              {'id':'S2','url':'https://www.miyoushe.com/ys/article/12345'},
              {'id':'S3','url':URL}, {'id':'S4','url':'https://genshin-builds.com/cn/character/fixture'}]
        result=self.reader.enrich(rows,deadline=time.monotonic()+7,guard=lambda:None)
        self.assertEqual(self.reader.read.call_count,2)
        self.assertNotIn('content',result[0]);self.assertNotIn('content',result[1])
        self.assertIn('content',result[2]);self.assertIn('content',result[3])

if __name__=='__main__':unittest.main()
