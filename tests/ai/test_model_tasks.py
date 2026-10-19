"""Task protocols stay independent of telemetry, corpus flags and parallel runs."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from genshin_assistant.ai.client import LLMError
from genshin_assistant.ai.context import ACTIVE_RUN
from genshin_assistant.ai.model_tasks import ModelTask, completion_settings
from genshin_assistant.ai.rag.service import QUERY_PROMPT
import tests.ai.test_agent_harness as harness
import tests.ai.test_rag as rag
from tests.ai.test_jev_intent import JEV_KEY, jev
from tests.ai.test_llm_api import CONFIG, response


class ModelTaskPolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = {**CONFIG, 'intent_provider': 'jev', 'intent_model': 'classifier',
                       'review_model': 'organizer', 'format_model': 'layout', 'output_tokens': 8192,
                       'jev_base_url': 'https://jev.example/v1', 'jev_api_key': JEV_KEY, 'jev_model': 'jev-latest'}

    def test_only_route_classification_selects_jev_for_every_stage_and_corpus_flag(self):
        for stage in ('intent', 'answer', 'organize', 'format', 'renamed-stage'):
            for corpus in (False, True):
                token = ACTIVE_RUN.set(SimpleNamespace(stage=stage, rag=corpus))
                try:
                    for task in ModelTask:
                        with self.subTest(stage=stage, rag=corpus, task=task):
                            settings = completion_settings(self.config, task)
                            route = task is ModelTask.ROUTE_CLASSIFICATION
                            self.assertEqual(settings['base_url'], self.config['jev_base_url'] if route else CONFIG['base_url'])
                            self.assertEqual(settings['api_key'], JEV_KEY if route else CONFIG['api_key'])
                finally:
                    ACTIVE_RUN.reset(token)
        self.assertIsNone(ACTIVE_RUN.get())

    def test_model_roles_and_structured_caps_are_selected_by_task(self):
        expected = {
            ModelTask.ROUTE_CLASSIFICATION: ('classifier', 2048),
            ModelTask.RAG_QUERY: (CONFIG['model'], 2048),
            ModelTask.ENTITY_RESOLUTION: (CONFIG['model'], 2048),
            ModelTask.EVIDENCE_CHECK: (CONFIG['model'], 2048),
            ModelTask.GAME_SCOPE_CHECK: (CONFIG['model'], 2048),
            ModelTask.RAG_ANSWER: (CONFIG['model'], 8192),
            ModelTask.RAG_ORGANIZATION: (CONFIG['model'], 8192),
            ModelTask.ANSWER_GENERATION: (CONFIG['model'], 8192),
            ModelTask.CONTENT_ORGANIZATION: ('organizer', 8192),
            ModelTask.LAYOUT_PLANNING: ('layout', 2048),
        }
        config = {**self.config, 'intent_provider': 'chat'}
        for task, (model, cap) in expected.items():
            with self.subTest(task=task):
                settings = completion_settings(config, task)
                self.assertEqual((settings['model'], settings['output_tokens']), (model, cap))
        self.assertEqual(self.config['model'], CONFIG['model'])
        self.assertEqual(self.config['output_tokens'], 8192)

    def test_blank_role_models_fall_back_to_main_and_lower_caps_survive(self):
        config = {**self.config, 'intent_provider': 'chat', 'intent_model': '',
                  'review_model': '', 'format_model': '', 'output_tokens': 512}
        for task in ModelTask:
            settings = completion_settings(config, task)
            self.assertEqual(settings['model'], CONFIG['model'])
            self.assertEqual(settings['output_tokens'], 512)

    def test_omitted_unknown_or_model_supplied_task_cannot_select_a_transport(self):
        with self.assertRaises(TypeError):
            completion_settings(self.config)
        for task in (None, 'route_classification', 'intent', {'task': 'route_classification'}):
            with self.subTest(task=task), self.assertRaises(TypeError):
                completion_settings(self.config, task)


class ModelTaskTransportTests(unittest.TestCase):
    def setUp(self):
        harness.HarnessTests.setUp(self)
        self.client.configure({**self.client.config, 'multi_agent_enabled': True,
                               'intent_provider': 'jev', 'jev_api_key': JEV_KEY})

    def tearDown(self):
        harness.HarnessTests.tearDown(self)

    def test_statistics_stage_rename_does_not_change_jev_protocol(self):
        invoke = self.client.agent.invoke
        def renamed_stage(name, messages, complete, **kwargs):
            def completion(rows, tools, deadline, *, task):
                run = ACTIVE_RUN.get()
                previous = run.stage
                run.stage = 'answer'
                try:
                    return complete(rows, tools, deadline, task=task)
                finally:
                    run.stage = previous
            return invoke(name, messages, completion, **kwargs)
        self.http.post.side_effect = [jev(), response('draft'), response('organized')]
        with patch.object(self.client.agent, 'invoke', side_effect=renamed_stage):
            result = self.client.group_chat('owner', '解释 PRIVATE 原理')
        self.assertEqual(result['text'], 'organized')
        self.assertTrue(self.http.post.call_args_list[0].args[0].endswith('/systemone'))
        self.assertTrue(all(c.args[0].endswith('/chat/completions') for c in self.http.post.call_args_list[1:]))
        self.assertIsNone(ACTIVE_RUN.get())

    def test_unknown_task_is_rejected_before_capacity_or_transport(self):
        with self.assertRaises(TypeError):
            self.client._agent_completion([], None, time.monotonic()+10,
                                          self.client.config, 0, lambda: None, task='route_classification')
        self.http.post.assert_not_called()


    def test_task_selected_model_keeps_its_own_image_capabilities(self):
        self.client.capabilities_configure({'model': CONFIG['model'], 'modes': {'vision': 'enabled'}})
        config = {**self.client.config, 'format_model': 'unknown-image-role'}
        settings = completion_settings(config, ModelTask.LAYOUT_PLANNING)
        with self.assertRaisesRegex(LLMError, '图片能力尚未确认'):
            self.client._agent_completion([], None, time.monotonic()+10, settings, 1,
                                          lambda: None, task=ModelTask.LAYOUT_PLANNING)
        self.http.post.assert_not_called()

    def test_answer_task_still_rejects_tools_for_unsupported_model(self):
        self.client.capabilities_configure({'model': CONFIG['model'], 'modes': {'tools': 'disabled'}})
        settings = completion_settings(self.client.config, ModelTask.ANSWER_GENERATION)
        with self.assertRaisesRegex(LLMError, '不支持工具调用'):
            self.client._agent_completion([], ['tool-schema'], time.monotonic()+10, settings, 0,
                                          lambda: None, task=ModelTask.ANSWER_GENERATION)
        self.http.post.assert_not_called()


class RagModelTaskTests(unittest.TestCase):
    def setUp(self):
        rag.RagIntegrationTests.setUp(self)
        self.client.configure({**self.client.config, 'intent_provider': 'jev', 'jev_api_key': JEV_KEY})
        self.tasks = []
        original = self.client._agent_completion
        def complete(*args, task):
            self.tasks.append(task)
            return original(*args, task=task)
        self.client._agent_completion = complete

    def tearDown(self):
        rag.RagIntegrationTests.tearDown(self)

    def test_spelling_confirmation_declares_entity_resolution(self):
        source = {**rag.SOURCE, 'title': '原神 幻象甲的攻略', 'content': '幻象甲的公开玩法。'+rag.TEXT}
        self.client.agent.search.search.return_value = {'status': 'ok', 'results': [source]}
        self.http.post.side_effect = [response(json.dumps({'topic': '幻象甲', 'source_id': 'S1',
                                                         'quote': '幻象甲的攻略', 'confidence': .95})),
                                     response(rag.indexed('按幻象甲说明', topic='幻象甲'))]
        result = self.client.chat([{'role': 'user', 'content': '幻像甲攻略'}])
        self.assertEqual(result['rag']['entity'], '幻象甲')
        self.assertEqual(self.tasks, [ModelTask.ENTITY_RESOLUTION, ModelTask.RAG_ANSWER])

    def test_other_game_confirmation_declares_game_scope_check(self):
        source = {**rag.SOURCE, 'title': '《合成游戏》幻象甲攻略',
                  'url': 'https://example.org/other-game', 'content': '《合成游戏》幻象甲攻略。'+rag.TEXT}
        self.client.agent.search.search.return_value = {'status': 'ok', 'results': [source]}
        self.http.post.return_value = response(json.dumps({'game_name': '合成游戏', 'source_id': 'S1',
                                                          'quote': '《合成游戏》幻象甲攻略'}))
        result = self.client.chat([{'role': 'user', 'content': '幻象甲攻略'}])
        self.assertEqual(result['rag']['status'], 'outside_game')
        self.assertEqual(self.tasks, [ModelTask.GAME_SCOPE_CHECK])
        self.store.upsert.assert_not_called()

    def test_descriptive_miss_organizes_with_rag_task_and_main_model(self):
        self.client.knowledge.resolver = Mock()
        self.client.knowledge.resolver.resolve.return_value = {'status': 'missing'}
        guide = {'guides': [{**rag.GUIDE['guides'][0], 'topic': '角色甲', 'identity_quote': rag.TEXT[:80]}],
                 'identity_match': {'topic': '角色甲', 'confidence': .95}}
        self.http.post.side_effect = [response('{"query":"原神 蓝绿色斗篷角色 攻略"}'),
                                     response(json.dumps(guide)), response('角色甲的玩法')]
        result = self.client.chat([{'role': 'user', 'content': '穿蓝绿色斗篷的角色怎么用'}])
        self.assertEqual(result['rag']['entity'], '角色甲')
        self.assertEqual(self.tasks, [ModelTask.RAG_QUERY, ModelTask.RAG_ORGANIZATION, ModelTask.RAG_ANSWER])
        self.assertTrue(all(c.kwargs['json']['model'] == CONFIG['model'] for c in self.http.post.call_args_list))


class ParallelModelTaskTests(unittest.TestCase):
    def setUp(self):
        rag.RagIntegrationTests.setUp(self)
        self.client.configure({**self.client.config, 'intent_provider': 'jev', 'jev_api_key': JEV_KEY})

    def tearDown(self):
        rag.RagIntegrationTests.tearDown(self)

    def test_rag_query_and_jev_classification_keep_their_protocols_when_interleaved(self):
        self.store.has_guides.return_value = False
        rendezvous = threading.Barrier(2)
        def transport(url, **kwargs):
            if url.endswith('/systemone'):
                rendezvous.wait(5)
                return jev()
            prompt = '\n'.join(row['content'] for row in kwargs['json']['messages'] if row['role']=='system')
            if QUERY_PROMPT in prompt:
                rendezvous.wait(5)
                return response(json.dumps({'query': '原神 元素反应 机制'}))
            return response('依据公开资料回答[S1]')
        self.http.post.side_effect = transport
        with ThreadPoolExecutor(2) as pool:
            guide = pool.submit(self.client.group_chat, 'rag-owner', '怎么理解原神的元素反应？')
            route = pool.submit(self.client.group_chat, 'route-owner', '解释 PRIVATE 原理')
            self.assertIn('依据公开资料回答', guide.result(10)['text'])
            self.assertIn('依据公开资料回答', route.result(10)['text'])
        self.assertEqual(sum(c.args[0].endswith('/systemone') for c in self.http.post.call_args_list), 1)
        self.client.agent.search.search.assert_called_once()
        self.assertIsNone(ACTIVE_RUN.get())


if __name__ == '__main__':
    unittest.main()
