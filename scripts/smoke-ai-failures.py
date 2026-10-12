"""Fixed failures through real QQ routing and Harness; no remote models or messages."""
import argparse,importlib.util,json,tempfile,time
from datetime import datetime,timezone
from pathlib import Path
import requests
from urllib3.exceptions import ReadTimeoutError
from genshin_assistant.ai.context import ACTIVE_RUN
from genshin_assistant.bot.qq_bot import QQBot,private_error
from genshin_assistant.tools.providers.search import SearchError


class LocalApi:
    def __init__(self):self.replies=[]
    def reply(self,message,text,sequence,image=None):self.replies.append(text)


class Response:
    def __init__(self,status=200,*,raw=None):
        self.status_code=status;self.raw=raw
    def __enter__(self):return self
    def __exit__(self,*a):return False
    def iter_content(self,size):
        if self.raw is not None:yield self.raw;return
        yield json.dumps({'choices':[{'message':{'content':'本地模拟正常回答'},'finish_reason':'stop'}],
                          'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}}).encode()


class Transport:
    def __init__(self,scenario):self.scenario=scenario;self.calls=0
    def __enter__(self):return self
    def __exit__(self,*a):return False
    def post(self,*a,**kw):
        self.calls+=1;name=self.scenario
        if name=='http_404':return Response(404)
        if name=='http_429':return Response(429)
        if name=='organize_429':return Response(429)
        if name=='connect_timeout':raise requests.ConnectTimeout('PRIVATE TRANSPORT')
        if name=='connection_failed':raise requests.ConnectionError('PRIVATE TRANSPORT')
        if name=='read_timeout':raise requests.ReadTimeout('PRIVATE TRANSPORT')
        if name=='stream_read_timeout':
            response=Response()
            response.iter_content=lambda size:(_ for _ in ()).throw(requests.ConnectionError(ReadTimeoutError(None,'PRIVATE URL','PRIVATE KEY')))
            return response
        if name=='invalid_json':return Response(raw=b'PRIVATE INVALID JSON')
        if name=='invalid_sse':return Response(raw=b'data: PRIVATE INVALID JSON\n\n')
        if name=='total_budget':
            response=Response()
            def chunks(size):
                ACTIVE_RUN.get().budget.deadline=time.monotonic()-1
                yield b'{}'
            response.iter_content=chunks;return response
        return Response()


class Search:
    def __init__(self,scenario):self.scenario=scenario
    def search(self,*a,**kw):
        if self.scenario=='search_timeout':raise SearchError('PRIVATE SEARCH','search_timeout')
        if self.scenario=='empty_search':return {'status':'empty','results':[]}
        return {'status':'ok','results':[{'title':'本地模拟标题','url':'https://example.org/mock','snippet':'本地模拟摘要'}]}


def smoke(directory):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    expected={'healthy':None,'queue_timeout':('queue_timeout','queue'),'http_404':('model_not_found','answer'),
        'http_429':('rate_limit','answer'),'connect_timeout':('connect_timeout','answer'),
        'connection_failed':('connection_failed','answer'),'read_timeout':('read_timeout','answer'),
        'stream_read_timeout':('read_timeout','answer'),'invalid_json':('invalid_response','answer'),
        'invalid_sse':('invalid_response','answer'),'total_budget':('total_budget','answer'),
        'search_timeout':('tool_timeout','research'),'empty_search':('tool_insufficient','research'),
        'organize_429':('rate_limit','organize')}
    records=[];cases=[]
    for index,(name,failure) in enumerate(expected.items()):
        with tempfile.TemporaryDirectory(prefix='failure-',dir=directory) as work:
            bot=QQBot(work);bot.config.update(app_id='1234567890',groups=['mock-group']);bot.online=True;bot.api=LocalApi()
            client=bot.features.llm;transport=Transport(name)
            client.configure({'base_url':'https://example.test/v1','api_key':'local-placeholder-key','model':'mock-model',
                'group_enabled':True,'web_enabled':True,'multi_agent_enabled':True,'remember':False,'search_provider':'tavily','search_api_key':'local-search-key'})
            client.session_factory=lambda:transport;client.agent.search=Search(name)
            # No article fetch is needed: this suite checks transport failures.
            client.agent.reader.enrich=lambda rows,**kw:rows
            research=name in ('search_timeout','empty_search','organize_429')
            prompt='AI 联网搜索本地模拟主题' if research else 'AI 解释本地模拟主题，不要联网'
            try:
                bot.receive('GROUP_AT_MESSAGE_CREATE',{'id':'mock-'+str(index),'group_openid':'mock-group',
                    'author':{'member_openid':'mock-user'},'timestamp':datetime.now(timezone.utc).isoformat(),'content':prompt})
                message=bot.jobs.get_nowait();message['_worker_managed']=True
                if name=='queue_timeout':message['received']=time.monotonic()-220
                try:bot.handle(message)
                except ValueError as exc:bot.reply(message,private_error(exc))
                finally:bot.finish_request(message);bot.jobs.task_done(message)
                record=client.runs()['requests']['recent'][-1];records.append(record)
                if failure:
                    row=record['failures'][-1]
                    assert (row['category'],row['stage'])==failure,(name,row)
                    assert row['retry_count']==0
                    if name=='total_budget':assert row['remaining_budget']['time_ms']==0
                else:assert not record['failures'] and record['status']=='completed'
                assert bot.api.replies
                assert transport.calls<=2
                cases.append({'scenario':name,'request_id':record['request_id'],'status':record['status'],
                    'failure':record['failures'][-1] if failure else None,'model_calls':transport.calls,'public_hint':bot.api.replies[-1]})
            finally:bot.stop()
    raw=json.dumps(records,ensure_ascii=False)
    for value in ('PRIVATE','local-placeholder-key','local-search-key','mock-user','mock-group','模拟主题'):assert value not in raw
    path=directory/'失败归因模拟记录.json';path.write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
    spec=importlib.util.spec_from_file_location('failure_check',Path(__file__).with_name('validate-ai-request-traces.py'))
    check=importlib.util.module_from_spec(spec);spec.loader.exec_module(check);check.validate(records,True,True,True)
    report={'valid':True,'scenarios':len(cases),'real_model_calls':0,'real_qq_sends':0,'cases':cases}
    (directory/'失败归因验收结果.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return {'valid':True,'scenarios':len(cases),'real_model_calls':0,'real_qq_sends':0}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output-dir',required=True,type=Path)
    print(json.dumps(smoke(parser.parse_args().output_dir),ensure_ascii=False))
