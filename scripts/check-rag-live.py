#!/usr/bin/env python3
"""Opt-in real API check using saved settings and an isolated, disposable corpus.

No example roles or identity mappings are built into this command. Supply a JSON
array of strings or {"label": ..., "question": ...} objects via --cases.
"""
import argparse,json,sys,time,shutil
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from genshin_assistant.ai.client import LLMClient


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--settings-data',type=Path,required=True)
    parser.add_argument('--cases',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--seed-data',type=Path,help='Copy only a previously verified corpus; original remains untouched.')
    args=parser.parse_args()
    cases=json.loads(args.cases.read_text())
    if not isinstance(cases,list) or not 1<=len(cases)<=10:raise SystemExit('Supply 1–10 explicit test questions.')
    if args.output.exists():raise SystemExit('Use a fresh output directory to keep the initial corpus empty.')
    loaded=LLMClient(args.settings_data)
    try:
        if loaded.restore_error or not loaded.config['api_key']:raise SystemExit('Saved model settings could not be loaded.')
        settings={**loaded.config,'remember':False,'rag':{**loaded.config['rag'],'enabled':True,'provider':'local','device':'auto'}}
    finally:loaded.close()
    args.output.mkdir(parents=True)
    if args.seed_data:
        shutil.copytree(args.seed_data/'知识库'/'chroma',args.output/'data'/'知识库'/'chroma')
    client=LLMClient(args.output/'data')
    report={'model':settings['model'],'initial_corpus':'copied prior real-API corpus' if args.seed_data else 'empty','cases':[]}
    try:
        client.configure(settings)
        for index,case in enumerate(cases,1):
            case={'question':case} if isinstance(case,str) else case
            question=case['question'];label=case.get('label',str(index))
            print(json.dumps({'event':'starting','index':index,'label':label},ensure_ascii=False),flush=True)
            before=client.knowledge.writer.snapshot();started=time.monotonic()
            try:
                result=client.chat([{'role':'user','content':question}],web=case.get('web'),pipeline=False)
                elapsed=round((time.monotonic()-started)*1000)
                row={'label':label,'question':question,'wall_ms':elapsed,**result}
                print(json.dumps({'event':'answer_ready','index':index,'elapsed_ms':elapsed,'rag':result.get('rag'),'web_queries':result['web_queries'],'tokens':result['reported_tokens']},ensure_ascii=False),flush=True)
                # Deliberately excluded from answer latency; ensure the next case
                # observes a fully completed lazy update, not an arbitrary sleep.
                client.knowledge.writer.jobs.join()
                after=client.knowledge.writer.snapshot()
                row['background']={'settled_ms':round((time.monotonic()-started)*1000)-elapsed,
                                   'model_calls':after['model_calls']-before['model_calls'],
                                   'known_tokens':after['known_tokens']-before['known_tokens'],
                                   'failed_updates':after['failed_updates']-before['failed_updates'],
                                   'saved_chunks':after['saved_chunks']-before['saved_chunks'],'usage_complete':after['usage_complete']}
                row['corpus_topics']=sorted(set(client.knowledge.store.known_topics(client.config['rag']).values()))
                corpus=client.knowledge.store.collection(client.config['rag']).get(include=['documents','metadatas'],limit=300)
                row['corpus_evidence']=[{'topic':meta['topic'],'aliases':json.loads(meta.get('aliases','[]')),
                                         'identity_quote':meta.get('identity_quote',''),'url':meta['url'],'excerpt':text[:500]}
                                        for text,meta in zip(corpus['documents'],corpus['metadatas'])]
            except Exception as exc:
                row={'label':label,'question':question,'error':client.redact(str(exc)),'wall_ms':round((time.monotonic()-started)*1000)}
                print(json.dumps({'event':'failed','index':index,'error':row['error']},ensure_ascii=False),flush=True)
            report['cases'].append(row)
            report['runtime']=client.rag_status().get('local_runtime')
            (args.output/'report.json').write_text(client.redact(json.dumps(report,ensure_ascii=False,indent=2)))
        print(json.dumps({'event':'finished','report':str(args.output/'report.json')},ensure_ascii=False),flush=True)
    finally:client.close()


if __name__=='__main__':main()
