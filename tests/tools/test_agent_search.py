"""Search API adapters using local response fixtures; no paid requests."""
import json,time,unittest,requests
from unittest.mock import Mock
from genshin_assistant.tools.providers.search import PublicSearch,SearchError,public_link,bilibili_target,search_query,exact_bilibili_profile
from genshin_assistant.ai.context import RunCancelled
from tests.bot.test_qq_bot import Response

KEY='independent-search-fixture-key'
ROW={'title':'公开攻略','url':'https://example.org/guide','content':'摘要包含实际结论','raw_content':'具体方案正文 '*600}

class SearchTests(unittest.TestCase):
    def setUp(self):
        self.http=Mock();self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.search=PublicSearch(lambda:self.http)
        self.http.post.return_value=Response({'results':[ROW]})
        self.http.get.return_value=Response({'grounding':{'generic':[{'title':'方案','url':'https://example.org/brave','snippets':['具体武器方案','队伍搭配理由']}]}})
    def ask(self,provider='tavily',**kwargs):return self.search.search('丝柯克的双丝头',provider=provider,api_key=KEY,**kwargs)
    def test_bilibili_name_query_preserves_name_and_prioritizes_exact_profile(self):
        exact={'title':'涅呐个人主页-哔哩哔哩视频','url':'https://space.bilibili.com/123456','content':'哔哩哔哩涅呐的个人空间','raw_content':None}
        self.http.post.return_value=Response({'results':[ROW,exact]})
        result=self.search.search('b站的涅呐',api_key=KEY)
        self.assertEqual(self.http.post.call_args.kwargs['json']['query'],'"涅呐" bilibili UP主 个人空间')
        self.assertEqual(result['results'][0]['url'],exact['url']);self.http.get.assert_not_called()
    def test_profile_matching_does_not_promote_similar_names_or_search_pages(self):
        for row in ({'title':'莫熙呐的个人空间','url':'https://space.bilibili.com/123'},
                    {'title':'涅呐','url':'https://search.bilibili.com/all?keyword=涅呐'},
                    {'title':'涅呐','url':'https://www.youtube.com/@fixture'}):
            self.assertFalse(exact_bilibili_profile(row,'涅呐'))
        self.assertEqual(bilibili_target('查一下B站的“涅呐”，整理相关信息'),'涅呐')
        self.assertEqual(search_query('B站的推荐机制是什么'),'B站的推荐机制是什么')
        self.assertEqual(search_query('B站的算法'),'B站的算法')
    def test_tavily_uses_original_query_fixed_endpoint_and_raw_text(self):
        result=self.ask();args,kw=self.http.post.call_args
        self.assertEqual(args[0],'https://api.tavily.com/search');self.assertFalse(kw['allow_redirects'])
        self.assertEqual(kw['json']['query'],'丝柯克的双丝头');self.assertEqual(kw['json']['search_depth'],'basic')
        self.assertFalse(kw['json']['include_answer']);self.assertFalse(kw['json']['auto_parameters'])
        self.assertEqual(len(result['results'][0]['content']),3500);self.http.get.assert_not_called()
        self.assertTrue(self.http.trust_env)
    def test_brave_uses_extracted_context_and_independent_header(self):
        result=self.ask('brave');args,kw=self.http.get.call_args
        self.assertEqual(args[0],'https://api.search.brave.com/res/v1/llm/context')
        self.assertEqual(kw['params']['q'],'丝柯克的双丝头');self.assertFalse(kw['allow_redirects'])
        self.assertIn('队伍搭配理由',result['results'][0]['content']);self.http.post.assert_not_called()
    def test_raw_text_keeps_code_and_paragraphs_without_html_interpretation(self):
        source='说明\n\n```python\nif a < b and c > d:\n    return "<tag>"\n```'
        self.http.post.return_value=Response({'results':[{**ROW,'raw_content':source}]})
        self.assertEqual(self.ask()['results'][0]['content'],source)
    def test_auth_clears_unrelated_session_keys_and_cookies(self):
        for provider in ('tavily','brave'):
            self.ask(provider)
            auth=(self.http.post if provider=='tavily' else self.http.get).call_args.kwargs['auth']
            req=requests.Request('GET','https://example.org',headers={'Authorization':'model-secret','Cookie':'game-secret','X-Subscription-Token':'other-secret'}).prepare()
            auth(req)
            self.assertNotIn('Cookie',req.headers)
            self.assertEqual(req.headers.get('Authorization'),'Bearer '+KEY if provider=='tavily' else None)
            self.assertEqual(req.headers.get('X-Subscription-Token'),KEY if provider=='brave' else None)
    def test_missing_key_and_unknown_provider_never_call_any_endpoint(self):
        for options,code in (({},'search_not_configured'),({'provider':'bing','api_key':KEY},'search_config')):
            with self.assertRaises(SearchError) as caught:self.search.search('公开问题',**options)
            self.assertEqual(caught.exception.code,code)
        self.http.post.assert_not_called();self.http.get.assert_not_called()
    def test_invalid_query_count_or_secret_never_leaves_process(self):
        for query,count in (('',5),('x'*301,5),('x\ny',5),('有效问题',6),(KEY,5)):
            with self.assertRaises(SearchError):self.search.search(query,count,api_key=KEY)
        self.http.post.assert_not_called();self.http.get.assert_not_called()
    def test_http_errors_are_distinct_redacted_and_have_no_fallback(self):
        for status,code in ((401,'search_auth'),(429,'search_rate_limit'),(432,'search_quota'),(503,'search_http'),(302,'search_http')):
            self.http.post.reset_mock();self.http.post.return_value=Response({'error':KEY+' private response'},status=status)
            with self.assertRaises(SearchError) as caught:self.ask()
            self.assertEqual(caught.exception.code,code);self.assertEqual(caught.exception.http_status,status)
            self.assertNotIn(KEY,str(caught.exception));self.http.post.assert_called_once();self.http.get.assert_not_called()
    def test_malformed_old_rss_and_oversized_json_are_not_accepted(self):
        for raw in (b'<rss><channel/></rss>',b'<html>captcha</html>',b'[]',b'x'*(1024*1024+1)):
            self.http.post.return_value=Response(raw=raw)
            with self.assertRaises(SearchError):self.ask()
        self.http.get.assert_not_called()
    def test_empty_results_and_title_only_results_do_not_invent_content(self):
        for rows in ([],[{'title':'入口','url':'https://example.org/','content':''}],[{**ROW,'raw_content':None,'content':None}]):
            self.http.post.return_value=Response({'results':rows});self.assertEqual(self.ask()['status'],'empty')
    def test_private_links_duplicates_and_secret_echo_are_filtered(self):
        rows=[{**ROW,'url':'http://127.0.0.1/'},{**ROW,'content':KEY},ROW,ROW]
        self.http.post.return_value=Response({'results':rows});self.assertEqual(len(self.ask()['results']),1)
        for url in ('file:///D:/private','http://[::1]/','http://10.0.0.1/','https://user:pass@example.org','http://foo.local','https://host\\bad'):
            self.assertEqual(public_link(url),'')
    def test_deadline_and_network_timeout_do_not_retry(self):
        with self.assertRaises(SearchError) as caught:self.ask(deadline=1)
        self.assertEqual(caught.exception.code,'search_timeout');self.http.post.assert_not_called()
        self.http.post.side_effect=requests.Timeout(KEY)
        with self.assertRaises(SearchError) as caught:self.ask()
        self.assertEqual(caught.exception.code,'search_timeout');self.assertNotIn(KEY,str(caught.exception));self.http.post.assert_called_once()
    def test_cancellation_during_response_remains_cancellation(self):
        calls=[]
        def guard():
            calls.append(1)
            if len(calls)==3:raise RunCancelled('已取消')
        with self.assertRaises(RunCancelled):self.ask(guard=guard)

if __name__=='__main__':unittest.main()
