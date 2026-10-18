"""Default local layout, legacy configuration and faithful rendered replies."""
from io import BytesIO
import json,unittest
from unittest.mock import Mock,patch
from PIL import Image
from genshin_assistant.ai.client import LLMClient,LLMError
from genshin_assistant.ai.harness import RunLimits
from genshin_assistant.ai.journal import validate
from genshin_assistant.common.secure_store import protected_bytes
from genshin_assistant.presentation.reply_layout import plain_reply,render_reply,wants_image
from tests.ai.test_agent_pipeline import intent,structured
from tests.ai.test_llm_vision import picture
from genshin_assistant.ai.vision import prepare_image
from tests.bot.test_qq_bot import Response
import tests.ai.test_agent_harness as fixture
import tests.ai.test_llm_api as api
import tests.bot.test_qq_bot as qq

RICH='# 固定说明\n\n- 第一项：42\n- 第二项：84\n\n```python\nif True:\n    value = 42\n```\n\n|名称|数值|\n|---|---|\n|测试|42|\n\n参考来源：\n[S1] 固定示例\nhttps://example.org/source'

class ProgramLayoutTests(unittest.TestCase):
    def setUp(self):
        fixture.HarnessTests.setUp(self)
        self.client.configure({**self.client.config,'multi_agent_enabled':True,'intent_model':'intent',
            'review_model':'organizer','format_model':'legacy-layout'})
    def tearDown(self):fixture.HarnessTests.tearDown(self)
    def record(self):
        row=self.client.runs()['requests']['recent'][-1];validate([row],True,True,True)
        self.assertEqual(row['usage']['stages']['format']['model_calls'],0);self.assertEqual(row['route']['stage_limits']['format'],0)
        return row
    def test_saved_formatter_name_does_not_enable_model_layout_by_default(self):
        self.assertEqual(self.client.snapshot()['format_mode'],'program')
        self.http.post.side_effect=[intent(),api.response('草稿'),api.response(RICH)]
        result=self.client.group_chat('A','解释固定示例')
        self.assertEqual(result['text'],RICH);self.assertEqual(result['stage_calls'],{'intent':1,'answer':1,'organize':1})
        self.assertEqual(result['format_status'],'program');self.assertEqual(self.http.post.call_count,3);self.record()
    def test_legacy_encrypted_configuration_restores_program_mode_without_erasing_role(self):
        old={**self.client.config,'remember':True};old.pop('format_mode')
        self.client.path.parent.mkdir(parents=True,exist_ok=True)
        self.client.path.write_bytes(protected_bytes(json.dumps(old).encode()))
        restored=LLMClient(self.root,lambda:self.http)
        self.assertEqual(restored.snapshot()['format_mode'],'program');self.assertEqual(restored.snapshot()['format_model'],'legacy-layout')
        self.assertEqual(restored.config['api_key'],api.KEY);self.assertEqual(restored.snapshot()['output_tokens'],old['output_tokens'])
    def test_program_choice_and_model_choice_survive_save_restart_and_forget(self):
        self.client.configure({**self.client.config,'remember':True,'format_mode':'model'})
        restored=LLMClient(self.root);self.assertEqual(restored.snapshot()['format_mode'],'model')
        restored.configure({**restored.config,'format_mode':'program'})
        restarted=LLMClient(self.root);self.assertEqual(restarted.snapshot()['format_mode'],'program')
        self.assertEqual(restarted.snapshot()['format_model'],'legacy-layout')
        self.assertEqual(restarted.forget()['format_mode'],'program')
    def test_invalid_layout_mode_is_atomic_and_cannot_modify_saved_configuration(self):
        self.client.configure({**self.client.config,'remember':True});before=self.client.path.read_bytes();snapshot=self.client.snapshot()
        for value in ('auto',None,True,[],{}):
            with self.subTest(value=value):
                with self.assertRaises(LLMError):self.client.configure({**self.client.config,'format_mode':value})
                self.assertEqual(self.client.path.read_bytes(),before);self.assertEqual(self.client.snapshot(),snapshot)
    def test_opt_in_model_layout_changes_style_without_rewriting_body(self):
        self.client.configure({**self.client.config,'format_mode':'model'})
        self.http.post.side_effect=[intent(),api.response('草稿'),api.response('说明\n\n固定数值 42。'),
            structured({'blocks':[{'id':'B1','kind':'heading'},{'id':'B2','kind':'paragraph'}]})]
        result=self.client.group_chat('A','解释固定数值')
        self.assertEqual(result['text'],'## 说明\n\n固定数值 42。');self.assertEqual(result['stage_calls']['format'],1)
    def test_chat_stays_program_layout_even_after_explicit_opt_in(self):
        self.client.configure({**self.client.config,'format_mode':'model'})
        self.http.post.return_value=api.response('你好')
        result=self.client.group_chat('A','你好');self.http.post.assert_called_once();self.assertEqual(result['format_status'],'program');self.record()
    def test_research_stays_program_layout_even_after_explicit_opt_in(self):
        self.client.configure({**self.client.config,'format_mode':'model'});self.http.post.return_value=api.response('资料结论[S1]')
        result=self.client.group_chat('A','联网查一下资料');self.http.post.assert_called_once();self.assertEqual(result['format_status'],'program');self.record()
    def test_images_and_image_followups_preserve_primary_answer_in_program_mode(self):
        self.client.configure({**self.client.config,'vision_mode':'enabled'})
        self.http.post.side_effect=[intent(),api.response('蓝色图形\n\n左边是蓝色。')]
        result=self.client.group_chat_images('A','解释图片',[prepare_image(picture())])
        self.assertIn('data:image',json.dumps(self.http.post.call_args.kwargs['json']));self.assertEqual(result['text'],'蓝色图形\n\n左边是蓝色。');self.record()
        self.http.post.side_effect=[intent('chat'),api.response('左边仍然是蓝色。')]
        self.client.group_chat('A','左边是什么颜色');self.assertIn('data:image',json.dumps(self.http.post.call_args.kwargs['json']));self.record()
    def test_program_mode_fits_knowledge_budget_without_extra_layout_call(self):
        self.client.agent.pipeline_limits=RunLimits(model_calls=2)
        self.http.post.side_effect=[api.response('已有说明'),api.response('完整整理')]
        result=self.client.group_chat('A','不要联网，解释固定示例')
        self.assertEqual(result['text'],'完整整理');self.assertEqual(self.http.post.call_count,2);self.record()
    def test_failure_is_short_text_and_never_sent_to_layout_model(self):
        self.http.post.side_effect=[intent(),Response({},status=404)]
        result=self.client.group_chat('A','解释固定示例')
        self.assertFalse(result['commit_allowed']);self.assertFalse(wants_image(result['text']))
        self.assertEqual(self.http.post.call_count,2);self.assertEqual(plain_reply(result['text']),result['text']);self.record()
    def test_layout_mode_change_during_generation_invalidates_old_answer(self):
        def change(*a,**kw):self.client.configure({**self.client.config,'format_mode':'model'});return api.response('旧配置答案')
        self.http.post.side_effect=change
        with self.assertRaisesRegex(LLMError,'配置已改变'):self.client.group_chat('A','你好')
        self.assertEqual(self.client.group_session('A')['turns'],0)
    def test_sources_do_not_acquire_markdown_escape_artifacts(self):
        text=plain_reply('结论\\[S1\\]。\n\n参考来源：\n\\[S1\\] 示例来源\nhttps://example.org/source')
        self.assertIn('[S1]',text);self.assertNotIn('\\[',text);self.assertNotIn('\\]',text)
    def test_existing_renderer_preserves_code_indent_and_renders_rich_content(self):
        text=plain_reply(RICH);self.assertIn('    value = 42',text);self.assertIn('[S1]',text);self.assertTrue(wants_image(RICH))
        pages=render_reply(RICH);self.assertTrue(pages)
        for page in pages:
            with Image.open(BytesIO(page)) as im:self.assertEqual(im.width,1080);self.assertNotIn('text',im.info)

class GroupLayoutTests(unittest.TestCase):
    def setUp(self):
        qq.BotTests.setUp(self);self.bot.api.reply_images=Mock()
    def tearDown(self):qq.BotTests.tearDown(self)
    def test_short_success_stays_text_and_long_code_reply_uses_existing_images(self):
        client=self.bot.features.llm;client.configure({**api.CONFIG,'group_enabled':True,'multi_agent_enabled':True,'format_model':'unused'})
        http=Mock();http.__enter__=Mock(return_value=http);http.__exit__=Mock(return_value=False);client.session_factory=lambda:http
        for index,(content,question,expected_image) in enumerate([('简短回答','你好',False),(RICH,'聊聊固定示例',True)]):
            http.post.reset_mock();http.post.return_value=api.response(content)
            self.bot.api.reply_images.reset_mock()
            event=qq.event(text='AI '+question);event['id']='layout-'+str(index)
            self.bot.receive('GROUP_AT_MESSAGE_CREATE',event);m=self.bot.jobs.get_nowait()
            with patch('genshin_assistant.bot.qq_bot.render_reply',wraps=render_reply) as render:
                self.bot.handle(m);self.assertEqual(bool(render.call_count),expected_image)
            http.post.assert_called_once()
            self.assertEqual(bool(self.bot.api.reply_images.call_count),expected_image)
            record=client.runs()['requests']['recent'][-1];self.assertEqual(record['usage']['stages']['format']['model_calls'],0)
            self.bot.jobs.task_done(m)

if __name__=='__main__':unittest.main()
