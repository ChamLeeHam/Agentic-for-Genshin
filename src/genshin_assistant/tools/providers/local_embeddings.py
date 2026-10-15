"""Multilingual E5 ONNX embeddings with accelerator preference and CPU fallback."""
from pathlib import Path
import hashlib,threading,time,sys
from genshin_assistant.common.paths import ASSETS,PROJECT_ROOT
from genshin_assistant.tools.providers.embeddings import EmbeddingError

MODEL_ID='multilingual-e5-base-fp16'
MODEL_REPOSITORY='Xenova/multilingual-e5-base'
REVISION='1ec9243030a27d1a115d5c340572074c125b58b2'
DIMENSIONS=768
MAX_INPUT_CHARS=8192
MAX_BATCH_CHARS=131072
MAX_DOCUMENT_CHARS=2000000
QUERY_PREFIX='query: '
PASSAGE_PREFIX='passage: '
VECTOR_VERSION=REVISION+':fp16:masked-mean:l2:e5-prefix-v1'
FILES={
    'model.onnx':('onnx/model_fp16.onnx','5d760477f691b665da2b94e1528eb6938b795f76064d9392e6af7118b8a3f54a',555234024),
    'tokenizer.json':('tokenizer.json','62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626',17082660),
}


def file_valid(path, expected):
    if not path.is_file() or path.stat().st_size!=expected[2]:return False
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for part in iter(lambda:stream.read(65536),b''):digest.update(part)
    return digest.hexdigest()==expected[1]


def locate(directory=None):
    candidates=[Path(directory)/MODEL_ID] if directory else []
    candidates.extend([ASSETS.parent/'embedding'/MODEL_ID,PROJECT_ROOT/'.models'/'embedding'/MODEL_ID])
    for candidate in candidates:
        if all((candidate/name).is_file() for name in FILES):return candidate
    raise EmbeddingError('本地多语言 Embedding 尚未安装，请点击安装/修复本地模型。')


def provider_attempts(available, cache, device='auto'):
    """ONNX exposes Apple Metal via Core ML, not PyTorch's MPS provider."""
    attempts=[]
    if device not in ('auto','cpu'):raise EmbeddingError('本地设备请选择自动或 CPU。')
    if device=='auto':
        if 'CUDAExecutionProvider' in available:
            attempts.append(('cuda',['CUDAExecutionProvider','CPUExecutionProvider']))
        if 'CoreMLExecutionProvider' in available:
            options={'ModelFormat':'NeuralNetwork','MLComputeUnits':'CPUAndGPU','RequireStaticInputShapes':'1',
                     'EnableOnSubgraphs':'0','ModelCacheDirectory':str(cache/'coreml-neuralnetwork-1x512-v1')}
            attempts.append(('coreml',[('CoreMLExecutionProvider',options),'CPUExecutionProvider']))
    attempts.append(('cpu',['CPUExecutionProvider']))
    return attempts


class LocalEmbeddings:
    _cache={};_cache_lock=threading.RLock()
    @classmethod
    def reset_runtime_cache(cls):
        with cls._cache_lock:cls._cache.clear()

    def __init__(self, directory=None, device='auto'):
        self.directory=directory;self.device=device;self.runtime={}

    def _load(self):
        path=locate(self.directory)
        identity=(str(path.resolve()),self.device,tuple((path/name).stat().st_mtime_ns for name in FILES))
        with self._cache_lock:
            cached=self._cache.get(identity)
            if cached:self.runtime=cached['runtime'];return cached
            # Device/path changes must not retain an unbounded number of the
            # 556 MB sessions. In-flight users keep their own session reference.
            while len(self._cache)>=2:self._cache.pop(next(iter(self._cache)))
            if not all(file_valid(path/name,spec) for name,spec in FILES.items()):
                raise EmbeddingError('本地 Embedding 文件校验失败，请重新安装。')
            import onnxruntime as ort
            from tokenizers import Tokenizer
            ort.disable_telemetry_events()
            options=ort.SessionOptions();options.intra_op_num_threads=4;options.inter_op_num_threads=1
            options.log_severity_level=3
            available=ort.get_available_providers()
            cache=(Path(self.directory) if self.directory else PROJECT_ROOT/'.models'/'embedding')/'runtime-cache'/MODEL_ID
            cache.mkdir(parents=True,exist_ok=True)
            failures=[];model=None;selected='cpu'
            for label,providers in provider_attempts(available,cache,self.device):
                if label!='cpu':
                    from genshin_assistant.tools.providers.embedding_probe import healthy
                    if not healthy(path,cache,label,VECTOR_VERSION+ort.__version__+':neuralnetwork-static-v1'):
                        failures.append(label+'_health_failed');continue
                try:
                    attempt_options=options
                    if label=='coreml':
                        attempt_options=ort.SessionOptions();attempt_options.intra_op_num_threads=4;attempt_options.inter_op_num_threads=1;attempt_options.log_severity_level=3
                        # Core ML requires bounded shapes. A single padded input
                        # avoids unbounded XLM-R attention shapes on Apple GPUs.
                        attempt_options.add_free_dimension_override_by_name('batch_size',1)
                        attempt_options.add_free_dimension_override_by_name('sequence_length',512)
                    candidate=ort.InferenceSession(str(path/'model.onnx'),sess_options=attempt_options,providers=providers)
                    expected=providers[0][0] if isinstance(providers[0],tuple) else providers[0]
                    if expected not in candidate.get_providers():
                        failures.append(label);continue
                    model=candidate;selected=label;break
                except Exception:
                    failures.append(label)
            if model is None:raise EmbeddingError('本地 Embedding 无法初始化，请检查 ONNX Runtime。')
            tokenizer=Tokenizer.from_file(str(path/'tokenizer.json'));tokenizer.no_truncation();tokenizer.no_padding()
            runtime={'preferred_device':selected,'providers':model.get_providers(),'available_providers':available,
                     'fallback_from':failures,'fixed_shape':selected=='coreml','apple_backend':'Core ML (Metal GPU/CPU scheduling)' if selected=='coreml' else ''}
            cached={'model':model,'tokenizer':tokenizer,'lock':threading.RLock(),'runtime':runtime,'path':path,'options':options}
            self._cache[identity]=cached;self.runtime=runtime
            return cached

    def status(self):
        # No model load/compilation just for a status snapshot.
        return {'loaded':bool(self.runtime),**self.runtime}

    def split(self,text,*,max_tokens=480):
        """Split on tokenizer offsets so no language silently loses long content."""
        if not isinstance(text,str) or not text.strip() or len(text)>MAX_DOCUMENT_CHARS:raise EmbeddingError('待分块文本为空或超过 200 万字符。')
        if type(max_tokens) is not int or not 1<=max_tokens<=480:raise EmbeddingError('分块长度无效。')
        _,tokenizer,_=self._components()
        parts=[]
        # Tokenize bounded windows, never the entire potentially huge page.
        for window_start in range(0,len(text),4096):
            window=text[window_start:window_start+4096]
            encoded=tokenizer.encode(window,add_special_tokens=False);start=0
            for index in range(max_tokens,len(encoded.ids),max_tokens):
                end=encoded.offsets[index][0]
                if end>start:parts.append(window[start:end]);start=end
            if start<len(window):parts.append(window[start:])
        return parts

    def _components(self):
        loaded=self._load();return loaded['model'],loaded['tokenizer'],loaded['lock']

    def embed(self,texts,*,deadline,guard=lambda:None,query=False):
        if not texts or len(texts)>128 or any(not isinstance(t,str) or not t.strip() for t in texts):raise EmbeddingError('本地 Embedding 文本无效。')
        if any(len(t)>MAX_INPUT_CHARS for t in texts) or sum(map(len,texts))>MAX_BATCH_CHARS:
            raise EmbeddingError('Embedding 输入过长，请先分块并分批处理。')
        if query and self.device=='auto' and sys.platform=='darwin' and max(map(len,texts))<=400:
            # Core ML's fixed 512-token graph is much slower for short queries
            # than dynamic CPU inference. Passage batches still prefer GPU.
            short=LocalEmbeddings(self.directory,device='cpu')
            result=short.embed(texts,deadline=deadline,guard=guard,query=True)
            self.runtime={**short.runtime,'query_optimization':'short_query_dynamic_cpu'}
            return result
        import numpy as np
        guard()
        if time.monotonic()>=deadline:raise EmbeddingError('本地 Embedding 已超时。')
        loaded=self._load();tokenizer=loaded['tokenizer'];vectors=[]
        with loaded['lock']:
            batch_size=1 if loaded['runtime'].get('fixed_shape') else 4
            for start in range(0,len(texts),batch_size):
                guard()
                if time.monotonic()>=deadline:raise EmbeddingError('本地 Embedding 已超时。')
                encoded=tokenizer.encode_batch([(QUERY_PREFIX if query else PASSAGE_PREFIX)+t for t in texts[start:start+batch_size]])
                if any(len(e.ids)>512 for e in encoded):raise EmbeddingError('本地 Embedding 文本超过 512 tokens，请缩短问题或分块。')
                length=512 if loaded['runtime'].get('fixed_shape') else max(len(e.ids) for e in encoded);pad_id=tokenizer.token_to_id('<pad>')
                pad_id=1 if pad_id is None else pad_id
                inputs={'input_ids':np.array([e.ids+[pad_id]*(length-len(e.ids)) for e in encoded],dtype=np.int64),
                        'attention_mask':np.array([e.attention_mask+[0]*(length-len(e.ids)) for e in encoded],dtype=np.int64),
                        'token_type_ids':np.array([e.type_ids+[0]*(length-len(e.ids)) for e in encoded],dtype=np.int64)}
                model=loaded['model']
                try:outputs=model.run(None,{item.name:inputs[item.name] for item in model.get_inputs()})
                except Exception:
                    if loaded['runtime']['preferred_device']=='cpu':raise EmbeddingError('本地 Embedding 推理未完成。') from None
                    import onnxruntime as ort
                    loaded['model']=ort.InferenceSession(str(loaded['path']/'model.onnx'),sess_options=loaded['options'],providers=['CPUExecutionProvider'])
                    loaded['runtime'].update(preferred_device='cpu',providers=['CPUExecutionProvider'],apple_backend='',fixed_shape=False,fallback_from=['accelerator_inference'])
                    model=loaded['model'];outputs=model.run(None,{item.name:inputs[item.name] for item in model.get_inputs()})
                result=outputs[0].astype(np.float32)
                if result.ndim==3:
                    mask=inputs['attention_mask'][...,None].astype(np.float32)
                    pooled=(result*mask).sum(axis=1)/np.maximum(mask.sum(axis=1),1)
                else:pooled=result
                norm=np.linalg.norm(pooled,axis=1,keepdims=True)
                if pooled.shape[1]!=DIMENSIONS or not np.isfinite(pooled).all() or (norm==0).any():raise EmbeddingError('本地 Embedding 输出无效。')
                vectors.extend((pooled/norm).tolist());guard()
        if time.monotonic()>=deadline:raise EmbeddingError('本地 Embedding 已超时。')
        return vectors
