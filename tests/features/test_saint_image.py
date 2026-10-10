"""Positive holy-card screenshots and negative ordinary QQ images, all local."""
from tests.paths import REPO_ROOT
from pathlib import Path
from unittest.mock import patch,Mock
from PIL import Image,ImageDraw
import tempfile,threading,time,unittest
from genshin_assistant.features.cards.core import Recognition,Evidence,CARDS
from genshin_assistant.bot.qq_bot import QQBot,BotError
from genshin_assistant.features.cards.saint_image import saint_grid_slots
from tests.bot.test_qq_bot import FakeApi,FakeQr,event,message

HERE=REPO_ROOT

class SaintImageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name)
        self.bot=QQBot(self.root,api_factory=FakeApi,qr_factory=FakeQr)
        self.bot.configure({'app_id':'1234567890','secret':'test-secret-123','remember':False})
        self.bot.groups['groupA']=True;self.bot.allow_group({'group':'groupA','allowed':True});self.bot.api=FakeApi();self.bot.online=True
    def tearDown(self):self.bot.stop();self.tmp.cleanup()
    def picture(self,text='',identity='picture',kind='image/png'):
        value=event(text,identity=identity);value['attachments']=[{'url':'https://gchat.qpic.cn/test.png','content_type':kind}];return value
    def ordinary(self):
        path=self.root/'chat-banner.png';image=Image.new('RGB',(800,220),'#FFFFFF');draw=ImageDraw.Draw(image)
        draw.rounded_rectangle((30,35,770,185),20,fill='#AAC1DC');draw.text((120,90),'ONLINE - WAITING FOR COMMANDS',fill='#151A29')
        image.save(path);return path
    def grid(self,columns=3,pointed=False,uneven=False):
        path=self.root/f'grid-{columns}-{pointed}-{uneven}.png';image=Image.new('RGB',(428,720),'#222B3A');draw=ImageDraw.Draw(image)
        for row in range(2):
            for column in range(columns):
                x=20+column*135 if columns==3 else 45+column*220;y=35+row*(410 if uneven else 320);w=108;h=250
                if pointed:
                    points=[(x+w//2,y),(x+w,y+35),(x+w,y+h-35),(x+w//2,y+h),(x,y+h-35),(x,y+35)]
                    draw.polygon(points,fill='#4083EB',outline='#D0DCEB',width=3)
                else:draw.rectangle((x,y,x+w,y+h),fill='#4083EB',outline='#D0DCEB',width=3)
        image.save(path);return path
    def test_real_full_and_cropped_holy_card_grids_pass_shape_gate(self):
        for name in ('reference.jpg','quantity-reference.png','gray-background-row.png'):
            with self.subTest(name=name):self.assertGreaterEqual(saint_grid_slots(HERE/'assets'/name),3)
    def test_ordinary_chat_portraits_background_and_single_card_do_not_pass(self):
        paths=[self.ordinary(),*[HERE/'assets'/name for name in ('glass-background.jpg','app-logo.png','owned-hanged.png','empty-wheel.png')]]
        for path in paths:
            with self.subTest(path=path.name):self.assertEqual(saint_grid_slots(path),0)
    def test_rectangular_album_two_columns_and_bad_row_spacing_do_not_pass(self):
        for path in (self.grid(),self.grid(2,True),self.grid(3,True,True)):
            with self.subTest(path=path.name):self.assertEqual(saint_grid_slots(path),0)
    def test_ordinary_image_returns_none_before_loading_ocr_and_cleans_temp_file(self):
        with patch("genshin_assistant.bot.qq_bot.download_image",return_value=self.ordinary().read_bytes()),patch("genshin_assistant.bot.qq_bot.Recognizer") as factory:
            self.assertIsNone(self.bot.features.recognize([{}],'',automatic=True));factory.assert_not_called()
        self.assertFalse(list((self.root/'QQ群机器人/临时图片').iterdir()))
    def test_short_cardlike_shapes_without_names_are_not_accepted_as_holy_cards(self):
        image=self.grid(3,True);self.assertGreaterEqual(saint_grid_slots(image),3)
        result=Recognition();result.evidence=[Evidence(name,1,'彩色卡面','test',(0,0,1,1)) for name in CARDS[:6]]
        self.bot.features.recognizer=Mock();self.bot.features.recognizer.recognize.return_value=result
        with patch("genshin_assistant.bot.qq_bot.download_image",return_value=image.read_bytes()):self.assertIsNone(self.bot.features.recognize([{}],'',automatic=True))
    def test_real_screenshots_keep_badge_two_and_infer_cropped_start(self):
        with patch("genshin_assistant.bot.qq_bot.download_image",return_value=(HERE/'assets/quantity-reference.png').read_bytes()):
            result=self.bot.features.recognize([{}],'',automatic=True)
        self.assertIn('恋人 ×2',result);self.assertIn('未拥有：',result)
        with patch("genshin_assistant.bot.qq_bot.download_image",return_value=(HERE/'assets/gray-background-row.png').read_bytes()):
            cropped=self.bot.features.recognize([{}],'',automatic=True)
        self.assertIn('倒吊人 ×1',cropped);self.assertNotIn('名称冲突',cropped)
    def test_bare_or_captioned_group_picture_is_a_candidate_and_non_card_is_silent(self):
        for i,text in enumerate(('', '发个图看看')):
            self.bot.receive('GROUP_MESSAGE_CREATE',self.picture(text,identity=str(i)))
            m=self.bot.jobs.get_nowait();self.assertTrue(m['auto_image']);self.assertEqual(m['kind'],'ocr')
            with patch("genshin_assistant.bot.qq_bot.download_image",return_value=self.ordinary().read_bytes()),patch("genshin_assistant.bot.qq_bot.Recognizer") as ocr:
                self.bot.handle(m);ocr.assert_not_called()
            self.bot.jobs.task_done(m)
        self.assertEqual(self.bot.api.replies,[])
    def test_real_holy_picture_automatic_reply_mentions_original_sender(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',self.picture())
        m=self.bot.jobs.get_nowait()
        with patch("genshin_assistant.bot.qq_bot.download_image",return_value=(HERE/'assets/quantity-reference.png').read_bytes()):self.bot.handle(m)
        self.bot.jobs.task_done(m)
        self.assertEqual(len(self.bot.api.replies),1);text=self.bot.api.replies[0][1]
        self.assertTrue(text.startswith('<qqbot-at-user id="memberA" />'));self.assertIn('指令：识图',text);self.assertIn('恋人 ×2',text)
    def test_explicit_ocr_with_start_and_header_bypasses_automatic_gate(self):
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',self.picture('识图 战车 测试列'))
        m=self.bot.jobs.get_nowait();self.assertFalse(m['auto_image'])
        with patch.object(self.bot.features,'recognize',return_value='手动结果') as read:self.bot.handle(m)
        read.assert_called_once_with(m['attachments'],'战车 测试列');self.assertIn('手动结果',self.bot.api.replies[0][1])
    def test_unsupported_group_image_and_private_picture_do_not_trigger(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',self.picture(kind='image/gif'));self.assertTrue(self.bot.jobs.empty())
        value=event('',group='');value['attachments']=self.picture()['attachments']
        self.bot.receive('C2C_MESSAGE_CREATE',value);self.assertTrue(self.bot.jobs.empty());self.assertEqual(self.bot.api.replies,[])
    def test_empty_group_card_or_nested_picture_does_not_fall_back_to_help(self):
        for field in ('ark_data','msg_elements'):
            value=event('',identity=field);value[field]={'fixture':'unrelated rich message'}
            self.bot.receive('GROUP_MESSAGE_CREATE',value)
        self.assertTrue(self.bot.jobs.empty());self.assertEqual(self.bot.api.replies,[])
    def test_existing_help_command_with_attachment_does_not_start_ocr(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',self.picture('帮助'));m=self.bot.jobs.get_nowait();self.assertFalse(m['auto_image'])
        with patch.object(self.bot.features,'recognize') as read:self.bot.handle(m);read.assert_not_called()
        self.assertIn('原神小助手',self.bot.api.replies[0][1])
    def test_overloaded_or_expired_auto_candidate_never_sends_unwanted_notice(self):
        from genshin_assistant.common.concurrency import CommandQueue
        self.bot.jobs=CommandQueue(maxsize=1);self.bot.jobs.put_nowait(message())
        self.bot.receive('GROUP_MESSAGE_CREATE',self.picture());self.assertTrue(self.bot.notices.empty())
        m={**message(''), 'attachments':self.picture()['attachments'],'auto_image':True};m['received']-=220
        with patch.object(self.bot.features,'recognize') as read:self.bot.handle(m);read.assert_not_called()
        self.assertEqual(self.bot.api.replies,[])
    def test_auto_download_error_is_silent_and_next_command_still_works(self):
        self.bot.receive('GROUP_MESSAGE_CREATE',self.picture())
        self.bot.receive('GROUP_AT_MESSAGE_CREATE',event('帮助',identity='help-next'))
        with patch.object(self.bot.features,'recognize',side_effect=BotError('模拟图片已失效')):
            worker=threading.Thread(target=self.bot._process);worker.start()
            try:
                until=time.monotonic()+3
                while not self.bot.api.replies and time.monotonic()<until:time.sleep(.01)
                self.assertEqual(len(self.bot.api.replies),1);self.assertEqual(self.bot.api.replies[0][0]['id'],'help-next')
            finally:self.bot.stop_event.set();worker.join(3)

if __name__=='__main__':unittest.main()
