"""Real client/graphs with fake model, retrieval, search and page transports."""
import itertools
import json
import unittest
from unittest.mock import Mock
from genshin_assistant.ai.model_tasks import ModelTask

from genshin_assistant.ai.pipeline import INTENT_PROMPT
from genshin_assistant.ai.rag.service import IDENTITY_PROMPT, QUERY_PROMPT, SUFFICIENCY_PROMPT
import tests.ai.test_rag as rag
from tests.ai.test_jev_intent import JEV_KEY, jev
from tests.ai.test_agent_pipeline import intent
from tests.ai.test_llm_api import CONFIG, response


ANSWER = '依据模拟资料回答'
FOLLOWUP_QUERY = '原神 刻晴 草主 替代纳西妲 配队'


class JevRagRoutingTests(unittest.TestCase):
    def setUp(self):
        rag.RagIntegrationTests.setUp(self)
        self.tasks = []
        original = self.client._agent_completion
        def complete(*args, task):
            self.tasks.append(task)
            return original(*args, task=task)
        self.client._agent_completion = complete

    def tearDown(self):
        rag.RagIntegrationTests.tearDown(self)

    def check_combination(self, provider, enabled, multi, scenario):
        self.client.configure({**self.client.config, 'intent_provider': provider,
                               'jev_api_key': JEV_KEY, 'rag': {**rag.RAG, 'enabled': enabled},
                               'multi_agent_enabled': multi})
        self.store.query.return_value = rag.full_hits()
        messages = [{'role': 'user', 'content': '刻晴攻略'}]
        if scenario == 'miss':
            messages = [{'role': 'user', 'content': '怎么理解原神的元素反应？'}]
            self.store.has_guides.return_value = False
            self.store.query.return_value = []
        elif scenario == 'description':
            messages = [{'role': 'user', 'content': '穿蓝绿色斗篷的角色怎么用'}]
            self.client.knowledge.resolver = Mock()
            self.client.knowledge.resolver.resolve.return_value = {
                'status': 'candidates', 'candidates': [
                    {'topic': '刻晴', 'quote': '离线测试角色穿蓝绿色斗篷。',
                     'url': rag.SOURCE['url'], 'score': .9}]}
        elif scenario.startswith('followup'):
            messages += [{'role': 'assistant', 'content': '之前的完整攻略'},
                         {'role': 'user', 'content': '我没有纳西妲，能用草主吗？'}]

        def transport(url, **kwargs):
            if url.endswith('/systemone'):
                return jev()
            self.assertTrue(url.endswith('/chat/completions'))
            prompt = '\n'.join(row['content'] for row in kwargs['json']['messages'] if row['role'] == 'system')
            if QUERY_PROMPT in prompt:
                return response(json.dumps({'query': '原神 元素反应 机制'}))
            if IDENTITY_PROMPT in prompt:
                return response(json.dumps({'topic': '刻晴', 'confidence': .95}))
            if SUFFICIENCY_PROMPT in prompt:
                sufficient = scenario == 'followup_hit'
                return response(json.dumps({'sufficient': sufficient, 'query': '' if sufficient else FOLLOWUP_QUERY}))
            if INTENT_PROMPT in prompt:
                return intent()
            return response(ANSWER + '[S1]')

        self.http.post.side_effect = transport
        result = self.client.chat(messages)
        self.client.knowledge.writer.jobs.join()
        self.assertIn(ANSWER, result['text'])
        calls = self.http.post.call_args_list
        jev_calls = [c for c in calls if c.args[0].endswith('/systemone')]
        if enabled:
            expected_tasks = {
                'hit': [ModelTask.RAG_ANSWER],
                'miss': [ModelTask.RAG_QUERY, ModelTask.RAG_ANSWER],
                'description': [ModelTask.ENTITY_RESOLUTION, ModelTask.RAG_ANSWER],
                'followup_hit': [ModelTask.EVIDENCE_CHECK, ModelTask.RAG_ANSWER],
                'followup_miss': [ModelTask.EVIDENCE_CHECK, ModelTask.RAG_ANSWER],
            }
            self.assertEqual(self.tasks, expected_tasks[scenario])
            self.assertEqual(jev_calls, [], 'RAG structured tasks must never use the route classifier')
            expected_status = {'hit': 'hit', 'miss': 'miss', 'description': 'hit',
                               'followup_hit': 'hit', 'followup_miss': 'partial_miss'}[scenario]
            self.assertEqual(result['rag']['status'], expected_status)
            self.assertEqual(result['model_calls'], 1 if scenario == 'hit' else 2)
            self.assertEqual(result['stage_calls'], {'answer': 1} if scenario == 'hit' else {'intent': 1, 'answer': 1})
            for call in calls:
                self.assertEqual(call.args[0], CONFIG['base_url'] + '/chat/completions')
                self.assertEqual(call.kwargs['json']['model'], CONFIG['model'])
                self.assertEqual(call.kwargs['headers']['Authorization'], 'Bearer ' + CONFIG['api_key'])
                self.assertNotIn(JEV_KEY, json.dumps(call.kwargs['json']))
            if scenario in ('miss', 'followup_miss'):
                self.client.agent.search.search.assert_called_once()
                self.assertEqual(self.client.agent.search.search.call_args.args[0],
                                 FOLLOWUP_QUERY if scenario == 'followup_miss' else '原神 元素反应 机制')
            else:
                self.client.agent.search.search.assert_not_called()
            if scenario.startswith('followup'):
                self.assertEqual(result['rag']['cache_check'], 'sufficient' if scenario == 'followup_hit' else 'missing')
            if scenario == 'description':
                self.assertEqual(result['rag']['entity'], '刻晴')
                self.assertEqual(self.store.query.call_args.kwargs['topic'], '刻晴')
        else:
            self.assertNotIn('rag', result)
            self.store.query.assert_not_called()
            # Explicit guide requests retain the normal rule-based web path
            # without RAG; other questions may skip model classification.
            self.assertEqual(self.client.agent.search.search.call_count, int(scenario == 'hit'))
            expected_jev = result['stage_calls'].get('intent', 0) if provider == 'jev' and multi else 0
            self.assertEqual(len(jev_calls), expected_jev)
            for call in jev_calls:
                self.assertEqual(call.args[0], self.client.config['jev_base_url'] + '/systemone')
                self.assertEqual(set(call.kwargs['json']), {'state', 'model', 'questions'})
                self.assertNotIn(CONFIG['api_key'], json.dumps(call.kwargs['json']))
        self.assertTrue(all(isinstance(task, ModelTask) for task in self.tasks))
        record = self.client.runs()['requests']['recent'][-1]
        self.assertEqual(sum(e['kind'] == 'jev_intent' for e in record['events']), len(jev_calls))


def matrix_test(provider, enabled, multi, scenario):
    def test(self):
        self.check_combination(provider, enabled, multi, scenario)
    return test


for provider, enabled, multi, scenario in itertools.product(
        ('chat', 'jev'), (False, True), (False, True),
        ('hit', 'miss', 'description', 'followup_hit', 'followup_miss')):
    name = f'test_{provider}_rag_{enabled}_multi_{multi}_{scenario}'
    setattr(JevRagRoutingTests, name, matrix_test(provider, enabled, multi, scenario))


if __name__ == '__main__':
    unittest.main()
