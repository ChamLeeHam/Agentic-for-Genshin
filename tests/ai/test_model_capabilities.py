"""Persistent capability isolation and transport preflight with fixed offline responses."""
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from genshin_assistant.ai.client import LLMClient, LLMError
from genshin_assistant.ai.model_tasks import ModelTask
from genshin_assistant.ai.capabilities import advertised, FEATURES
from genshin_assistant.application.native_service import AssistantService
from genshin_assistant.common.secure_store import protected_bytes
from tests.paths import REPO_ROOT
from tests.ai.test_llm_api import CONFIG, KEY, response
from tests.bot.test_qq_bot import Response
from tests.ai.test_llm_vision import picture
from genshin_assistant.ai.vision import prepare_image


class ModelCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=REPO_ROOT/'tmp')
        self.root = Path(self.tmp.name)
        self.http = Mock()
        self.http.__enter__ = Mock(return_value=self.http)
        self.http.__exit__ = Mock(return_value=False)
        self.http.post.return_value = response('固定回答')
        self.client = LLMClient(self.root, lambda:self.http)
        self.configure(remember=True)

    def tearDown(self):
        self.tmp.cleanup()

    def configure(self, **changes):
        return self.client.configure({**CONFIG, 'remember':True, **changes})

    def save(self, model='test-model', **modes):
        return self.client.capabilities_configure({'model':model,'modes':modes})

    def states(self, client=None, model='test-model'):
        return (client or self.client).capabilities({'model':model})['capabilities']

    def test_four_manual_flags_are_encrypted_and_survive_restart(self):
        self.save(vision='enabled',tools='disabled',structured_output='enabled',streaming='disabled')
        restored = LLMClient(self.root, lambda:self.http)
        self.assertEqual(self.states(), self.states(restored))
        self.assertEqual([self.states()[f]['state'] for f in FEATURES], ['supported','unsupported','supported','unsupported'])
        self.assertNotIn(KEY.encode(), self.client.path.read_bytes())
        self.assertNotIn(KEY, json.dumps(restored.snapshot()))
        self.assertNotIn('credential_hash', json.dumps(restored.snapshot()))
        self.http.get.assert_not_called(); self.http.post.assert_not_called()

    def test_same_model_at_different_provider_keeps_independent_flags(self):
        self.save(vision='enabled',tools='disabled')
        self.configure(base_url='https://other.example/v1')
        self.assertTrue(all(v['state']=='unknown' for v in self.states().values()))
        self.save(vision='disabled',tools='enabled')
        self.configure()
        self.assertEqual(self.states()['vision']['state'],'supported')
        self.assertEqual(self.states()['tools']['state'],'unsupported')
        self.configure(base_url='https://other.example/v1')
        self.assertEqual(self.states()['vision']['state'],'unsupported')
        self.assertEqual(self.states()['tools']['state'],'supported')

    def test_switching_models_never_inherits_main_image_confirmation(self):
        self.save(vision='enabled')
        self.configure(model='different-model')
        self.assertEqual(self.client.snapshot()['vision_state'],'unknown')
        with self.assertRaisesRegex(LLMError,'图片能力尚未确认'):
            self.client.chat([{'role':'user','content':[{'type':'text','text':'看图'},prepare_image(picture())]}])
        self.http.post.assert_not_called()
        self.configure()
        self.assertEqual(self.client.snapshot()['vision_state'],'supported')

    def test_even_previously_known_model_name_requires_real_confirmation(self):
        self.configure(model='GLM-5.3-Flash')
        self.assertEqual(self.client.snapshot()['vision_state'],'unknown')

    def test_metadata_all_four_flags_are_saved_and_restored(self):
        self.http.get.return_value = Response({'data':[{'id':'test-model','input_modalities':['text','image'],
            'capabilities':{'tool_calling':True,'structured_output':False,'streaming':True}}]})
        self.client.models()
        restored = LLMClient(self.root, lambda:self.http)
        self.assertEqual(self.states(),self.states(restored))
        self.assertTrue(all(v['source']=='provider' for v in self.states().values()))
        self.assertEqual([self.states()[f]['state'] for f in FEATURES],['supported','supported','unsupported','supported'])

    def test_manual_override_wins_and_auto_restores_provider_information(self):
        self.http.get.return_value = Response({'data':[{'id':'test-model','capabilities':{'vision':False}}]})
        self.save(vision='enabled'); self.client.models()
        self.assertEqual(self.states()['vision']['state'],'supported')
        self.save(vision='auto')
        self.assertEqual(self.states()['vision']['state'],'unsupported')
        self.assertEqual(self.states()['vision']['source'],'provider')

    def test_metadata_is_not_reused_after_key_change_but_manual_choice_is_model_scoped(self):
        self.http.get.return_value = Response({'data':[{'id':'test-model','capabilities':{'vision':True}}]})
        self.client.models(); self.configure(api_key='other-fixture-key')
        self.assertEqual(self.states()['vision']['state'],'unknown')
        self.save(vision='enabled'); self.configure(api_key='third-fixture-key')
        self.assertEqual(self.states()['vision']['state'],'supported')

    def test_draft_discovery_is_persisted_only_on_first_save(self):
        fresh = LLMClient(self.root/'fresh',lambda:self.http)
        self.http.get.return_value = Response({'data':[{'id':'draft-model','supports_streaming':False,'supports_vision':True}]})
        fresh.models({'base_url':CONFIG['base_url'],'api_key':KEY})
        self.assertFalse(fresh.path.exists()); self.assertFalse(fresh.snapshot()['configured'])
        fresh.configure({**CONFIG,'model':'draft-model','remember':True})
        restored = LLMClient(self.root/'fresh',lambda:self.http)
        self.assertEqual(restored.capabilities()['capabilities']['vision']['state'],'supported')
        self.assertEqual(restored.capabilities()['capabilities']['streaming']['state'],'unsupported')

    def test_saved_stage_model_metadata_survives_restart(self):
        self.configure(review_model='review-model')
        self.http.get.return_value = Response({'data':[{'id':'review-model','capabilities':{'streaming':False}},{'id':'test-model'}]})
        self.client.models()
        restored = LLMClient(self.root,lambda:self.http)
        self.assertEqual(self.states(restored,'review-model')['streaming']['state'],'unsupported')

    def test_saving_metadata_for_an_inactive_model_survives_restart(self):
        self.http.get.return_value = Response({'data':[{'id':'other-model','supports_vision':True},{'id':'test-model'}]})
        self.client.models(); self.save(model='other-model',vision='auto')
        restored=LLMClient(self.root,lambda:self.http)
        self.assertEqual(self.states(restored,'other-model')['vision']['state'],'supported')

    def test_inactive_model_save_does_not_change_main_model_capability(self):
        self.save(model='another-model',vision='enabled',streaming='disabled')
        self.assertEqual(self.client.snapshot()['model'],'test-model')
        self.assertEqual(self.client.snapshot()['vision_state'],'unknown')
        self.assertEqual(self.states(model='another-model')['vision']['state'],'supported')

    def test_invalid_edits_are_atomic_for_memory_and_encrypted_file(self):
        before = self.client.snapshot(); binary = self.client.path.read_bytes()
        for value in (None,[],{'vision':True},{'tools':'yes'},{'unexpected':'enabled'}):
            with self.subTest(value=value), self.assertRaises(LLMError):
                self.client.capabilities_configure({'model':'test-model','modes':value})
            self.assertEqual(before,self.client.snapshot()); self.assertEqual(binary,self.client.path.read_bytes())

    def test_duplicate_and_oversized_profile_sets_are_atomic(self):
        row = copy.deepcopy(self.client.config['capability_profiles'][0])
        for rows in ([row,row],[{**row,'model':f'm{i}'} for i in range(129)]):
            before = self.client.path.read_bytes()
            with self.assertRaises(LLMError):self.configure(capability_profiles=rows)
            self.assertEqual(before,self.client.path.read_bytes())

    def test_storage_failure_does_not_apply_unsaved_capability(self):
        before = self.client.snapshot(); binary = self.client.path.read_bytes()
        with patch('genshin_assistant.ai.client.protected_bytes',side_effect=OSError('test storage failure')):
            with self.assertRaises(OSError):self.save(vision='enabled')
        self.assertEqual(before,self.client.snapshot()); self.assertEqual(binary,self.client.path.read_bytes())

    def test_session_and_active_run_are_invalidated_when_capability_changes(self):
        self.configure(group_enabled=True)
        self.client.group_chat('member','你好')
        epoch = self.client.epoch
        with patch.object(self.client.agent.manager,'cancel',wraps=self.client.agent.manager.cancel) as cancel:
            self.save(vision='disabled')
            cancel.assert_called_once_with(code='config_changed')
        self.assertGreater(self.client.epoch,epoch); self.assertFalse(self.client.sessions.entries)

    def test_explicit_image_unsupported_is_checked_before_any_transport(self):
        self.configure(group_enabled=True); self.save(vision='disabled')
        with self.assertRaisesRegex(LLMError,'仅支持文字'):self.client.image_epoch()
        self.http.post.assert_not_called(); self.http.get.assert_not_called()

    def test_actual_stage_model_image_support_is_checked_separately(self):
        self.save(vision='enabled')
        settings={**self.client.config,'model':'text-only-role'}
        with self.assertRaisesRegex(LLMError,'图片能力尚未确认'):
            self.client._agent_completion([],None,time.monotonic()+10,settings,1,lambda:None,task=ModelTask.ANSWER_GENERATION)
        self.http.post.assert_not_called()

    def test_stream_unsupported_uses_json_without_stream_options(self):
        self.save(streaming='disabled')
        self.client.test()
        body=self.http.post.call_args.kwargs['json']
        self.assertFalse(body['stream']); self.assertNotIn('stream_options',body)
        self.assertEqual(self.http.post.call_args.kwargs['headers']['Accept'],'application/json')
        self.assertTrue(self.client.snapshot()['stream_enabled'])

    def test_organizer_uses_its_own_streaming_capability(self):
        self.configure(multi_agent_enabled=True,review_model='review-model')
        self.save(model='review-model',streaming='disabled')
        self.client.chat([{'role':'user','content':'不要联网，解释 Python 的 for 循环。'}])
        calls=self.http.post.call_args_list
        self.assertEqual(len(calls),2)
        self.assertTrue(calls[0].kwargs['json']['stream'])
        self.assertEqual(calls[1].kwargs['json']['model'],'review-model')
        self.assertFalse(calls[1].kwargs['json']['stream'])

    def test_explicit_tools_unsupported_never_sends_tool_schema(self):
        self.save(tools='disabled')
        with self.assertRaisesRegex(LLMError,'不支持工具调用'):
            self.client._agent_completion([],['tool-schema'],time.monotonic()+10,self.client.config,0,lambda:None,task=ModelTask.ANSWER_GENERATION)
        self.http.post.assert_not_called()
        self.client.test(); self.assertNotIn('tools',self.http.post.call_args.kwargs['json'])

    def test_legacy_manual_vision_migrates_to_only_original_model_without_rewrite(self):
        original = {**CONFIG,'remember':True,'vision_mode':'enabled'}
        self.client.path.write_bytes(protected_bytes(json.dumps(original).encode()))
        binary=self.client.path.read_bytes()
        restored=LLMClient(self.root,lambda:self.http)
        self.assertEqual(restored.snapshot()['vision_state'],'supported')
        self.assertEqual(binary,restored.path.read_bytes())
        restored.configure({**CONFIG,'model':'new-model','remember':True})
        self.assertEqual(restored.snapshot()['vision_state'],'unknown')

    def test_remember_off_and_forget_remove_persisted_profiles(self):
        self.save(vision='enabled',structured_output='disabled')
        self.configure(remember=False)
        self.assertFalse(self.client.path.exists())
        self.assertEqual(LLMClient(self.root).snapshot()['capability_profiles'],[])
        self.client.forget(); self.assertEqual(self.client.snapshot()['capability_profiles'],[])
        self.assertEqual(self.client.snapshot()['vision_state'],'unknown')

    def test_stale_model_discovery_does_not_overwrite_new_configuration(self):
        class ChangingResponse(Response):
            def iter_content(inner,size):
                self.configure(api_key='changed-fixture-key')
                yield from super().iter_content(size)
        self.http.get.return_value=ChangingResponse({'data':[{'id':'test-model','supports_vision':True}]})
        self.client.models()
        self.assertEqual(self.states()['vision']['state'],'unknown')
        self.assertFalse(self.client.model_capabilities)

    def test_metadata_requires_boolean_flags_and_keeps_unknown_fields_unknown(self):
        self.assertEqual(advertised({'id':'vision-tools-json','capabilities':{'vision':'true','tools':1,'streaming':None}}),{})
        self.assertEqual(advertised({'supports_tools':False,'supports_structured_outputs':True,'supports_streaming':False}),
                         {'tools':False,'structured_output':True,'streaming':False})

    def test_native_service_exposes_read_save_without_model_or_search_calls(self):
        service=AssistantService(self.root/'service',REPO_ROOT/'assets/塔罗牌.xlsx')
        service.llm.session_factory=lambda:self.http
        service.dispatch('ai_configure',{**CONFIG,'remember':True})
        value=service.dispatch('ai_capabilities_configure',{'model':'test-model','modes':{'vision':'enabled','structured_output':'disabled'}})
        self.assertEqual(value['capabilities']['vision']['state'],'supported')
        self.assertEqual(service.dispatch('ai_capabilities',{'model':'test-model'})['capabilities']['structured_output']['state'],'unsupported')
        self.assertNotIn(KEY,json.dumps(value)); self.http.post.assert_not_called();self.http.get.assert_not_called()
