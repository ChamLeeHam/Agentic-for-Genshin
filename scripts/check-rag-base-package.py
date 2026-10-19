#!/usr/bin/env python3
"""Synthetic base release → packaged retrieval; real local BGE/PG, loopback chat only."""
import argparse,json,os,subprocess,sys,tempfile,threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT)]
from genshin_assistant.ai.rag.build import BaseBuilder,validate_manifest
from genshin_assistant.ai.rag.config import DEFAULTS
from genshin_assistant.ai.rag.postgres import PostgreSQLGuides
from genshin_assistant.ai.rag.store import LazyWriter
from genshin_assistant.tools.providers.local_embeddings import LocalEmbeddings
from tests.fixtures.rag_base import corpus_fixture


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--service',type=Path,default=ROOT/'build-macos/原神小助手.app/Contents/Resources/backend/assistant_service')
    args=parser.parse_args();calls=[]
    class ChatFixture(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path!='/v1/chat/completions':self.send_error(404);return
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));calls.append(body)
            raw=json.dumps({'choices':[{'message':{'role':'assistant','content':'这是合成资料的离线测试回答，仅依据当前基础库。 [S1]'},'finish_reason':'stop'}]}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),ChatFixture)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        (ROOT/'tmp').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'tmp',prefix='base-package-') as directory:
            data=Path(directory);store=PostgreSQLGuides(data/'知识库/postgres')
            try:
                # Approval helper is exclusively a synthetic fixture, never a
                # production auto-approval path or real character source.
                path,plan,_=corpus_fixture(data/'synthetic-input')
                checked=validate_manifest(path,plan)
                config={**DEFAULTS,'enabled':True,'device':'cpu'}
                embedding=LocalEmbeddings(device='cpu')
                BaseBuilder(store,config,embedding).publish(checked)
                writer=LazyWriter(store)
                try:
                    writer.submit(config,[checked.chunks[0]],embedding);writer.jobs.join()
                finally:writer.close()
                LocalEmbeddings.reset_runtime_cache()
                base=f'http://127.0.0.1:{server.server_port}/v1'
                operations=[('ai_configure',{'base_url':base,'model':'base-fixture','remember':False,
                    'stream_enabled':False,'web_enabled':False,'multi_agent_enabled':True,'intent_provider':'jev',
                    'jev_base_url':base,'jev_api_key':'synthetic-test-key','rag':config}),
                    ('ai_rag_status',{}),
                    ('ai_chat',{'messages':[{'role':'user','content':'角色甲6.0版本攻略'}],'offline':True}),
                    ('ai_chat',{'messages':[{'role':'user','content':'角色甲6.1版本攻略'}],'offline':True}),
                    ('ai_rag_clear',{}),('ai_rag_status',{})]
                wire=''.join(json.dumps({'id':i,'method':method,'params':params})+'\n' for i,(method,params) in enumerate(operations,1))
                result=subprocess.run([str(args.service.resolve()),'--data-dir',str(data),'--workbook',str(data/'unused.xlsx')],
                    input=wire,text=True,capture_output=True,timeout=120,env={**os.environ,'GENSHIN_DATA_DIR':str(data)})
                replies={row['id']:row for line in result.stdout.splitlines() if (row:=json.loads(line)).get('id') and 'ok' in row}
                assert result.returncode==0 and len(replies)==6 and all(row['ok'] for row in replies.values()),'Packaged base RPC failed'
                status=replies[2]['result']['base_corpus']
                assert status['active_release']['release_id']=='fixture-1' and status['covered_cells']==12,status
                assert status['layers']=={'stable':12,'pending':1,'legacy':0},status
                hit=replies[3]['result']['rag']
                assert hit['status']=='hit' and hit['layer']=='stable' and hit['applicable_version']=='6.0',hit
                assert replies[4]['result']['rag']['status']=='local_miss'
                assert len(calls)==1 and calls[0]['model']=='base-fixture' and 'tools' not in calls[0]
                assert replies[5]['result']['deleted_chunks']>=13
                assert replies[6]['result']['base_corpus']['active_release']=={}
                print('PASS: synthetic release, real BGE/PG, packaged stable hit, pending isolation, version mismatch and clear; one loopback answer, zero external requests.')
            finally:store.clear();store.close();LocalEmbeddings.reset_runtime_cache()
    finally:server.shutdown();server.server_close();thread.join(2)


if __name__=='__main__':main()
