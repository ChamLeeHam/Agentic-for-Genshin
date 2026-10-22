"""Windows NativeClient E2E fixture: real service/RAG/SSE, isolated retrieval and loopback model.

Run only through scripts/check-native-client.ps1; never opens the user's runtime data.
No external model, QQ, account, PostgreSQL or embedding-model request is made.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading
import time
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from genshin_assistant.application import native_service
from genshin_assistant.ai.rag.config import DEFAULTS
from genshin_assistant.ai.rag.service import KnowledgeBase


class Model(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert self.path == '/v1/chat/completions' and body['stream'] is True
        assert body['model'] == 'native-reader-fixture'
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Connection', 'close')
        self.end_headers()
        for i in range(4):
            content = f'离线流式第{i + 1}段：这是用于客户端回归的合成配队资料，不代表真实游戏攻略。' * 4
            value = {'choices': [{'index': 0, 'delta': {'content': content}, 'finish_reason': None}]}
            self.wfile.write(('data: ' + json.dumps(value, ensure_ascii=False) + '\n\n').encode('utf8'))
            self.wfile.flush()
            time.sleep(.25)
        self.wfile.write(b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        self.wfile.flush()

    def log_message(self, *_):
        pass


def main():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Model)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    original = native_service.AssistantService

    def service(data, workbook, emit):
        instance = original(data, workbook, emit)
        assert instance.auth is None, 'E2E fixture requires fresh isolated data'
        instance.llm.configure({
            'base_url': f'http://127.0.0.1:{server.server_port}/v1',
            'model': 'native-reader-fixture', 'remember': False, 'web_enabled': False,
            'group_enabled': False, 'stream_enabled': True, 'fast_mode': False,
            'multi_agent_enabled': True, 'rag': {**DEFAULTS, 'enabled': True, 'provider': 'local'},
        })
        instance.llm.knowledge.writer.close()
        instance.llm.knowledge.store.close()
        store = Mock()
        store.learned_profiles.return_value = []
        store.active_release.return_value = None
        store.query.return_value = [{
            'text': '丝柯克配队合成测试资料：辅助角色先施放技能，再由输出角色站场；具体队友和循环需要独立核实。' * 4,
            'title': '原神合成测试配队', 'url': 'https://example.com/fixture-team',
            'section': '配队', 'fetched_at': int(time.time()),
        }]
        embedding = Mock()
        embedding.embed.return_value = [[1., 0.]]
        instance.llm.knowledge = KnowledgeBase(Path(data) / 'fixture-knowledge', store=store,
                                             embeddings_factory=lambda _: embedding)
        return instance

    try:
        with patch.object(native_service, 'AssistantService', side_effect=service):
            native_service.main()
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)


if __name__ == '__main__':
    main()
