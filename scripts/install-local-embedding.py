#!/usr/bin/env python3
"""Install the pinned Chinese BGE FP32 ONNX model, without installing another runtime."""
import argparse,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'src'))
from genshin_assistant.ai.rag.install import install
from genshin_assistant.tools.providers.local_embeddings import LocalEmbeddings
import time
parser=argparse.ArgumentParser()
parser.add_argument('--directory',type=Path,default=root/'.models'/'embedding')
parser.add_argument('--device',choices=['auto','cpu'],default='auto')
args=parser.parse_args()
result=install(args.directory,emit=print)
embedding=LocalEmbeddings(args.directory,device=args.device)
vectors=embedding.embed(['原神角色圣遗物攻略'],deadline=time.monotonic()+300,query=True)
print('Runtime:', embedding.status())
print(f"Installed {result['model']}: {len(vectors[0])} dimensions; offline inference passed.")
