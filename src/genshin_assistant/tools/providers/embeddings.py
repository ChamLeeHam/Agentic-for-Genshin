"""Bounded OpenAI-compatible /embeddings transport; no SDK or model downloads."""
import json,math,time
import requests
from genshin_assistant.common.http_deadline import request_timeout,iter_content_until
from genshin_assistant.tools.providers.search import _NoAuth


class EmbeddingError(ValueError): pass


class _EmbeddingAuth(_NoAuth):
    def __init__(self, key): self.key = key
    def __call__(self, request):
        super().__call__(request)
        if self.key: request.headers['Authorization'] = 'Bearer ' + self.key
        return request


class APIEmbeddings:
    def __init__(self, configuration, session_factory=requests.Session):
        self.configuration = dict(configuration); self.session_factory = session_factory

    def embed(self, texts, *, deadline, guard=lambda: None, query=False):
        c = self.configuration
        if not texts or len(texts) > 32 or any(not isinstance(t,str) or not t.strip() or len(t)>4000 for t in texts):
            raise EmbeddingError('Embedding 文本大小无效。')
        guard()
        if time.monotonic() >= deadline: raise EmbeddingError('Embedding 请求超时。')
        # Do not send the optional OpenAI dimensions parameter to providers that
        # lack it. Validate the returned dimension against the configured space.
        try:
            with self.session_factory() as session:
                session.cookies.clear(); session.headers.clear()
                with session.post(c['base_url'] + '/embeddings', json={'model': c['model'], 'input': texts},
                                  headers={'Accept':'application/json','Content-Type':'application/json'},
                                  auth=_EmbeddingAuth(c['api_key']), timeout=request_timeout(deadline,5,15),
                                  stream=True, allow_redirects=False) as response:
                    if response.status_code != 200: raise EmbeddingError('Embedding 服务未接受请求，请核对地址、模型、密钥和额度。')
                    raw = bytearray()
                    for part in iter_content_until(response,16384,deadline,guard):
                        guard(); raw.extend(part)
                        if len(raw) > 4*1024*1024: raise EmbeddingError('Embedding 响应过大。')
            guard(); rows = json.loads(raw)['data']
            if not isinstance(rows,list) or len(rows) != len(texts): raise ValueError()
            ordered = {}
            for row in rows:
                index = row['index']; vector = row['embedding']
                if type(index) is not int or not 0 <= index < len(texts) or index in ordered: raise ValueError()
                if not isinstance(vector,list) or len(vector) != c['dimensions']: raise ValueError()
                if any(type(n) not in (int,float) or not math.isfinite(n) for n in vector) or not any(vector): raise ValueError()
                ordered[index] = vector
            return [ordered[i] for i in range(len(texts))]
        except EmbeddingError: raise
        except (ValueError,KeyError,TypeError): raise EmbeddingError('Embedding 返回格式或向量维度不匹配，请核对配置。') from None
        except requests.RequestException: raise EmbeddingError('Embedding 网络请求未完成；没有自动重试。') from None
