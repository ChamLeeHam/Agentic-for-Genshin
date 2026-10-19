#!/usr/bin/env python3
"""Offline package smoke test: real ONNX/PostgreSQL and a loopback mock chat API."""
import argparse,json,os,subprocess,sys,tempfile,threading,time
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'src'))
from genshin_assistant.ai.rag.config import DEFAULTS
from genshin_assistant.ai.rag.store import GuideChunk
from genshin_assistant.ai.rag.postgres import PostgreSQLGuides
from genshin_assistant.tools.providers.local_embeddings import LocalEmbeddings

parser=argparse.ArgumentParser()
parser.add_argument('--service',type=Path,default=root/'build-macos'/'原神小助手.app'/'Contents'/'Resources'/'backend'/'assistant_service')
parser.add_argument('--device',choices=['auto','cpu'],default='cpu')
parser.add_argument('--intent-provider',choices=['chat','jev'],default='chat')
args=parser.parse_args();calls=[]
class ChatFixture(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path!='/v1/chat/completions':self.send_error(404);return
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        calls.append(body)
        if 'candidates' not in body['messages'][-1]['content']:
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
            for part in ('角色甲玩法：本机攻略测试回答。'*5,'仅使用公开中文资料回答。'):
                event={'choices':[{'index':0,'delta':{'content':part},'finish_reason':None}]}
                self.wfile.write(('data: '+json.dumps(event,ensure_ascii=False)+'\n\n').encode());self.wfile.flush();time.sleep(.2)
            self.wfile.write(b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');self.wfile.flush();return
        text=json.dumps({'topic':'角色甲','confidence':.95},ensure_ascii=False)
        raw=json.dumps({'choices':[{'message':{'role':'assistant','content':text},'finish_reason':'stop'}]},ensure_ascii=False).encode()
        self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def log_message(self,*args):pass

server=ThreadingHTTPServer(('127.0.0.1',0),ChatFixture)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
try:
    (root/'tmp').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root/'tmp',prefix='rag-package-') as folder:
        data=Path(folder);configuration={**DEFAULTS,'enabled':True,'device':args.device}
        quote='合成角色甲身穿蓝绿色斗篷，佩戴黄铜单片眼镜。'
        text='角色甲 · 操作\n角色甲是原神中的单手剑输出角色。角色甲养成攻略：武器选择暴击与暴击伤害，圣遗物提升攻击力和元素伤害，配队选择水与冰元素队友，先让辅助施放技能，再切角色甲站场输出。'+quote
        store=PostgreSQLGuides(data/'知识库'/'postgres')
        chunks=[GuideChunk(text,'原神角色甲合成离线来源','https://example.com/fixture-role',int(time.time()),'角色甲',section,quote)
                for section in ('武器','圣遗物','配队','操作')]
        store.upsert(configuration,chunks,LocalEmbeddings(device='cpu').embed([text]*len(chunks),deadline=time.monotonic()+60))
        store.close()
        LocalEmbeddings.reset_runtime_cache()
        base=f'http://127.0.0.1:{server.server_port}/v1'
        settings={'base_url':base,'model':'deepseek-fixture','remember':False,'web_enabled':False,'rag':configuration,
                  'multi_agent_enabled':True,'intent_provider':args.intent_provider,
                  'jev_base_url':base,'jev_api_key':'offline-package-jev-fixture'}
        operations=[('ai_configure',settings),('ai_rag_status',{}),('ai_chat',{'messages':[{'role':'user','content':'戴黄铜单片眼镜披蓝绿斗篷的角色怎么用'}]}),
                    ('ai_configure',{**settings,'model':'glm-fixture'}),('ai_chat',{'messages':[{'role':'user','content':'戴黄铜单片眼镜披蓝绿斗篷的角色怎么用'}]}),('ai_rag_status',{}),
                    ('ai_rag_clear',{}),('ai_rag_status',{}),
                    ('ai_chat',{'messages':[{'role':'user','content':'戴黄铜单片眼镜披蓝绿斗篷的角色怎么用'}],'offline':True}),('ai_rag_clear',{})]
        wire=''.join(json.dumps({'id':i,'method':method,'params':params})+'\n' for i,(method,params) in enumerate(operations,1))
        result=subprocess.run([str(args.service.resolve()),'--data-dir',str(data),'--workbook',str(data/'cards.xlsx')],input=wire,text=True,capture_output=True,
                              timeout=90,env={**os.environ,'GENSHIN_DATA_DIR':str(data)})
        replies={row['id']:row for line in result.stdout.splitlines() if (row:=json.loads(line)).get('id') and 'ok' in row}
        assert result.returncode==0 and len(replies)==len(operations),'Packaged service failed'
        assert all(row['ok'] for row in replies.values()),{i:row.get('error') for i,row in replies.items() if not row['ok']}
        previews=[json.loads(line) for line in result.stdout.splitlines() if json.loads(line).get('event')=='ai_answer_preview']
        assert {p['id'] for p in previews}=={3,5},'Packaged streamed answer previews missing'
        assert all('rag_evidence' not in p['text'] for p in previews)
        assert replies[2]['result']['local_installed'] is True
        for identity in (3,5):
            rag=replies[identity]['result']['rag']
            assert rag['status']=='hit' and rag['entity']=='角色甲' and rag['retrieval_passes']==2,rag
        assert len(calls)==4 and [row['model'] for row in calls]==['deepseek-fixture','deepseek-fixture','glm-fixture','glm-fixture']
        assert all('统一使用简体中文' in row['messages'][0]['content'] for row in calls if 'candidates' not in row['messages'][-1]['content'])
        assert all('tools' not in row and 'chat/completions' not in row['messages'][0]['content'] for row in calls)
        runtime=replies[6]['result']['local_runtime']
        assert runtime['loaded'] is True
        cleared=replies[7]['result']
        assert cleared['deleted_chunks']>=len(chunks) and cleared['deleted_collections']>=2,cleared
        assert cleared['chunks']==replies[8]['result']['chunks']==0
        assert cleared['local_installed'] is True and cleared['local_runtime']['loaded'] is True
        assert replies[9]['result']['rag']['status']=='local_miss',replies[9]['result']
        assert replies[10]['result']['deleted_chunks']==0
        print('Packaged inference backend: '+json.dumps(runtime,ensure_ascii=False))
    print('Packaged ONNX + PostgreSQL/pgvector retrieval and clear→miss passed for DS/GLM fixtures; only four loopback identity/answer calls, no external API.')
finally:
    server.shutdown();server.server_close();thread.join(2)
