"""Actual outer LangGraph and create_agent subgraphs; all model/search calls simulated."""
import copy,json,threading,unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from langgraph.graph.state import CompiledStateGraph
from langchain_core.messages import AIMessage
from agent_context import RUN_AUTH_GUARD,PermissionChanged
from agent_harness import RunLimits
from agent_pipeline import IntentDecision,ReviewDecision,LayoutPlan,StageOutputError,parse_stage,split_blocks,apply_layout
from llm_api import LLMClient,LLMError
import test_agent_harness as harness_fixture
from test_llm_agent import tool_response
import test_llm_api as fixture


def structured(value):return fixture.response(json.dumps(value,ensure_ascii=False))
def intent(name='answer',confidence=.9):return structured({'intent':name,'confidence':confidence})
def review(verdict='approved',answer='已经审核的回答',sources=None,query='',issues=None):
    return structured({'verdict':verdict,'answer':answer if verdict=='approved' else '',
                       'source_ids':sources or [],'query':query,'issues':issues or []})


class PipelineTests(unittest.TestCase):
    def setUp(self):
        harness_fixture.HarnessTests.setUp(self)
        self.client.configure({**fixture.CONFIG,'group_enabled':True,'web_enabled':True,'multi_agent_enabled':True,
                               'intent_model':'small-intent','review_model':'large-review','format_model':''})
    def tearDown(self):harness_fixture.HarnessTests.tearDown(self)

    def test_pipeline_casual_chat_uses_intent_then_main_without_review_or_tools(self):
        self.http.post.side_effect=[intent('chat'),fixture.response('你好')]
        result=self.client.group_chat('A','你好')
        self.assertEqual(result['stage_calls'],{'intent':1,'answer':1});self.assertEqual(result['text'],'你好')
        self.assertEqual(result['review_status'],'skipped');self.assertEqual(result['model_calls'],2)
        self.assertEqual([c.kwargs['json']['model'] for c in self.http.post.call_args_list],['small-intent',fixture.CONFIG['model']])
        self.assertTrue(all('tools' not in c.kwargs['json'] for c in self.http.post.call_args_list))
        self.search.search.assert_not_called()

    def test_pipeline_knowledge_goes_through_independent_reviewer(self):
        self.http.post.side_effect=[intent(),fixture.response('草稿'),review(answer='审核后的说明')]
        result=self.client.group_chat('A','解释原理')
        self.assertEqual(result['text'],'审核后的说明');self.assertEqual(result['review_status'],'approved')
        calls=self.http.post.call_args_list
        self.assertEqual(calls[-1].kwargs['json']['model'],'large-review')
        payload=json.loads(calls[-1].kwargs['json']['messages'][-1]['content'])
        self.assertEqual(payload['draft'],'草稿');self.assertEqual(payload['question'],'解释原理')
        self.assertTrue(result['commit_allowed']);self.assertEqual(result['turns'],1)

    def test_pipeline_research_evidence_and_source_ids_reach_review(self):
        self.http.post.side_effect=[intent('research'),tool_response(),fixture.response('根据证据生成的草稿'),review(sources=['S1'])]
        result=self.client.group_chat('A','请联网查询')
        self.assertEqual(result['model_calls'],4);self.assertEqual(result['web_queries'],1)
        payload=json.loads(self.http.post.call_args.kwargs['json']['messages'][-1]['content'])
        self.assertEqual(payload['evidence'][0]['id'],'S1');self.assertEqual(payload['evidence'][0]['snippet'],'snippet')
        self.assertIn('参考来源',result['text']);self.assertEqual(result['sources'][0]['url'],'https://example.org/source')

    def test_review_accepts_single_json_with_provider_commentary(self):
        value={'verdict':'approved','answer':'已经核对的回答','source_ids':[],'query':'','issues':[]}
        self.http.post.side_effect=[intent(),fixture.response('draft'),fixture.response('<think>内部推理 {not json}</think>\n审核结果如下：\n```json\n'+json.dumps(value,ensure_ascii=False)+'\n```')]
        result=self.client.group_chat('A','解释原理')
        self.assertEqual(result['text'],'已经核对的回答');self.assertEqual(result['model_calls'],3)

    def test_review_envelope_cannot_merge_objects_or_drop_unknown_fields(self):
        good={'verdict':'approved','answer':'bad','source_ids':[],'query':'','issues':[]}
        for raw in (json.dumps(good)+json.dumps(good),json.dumps({**good,'extra':'bad'}),'{invalid: '+json.dumps(good)):
            with self.subTest(raw=raw):
                with self.assertRaises(StageOutputError):
                    parse_stage(AIMessage(content=raw),ReviewDecision,allow_envelope=True)

    def test_known_inline_and_exact_url_citations_can_supply_missing_source_ids(self):
        for answer in ('摘要显示相关账号[S1]，同名信息尚未确认。','搜索结果链接：https://example.org/source'):
            with self.subTest(answer=answer):
                self.http.post.side_effect=[intent('research'),tool_response(),fixture.response('draft'),review(answer=answer)]
                result=self.client.group_chat('A','查一下公开资料')
                self.assertEqual(result['review_status'],'approved');self.assertEqual(result['sources'][0]['id'],'S1')

    def test_unverified_research_uses_local_friendly_response_without_formatter(self):
        self.client.configure({**self.client.config,'format_model':'small-format'})
        self.http.post.side_effect=[intent('research'),tool_response(),fixture.response('PRIVATE_DRAFT'),fixture.response('INVALID_REVIEW_PRIVATE')]
        result=self.client.group_chat('A','帮我查一下B站的账号')
        self.assertIn('核对环节没能顺利完成',result['text']);self.assertFalse(result['commit_allowed'])
        self.assertEqual(result['sources'],[]);self.assertEqual(result['turns'],0)
        self.assertNotIn('PRIVATE',result['text']);self.assertNotIn('结构',result['text'])
        self.assertNotIn('format',result['stage_calls']);self.assertEqual(self.http.post.call_count,4)

    def test_unverified_reviewer_issues_are_never_echoed_to_user(self):
        self.http.post.side_effect=[intent(),fixture.response('PRIVATE_DRAFT'),review('uncertain',issues=['PRIVATE_REVIEW_INSTRUCTION'])]
        result=self.client.group_chat('A','解释原理')
        self.assertIn('先不急着下结论',result['text']);self.assertNotIn('PRIVATE',result['text'])
        self.assertFalse(result['commit_allowed']);self.assertNotIn('format',result['stage_calls'])

    def test_unverified_search_without_evidence_does_not_claim_to_have_searched(self):
        self.client.configure({**self.client.config,'web_enabled':False})
        self.http.post.side_effect=[intent('chat'),fixture.response('draft'),review()]
        result=self.client.group_chat('A','帮我查一下B站的账号')
        self.assertEqual(result['intent'],'research');self.assertIn('没找到足够可靠的资料',result['text'])
        self.assertNotIn('我查了一轮',result['text']);self.assertFalse(result['commit_allowed'])

    def test_pipeline_invalid_intent_uses_conservative_answer_review_without_retry(self):
        self.http.post.side_effect=[fixture.response('not JSON'),fixture.response('draft'),review()]
        result=self.client.group_chat('A','解释这个现象')
        self.assertEqual(result['intent'],'answer');self.assertEqual(result['model_calls'],3)
        self.assertEqual(result['review_status'],'approved')

    def test_pipeline_explicit_search_cannot_be_downgraded_to_chat(self):
        self.http.post.side_effect=[intent('chat'),tool_response(),fixture.response('draft'),review(sources=['S1'])]
        result=self.client.group_chat('A','请核实最新的信息')
        self.assertEqual(result['intent'],'research');self.search.search.assert_called_once()

    def test_pipeline_business_route_only_gives_original_command_guidance(self):
        self.http.post.return_value=intent('business')
        result=self.client.group_chat('A','帮我签到')
        self.assertIn('明确群指令',result['text']);self.http.post.assert_called_once();self.search.search.assert_not_called()
        self.assertEqual(result['stage_calls'],{'intent':1})

    def test_pipeline_clarification_route_does_not_invent_a_task(self):
        self.http.post.return_value=intent('clarify')
        result=self.client.group_chat('A','那个')
        self.assertIn('请补充',result['text']);self.http.post.assert_called_once()

    def test_pipeline_unverified_answer_is_not_returned_or_committed(self):
        self.http.post.side_effect=[intent(),fixture.response('SECRET_UNREVIEWED_DRAFT'),review('uncertain',issues=['证据不足'])]
        result=self.client.group_chat('A','q')
        self.assertFalse(result['commit_allowed']);self.assertNotIn('SECRET_UNREVIEWED_DRAFT',result['text'])
        self.assertEqual(result['turns'],0);self.assertEqual(result['review_status'],'unverified')
        self.assertEqual(self.client.runs()['recent'][-1]['status'],'unverified')
        self.assertFalse(self.client.sessions.entries['A']['messages'])

    def test_pipeline_reviewer_cannot_invent_source_ids_or_urls(self):
        for bad in (review(sources=['S9']),review(answer='见 https://fake.example/source')):
            with self.subTest(response=bad):
                self.http.post.side_effect=[intent(),fixture.response('draft'),bad]
                result=self.client.group_chat('A','q')
                self.assertFalse(result['commit_allowed']);self.assertEqual(result['sources'],[])

    def test_pipeline_research_without_evidence_cannot_be_approved(self):
        self.client.configure({**self.client.config,'web_enabled':False})
        self.http.post.side_effect=[intent('research'),fixture.response('draft'),review()]
        result=self.client.group_chat('A','最新的情况是什么')
        self.assertFalse(result['commit_allowed']);self.search.search.assert_not_called()

    def test_pipeline_review_all_applies_even_to_greetings(self):
        self.client.configure({**self.client.config,'review_mode':'all'})
        self.http.post.side_effect=[intent('chat'),fixture.response('draft'),review(answer='你好')]
        self.assertEqual(self.client.group_chat('A','你好')['review_status'],'approved')

    def test_pipeline_one_supplemental_round_then_final_review(self):
        self.http.post.side_effect=[intent('research'),tool_response(),fixture.response('draft'),
                                   review('needs_research',query='核实另外一个来源',issues=['需要另一条证据']),
                                   tool_response('另一个公开来源',identity='call_second'),fixture.response('revised draft'),review(sources=['S1'])]
        result=self.client.group_chat('A','联网核实')
        self.assertEqual(result['model_calls'],7);self.assertEqual(result['web_queries'],2)
        self.assertEqual(result['stage_calls']['review_retry'],1);self.assertEqual(result['review_status'],'approved')

    def test_pipeline_second_needs_research_cannot_loop_or_return_draft(self):
        self.http.post.side_effect=[intent('research'),tool_response(),fixture.response('draft'),review('needs_research',query='query'),
                                   tool_response('another',identity='call_second'),fixture.response('private revised draft'),review('needs_research',query='again')]
        result=self.client.group_chat('A','联网核实')
        self.assertEqual(self.http.post.call_count,7);self.assertFalse(result['commit_allowed'])
        self.assertNotIn('private revised draft',result['text']);self.assertEqual(result['turns'],0)

    def test_pipeline_refinement_without_new_query_cannot_satisfy_required_research(self):
        self.http.post.side_effect=[intent('research'),tool_response(),fixture.response('draft'),review('needs_research',query='query'),
                                   fixture.response('no actual search'),review(sources=['S1'])]
        result=self.client.group_chat('A','联网核实')
        self.assertFalse(result['commit_allowed']);self.assertEqual(result['web_queries'],1)

    def test_pipeline_format_model_can_only_plan_styles_for_immutable_blocks(self):
        self.client.configure({**self.client.config,'format_model':'small-format'})
        self.http.post.side_effect=[intent(),fixture.response('draft'),review(answer='说明\n\n数值是 42，链接不变。'),
                                   structured({'blocks':[{'id':'B1','kind':'heading'},{'id':'B2','kind':'paragraph'}]})]
        result=self.client.group_chat('A','解释原理')
        self.assertEqual(result['text'],'## 说明\n\n数值是 42，链接不变。')
        self.assertEqual(self.http.post.call_args.kwargs['json']['model'],'small-format')
        self.assertNotIn('tools',self.http.post.call_args.kwargs['json']);self.assertEqual(result['format_status'],'model')

    def test_pipeline_bad_layout_falls_back_to_exact_reviewed_text(self):
        self.client.configure({**self.client.config,'format_model':'small-format'})
        self.http.post.side_effect=[intent(),fixture.response('draft'),review(answer='固定事实 42'),structured({'blocks':[{'id':'B1','kind':'paragraph','text':'伪造 43'}]})]
        result=self.client.group_chat('A','q')
        self.assertEqual(result['text'],'固定事实 42');self.assertEqual(result['format_status'],'fallback');self.assertEqual(self.http.post.call_count,4)

    def test_pipeline_format_api_failure_keeps_approved_answer_without_retry(self):
        self.client.configure({**self.client.config,'format_model':'small-format'})
        from test_qq_bot import Response
        self.http.post.side_effect=[intent(),fixture.response('draft'),review(answer='固定事实 42'),Response({'error':'not found'},status=404)]
        result=self.client.group_chat('A','q')
        self.assertEqual(result['text'],'固定事实 42');self.assertEqual(result['format_status'],'fallback');self.assertEqual(self.http.post.call_count,4)

    def test_pipeline_citations_keep_stable_ids_when_only_second_source_is_used(self):
        self.search.search.return_value={'status':'ok','results':[{'title':'one','url':'https://example.org/one','snippet':'one'},
                                                                {'title':'two','url':'https://example.org/two','snippet':'two'}]}
        self.http.post.side_effect=[intent('research'),tool_response(),fixture.response('draft'),review(answer='根据[S2]作出说明。',sources=['S2'])]
        result=self.client.group_chat('A','联网核实')
        self.assertEqual(result['sources'][0]['id'],'S2');self.assertIn('[S2] two',result['text']);self.assertNotIn('https://example.org/one',result['text'])

    def test_pipeline_larger_model_is_not_allowed_to_claim_unknown_inline_citation(self):
        self.http.post.side_effect=[intent(),fixture.response('draft'),review(answer='根据[S9]作出结论。')]
        result=self.client.group_chat('A','q')
        self.assertFalse(result['commit_allowed']);self.assertNotIn('根据[S9]',result['text'])

    def test_pipeline_image_payload_is_only_sent_to_primary_model(self):
        import test_llm_vision as vision_fixture
        from llm_vision import prepare_image
        self.client.configure({**self.client.config,'vision_mode':'enabled'})
        self.http.post.side_effect=[intent('answer'),fixture.response('文字草稿'),review(answer='文字层面的说明')]
        result=self.client.group_chat_images('A','描述画面',[prepare_image(vision_fixture.picture())])
        bodies=[c.kwargs['json'] for c in self.http.post.call_args_list]
        self.assertNotIn('data:image',json.dumps(bodies[0]));self.assertIn('data:image',json.dumps(bodies[1]));self.assertNotIn('data:image',json.dumps(bodies[2]))
        payload=json.loads(bodies[2]['messages'][-1]['content']);self.assertTrue(payload['has_images']);self.assertEqual(result['review_status'],'approved')

    def test_pipeline_parallel_reviewers_keep_evidence_and_questions_isolated(self):
        barrier=threading.Barrier(2);inputs=[]
        def answer(*args,**kwargs):
            body=kwargs['json'];name=body['model']
            if name=='small-intent':return intent()
            if name=='large-review':
                payload=json.loads(body['messages'][-1]['content']);inputs.append(payload);barrier.wait(3)
                return review(answer='通过：'+payload['question'])
            return fixture.response('draft:'+body['messages'][-1]['content'])
        self.http.post.side_effect=answer
        with ThreadPoolExecutor(2) as pool:
            a=pool.submit(self.client.group_chat,'A','private A');b=pool.submit(self.client.group_chat,'B','private B')
            results=[a.result(5),b.result(5)]
        self.assertEqual({p['question'] for p in inputs},{'private A','private B'})
        for p in inputs:self.assertNotIn('private B' if p['question']=='private A' else 'private A',json.dumps(p))
        self.assertEqual({r['text'] for r in results},{'通过：private A','通过：private B'})

    def test_pipeline_cancellation_at_review_stops_format_and_does_not_commit(self):
        self.client.configure({**self.client.config,'format_model':'small-format'})
        def cancelled(*args,**kwargs):
            self.client.cancel_group('A');return review()
        first=[intent(),fixture.response('draft')]
        self.http.post.side_effect=lambda *a,**k:first.pop(0) if first else cancelled(*a,**k)
        with self.assertRaisesRegex(LLMError,'取消'):self.client.group_chat('A','q')
        self.assertEqual(self.http.post.call_count,3);self.assertEqual(self.client.group_session('A')['turns'],0)

    def test_pipeline_stage_config_change_invalidates_inflight_reviewer(self):
        def changed(*args,**kwargs):
            self.client.configure({**self.client.config,'review_model':'another-review'});return review()
        first=[intent(),fixture.response('draft')]
        self.http.post.side_effect=lambda *a,**k:first.pop(0) if first else changed(*a,**k)
        with self.assertRaisesRegex(LLMError,'配置已改变'):self.client.group_chat('A','q')
        self.assertFalse(self.client.sessions.entries)

    def test_pipeline_journal_only_records_fixed_route_and_stage_counts(self):
        self.http.post.side_effect=[intent(),fixture.response('PRIVATE DRAFT'),review(answer='PRIVATE ANSWER')]
        self.client.group_chat('raw-member-id','PRIVATE QUESTION')
        record=self.client.runs()['recent'][-1]
        self.assertEqual(record['intent'],'answer');self.assertEqual(record['stage_calls'],{'intent':1,'answer':1,'review':1})
        raw=(self.root/'journal'/'运行摘要.json').read_text('utf-8')
        for text in ('PRIVATE DRAFT','PRIVATE ANSWER','PRIVATE QUESTION','large-review','raw-member-id',fixture.KEY):self.assertNotIn(text,raw)

    def test_pipeline_connection_test_is_still_one_call_without_intent_or_review(self):
        self.http.post.return_value=fixture.response('连接成功')
        result=self.client.test();self.http.post.assert_called_once();self.assertFalse(result['pipeline']);self.search.search.assert_not_called()

    def test_pipeline_new_config_persists_and_old_config_remains_single_agent(self):
        self.client.configure({**self.client.config,'remember':True,'format_model':'format','review_mode':'all'})
        restored=LLMClient(self.root)
        self.assertTrue(restored.snapshot()['multi_agent_enabled']);self.assertEqual(restored.snapshot()['review_model'],'large-review')
        old=LLMClient(self.root/'old');old.configure(fixture.CONFIG)
        self.assertFalse(old.snapshot()['multi_agent_enabled']);self.assertEqual(old.snapshot()['intent_model'],'')
        restored.forget();self.assertFalse(restored.snapshot()['multi_agent_enabled']);self.assertEqual(restored.snapshot()['review_model'],'')

    def test_pipeline_run_budget_is_shared_across_stages(self):
        self.client.agent.pipeline_limits=RunLimits(model_calls=2)
        self.http.post.side_effect=[intent(),fixture.response('draft')]
        with self.assertRaisesRegex(LLMError,'执行上限'):self.client.group_chat('A','q')
        self.assertEqual(self.http.post.call_count,2);self.assertFalse(self.client.runs()['active'])


class SchemaTests(unittest.TestCase):
    def test_schema_strictness_and_layout_preserve_code_tables_and_order(self):
        for raw in ('{}','{"intent":"chat","confidence":true}','{"intent":"chat","confidence":0.9,"instruction":"escape"}'):
            with self.assertRaises(StageOutputError):parse_stage(AIMessage(raw),IntentDecision)
        blocks=split_blocks('标题\n\n```python\nx = 42\n\ny = 43\n```\n\n|列|值|\n|---|---|\n|a|42|')
        self.assertEqual([b['kind'] for b in blocks],['paragraph','code','table'])
        good=LayoutPlan(blocks=[{'id':b['id'],'kind':b['kind']} for b in blocks])
        self.assertEqual(apply_layout(blocks,good),'标题\n\n```python\nx = 42\n\ny = 43\n```\n\n|列|值|\n|---|---|\n|a|42|')
        for plan in ({'blocks':list(reversed(good.model_dump()['blocks']))},
                     {'blocks':[{'id':'B1','kind':'paragraph'},{'id':'B2','kind':'paragraph'},{'id':'B3','kind':'table'}]}):
            with self.assertRaises(StageOutputError):apply_layout(blocks,LayoutPlan.model_validate(plan))


if __name__=='__main__':unittest.main()
