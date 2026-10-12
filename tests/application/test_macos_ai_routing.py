"""Desktop per-request offline routing without model calls or local credentials."""
import unittest
from unittest.mock import Mock
from genshin_assistant.application.native_service import AssistantService


class MacOSOfflineRoutingTests(unittest.TestCase):
    def test_offline_request_preserves_saved_web_configuration(self):
        service = AssistantService.__new__(AssistantService)
        service.llm = Mock()
        service.emit = Mock()
        service.llm.config = {'web_enabled': True}
        messages = [{'role': 'user', 'content': '离线说明'}]
        service.ai_chat({'messages': messages, 'session_id': 'a' * 32, 'offline': True})
        service.llm.chat.assert_called_once_with(messages, session_id='a' * 32, emit=service.emit, web=False)
        self.assertEqual(service.llm.config, {'web_enabled': True})
        service.llm.chat.reset_mock()
        service.ai_chat({'messages': messages})
        service.llm.chat.assert_called_once_with(messages, session_id=None, emit=service.emit, web=None)


if __name__ == '__main__':
    unittest.main()
