#!/usr/bin/env python3
"""Headless packaged search fallback check; loopback model only, no search credentials."""
import argparse,json,subprocess,tempfile,threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--service',type=Path,default=ROOT/'build-macos'/'原神小助手.app'/'Contents'/'Resources'/'backend'/'assistant_service')
    args=parser.parse_args();calls=[]
    class ModelFixture(BaseHTTPRequestHandler):
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));calls.append(body)
            raw=json.dumps({'choices':[{'message':{'content':'离线测试回答'},'finish_reason':'stop'}]}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),ModelFixture)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix='search-package-',dir=ROOT/'tmp') as folder:
            data=Path(folder)
            settings={'base_url':f'http://127.0.0.1:{server.server_port}/v1','model':'fixture','api_key':'offline-fixture','remember':False,'stream_enabled':False,'web_enabled':True,'rag':{'enabled':False}}
            operations=[('ai_configure',settings),('ai_chat',{'messages':[{'role':'user','content':'若娜瓦是谁'}]}),
                        ('ai_chat',{'messages':[{'role':'user','content':'莱茵多特在最新剧情中的具体作用是什么'}]}),
                        ('ai_chat',{'messages':[{'role':'user','content':'你好'}],'offline':True})]
            wire=''.join(json.dumps({'id':i,'method':method,'params':params},ensure_ascii=False)+'\n' for i,(method,params) in enumerate(operations,1))
            process=subprocess.run([str(args.service.resolve()),'--data-dir',str(data),'--workbook',str(data/'cards.xlsx')],input=wire,text=True,capture_output=True,timeout=45)
            replies={row['id']:row for line in process.stdout.splitlines() if (row:=json.loads(line)).get('id') and 'ok' in row}
            assert process.returncode==0 and len(replies)==4,'Packaged service did not complete'
            assert all(row['ok'] for row in replies.values()),'Packaged RPC failed'
            for identity in (2,3):
                result=replies[identity]['result']
                assert result['route']['path']=='research'
                assert result['model_calls']==0 and result['commit_allowed'] is False
                assert not result['sources'] and '搜索' in result['text']
            assert replies[4]['result']['text']=='离线测试回答'
            assert len(calls)==1 and calls[0]['messages'][-1]['content']=='你好','Search fallback unexpectedly called the model'
        print('Packaged identity/latest-information routes fail safely without search credentials; no guessed answers or external calls; loopback ordinary chat passed.')
    finally:server.shutdown();server.server_close();thread.join(2)

if __name__=='__main__':main()
