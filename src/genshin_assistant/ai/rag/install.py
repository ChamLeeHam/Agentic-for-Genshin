"""Explicit, resumable-by-retry local model installer with atomic verified files."""
from pathlib import Path
import threading,time,hashlib
import requests
from genshin_assistant.tools.providers.local_embeddings import LocalEmbeddings,MODEL_ID,MODEL_REPOSITORY,REVISION,DIMENSIONS,FILES,file_valid
from genshin_assistant.tools.providers.search import _NoAuth
from genshin_assistant.tools.providers.embeddings import EmbeddingError
from genshin_assistant.common.http_deadline import request_timeout,iter_content_until

_INSTALL_LOCK=threading.Lock()


def install(directory,*,emit=None,session_factory=requests.Session):
    destination=Path(directory)/MODEL_ID
    with _INSTALL_LOCK:
        destination.mkdir(parents=True,exist_ok=True)
        for name,(remote,digest,size) in FILES.items():
            target=destination/name
            if file_valid(target,FILES[name]):continue
            if emit:emit('正在安装本地 Embedding：'+name)
            partial=destination/(name+'.partial')
            deadline=time.monotonic()+600
            try:
                with session_factory() as session:
                    session.cookies.clear();session.headers.clear()
                    url=f'https://huggingface.co/{MODEL_REPOSITORY}/resolve/{REVISION}/{remote}'
                    with session.get(url,auth=_NoAuth(),stream=True,timeout=request_timeout(deadline,15,60)) as response:
                        response.raise_for_status();hasher=hashlib.sha256();total=0
                        with partial.open('wb') as output:
                            for part in iter_content_until(response,65536,deadline):
                                total+=len(part)
                                if total>size:raise EmbeddingError('本地模型下载大小不符。')
                                hasher.update(part);output.write(part)
                        if total!=size or hasher.hexdigest()!=digest:raise EmbeddingError('本地模型下载校验失败。')
                partial.replace(target)
            except requests.RequestException:raise EmbeddingError('本地模型下载未完成，请检查网络后重新安装。') from None
            finally:partial.unlink(missing_ok=True)
    # An explicit repair retries accelerator health checks after driver updates.
    for health in (Path(directory)/'runtime-cache'/MODEL_ID).glob('health-*.json'):
        health.unlink(missing_ok=True)
    LocalEmbeddings.reset_runtime_cache()
    return {'installed':True,'model':MODEL_ID,'dimensions':DIMENSIONS,'directory':str(destination)}
