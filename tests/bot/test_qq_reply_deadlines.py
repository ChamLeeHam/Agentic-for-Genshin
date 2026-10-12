"""Check deadlines across token refresh at every ordinary reply HTTP step."""
import unittest
from unittest.mock import Mock, patch

from genshin_assistant.bot.qq_bot import BotError, QQApi
from tests.ai.test_ai_reply_transport import Response


class QQReplyDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        clock = patch("genshin_assistant.bot.qq_bot.time.monotonic", side_effect=lambda: self.now)
        clock.start(); self.addCleanup(clock.stop)
        self.http = Mock()
        self.http.request.side_effect = self.respond
        self.api = QQApi('1234567890', 'fixture-secret', self.http)
        self.api.token = 'fixture-token'; self.api.expires = float('inf')
        self.refresh_finishes = 151.0
        self.after_upload = None; self.after_message = None
        self.message = {'scope': 'group', 'group': 'groupA', 'target': 'groupA',
                        'member': 'senderOne', 'id': 'incoming-message',
                        'received': 100.0, 'deadline': 150.0}

    def respond(self, method, url, **kwargs):
        if url.endswith('getAppAccessToken'):
            self.now = self.refresh_finishes
            return Response({'access_token': 'fixture-refreshed-token', 'expires_in': '7200'})
        if url.endswith('/files'):
            if self.after_upload: self.after_upload()
            return Response({'file_info': 'fixture-media'})
        if self.after_message: self.after_message()
        return Response({'id': 'fixture-sent'})

    def paths(self):
        return [call.args[1].rsplit('/', 1)[-1] for call in self.http.request.call_args_list]

    def private(self):
        self.message.update(scope='c2c', group='', target='privateA', member='privateA')

    def assert_refresh_blocks_reply(self, image=None):
        self.api.expires = 0
        with self.assertRaises(BotError): self.api.reply(self.message, 'fixture answer', image=image)
        self.assertEqual(self.paths(), ['getAppAccessToken'])

    def test_group_text_expired_during_refresh_is_not_submitted(self):
        self.assert_refresh_blocks_reply()

    def test_private_text_expired_during_refresh_is_not_submitted(self):
        self.private(); self.assert_refresh_blocks_reply()

    def test_group_image_expired_during_refresh_is_not_uploaded(self):
        self.assert_refresh_blocks_reply(b'fixture-image')

    def test_private_image_expired_during_refresh_is_not_uploaded(self):
        self.private(); self.assert_refresh_blocks_reply(b'fixture-image')

    def test_split_text_expired_during_initial_refresh_is_not_submitted(self):
        self.message['_ai_split'] = True
        self.assert_refresh_blocks_reply()

    def test_reply_expiring_exactly_at_deadline_is_not_submitted(self):
        self.refresh_finishes = 150.0
        self.assert_refresh_blocks_reply()

    def test_caption_refresh_after_upload_cannot_send_expired_caption(self):
        self.after_upload = lambda: setattr(self.api, 'expires', 0)
        with self.assertRaises(BotError): self.api.reply(self.message, 'caption', image=b'image')
        self.assertEqual(self.paths(), ['files', 'getAppAccessToken'])

    def test_media_refresh_after_caption_cannot_send_expired_image(self):
        self.after_message = lambda: setattr(self.api, 'expires', 0)
        with self.assertRaises(BotError): self.api.reply(self.message, 'caption', image=b'image')
        self.assertEqual(self.paths(), ['files', 'messages', 'getAppAccessToken'])
        self.assertEqual(self.http.request.call_args_list[1].kwargs['json']['msg_type'], 2)

    def test_private_media_refresh_after_upload_cannot_send_expired_image(self):
        self.private(); self.after_upload = lambda: setattr(self.api, 'expires', 0)
        with self.assertRaises(BotError): self.api.reply(self.message, 'caption', image=b'image')
        self.assertEqual(self.paths(), ['files', 'getAppAccessToken'])

    def test_split_text_refresh_before_second_segment_does_not_repeat_first(self):
        self.message['_ai_split'] = True
        self.after_message = lambda: setattr(self.api, 'expires', 0)
        with self.assertRaises(BotError): self.api.reply(self.message, '中' * 4000)
        self.assertEqual(self.paths(), ['messages', 'getAppAccessToken'])
        self.assertEqual(self.http.request.call_args_list[0].kwargs['json']['msg_seq'], 1)

    def test_already_expired_reply_does_not_even_refresh_token(self):
        self.now = 150.0
        self.api.expires = 0
        with self.assertRaises(BotError): self.api.reply(self.message, 'text')
        self.http.request.assert_not_called()

    def test_valid_group_image_keeps_caption_media_and_sequence(self):
        self.api.expires = 0; self.refresh_finishes = 110.0
        self.api.reply(self.message, 'caption', sequence=2, image=b'image')
        self.assertEqual(self.paths(), ['getAppAccessToken', 'files', 'messages', 'messages'])
        sent = [c.kwargs['json'] for c in self.http.request.call_args_list if c.args[1].endswith('/messages')]
        self.assertEqual([(p['msg_type'], p['msg_seq']) for p in sent], [(2, 2), (7, 3)])
        self.assertTrue(all(p['msg_id'] == self.message['id'] for p in sent))

    def test_valid_private_image_stays_single_media_message(self):
        self.private(); self.api.reply(self.message, 'caption', sequence=2, image=b'image')
        self.assertEqual(self.paths(), ['files', 'messages'])
        sent = self.http.request.call_args.kwargs['json']
        self.assertEqual((sent['msg_type'], sent['msg_seq'], sent['content']), (7, 2, 'caption'))

    def test_valid_split_text_keeps_contiguous_sequences(self):
        self.message['_ai_split'] = True
        self.api.reply(self.message, '中' * 4000)
        self.assertEqual(self.paths(), ['messages', 'messages'])
        self.assertEqual([c.kwargs['json']['msg_seq'] for c in self.http.request.call_args_list], [1, 2])


if __name__ == '__main__': unittest.main()
