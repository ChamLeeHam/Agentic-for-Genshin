"""Search evidence must survive limits; identity lookups must execute before generation."""
import json,unittest
from unittest.mock import Mock
from genshin_assistant.ai.rag.config import DEFAULTS
from genshin_assistant.tools.providers.search import SearchError
from tests.ai.test_llm_agent import tool_response
import tests.ai.test_agent_harness as fixture
import tests.ai.test_llm_api as api


class SearchGroundingTests(unittest.TestCase):
    def setUp(self):
        fixture.HarnessTests.setUp(self)
        self.client.agent.reader=Mock();self.client.agent.reader.enrich.side_effect=lambda rows,**kw:rows
    def tearDown(self):fixture.HarnessTests.tearDown(self)
    def test_large_manual_tool_result_keeps_every_title_url_and_summary(self):
        rows=[{'title':'来源 '+str(i),'url':'https://example.org/'+str(i),'snippet':'身份与剧情摘要 '+str(i),'content':'正文"\\\n'*900} for i in range(5)]
        self.search.search.return_value={'status':'ok','results':rows}
        self.http.post.side_effect=[tool_response(),api.response('资料支持的结论')]
        self.client.group_chat('A','查询公开资料')
        messages=self.http.post.call_args.kwargs['json']['messages']
        wire=next(m['content'] for m in messages if m['role']=='tool');result=json.loads(wire)
        self.assertLessEqual(len(wire),10000);self.assertEqual(result['status'],'ok')
        self.assertEqual(len(result['results']),5)
        for original,bounded in zip(rows,result['results']):
            for field in ('title','url','snippet'):self.assertEqual(bounded[field],original[field])
        self.assertTrue(all(row.get('content') for row in result['results']))
    def test_latest_plot_search_executes_before_generation_without_optional_pipeline(self):
        self.client.configure({**self.client.config,'rag':{**DEFAULTS,'enabled':True}})
        self.search.search.return_value={'status':'ok','results':[{'title':'莱茵多特：剧情资料','url':'https://example.org/plot','snippet':'剧情摘要：仅支持资料中的角色作用','content':'已读取的公开剧情文字节选。'}]}
        def organize(*args,**kw):
            self.search.search.assert_called_once()
            payload=json.loads(kw['json']['messages'][-1]['content'])
            evidence=payload['evidence'][0]
            self.assertEqual(evidence['title'],'莱茵多特：剧情资料')
            self.assertEqual(evidence['url'],'https://example.org/plot')
            self.assertIn('角色作用',evidence['snippet']);self.assertIn('公开剧情',evidence['content'])
            self.assertNotIn('tools',kw['json'])
            return api.response('依据已传入的剧情资料说明。[S1]')
        self.http.post.side_effect=organize
        result=self.client.group_chat('plot','莱茵多特在最新剧情中的具体作用是什么')
        self.http.post.assert_called_once();self.assertEqual(result['route']['path'],'research')
        self.assertEqual(result['stage_calls'],{'organize':1})

    def test_unknown_identity_searches_with_rag_enabled_in_both_modes(self):
        for pipeline in (False,True):
            with self.subTest(pipeline=pipeline):
                self.client.configure({**self.client.config,'multi_agent_enabled':pipeline,'rag':{**DEFAULTS,'enabled':True}})
                self.search.search.reset_mock();self.http.post.reset_mock();self.http.post.side_effect=None
                self.search.search.return_value={'status':'ok','results':[{'title':'若娜瓦：公开来源','url':'https://example.org/source','snippet':'snippet'}]}
                def organize(*args,**kw):
                    self.assertTrue(self.search.search.called,'search must precede any generation')
                    payload=json.loads(kw['json']['messages'][-1]['content'])
                    self.assertEqual(payload['question'],'若娜瓦是谁')
                    self.assertEqual(payload['evidence'][0]['snippet'],'snippet')
                    self.assertNotIn('tools',kw['json'])
                    return api.response('本次资料支持的身份说明。[S1]')
                self.http.post.side_effect=organize
                result=self.client.group_chat('owner-'+str(pipeline),'若娜瓦是谁')
                self.search.search.assert_called_once();self.http.post.assert_called_once()
                self.assertIn('若娜瓦',self.search.search.call_args.args[0]);self.assertEqual(result['route']['path'],'research')
                self.assertEqual(result['web_queries'],1);self.assertTrue(result['sources'])
    def test_identity_lookup_empty_or_failed_search_cannot_generate_or_commit_a_guess(self):
        for failure in (False,True):
            with self.subTest(failure=failure):
                self.search.search.reset_mock();self.http.post.reset_mock()
                self.search.search.return_value={'status':'empty','results':[]}
                self.search.search.side_effect=SearchError('fixture','search_timeout') if failure else None
                result=self.client.group_chat('empty-'+str(failure),'若娜瓦是谁')
                self.search.search.assert_called_once();self.http.post.assert_not_called()
                self.assertFalse(result['commit_allowed']);self.assertEqual(result['turns'],0)
    def test_unrelated_identity_results_do_not_pay_for_or_commit_an_invented_biography(self):
        self.search.search.return_value={'status':'ok','results':[{'title':'另一个人物','url':'https://example.org/other','snippet':'与所问姓名无关的资料'}]}
        result=self.client.group_chat('unrelated','若娜瓦是谁')
        self.search.search.assert_called_once();self.http.post.assert_not_called()
        self.assertIn('未能确认',result['text']);self.assertFalse(result['commit_allowed'])
        self.assertNotIn('不存在',result['text'].split('没有将')[0])
    def test_identity_answer_without_valid_evidence_reference_is_not_committed(self):
        self.search.search.return_value={'status':'ok','results':[{'title':'若娜瓦的公开资料','url':'https://example.org/person','snippet':'若娜瓦：仅有这段公开资料'}]}
        self.http.post.return_value=api.response('编造的身份与事件。[S99]')
        result=self.client.group_chat('uncited','若娜瓦是谁')
        self.http.post.assert_called_once();self.assertNotIn('编造的身份',result['text'])
        self.assertFalse(result['commit_allowed']);self.assertEqual(result['turns'],0)
    def test_disabled_search_is_reported_without_generating_an_identity_guess(self):
        self.client.configure({**self.client.config,'web_enabled':False})
        result=self.client.group_chat('disabled','若娜瓦是谁')
        self.search.search.assert_not_called();self.http.post.assert_not_called()
        self.assertFalse(result['commit_allowed']);self.assertIn('联网',result['text'])

    def test_explicit_offline_identity_question_never_searches(self):
        self.http.post.return_value=api.response('离线知识可能不完整，尚不能确认。')
        self.client.group_chat('offline','不要联网，若娜瓦是谁')
        self.search.search.assert_not_called()
    def test_new_identity_does_not_reuse_old_persons_question_or_answer(self):
        self.client.configure({**self.client.config,'multi_agent_enabled':True})
        self.http.post.return_value=api.response('资料结论。[S1]')
        self.search.search.side_effect=lambda q,*a,**kw:{'status':'ok','results':[{'title':q,'url':'https://example.org/source','snippet':'snippet'}]}
        self.client.group_chat('followup','莱茵多特是谁')
        self.search.search.reset_mock()
        self.client.group_chat('followup','莫娜是谁')
        query=self.search.search.call_args.args[0]
        self.assertIn('莫娜',query);self.assertNotIn('莱茵多特',query)
        payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
        self.assertEqual(payload['recent'],[])

if __name__=='__main__':unittest.main()
