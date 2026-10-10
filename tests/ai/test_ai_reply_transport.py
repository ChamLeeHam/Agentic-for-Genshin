"""AI reply transport tests: simulated HTTP only; no live accounts or QQ messages."""
from tests.paths import REPO_ROOT
import base64
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from genshin_assistant.bot.qq_bot import BotError, QQApi, QQBot


HERE = REPO_ROOT
PAGES = [b'png-page-one', b'png-page-two', b'png-page-three']
AUTHOR_TAG = '<qqbot-at-user id="senderOne" />'


class Response:
    def __init__(self, data, status=200):
        self.status_code = status
        self.content = json.dumps(data).encode('utf-8')
        self.data = data

    def json(self):
        return self.data


def message():
    return {
        'scope': 'group', 'group': 'groupA', 'target': 'groupA',
        'member': 'senderOne', 'id': 'incoming-ai-message',
        'content': '请给一个示例', 'attachments': [],
        'received': time.monotonic(), 'direct_ai': True,
    }


def unescape_markdown(text):
    return re.sub(r'\\([\\`*_\[\]{}()#!|~<>])', r'\1', text)


class AIReplyTransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=HERE / 'tmp')
        self.bot = QQBot(self.tmp.name, api_factory=Mock)
        self.bot.config.update(app_id='1234567890', groups=['groupA'])
        self.bot.online = True
        self.http = Mock()
        self.http.request.side_effect = self.success_response
        self.api = QQApi('1234567890', 'unit-test-secret', session=self.http)
        self.api.token = 'unit-test-access-token'
        self.api.expires = float('inf')
        self.bot.api = self.api
        self.upload_count = 0

    def tearDown(self):
        self.bot.stop()
        self.tmp.cleanup()

    def success_response(self, method, url, **kwargs):
        if url.endswith('/files'):
            self.upload_count += 1
            return Response({'file_info': 'uploaded-' + str(self.upload_count)})
        return Response({'id': 'accepted'})

    def requests(self, suffix):
        return [call.kwargs['json'] for call in self.http.request.call_args_list
                if call.args[1].endswith(suffix)]

    def deliver_images(self, m, pages=PAGES, answer='长回复正文'):
        with patch("genshin_assistant.bot.qq_bot.wants_image", return_value=True), \
                patch("genshin_assistant.bot.qq_bot.render_reply", return_value=list(pages)):
            return self.bot.reply_ai(m, answer)

    def assert_author_only(self, text):
        self.assertTrue(text.startswith(AUTHOR_TAG + '\n'))
        self.assertEqual(text.count('<qqbot-at-user'), 1)
        self.assertNotIn('<qqbot-at-everyone', text)
        self.assertIsNone(re.search(r'(?<!\\)<@', text))

    def test_three_pages_upload_before_one_caption_and_contiguous_media(self):
        m = message()
        observed_reservations = []

        def request(method, url, **kwargs):
            observed_reservations.append(m.get('_sequence'))
            return self.success_response(method, url, **kwargs)

        self.http.request.side_effect = request
        self.deliver_images(m)
        paths = [call.args[1].rsplit('/', 1)[-1]
                 for call in self.http.request.call_args_list]
        self.assertEqual(paths, ['files'] * 3 + ['messages'] * 4)
        self.assertEqual(observed_reservations, [4] * 7)
        uploads = self.requests('/files')
        self.assertEqual([base64.b64decode(p['file_data']) for p in uploads], PAGES)
        self.assertTrue(all(p['srv_send_msg'] is False for p in uploads))
        payloads = self.requests('/messages')
        self.assertEqual([p['msg_type'] for p in payloads], [2, 7, 7, 7])
        self.assertEqual([p['msg_seq'] for p in payloads], [1, 2, 3, 4])
        self.assertTrue(all(p['msg_id'] == m['id'] for p in payloads))
        self.assert_author_only(payloads[0]['markdown']['content'])
        self.assertNotIn('指令：AI 对话', payloads[0]['markdown']['content'])
        self.assertEqual([p['media']['file_info'] for p in payloads[1:]],
                         ['uploaded-1', 'uploaded-2', 'uploaded-3'])
        self.assertTrue(all('markdown' not in p for p in payloads[1:]))
        self.assertEqual(m['_sequence'], 4)

    def test_api_caption_cannot_create_extra_user_or_everyone_mentions(self):
        m = message()
        caption = ('结果 <qqbot-at-user id="intruder" /> '
                   '<qqbot-at-everyone /> <@!intruder> <@intruder>')
        self.api.reply_images(m, caption, PAGES[:1], 1)
        self.assert_author_only(self.requests('/messages')[0]['markdown']['content'])

    def test_one_and_two_pages_consume_exactly_one_header_plus_images(self):
        for count in (1, 2):
            with self.subTest(count=count):
                self.http.reset_mock()
                m = message()
                self.deliver_images(m, PAGES[:count])
                payloads = self.requests('/messages')
                self.assertEqual(len(payloads), 1 + count)
                self.assertEqual([p['msg_seq'] for p in payloads],
                                 list(range(1, count + 2)))
                self.assertEqual(m['_sequence'], 1 + count)

    def test_invalid_image_batches_fail_before_any_http(self):
        invalid = [[], PAGES + [b'fourth'], [b''], ['not-bytes'], [b'x' * 6_000_000]]
        for pages in invalid:
            with self.subTest(count=len(pages), kind=type(pages[0]).__name__ if pages else 'empty'):
                self.http.reset_mock()
                with self.assertRaises(BotError):
                    self.api.reply_images(message(), '回答', pages, 1)
                self.http.request.assert_not_called()

    def test_image_batch_is_group_only(self):
        m = message()
        m.update(scope='c2c', group='', target=m['member'])
        with self.assertRaises(BotError):
            self.api.reply_images(m, '回答', PAGES[:1], 1)
        self.http.request.assert_not_called()

    def test_batch_rejects_budget_that_would_use_failure_notice_slot(self):
        m = message()
        m['_sequence'] = 1
        with self.assertRaises(BotError):
            self.deliver_images(m)
        self.http.request.assert_not_called()
        self.assertEqual(m['_sequence'], 1)
        with self.assertRaises(BotError):
            self.api.reply_images(message(), '回答', PAGES, 2)
        self.http.request.assert_not_called()

    def test_second_upload_failure_sends_no_caption_and_does_not_reuse_reserved_sequence(self):
        self.http.request.side_effect = [Response({'file_info': 'uploaded-1'}),
                                         Response({'code': 500}, status=503),
                                         Response({'id': 'failure-notice'})]
        m = message()
        with self.assertRaises(BotError):
            self.deliver_images(m)
        self.assertEqual(self.http.request.call_count, 2)
        self.assertFalse(self.requests('/messages'))
        self.assertEqual(m['_sequence'], 4)
        self.bot.reply(m, '图片上传未完成，请重新提问。')
        self.assertEqual(self.requests('/messages')[0]['msg_seq'], 5)

    def test_missing_upload_file_info_stops_without_any_message(self):
        self.http.request.side_effect = [Response({'file_info': 'uploaded-1'}), Response({})]
        with self.assertRaises(BotError):
            self.deliver_images(message())
        self.assertEqual(self.http.request.call_count, 2)
        self.assertFalse(self.requests('/messages'))

    def test_caption_failure_sends_no_media_and_does_not_fall_back_to_text(self):
        self.http.request.side_effect = [Response({'file_info': str(i)}) for i in range(3)] + [
            Response({'code': 304036}, status=403)]
        with patch("genshin_assistant.bot.qq_bot.plain_reply") as plain, self.assertRaises(BotError):
            self.deliver_images(message())
        plain.assert_not_called()
        self.assertEqual(self.http.request.call_count, 4)
        self.assertEqual([p['msg_type'] for p in self.requests('/messages')], [2])

    def test_second_image_send_failure_stops_and_error_uses_fifth_sequence(self):
        self.http.request.side_effect = [Response({'file_info': str(i)}) for i in range(3)] + [
            Response({'id': 'caption'}), Response({'id': 'first-image'}),
            Response({'code': 50055001}, status=503), Response({'id': 'failure-notice'})]
        m = message()
        with patch("genshin_assistant.bot.qq_bot.plain_reply") as plain, self.assertRaises(BotError):
            self.deliver_images(m)
        plain.assert_not_called()
        self.assertEqual(self.http.request.call_count, 6)
        self.assertEqual(m['_sequence'], 4)
        self.bot.reply(m, '图片发送未确认，没有自动重复发送。')
        self.assertEqual([(p['msg_seq'], p['msg_type']) for p in self.requests('/messages')],
                         [(1, 2), (2, 7), (3, 7), (5, 2)])
        with self.assertRaises(BotError):
            self.bot.reply(m, '不得发送第六条')
        self.assertEqual(self.http.request.call_count, 7)

    def test_network_timeout_after_send_has_no_retry_or_text_fallback(self):
        self.http.request.side_effect = [Response({'file_info': 'image'}),
                                         Response({'id': 'caption'}), TimeoutError('simulated')]
        with patch("genshin_assistant.bot.qq_bot.plain_reply") as plain, self.assertRaises(BotError):
            self.deliver_images(message(), PAGES[:1])
        plain.assert_not_called()
        self.assertEqual(self.http.request.call_count, 3)

    def test_expired_batch_performs_no_http(self):
        m = message()
        m['deadline'] = time.monotonic() - 1
        with self.assertRaises(BotError):
            self.api.reply_images(m, '回答', PAGES, 1)
        self.http.request.assert_not_called()

    def test_token_refresh_crossing_deadline_cannot_start_image_upload(self):
        m = message()
        m['deadline'] = 150
        clock = {'now': 100}
        self.api.expires = 0

        def request(method, url, **kwargs):
            if url.endswith('/getAppAccessToken'):
                clock['now'] = 151
                return Response({'access_token': 'refreshed-test-token', 'expires_in': '7200'})
            return self.success_response(method, url, **kwargs)

        self.http.request.side_effect = request
        with patch("genshin_assistant.bot.qq_bot.time.monotonic", side_effect=lambda: clock['now']), \
                self.assertRaises(BotError):
            self.api.reply_images(m, '回答', PAGES, 1)
        self.assertEqual(self.http.request.call_count, 1)
        self.assertFalse(self.requests('/files'))
        self.assertFalse(self.requests('/messages'))

    def test_deadline_is_checked_between_every_upload_and_message(self):
        for expires_after in (1, 3, 4, 5):
            with self.subTest(expires_after=expires_after):
                self.http.reset_mock()
                self.upload_count = 0
                clock = {'now': 100}
                m = message()
                m['deadline'] = 150

                def request(method, url, **kwargs):
                    response = self.success_response(method, url, **kwargs)
                    if self.http.request.call_count == expires_after:
                        clock['now'] = 151
                    return response

                self.http.request.side_effect = request
                with patch("genshin_assistant.bot.qq_bot.time.monotonic", side_effect=lambda: clock['now']), \
                        self.assertRaises(BotError):
                    self.api.reply_images(m, '回答', PAGES, 1)
                self.assertEqual(self.http.request.call_count, expires_after)

    def test_short_reply_has_author_mention_no_command_prefix_and_preserves_angle_operators(self):
        m = message()
        answer = '比较 a < b 与 c > d；vector<int>；x <= 3。'
        with patch("genshin_assistant.bot.qq_bot.wants_image", return_value=False), \
                patch("genshin_assistant.bot.qq_bot.plain_reply", return_value=answer) as plain, \
                patch("genshin_assistant.bot.qq_bot.render_reply") as render:
            self.bot.reply_ai(m, answer)
        plain.assert_called_once()
        render.assert_not_called()
        payloads = self.requests('/messages')
        self.assertEqual(len(payloads), 1)
        body = payloads[0]['markdown']['content']
        self.assert_author_only(body)
        self.assertEqual(unescape_markdown(body.split('\n', 1)[1]), answer)
        self.assertNotIn('指令：', body)
        self.assertIn('\\<', body)
        self.assertIn('\\>', body)
        self.assertNotIn('_ai_split', m)

    def test_short_reply_neutralizes_all_model_generated_mention_tags(self):
        m = message()
        answer = ('a < b；<qqbot-at-user id="intruder" /> '
                  '<qqbot-at-everyone /> <@!intruder> <@intruder>')
        with patch("genshin_assistant.bot.qq_bot.wants_image", return_value=False), \
                patch("genshin_assistant.bot.qq_bot.plain_reply", return_value=answer):
            self.bot.reply_ai(m, answer)
        body = self.requests('/messages')[0]['markdown']['content']
        self.assert_author_only(body)
        self.assertIn('a < b', unescape_markdown(body))
        self.assertNotIn('<qqbot-at-user id="intruder"', unescape_markdown(body))
        self.assertNotIn('<@!intruder>', unescape_markdown(body))
        self.assertNotIn('<@intruder>', unescape_markdown(body))

    def test_short_reply_clears_temporary_split_flag_after_send_failure(self):
        self.http.request.side_effect = TimeoutError('simulated')
        m = message()
        with patch("genshin_assistant.bot.qq_bot.wants_image", return_value=False), \
                patch("genshin_assistant.bot.qq_bot.plain_reply", return_value='简短回答'), \
                self.assertRaises(BotError):
            self.bot.reply_ai(m, '简短回答')
        self.assertNotIn('_ai_split', m)
        self.assertEqual(self.http.request.call_count, 1)

    def test_local_render_failure_uses_cleaned_text_without_second_llm_call(self):
        m = message()
        with patch.object(self.bot.features, 'ai', return_value='# 原始回答') as llm, \
                patch("genshin_assistant.bot.qq_bot.wants_image", return_value=True), \
                patch("genshin_assistant.bot.qq_bot.render_reply", side_effect=RuntimeError('local renderer unavailable')), \
                patch("genshin_assistant.bot.qq_bot.plain_reply", return_value='原始回答') as plain:
            self.bot.handle(m)
        llm.assert_called_once()
        plain.assert_called_once()
        self.assertFalse(self.requests('/files'))
        self.assertEqual(len(self.requests('/messages')), 1)
        body = self.requests('/messages')[0]['markdown']['content']
        self.assert_author_only(body)
        self.assertIn('原始回答', body)
        self.assertNotIn('指令：', body)
        self.assertNotIn('_ai_split', m)

    def test_worker_failure_notice_does_not_repeat_llm_or_image_send(self):
        self.http.request.side_effect = [Response({'file_info': str(i)}) for i in range(3)] + [
            Response({'id': 'caption'}), Response({'id': 'first-image'}),
            Response({'code': 500}, status=503), Response({'id': 'failure-notice'})]
        m = message()
        self.bot.jobs.put_nowait(m)
        processed = threading.Event()
        original_task_done = self.bot.jobs.task_done

        def done(item):
            original_task_done(item)
            processed.set()

        with patch.object(self.bot.features, 'ai', return_value='原始长回复') as llm, \
                patch("genshin_assistant.bot.qq_bot.wants_image", return_value=True), \
                patch("genshin_assistant.bot.qq_bot.render_reply", return_value=list(PAGES)), \
                patch("genshin_assistant.bot.qq_bot.plain_reply") as plain, \
                patch.object(self.bot.jobs, 'task_done', side_effect=done):
            worker = threading.Thread(target=self.bot._process)
            worker.start()
            try:
                self.assertTrue(processed.wait(3), 'worker did not finish simulated request')
            finally:
                self.bot.stop_event.set()
                worker.join(3)
            self.assertFalse(worker.is_alive())
        llm.assert_called_once()
        plain.assert_not_called()
        self.assertEqual(self.http.request.call_count, 7)
        self.assertEqual([(p['msg_seq'], p['msg_type']) for p in self.requests('/messages')],
                         [(1, 2), (2, 7), (3, 7), (5, 2)])


if __name__ == '__main__':
    unittest.main()
