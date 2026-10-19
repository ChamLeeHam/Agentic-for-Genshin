#!/usr/bin/env python3
"""Opt-in real API check using saved settings and an isolated, disposable corpus.

No example roles or identity mappings are built into this command. Supply a JSON
array of strings or {"label": ..., "question": ...} objects via --cases.
"""
import argparse,json,sys,time,re,uuid
from urllib.parse import urlsplit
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
    if not isinstance(cases,list) or not 1<=len(cases)<=32:raise SystemExit('Supply 1–32 explicit test questions.')
    for case in cases:
        if isinstance(case,str):continue
        if not isinstance(case,dict) or not isinstance(case.get('question'),str) or set(case)-{'label','question','web','session'}:
            raise SystemExit('Cases accept question, label, web and an optional conversation session only.')
        if 'session' in case and (not isinstance(case['session'],str) or not case['session']):raise SystemExit('Session must be a nonempty label.')
    if args.output.exists():raise SystemExit('Use a fresh output directory to keep the initial corpus empty.')
    loaded=LLMClient(args.settings_data)
    try:
        if loaded.restore_error or not loaded.config['api_key']:raise SystemExit('Saved model settings could not be loaded.')
        settings={**loaded.config,'remember':False,'rag':{**loaded.config['rag'],'enabled':True,'provider':'local','device':'auto'}}
    finally:loaded.close()
    args.output.mkdir(parents=True)
    if args.seed_data:
        from genshin_assistant.ai.rag.postgres import PostgreSQLGuides
        from importlib.util import spec_from_file_location,module_from_spec
        spec=spec_from_file_location('rag_migration',ROOT/'scripts'/'migrate-rag-postgres.py')
        migration=module_from_spec(spec);spec.loader.exec_module(migration)
        source=PostgreSQLGuides(args.seed_data/'知识库'/'postgres')
        target=PostgreSQLGuides(args.output/'data'/'知识库'/'postgres')
        try:
            source._open();migration.copy_collections(source.client,target)
        finally:source.close();target.close()
    client=LLMClient(args.output/'data')
    completions=[];queries=[];source_reads=[];model_calls=[]
    original_completion=client._agent_completion
    def capture_completion(*values,**kwargs):
        config=values[3];task=kwargs['task'];images=values[4]
        entry={'task':task.value,'model':config['model'],'host':urlsplit(config['base_url']).hostname,
               'images':images,'tools':bool(values[1]),'input_chars':sum(len(str(r.get('content',''))) for r in values[0])}
        started=time.monotonic();model_calls.append(entry)
        try:
            result=original_completion(*values,**kwargs)
            message=result.get('message',{})
            if isinstance(message.get('content'),str):completions.append(message['content'])
            entry.update(status='ok',finish_reason=result.get('finish_reason'),usage=result.get('_usage'))
            return result
        except Exception as exc:
            entry.update(status='failed',failure_category=getattr(exc,'failure_category','unknown'))
            raise
        finally:entry['wall_ms']=round((time.monotonic()-started)*1000)
    client._agent_completion=capture_completion
    original_search=client.agent.search.search
    def capture_search(query,*values,**kwargs):
        queries.append(query)
        return original_search(query,*values,**kwargs)
    client.agent.search.search=capture_search
    original_read=client.agent.reader.enrich
    def capture_read(*values,**kwargs):
        result=original_read(*values,**kwargs)
        source_reads.extend(result)
        return result
    client.agent.reader.enrich=capture_read
    report={'model':settings['model'],'initial_corpus':'copied prior real-API corpus' if args.seed_data else 'empty',
            'rag_settings':{k:settings['rag'][k] for k in ('provider','model','device','threshold','top_k','max_age_days')},
            'multi_agent_enabled':settings['multi_agent_enabled'],'intent_provider':settings['intent_provider'],
            'jev_model':settings['jev_model'],'cases':[]}
    sessions={};histories={}
    try:
        client.configure(settings)
        for index,case in enumerate(cases,1):
            case={'question':case} if isinstance(case,str) else case
            question=case['question'];label=case.get('label',str(index))
            session=case.get('session');history=histories.get(session,[]) if session else []
            session_id=sessions.setdefault(session,uuid.uuid4().hex) if session else uuid.uuid4().hex
            messages=[*history,{'role':'user','content':question}]
            print(json.dumps({'event':'starting','index':index,'label':label},ensure_ascii=False),flush=True)
            before=client.knowledge.writer.snapshot();started=time.monotonic()
            completions.clear();queries.clear();source_reads.clear();model_calls.clear()
            preview_times=[]
            def progress(value):
                if isinstance(value,dict) and value.get('type')=='answer_preview':
                    assert '<rag_evidence>' not in value['text']
                    preview_times.append(round((time.monotonic()-started)*1000,2))
                    if len(preview_times)==1:print(json.dumps({'event':'first_preview','index':index,'elapsed_ms':preview_times[0]}),flush=True)
            try:
                result=client.chat(messages,session_id=session_id,web=case.get('web'),emit=progress)
                elapsed=round((time.monotonic()-started)*1000)
                row={'label':label,'question':question,'session':session,'history_messages':len(history),'wall_ms':elapsed,**result}
                if session and result.get('commit_allowed'):
                    histories[session]=[*messages,{'role':'assistant','content':result['text']}][-10:]
                traces=client.runs()['requests']['recent']
                trace=next((t for t in traces if t.get('request_id')==result.get('request_id')),None)
                if trace:
                    row['request_timing']=trace.get('timing',trace.get('timings'))
                    row['request_trace']=trace
                row['answer_chars']=len(result['text'])
                row['preview']={'first_ms':preview_times[0] if preview_times else None,'updates':len(preview_times)}
                row['cited_source_ids']=sorted(set(re.findall(r'\[(S\d+)\]',result['text'])))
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
                row['background']['local_processing']=after.get('last_job') if after.get('completed_jobs',0)>before.get('completed_jobs',0) else None
                row['corpus_topics']=sorted(set(client.knowledge.store.known_topics(client.config['rag']).values()))
                corpus=client.knowledge.store.collection(client.config['rag']).get(include=['documents','metadatas'],limit=300)
                row['corpus_evidence']=[{'topic':meta['topic'],'aliases':json.loads(meta.get('aliases','[]')),
                                         'identity_quote':meta.get('identity_quote',''),'section':meta['section'],'content_kind':meta.get('content_kind','summary'),
                                         'url':meta['url'],'excerpt':text[:4096]}
                                        for text,meta in zip(corpus['documents'],corpus['metadatas'])]
            except Exception as exc:
                row={'label':label,'question':question,'error':client.redact(str(exc)),'wall_ms':round((time.monotonic()-started)*1000)}
                print(json.dumps({'event':'failed','index':index,'error':row['error']},ensure_ascii=False),flush=True)
            report['cases'].append(row)
            row['model_completions']=list(completions);row['search_queries']=list(queries)
            row['public_source_reads']=list(source_reads)
            row['actual_model_calls']=list(model_calls)
            row['text_only']=all(c['images']==0 for c in model_calls)
            row['jev_task_isolation']=all(c['task']=='route_classification' for c in model_calls if c['model']==settings['jev_model'])
            report['runtime']=client.rag_status().get('local_runtime')
            (args.output/'report.json').write_text(client.redact(json.dumps(report,ensure_ascii=False,indent=2)))
        print(json.dumps({'event':'finished','report':str(args.output/'report.json')},ensure_ascii=False),flush=True)
    finally:client.close()


if __name__=='__main__':main()
