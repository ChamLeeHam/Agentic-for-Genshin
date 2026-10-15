"""Crash-isolated accelerator health check. Never receives user text or credentials."""
from pathlib import Path
import atexit,hashlib,json,os,platform,subprocess,sys,threading,time

_LOCK=threading.Lock();_PROCESSES=set()


def stop_probes():
    with _LOCK:processes=list(_PROCESSES)
    for child in processes:
        if child.poll() is None:
            child.kill()
            try:child.wait(timeout=2)
            except subprocess.TimeoutExpired:pass

atexit.register(stop_probes)


def healthy(path,cache,label,version):
    cache=Path(cache);cache.mkdir(parents=True,exist_ok=True)
    fingerprint=hashlib.sha256((version+platform.platform()+label+os.environ.get('CUDA_VISIBLE_DEVICES','')).encode()).hexdigest()[:24]
    target=cache/('health-'+label+'-'+fingerprint+'.json')
    try:
        value=json.loads(target.read_text())
        if type(value.get('healthy')) is bool:
            # Transient timeouts can be retried; native crashes stay quarantined
            # for this model/runtime/OS fingerprint until explicit repair.
            if value.get('reason')!='timeout' or time.time()-value.get('checked_at',0)<300:return value['healthy']
    except (OSError,ValueError,TypeError):pass
    if getattr(sys,'frozen',False):
        command=[sys.executable,'--embedding-probe',str(path),str(cache),label]
    else:command=[sys.executable,'-m','genshin_assistant.tools.providers.embedding_probe',str(path),str(cache),label]
    try:child=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    except OSError:return False
    with _LOCK:_PROCESSES.add(child)
    try:
        try:
            output,_=child.communicate(timeout=15)
            ok=child.returncode==0 and json.loads(output).get('healthy') is True
            reason='passed' if ok else 'native_or_runtime_failure'
        except subprocess.TimeoutExpired:
            child.kill();child.communicate();ok=False;reason='timeout'
        except (ValueError,TypeError):ok=False;reason='invalid_probe'
    finally:
        with _LOCK:_PROCESSES.discard(child)
    value={'healthy':ok,'reason':reason,'checked_at':int(time.time())}
    temporary=target.with_suffix('.tmp')
    try:temporary.write_text(json.dumps(value));temporary.replace(target)
    except OSError:pass
    return ok


def main(arguments=None):
    import numpy as np,onnxruntime as ort
    from tokenizers import Tokenizer
    from genshin_assistant.tools.providers.local_embeddings import provider_attempts,QUERY_PREFIX,PASSAGE_PREFIX
    args=arguments if arguments is not None else sys.argv[1:]
    if len(args)!=3:raise SystemExit(2)
    path,cache,label=Path(args[0]),Path(args[1]),args[2]
    options=ort.SessionOptions();options.log_severity_level=3;options.intra_op_num_threads=4
    if label=='coreml':
        options.add_free_dimension_override_by_name('batch_size',1)
        options.add_free_dimension_override_by_name('sequence_length',512)
    attempts=dict(provider_attempts(ort.get_available_providers(),cache))
    if label not in attempts:raise SystemExit(2)
    session=ort.InferenceSession(str(path/'model.onnx'),sess_options=options,providers=attempts[label])
    expected='CoreMLExecutionProvider' if label=='coreml' else 'CUDAExecutionProvider'
    if expected not in session.get_providers():raise SystemExit(2)
    tokenizer=Tokenizer.from_file(str(path/'tokenizer.json'))
    for text in (QUERY_PREFIX+'中文检索健康检查。',PASSAGE_PREFIX+('原神攻略介绍武器、圣遗物与配队条件。'*20)):
        encoded=tokenizer.encode(text)
        size=512 if label=='coreml' else len(encoded.ids)
        pad_id=tokenizer.token_to_id('[PAD]') or 0
        inputs={'input_ids':np.array([encoded.ids+[pad_id]*(size-len(encoded.ids))],dtype=np.int64),
                'attention_mask':np.array([encoded.attention_mask+[0]*(size-len(encoded.ids))],dtype=np.int64),
                'token_type_ids':np.array([encoded.type_ids+[0]*(size-len(encoded.ids))],dtype=np.int64)}
        result=session.run(None,{item.name:inputs[item.name] for item in session.get_inputs()})[0]
        if not np.isfinite(result).all():raise SystemExit(2)
    print(json.dumps({'healthy':True}))

if __name__=='__main__':main()
