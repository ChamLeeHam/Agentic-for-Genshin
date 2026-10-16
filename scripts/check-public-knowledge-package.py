#!/usr/bin/env python3
"""Real packaged PostgreSQL/ONNX public-source reuse; loopback model, no external API."""
import argparse,json,os,subprocess,sys,tempfile,threading,time
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from genshin_assistant.ai.rag.config import DEFAULTS
from genshin_assistant.ai.rag.public import fact_configuration
from genshin_assistant.ai.rag.postgres import PostgreSQLGuides
from genshin_assistant.ai.rag.store import GuideChunk
from genshin_assistant.tools.providers.local_embeddings import LocalEmbeddings


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--service',type=Path,default=ROOT/'build-macos'/'原神小助手.app'/'Contents'/'Resources'/'backend'/'assistant_service')
    args=parser.parse_args();calls=[]
    class ModelFixture(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            raw=json.dumps({'choices':[{'message':{'content':'合成角色甲的身份见本机公开来源。[S1]'},'finish_reason':'stop'}]}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),ModelFixture)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        (ROOT/'tmp').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='public-package-',dir=ROOT/'tmp') as folder:
            data=Path(folder);configuration={**DEFAULTS,'enabled':True,'device':'cpu'}
            store=PostgreSQLGuides(data/'知识库'/'postgres')
            try:
                body='合成角色甲是离线测试资料中的人物。本文只用于测试公开来源检索，不代表真实游戏设定。合成角色甲的背景、身份和事迹以本合成资料为准。'*4
                chunk=GuideChunk(body,'合成角色甲公开来源','https://example.org/public-fixture',int(time.time())-30*86400,'合成角色甲','身份',content_kind='source')
                store.upsert(fact_configuration(configuration,'身份'),[chunk],LocalEmbeddings(device='cpu').embed([body],deadline=time.monotonic()+60))
                LocalEmbeddings.reset_runtime_cache()
                settings={'base_url':f'http://127.0.0.1:{server.server_port}/v1','model':'fixture','api_key':'offline-fixture','remember':False,'stream_enabled':False,'web_enabled':False,'rag':configuration}
                operations=[('ai_configure',settings),('ai_rag_status',{}),
                            ('ai_chat',{'messages':[{'role':'user','content':'合成角色甲是谁'}]}),
                            ('ai_chat',{'messages':[{'role':'user','content':'请介绍一下合成角色甲的身份背景'}]}),
                            ('ai_rag_clear',{}),('ai_rag_status',{}),
                            ('ai_chat',{'messages':[{'role':'user','content':'合成角色甲是谁'}],'offline':True})]
                wire=''.join(json.dumps({'id':i,'method':method,'params':params},ensure_ascii=False)+'\n' for i,(method,params) in enumerate(operations,1))
                process=subprocess.run([str(args.service.resolve()),'--data-dir',str(data),'--workbook',str(data/'cards.xlsx')],input=wire,text=True,capture_output=True,timeout=90,env={**os.environ,'GENSHIN_DATA_DIR':str(data)})
                replies={row['id']:row for line in process.stdout.splitlines() if (row:=json.loads(line)).get('id') and 'ok' in row}
                assert process.returncode==0 and len(replies)==len(operations),'Packaged service did not complete'
                assert all(row['ok'] for row in replies.values()),{i:row.get('error') for i,row in replies.items() if not row['ok']}
                assert replies[2]['result']['guide_chunks']==0 and replies[2]['result']['public_chunks']==1
                for identity in (3,4):
                    result=replies[identity]['result']
                    assert result['rag']['status']=='hit' and result['rag']['storage']=='postgres',result
                    assert result['web_queries']==0 and result['sources'][0]['url']==chunk.url
                assert len(calls)==2,'Unexpected model calls after clear or during retrieval'
                for call in calls:
                    payload=json.loads(call['messages'][-1]['content'])
                    assert payload['task']=='cached_search_results' and payload['evidence'][0]['content']==body
                    assert payload['evidence'][0]['fetched_at']
                assert replies[5]['result']['deleted_chunks']==1 and replies[6]['result']['chunks']==0
                assert replies[7]['result']['model_calls']==0 and replies[7]['result']['commit_allowed'] is False
            finally:store.clear();store.close()
        print('Packaged public-source retrieval passed with real PostgreSQL/ONNX: two independent reworded chats, no search, 30-day source reuse, explicit source date, clear→safe miss; two loopback model calls only.')
    finally:server.shutdown();server.server_close();thread.join(2)


if __name__=='__main__':main()
