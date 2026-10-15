#!/usr/bin/env python3
"""Run bounded long-input embedding checks in a disposable process (macOS/Linux)."""
import argparse,json,resource,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from genshin_assistant.tools.providers.local_embeddings import LocalEmbeddings
from genshin_assistant.tools.providers.embeddings import EmbeddingError

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--device',choices=['cpu','auto'],default='cpu')
args=parser.parse_args();embedding=LocalEmbeddings(device=args.device);started=time.monotonic()
text=('A multilingual guide explains weapons, artifacts and team rotations. 多语言攻略介绍武器圣遗物配队。 日本語の説明。 '*12000)[:1000000]
try:embedding.embed([text],deadline=time.monotonic()+30)
except EmbeddingError:rejected=True
else:raise AssertionError('Unbounded direct input reached inference')
parts=embedding.split(text)
assert ''.join(parts)==text
sample=sorted(parts,key=len,reverse=True)[:128]
count=0
for start in range(0,len(sample),32):
    vectors=embedding.embed(sample[start:start+32],deadline=time.monotonic()+180)
    assert all(len(v)==768 for v in vectors);count+=len(vectors)
peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
print(json.dumps({'input_chars':len(text),'oversized_direct_rejected':rejected,'lossless_chunks':len(parts),
                  'real_inference_chunks':count,'largest_batch':32,'runtime':embedding.status(),
                  'peak_rss_mib':round(peak/(1024**2 if sys.platform=='darwin' else 1024),1),
                  'elapsed_seconds':round(time.monotonic()-started,2)}))
LocalEmbeddings.reset_runtime_cache()
