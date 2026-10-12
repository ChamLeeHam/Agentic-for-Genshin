"""Actual local QQ/Harness flow with fixed transports, no online API or sending."""
import argparse
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
import requests
from PIL import Image
from genshin_assistant.bot.qq_bot import QQBot


class LocalApi:
    def __init__(self):self.calls=[]
    def reply(self,message,text,sequence,image=None):self.calls.append(message['_request_id'])
    def reply_images(self,message,text,images,sequence):self.calls.append(message['_request_id'])


class LocalResponse:
    status_code=200
    def __init__(self,text,usage=False,stream=False):
        self.body={'choices':[{'message':{'content':text},'finish_reason':'stop'}]};self.stream=stream
        if usage:self.body['usage']={'prompt_tokens':21,'completion_tokens':7,'total_tokens':28,'completion_tokens_details':{'reasoning_tokens':3}}
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def iter_content(self,size):
        if not self.stream:yield json.dumps(self.body).encode();return
        yield ('data: '+json.dumps({'choices':[{'index':0,'delta':{'content':self.body['choices'][0]['message']['content']},'finish_reason':'stop'}]})+'\n\n').encode()
        if 'usage' in self.body:yield ('data: '+json.dumps({'choices':[],'usage':self.body['usage']})+'\n\n').encode()
        yield b'data: [DONE]\n\n'


class LocalTransport:
    def __init__(self,with_usage=False):self.with_usage=with_usage
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def post(self,url,**kwargs):
        body=kwargs['json'];content=body['messages'][-1]['content']
        if isinstance(content,str) and content=='模拟超时':raise requests.ReadTimeout()
        return LocalResponse('{"intent":"answer","confidence":0.95}' if body['model']=='trace-intent' else '这是本地固定回复。',
                             usage=self.with_usage,stream=self.with_usage and body['stream'])


def smoke(output,with_usage=False,stream=False):
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='request-trace-',dir=output.parent) as work:
        bot=QQBot(work);bot.config.update(app_id='1234567890',groups=['demo-group']);bot.online=True;bot.api=LocalApi()
        client=bot.features.llm
        client.configure({'base_url':'https://example.test/v1','api_key':'local-mock-placeholder',
                          'model':'trace-answer','intent_model':'trace-intent','review_model':'trace-organize',
                          'multi_agent_enabled':True,'group_enabled':True,'remember':False,'vision_mode':'enabled',
                          'web_enabled':False,'stream_enabled':stream})
        client.session_factory=lambda:LocalTransport(with_usage)
        image=Image.new('RGB',(120,80),'blue');buffer=BytesIO();image.save(buffer,format='PNG');image.close()
        try:
            for n,(member,prompt,attach) in enumerate((('demo-A','AI 解释测试主题',False),('demo-B','AI 解释另一主题',False),('demo-A','描述图片',True),('demo-C','AI 模拟超时',False))):
                value={'id':'demo-event-'+str(n),'group_openid':'demo-group','author':{'member_openid':member},
                       'timestamp':datetime.now(timezone.utc).isoformat(),'content':prompt}
                if attach:value['attachments']=[{'content_type':'image/png','url':'https://gchat.qpic.cn/mock-image'}]
                bot.receive('GROUP_AT_MESSAGE_CREATE',value);message=bot.jobs.get_nowait();message['_worker_managed']=True
                try:
                    with patch('genshin_assistant.bot.qq_bot.download_image',return_value=buffer.getvalue()):bot.handle(message)
                except ValueError:bot.reply(message,'本地模拟失败提示。')
                finally:bot.finish_request(message);bot.jobs.task_done(message)
            records=client.runs()['requests']['recent']
            assert len(records)==4 and set(bot.api.calls)=={r['request_id'] for r in records}
            assert all(any(e['kind']=='send_finished' for e in r['events']) for r in records)
            assert len({r['request_id'] for r in records})==4
            assert records[0]['session_hash']==records[2]['session_hash']
            assert records[0]['session_hash']!=records[1]['session_hash']
            if with_usage:
                assert records[0]['usage']['total_tokens']==84
                assert records[0]['usage']['reasoning_tokens']==9
                assert records[2]['usage']['total_tokens']==56
                assert records[3]['usage']['calls'][-1]['status']=='failed'
                assert all(c['transport']==('sse' if stream else 'json') for r in records[:3] for c in r['usage']['calls'])
            raw=json.dumps(records,ensure_ascii=False)
            for text in ('demo-group','demo-A','demo-B','local-mock-placeholder','解释测试主题','固定回复'):
                assert text not in raw,'Private content entered request journal'
            output.write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
            return {'requests':4,'simulated_sends':len(bot.api.calls),'real_model_calls':0,'real_qq_sends':0,
                    'one_request_id_through_send':True,'session_isolation':True}
        finally:bot.stop()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--with-usage',action='store_true');parser.add_argument('--stream',action='store_true')
    args=parser.parse_args();print(json.dumps(smoke(args.output,args.with_usage,args.stream),ensure_ascii=False))

if __name__=='__main__':main()
