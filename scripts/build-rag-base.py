#!/usr/bin/env python3
"""Build/validate versioned base guides offline; never fetch or classify sources."""
import argparse,hashlib,json,sys,time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from genshin_assistant.ai.rag.build import BaseBuilder,corpus_status,digest,load_json,load_plan,template,validate_manifest,SECTIONS


def write_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as output:json.dump(value,output,ensure_ascii=False,indent=2);output.write('\n')


def configuration(path):
    from genshin_assistant.ai.rag.config import validated
    from genshin_assistant.ai.client import base_url,model_name
    return validated(load_json(path) if path else {},{},base_url,model_name)


def export_candidates(store,config,plan,args):
    output=args.output_dir
    output.mkdir(parents=True,exist_ok=False)
    collection=store.collection(config)
    rows=collection.get(where={'review_status':{'$in':['pending','legacy'] if args.include_legacy else ['pending']}},include=['documents','metadatas'])
    scope=args.characters or plan['characters'];manifest=template(plan,args.release_id,args.game_version,scope)
    groups={};excluded=set()
    for text,meta in zip(rows['documents'],rows['metadatas']):
        section='循环' if meta['section']=='操作' else meta['section']
        if meta['topic'] not in scope or section not in SECTIONS:excluded.add(meta['topic']);continue
        groups.setdefault((meta['topic'],section,meta['url']),[]).append((text,meta))
    for index,((character,section,url),parts) in enumerate(sorted(groups.items())):
        parts.sort(key=lambda p:p[1].get('chunk_index',0));first=parts[0][1]
        raw=all(meta.get('content_kind') in ('source','source_unindexed') for _,meta in parts)
        text=('' if raw else '\n').join(text for text,_ in parts)
        storage_section='操作' if section=='循环' else section
        text=text.removeprefix(character+' · '+storage_section+'\n')
        sid=f'source-{index}';filename=f'sources/{sid}.txt';snapshot=output/filename;snapshot.parent.mkdir(exist_ok=True)
        snapshot.write_text(text,encoding='utf-8');checksum=hashlib.sha256(snapshot.read_bytes()).hexdigest()
        manifest['sources'].append({'id':sid,'title':first['title'],'url':url,'file':filename,'sha256':checksum,
            'source_published_at':min(meta.get('source_published_at',0) for _,meta in parts),
            'source_updated_at':min(meta.get('source_updated_at',0) for _,meta in parts),
            'fetched_at':min(meta['fetched_at'] for _,meta in parts),'kind':'public_excerpt' if raw else 'derived_summary'})
        manifest['entries'].append({'id':f'entry-{index}','character':character,'section':section,'source_id':sid,
                                    'quote':text,'applicable_versions':[]})
    # Version is deliberately unknown for runtime discoveries. Export never
    # asserts that a fetch timestamp proves applicability or human approval.
    write_json(output/'manifest.json',manifest)
    return {'exported_entries':len(manifest['entries']),'excluded_topics':sorted(excluded),'requires_version_confirmation':True}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    for command in ('template','validate','publish','status','activate','retire','export-candidates','record-version-event'):
        cmd=sub.add_parser(command)
        cmd.add_argument('--plan',type=Path)
        if command in ('template','export-candidates'):
            cmd.add_argument('--release-id',required=True);cmd.add_argument('--game-version',required=True)
            cmd.add_argument('--characters',nargs='+')
        if command=='template':cmd.add_argument('--output',type=Path,required=True)
        if command in ('validate','publish'):
            cmd.add_argument('--manifest',type=Path,required=True);cmd.add_argument('--report',type=Path,required=True)
        if command in ('publish','status','activate','retire','export-candidates','record-version-event'):
            cmd.add_argument('--data-dir',type=Path,required=True);cmd.add_argument('--embedding-config',type=Path)
        if command in ('activate','retire'):cmd.add_argument('--release-id',required=True)
        if command=='record-version-event':
            cmd.add_argument('--game-version',required=True)
            cmd.add_argument('--kind',required=True,choices=('equipment_added','teammate_added','mechanics_changed'))
            cmd.add_argument('--entities',required=True,nargs='+')
        if command=='export-candidates':
            cmd.add_argument('--output-dir',type=Path,required=True);cmd.add_argument('--include-legacy',action='store_true')
    args=parser.parse_args(argv);store=None
    try:
        plan=load_plan(args.plan)
        if args.command=='template':
            manifest=template(plan,args.release_id,args.game_version,args.characters)
            if not set(manifest['characters'])<=set(plan['characters']):raise ValueError('角色不在覆盖策略中。')
            write_json(args.output,manifest);print(json.dumps({'template':str(args.output),'target_cells':len(manifest['characters'])*6}));return 0
        if args.command in ('validate','publish'):
            build=validate_manifest(args.manifest,plan)
            write_json(args.report,build.report)
            if not build.report['valid']:
                print(json.dumps({'valid':False,'errors':len(build.report['errors']),'report':str(args.report)}));return 2
            if args.command=='validate':
                print(json.dumps({'valid':True,'covered_cells':build.report['covered_cells']}));return 0
        from genshin_assistant.ai.rag.postgres import PostgreSQLGuides
        config=configuration(args.embedding_config)
        store=PostgreSQLGuides(args.data_dir/'知识库'/'postgres')
        if args.command=='status':result=corpus_status(store,config,plan)
        elif args.command=='record-version-event':result=store.record_version_event(config,game_version=args.game_version,kind=args.kind,entities=args.entities)
        elif args.command=='export-candidates':result=export_candidates(store,config,plan,args)
        else:
            from genshin_assistant.tools.providers.local_embeddings import LocalEmbeddings
            from genshin_assistant.tools.providers.embeddings import APIEmbeddings
            embedding=LocalEmbeddings(store.directory.parent/'embedding',device=config['device']) if config['provider']=='local' else APIEmbeddings(config)
            builder=BaseBuilder(store,config,embedding)
            result=builder.publish(build) if args.command=='publish' else builder.activate(args.release_id) if args.command=='activate' else builder.retire(args.release_id)
        print(json.dumps(result,ensure_ascii=False));return 0
    except (ValueError,TypeError,KeyError,OSError) as exc:
        # No connection dictionaries, credentials, source contents or provider
        # exceptions are echoed by this maintenance entry point.
        print('基础库操作未完成：请检查清单、门禁报告、数据库和本地模型。',file=sys.stderr);return 1
    finally:
        if store is not None:store.close()


if __name__=='__main__':raise SystemExit(main())
