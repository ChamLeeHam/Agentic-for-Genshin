#!/usr/bin/env python3
"""Copy all guide vectors to PostgreSQL without re-embedding or deleting the source."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from genshin_assistant.ai.rag.postgres import PostgreSQLGuides


def copy_collections(source,target):
    target._open();counts={}
    for old in source.list_collections():
        if not old.name.startswith('guides_'):continue
        collection=target.client.get_or_create_collection(old.name)
        offset=0;total=0
        with target.client.transaction():
            while True:
                rows=old.get(limit=256,offset=offset,include=['documents','metadatas','embeddings'])
                if not rows['ids']:break
                vectors=rows['embeddings']
                if hasattr(vectors,'tolist'):vectors=vectors.tolist()
                collection.upsert(ids=rows['ids'],documents=rows['documents'],embeddings=vectors,
                                  metadatas=[m or {} for m in rows['metadatas']])
                total+=len(rows['ids']);offset+=256
            if collection.count()!=total:raise ValueError('Migration count differs; source was not deleted')
            if old.metadata:collection.modify(old.metadata)
        counts[old.name]=total
    return counts


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,required=True)
    args=parser.parse_args();source_path=args.data_dir/'知识库'/'chroma'
    if not (source_path/'chroma.sqlite3').is_file():raise SystemExit('No existing Chroma corpus found; nothing was created or deleted.')
    import chromadb
    from chromadb.config import Settings
    source=chromadb.PersistentClient(path=str(source_path),settings=Settings(anonymized_telemetry=False))
    target=PostgreSQLGuides(args.data_dir/'知识库'/'postgres')
    try:
        counts=copy_collections(source,target)
        print(json.dumps({'collections':len(counts),'chunks':sum(counts.values()),'source_preserved':True},ensure_ascii=False))
    finally:target.close();source.close()

if __name__=='__main__':main()
