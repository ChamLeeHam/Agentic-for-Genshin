"""Model capabilities, safe image preprocessing and isolated QQ image conversations. Mocks only."""
from tests.paths import REPO_ROOT
from pathlib import Path
from unittest.mock import Mock,patch
from io import BytesIO
import base64,copy,json,tempfile,unittest
from PIL import Image
from genshin_assistant.ai.client import LLMClient,LLMError
from genshin_assistant.ai.vision import capability,advertised_vision,prepare_image,image_blocks,messages_cost
from genshin_assistant.ai.sessions import Conversations
from genshin_assistant.bot.qq_bot import QQBot,BotError,key_for
import tests.ai.test_llm_api as llm_fixture
import tests.bot.test_qq_bot as qq_fixture

HERE=REPO_ROOT

def picture(mode='RGB',size=(320,180),fmt='PNG'):
    out=BytesIO();image=Image.new(mode,size,'white');image.save(out,format=fmt);image.close();return out.getvalue()

class VisionInputTests(unittest.TestCase):
    def test_model_names_alone_do_not_confirm_image_capability(self):
        for name in ('GLM-5.3-Flash','glm-5.3-flash','zai/glm-5.3-flashx'):
            self.assertEqual(capability(name)['vision_state'],'unknown')
        for name in ('GLM-5','test-model','random-flash'):
            self.assertEqual(capability(name)['vision_state'],'unknown')
    def test_metadata_and_manual_choice_override_name(self):
        self.assertEqual(capability('GLM-5.3-Flash',advertised=False)['vision_state'],'unsupported')
        self.assertEqual(capability('unknown',advertised=True)['vision_state'],'supported')
        self.assertEqual(capability('unknown','enabled')['vision_state'],'supported')
        self.assertEqual(capability('GLM-5.3-Flash','disabled')['vision_state'],'unsupported')
    def test_metadata_detection_does_not_assume_missing_flags_or_truthy_strings(self):
        for row in ({'input_modalities':['text','image']},{'architecture':{'input_modalities':['image']}},{'capabilities':{'vision':True}}):self.assertIs(advertised_vision(row),True)
        for row in ({'input_modalities':['text']},{'capabilities':{'vision':False}}):self.assertIs(advertised_vision(row),False)
        for row in ({'id':'random-vision'}, {'supports_vision':'true'},{'input_modalities':[]}):self.assertIsNone(advertised_vision(row))
    def test_preprocessing_supported_formats_size_alpha_and_metadata_stripping(self):
        for mode,fmt in (('RGB','PNG'),('RGBA','PNG'),('RGB','JPEG'),('RGB','WEBP')):
            block=prepare_image(picture(mode,(3000,800),fmt));data=base64.b64decode(block['image_url']['url'].split(',',1)[1])
            with Image.open(BytesIO(data)) as image:
                self.assertEqual(image.format,'JPEG');self.assertEqual(image.mode,'RGB');self.assertLessEqual(max(image.size),2048)
                self.assertFalse(image.getexif());self.assertLess(len(data),768001)
    def test_invalid_images_and_gif_rejected(self):
        for raw in (b'not an image',picture('RGB',fmt='GIF'),b'',None):
            with self.assertRaises(ValueError):prepare_image(raw)
    def test_urls_or_arbitrary_base64_cannot_be_used_as_image_inputs(self):
        for url in ('https://example.com/private','file:///D:/secret.txt','data:image/jpeg;base64,AAAA','data:image/png;base64,AAAA'):
            with self.assertRaises(ValueError):image_blocks([{'type':'image_url','image_url':{'url':url}}])
        with self.assertRaises(ValueError):image_blocks([prepare_image(picture())]*4)
    def test_preprocessor_never_fetches_external_resources_or_copies_metadata(self):
        image=Image.new('RGB',(80,60),'white');exif=Image.Exif();exif[270]='private EXIF details';out=BytesIO();image.save(out,format='JPEG',exif=exif);image.close()
        with patch('requests.Session',side_effect=AssertionError('no network')):block=prepare_image(out.getvalue())
        data=base64.b64decode(block['image_url']['url'].split(',',1)[1]);self.assertNotIn(b'private EXIF',data)

class VisionClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name)
        self.http=Mock();self.http.__enter__=Mock(return_value=self.http);self.http.__exit__=Mock(return_value=False)
        self.http.post.return_value=llm_fixture.response('这是一张测试图片。')
        self.client=LLMClient(self.root,lambda:self.http)
        self.config={**llm_fixture.CONFIG,'model':'GLM-5.3-Flash','group_enabled':True,'vision_mode':'enabled'}
        self.client.configure(self.config);self.img=prepare_image(picture())
    def tearDown(self):self.tmp.cleanup()
    def test_legacy_and_explicit_capability_restore_without_rewriting_config(self):
        self.client.configure({**self.config,'remember':True,'vision_mode':'disabled'});before=self.client.path.read_bytes()
        restored=LLMClient(self.root);self.assertEqual(restored.snapshot()['vision_state'],'unsupported');self.assertEqual(before,self.client.path.read_bytes())
        self.client.configure({**self.config,'remember':True,'vision_mode':'auto'});self.assertEqual(LLMClient(self.root).snapshot()['vision_state'],'unknown')
        self.http.get.return_value=qq_fixture.Response({'data':[{'id':'GLM-5.3-Flash','capabilities':{'vision':True}}]})
        self.client.models();self.assertEqual(LLMClient(self.root).snapshot()['vision_state'],'supported')
        self.assertNotIn(llm_fixture.KEY,json.dumps(restored.snapshot()))
    def test_invalid_capability_does_not_replace_config(self):
        old=self.client.snapshot()
        for bad in ('true',True,None,1):
            with self.assertRaises(LLMError):self.client.configure({**self.config,'vision_mode':bad})
            self.assertEqual(old,self.client.snapshot())
    def test_models_metadata_recognizes_new_models_and_negative_override(self):
        self.client.capabilities_configure({'model':'GLM-5.3-Flash','modes':{'vision':'auto'}})
        self.client.configure({**self.config,'model':'new-model','vision_mode':'auto'})
        self.http.get.return_value=qq_fixture.Response({'data':[{'id':'new-model','input_modalities':['text','image']},{'id':'GLM-5.3-Flash','capabilities':{'vision':False}}]})
        result=self.client.models();self.assertEqual(self.client.snapshot()['vision_state'],'supported')
        self.assertEqual(next(m for m in result['model_capabilities'] if m['id']=='GLM-5.3-Flash')['vision_state'],'unsupported')
        self.http.post.assert_not_called()
    def test_draft_model_discovery_survives_first_save_but_not_different_key(self):
        client=LLMClient(self.root/'new',lambda:self.http)
        self.http.get.return_value=qq_fixture.Response({'data':[{'id':'new-vision','input_modalities':['text','image']}]})
        client.models({'base_url':self.config['base_url'],'api_key':llm_fixture.KEY})
        client.configure({**self.config,'model':'new-vision','vision_mode':'auto'});self.assertEqual(client.snapshot()['vision_state'],'supported')
        client.configure({**self.config,'model':'new-vision','vision_mode':'auto','api_key':'other-key'});self.assertEqual(client.snapshot()['vision_state'],'unknown')
    def test_image_payload_contains_only_prompt_and_processed_data_not_qq_urls_or_auth(self):
        self.client.group_chat_images('opaque-user','这张是什么？',[self.img])
        body=self.http.post.call_args.kwargs['json'];content=body['messages'][0]['content']
        self.assertEqual(content[0],{'type':'text','text':'这张是什么？'});self.assertEqual(content[1],self.img)
        encoded=json.dumps(body)
        for secret in ('opaque-user',llm_fixture.KEY,'gchat.qpic.cn','cookie_token','stoken','member_openid'):self.assertNotIn(secret,encoded)
    def test_image_followups_reuse_only_same_member_context_and_reset_removes_it(self):
        first=self.client.group_chat_images('A','看这张',[self.img]);self.client.group_chat('B','我是乙');second=self.client.group_chat('A','接着刚才的图片说')
        messages=self.http.post.call_args.kwargs['json']['messages'];self.assertEqual(first['session_id'],second['session_id'])
        self.assertEqual(messages[0]['content'][1],self.img);self.assertNotIn('我是乙',json.dumps(messages,ensure_ascii=False))
        self.client.group_session('A',reset=True);self.client.group_chat('A','新对话')
        self.assertEqual(self.http.post.call_args.kwargs['json']['messages'],[{'role':'user','content':'新对话'}])
    def test_unsupported_unknown_and_disabled_group_do_not_call_model_or_commit_images(self):
        for changes in ({'model':'unknown','vision_mode':'auto'}, {'vision_mode':'disabled'},{'group_enabled':False}):
            self.client.configure({**self.config,**changes});self.http.post.reset_mock()
            with self.assertRaises(LLMError):self.client.group_chat_images('A','看图',[self.img])
            self.http.post.assert_not_called();self.assertFalse(self.client.sessions.entries)
    def test_config_change_during_download_cannot_send_images_to_new_endpoint(self):
        epoch=self.client.image_epoch();self.client.configure({**self.config,'base_url':'https://other.example/v1'})
        with self.assertRaisesRegex(LLMError,'本次未发送图片'):self.client.group_chat_images('A','看图',[self.img],expected_epoch=epoch)
        self.http.post.assert_not_called()
    def test_service_rejecting_image_returns_specific_hint_without_retry(self):
        self.http.post.return_value=qq_fixture.Response({'error':llm_fixture.KEY+' raw-secret'},status=400)
        with self.assertRaisesRegex(LLMError,'未接受图片') as caught:self.client.group_chat_images('A','看图',[self.img])
        self.assertNotIn(llm_fixture.KEY,str(caught.exception));self.http.post.assert_called_once();self.assertEqual(self.client.group_session('A')['turns'],0)
    def test_new_image_drops_whole_old_pairs_when_image_count_limit_reached(self):
        self.client.group_chat_images('A','前3张',[self.img]*3);self.client.group_chat_images('A','后1张',[self.img])
        messages=self.http.post.call_args.kwargs['json']['messages'];self.assertEqual(messages_cost(messages)[2],1)
        self.assertEqual(messages[0]['content'][0]['text'],'后1张')
    def test_global_image_budget_is_bounded_and_text_only_context_remains(self):
        store=Conversations(lambda m:{'text':'answer'});size=len(self.img['image_url']['url'])
        with patch("genshin_assistant.ai.sessions.MAX_TOTAL_IMAGE_CHARS",size+10):
            store.converse('text','text-only');store.converse('A','first',images=[self.img]);store.converse('B','second',images=[self.img])
        self.assertIn('text',store.entries);self.assertNotIn('A',store.entries);self.assertIn('B',store.entries)
    def test_image_blocks_are_copied_and_never_saved_to_disk(self):
        originals=[copy.deepcopy(self.img)];self.client.group_chat_images('A','看图',originals);originals[0]['image_url']['url']='modified'
        self.client.group_chat('A','继续');self.assertEqual(self.http.post.call_args.kwargs['json']['messages'][0]['content'][1],self.img)
        self.assertFalse(list(self.root.rglob('*.jpg')));self.assertFalse(list(self.root.rglob('*.png')));self.assertFalse(self.client.path.exists())

class VisionRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.bot=QQBot(self.tmp.name,api_factory=qq_fixture.FakeApi)
        self.bot.config.update(app_id='1234567890',groups=['groupA']);self.bot.api=qq_fixture.FakeApi();self.bot.online=True
        self.bot.features.llm.configure({**llm_fixture.CONFIG,'model':'GLM-5.3-Flash','group_enabled':True,'vision_mode':'enabled'})
        self.attachment={'content_type':'image/png','url':'https://gchat.qpic.cn/mock-image.png'}
    def tearDown(self):self.bot.stop();self.tmp.cleanup()
    def receive(self,text='',name='GROUP_AT_MESSAGE_CREATE',**fields):
        e=qq_fixture.event(text);e['attachments']=[self.attachment];e.update(fields);self.bot.receive(name,e);return self.bot.jobs.get_nowait()
    def test_mentioned_image_question_and_bare_image_route_to_ai(self):
        for text in ('这张图是什么？','','AI 帮我看图'):
            self.bot.seen.clear();m=self.receive(text);self.assertTrue(m['image_ai']);self.assertFalse(m['auto_image']);self.assertEqual(m['kind'],'ai')
            self.bot.jobs.task_done(m)
    def test_modern_is_you_routes_images_but_other_mentions_do_not(self):
        m=self.receive('这张是什么',name='GROUP_MESSAGE_CREATE',mentions=[{'is_you':True}]);self.assertTrue(m['image_ai']);self.bot.jobs.task_done(m)
        self.bot.seen.clear();m=self.receive('这张是什么',name='GROUP_MESSAGE_CREATE',mentions=[{'is_you':False}]);self.assertFalse(m['image_ai']);self.assertTrue(m['auto_image'])
    def test_explicit_holy_and_other_function_commands_keep_priority(self):
        for text in ('识图 魔法师','帮助','抽卡统计','AI 新对话'):
            self.bot.seen.clear();m=self.receive(text);self.assertFalse(m['image_ai']);self.bot.jobs.task_done(m)
    def test_unknown_model_gives_hint_before_downloading_or_calling_paid_api(self):
        self.bot.features.llm.configure({**llm_fixture.CONFIG,'group_enabled':True});m=self.receive('帮我看图')
        with patch("genshin_assistant.bot.qq_bot.download_image") as fetch:
            with self.assertRaisesRegex(LLMError,'图片能力尚未确认'):self.bot.handle(m)
            fetch.assert_not_called()
    def test_image_feature_downloads_current_attachments_only_and_keeps_sender_reply(self):
        m=self.receive('帮我看图');client=self.bot.features.llm
        http=Mock();http.__enter__=Mock(return_value=http);http.__exit__=Mock(return_value=False);http.post.return_value=llm_fixture.response('看到了测试图片。');client.session_factory=lambda:http
        with patch("genshin_assistant.bot.qq_bot.download_image",return_value=picture()) as fetch,patch.object(self.bot.features,'recognize',side_effect=AssertionError('no OCR')):
            self.bot.handle(m);fetch.assert_called_once_with(self.attachment)
        self.assertEqual(self.bot.api.replies[-1][1],'<qqbot-at-user id="memberA" />\n看到了测试图片。')
        self.assertNotIn('gchat.qpic.cn',json.dumps(http.post.call_args.kwargs['json']))
    def test_visual_description_reaches_original_image_despite_business_misclassification(self):
        client=self.bot.features.llm
        client.configure({**client.config,'multi_agent_enabled':True,'intent_model':'intent-only','review_model':'organizer'})
        for text in ('描述一下图片',''):
            with self.subTest(text=text):
                self.bot.seen.clear();client.sessions.clear();m=self.receive(text)
                http=Mock();http.__enter__=Mock(return_value=http);http.__exit__=Mock(return_value=False)
                http.post.side_effect=[llm_fixture.response('{"intent":"business","confidence":0.95}'),
                                       llm_fixture.response('图中是一只竖起大拇指的卡通猫。'),
                                       llm_fixture.response('本次没有收到图片。')]
                client.session_factory=lambda:http
                with patch('genshin_assistant.bot.qq_bot.download_image',return_value=picture()) as fetch,patch.object(self.bot.features,'recognize',side_effect=AssertionError('no holy-card OCR')):
                    self.bot.handle(m)
                fetch.assert_called_once_with(self.attachment)
                bodies=[call.kwargs['json'] for call in http.post.call_args_list]
                self.assertEqual(len(bodies),2)
                self.assertTrue(json.loads(bodies[0]['messages'][-1]['content'])['has_images'])
                content=bodies[1]['messages'][-1]['content']
                self.assertEqual(content[0]['text'],text or '请描述这些图片里的内容；如果有文字，请一并说明。')
                self.assertEqual(content[1]['type'],'image_url')
                self.assertTrue(content[1]['image_url']['url'].startswith('data:image/jpeg;base64,'))
                self.assertNotIn('tools',bodies[1])
                self.assertNotIn('image_url',json.dumps(bodies[0]))
                self.assertEqual(self.bot.api.replies[-1][1],'<qqbot-at-user id="memberA" />\n图中是一只竖起大拇指的卡通猫。')
                self.assertNotIn('organize',client.runs()['recent'][-1]['stage_calls'])
                self.assertEqual(client.runs()['recent'][-1]['intent'],'answer')
                self.bot.jobs.task_done(m)
    def test_bad_formats_and_too_many_images_fail_before_download(self):
        for images in ([self.attachment]*4,[{'content_type':'image/gif','url':'https://gchat.qpic.cn/gif'}]):
            self.bot.seen.clear();m=self.receive('看图',attachments=images)
            with patch("genshin_assistant.bot.qq_bot.download_image") as fetch:
                with self.assertRaises(BotError):self.bot.handle(m)
                fetch.assert_not_called()
            self.bot.jobs.task_done(m)
    def test_nested_quoted_picture_is_not_sent_as_current_attachment(self):
        m=self.receive('看图',msg_elements=[{'attachments':[{'url':'https://gchat.qpic.cn/quoted-private'}]}])
        with patch("genshin_assistant.bot.qq_bot.download_image",return_value=picture()) as fetch,patch.object(self.bot.features.llm,'group_chat_images',return_value={'text':'ok'}):
            self.bot.handle(m);fetch.assert_called_once_with(self.attachment)

if __name__=='__main__':unittest.main()
