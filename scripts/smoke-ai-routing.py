"""Routing through actual QQ/Harness paths with entirely local fixed transports."""
import argparse,importlib.util,json,tempfile
from datetime import datetime,timezone
from pathlib import Path
from genshin_assistant.bot.qq_bot import QQBot


class LocalApi:
    def __init__(self):self.replies=[]
    def reply(self,message,text,sequence,image=None):self.replies.append(text)


class Response:
    status_code=200
    def __init__(self,content,*,tool=False):
        message={'content':content};finish='stop'
        if tool:
            message={'content':None,'tool_calls':[{'id':'local-call','type':'function',
                'function':{'name':'web_search','arguments':json.dumps({'query':'本地模拟资料'})}}]};finish='tool_calls'
        self.body={'choices':[{'message':message,'finish_reason':finish}],
                   'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}}
    def __enter__(self):return self
    def __exit__(self,*a):return False
    def iter_content(self,size):yield json.dumps(self.body,ensure_ascii=False).encode()


class Transport:
    def __init__(self,label,complex=False):self.label=label;self.complex=complex;self.calls=0
    def __enter__(self):return self
    def __exit__(self,*a):return False
    def post(self,*a,**kw):
        self.calls+=1
        if kw['json']['model']=='local-intent':return Response(json.dumps({'intent':self.label,'confidence':.9}))
        return Response('本地固定回答，依据已提供资料。',tool=self.complex and self.calls==1)


class Search:
    def __init__(self):self.calls=0
    def search(self,*a,**kw):
        self.calls+=1
        return {'status':'ok','results':[{'title':'本地资料','url':'https://example.org/source','snippet':'本地固定资料'}]}


def smoke(directory):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    # Ordinary chat must never request these classifier labels.
    cases=[('greeting','AI 你好','research','chat',1,0),
        ('topic','AI 丝柯克双暴头','clarify','chat',1,0),
        ('casual_time','AI 今天有点累','research','chat',1,0),
        ('missing_account','AI 他一般直播什么','chat','clarify',0,0),
        ('business_hint','AI 帮我执行游戏签到','chat','business',0,0),
        ('offline','AI 不要联网，用约800字介绍原神','answer','knowledge',2,0),
        ('research','AI 联网查一下本地模拟资料','chat','research',1,1),
        ('complex','AI 多步骤搜索本地模拟资料并交叉核实','chat','complex',2,1),
        ('original_help','帮助','chat','business',0,0)]
    records=[];checks=[]
    for index,(name,prompt,label,path,models,tools) in enumerate(cases):
        with tempfile.TemporaryDirectory(prefix='route-',dir=directory) as work:
            bot=QQBot(work);bot.config.update(app_id='1234567890',groups=['mock-group']);bot.online=True;bot.api=LocalApi()
            client=bot.features.llm;transport=Transport(label,name=='complex');search=Search()
            client.configure({'base_url':'https://example.test/v1','api_key':'local-placeholder-key','model':'local-answer',
                'intent_model':'local-intent','review_model':'local-organizer','multi_agent_enabled':True,
                'group_enabled':True,'web_enabled':True,'remember':False,'search_provider':'tavily','search_api_key':'local-search-key',
                'review_mode':'all' if path in ('chat','research') else 'auto','format_model':'local-layout' if path in ('chat','research') else ''})
            client.session_factory=lambda:transport;client.agent.search=search;client.agent.reader.enrich=lambda rows,**kw:rows
            try:
                bot.receive('GROUP_AT_MESSAGE_CREATE',{'id':'mock-'+str(index),'group_openid':'mock-group',
                    'author':{'member_openid':'mock-user'},'timestamp':datetime.now(timezone.utc).isoformat(),'content':prompt})
                message=bot.jobs.get_nowait();message['_worker_managed']=True
                try:bot.handle(message)
                finally:bot.finish_request(message);bot.jobs.task_done(message)
                record=client.runs()['requests']['recent'][-1];records.append(record)
                assert record['status']=='completed' and not record['failures'],(name,record['failures'])
                assert record['route']['path']==path,(name,record['route'])
                assert (record['usage']['model_calls'],record['usage']['tool_calls'])==(models,tools),name
                assert (transport.calls,search.calls)==(models,tools),name
                assert models<=record['route']['model_calls'] and tools<=record['route']['tool_calls']
                assert bot.api.replies
                checks.append({'scenario':name,'request_id':record['request_id'],'path':path,'model_calls':models,'tool_calls':tools})
            finally:bot.stop()
    raw=json.dumps(records,ensure_ascii=False)
    for value in ('local-placeholder-key','local-search-key','mock-user','mock-group','本地模拟资料'):assert value not in raw
    spec=importlib.util.spec_from_file_location('route_check',Path(__file__).with_name('validate-ai-request-traces.py'))
    check=importlib.util.module_from_spec(spec);spec.loader.exec_module(check);check.validate(records,True,True,True)
    (directory/'路由模拟记录.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
    report={'passed':True,'scenarios':len(checks),'real_model_calls':0,'real_qq_sends':0,'cases':checks}
    (directory/'路由验收结果.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return {k:v for k,v in report.items() if k!='cases'}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output-dir',required=True,type=Path)
    print(json.dumps(smoke(parser.parse_args().output_dir),ensure_ascii=False))
