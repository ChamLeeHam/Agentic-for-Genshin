"""New desktop capability RPCs with memory-only settings and no remote calls."""
import tempfile
import unittest
from pathlib import Path
from genshin_assistant.ai.client import LLMClient
from genshin_assistant.application.native_service import AssistantService
from tests.paths import REPO_ROOT


class MacOSCapabilityRpcTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=REPO_ROOT / 'tmp')
        self.client = LLMClient(Path(self.directory.name), self.no_network)
        self.service = AssistantService.__new__(AssistantService)
        self.service.llm = self.client
        self.configuration = {'base_url': 'https://example.test/v1', 'model': 'text-model', 'api_key': 'offline-fixture', 'remember': False}
        self.service.dispatch('ai_configure', self.configuration)

    def tearDown(self):
        self.directory.cleanup()

    def no_network(self):
        raise AssertionError('Capability configuration must not make network calls')

    def test_other_model_capability_does_not_change_main_model(self):
        self.service.dispatch('ai_capabilities_configure', {'model': 'image-model', 'modes': {'vision': 'enabled', 'tools': 'disabled', 'streaming': 'disabled'}})
        image = self.service.dispatch('ai_capabilities', {'model': 'image-model'})['capabilities']
        main = self.service.dispatch('ai_capabilities', {'model': 'text-model'})['capabilities']
        self.assertEqual(image['vision']['state'], 'supported')
        self.assertEqual(image['streaming']['state'], 'unsupported')
        self.assertEqual(main['vision']['state'], 'unknown')
        self.assertFalse(self.client.path.exists())

    def test_general_settings_preserve_manual_vision_mode(self):
        self.service.dispatch('ai_capabilities_configure', {'model': 'text-model', 'modes': {'vision': 'enabled'}})
        self.service.dispatch('ai_configure', {**self.configuration, 'format_mode': 'program', 'format_model': 'retained-layout-model'})
        value = self.service.dispatch('ai_config', {})
        self.assertEqual(value['capabilities']['vision']['state'], 'supported')
        self.assertEqual(value['format_mode'], 'program')
        self.assertEqual(value['format_model'], 'retained-layout-model')
        self.assertFalse(self.client.path.exists())

    def test_provider_change_does_not_transfer_manual_modes(self):
        self.service.dispatch('ai_capabilities_configure', {'model': 'text-model', 'modes': {'tools': 'disabled', 'vision': 'enabled'}})
        self.service.dispatch('ai_configure', {**self.configuration, 'base_url': 'https://other.test/v1'})
        flags = self.service.dispatch('ai_capabilities', {'model': 'text-model'})['capabilities']
        self.assertEqual(flags['tools']['state'], 'unknown')
        self.assertEqual(flags['vision']['state'], 'unknown')

    def test_request_policies_roundtrip_preserve_and_reset(self):
        times = {'total': 600, 'queue': 7, 'connect': 60, 'model': 15, 'tools': 12,
                 'intent': 10, 'answer': 40, 'research': 30, 'organize': 20, 'format': 8}
        capacity = {'provider': 6, 'model': 1, 'queue': 1024, 'member': 64}
        self.service.dispatch('ai_configure', {**self.configuration, 'time_limits': times, 'concurrency_limits': capacity})
        self.service.dispatch('ai_capabilities_configure', {'model': 'text-model', 'modes': {'vision': 'enabled'}})
        value = self.service.dispatch('ai_config', {})
        self.assertEqual(value['time_limits'], times)
        self.assertEqual(value['concurrency_limits'], capacity)
        self.assertEqual(value['capabilities']['vision']['state'], 'supported')
        for update in ({'time_limits': {'connect': 61}}, {'concurrency_limits': {'provider': 7}}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.service.dispatch('ai_configure', {**self.configuration, **update})
            self.assertEqual(self.service.dispatch('ai_config', {})['time_limits'], times)
            self.assertEqual(self.service.dispatch('ai_config', {})['concurrency_limits'], capacity)
        cleared = self.service.dispatch('ai_forget', {})
        self.assertEqual(cleared['time_limits']['total'], 180)
        self.assertEqual(cleared['concurrency_limits']['queue'], 256)
        self.assertFalse(self.client.path.exists())


if __name__ == '__main__':
    unittest.main()
