"""Synthetic public excerpts only; no real character advice or credentials."""
import hashlib,json,time
from pathlib import Path
from genshin_assistant.ai.rag.build import SECTIONS,digest,template,validate_manifest


def corpus_fixture(directory,release='fixture-1',version='6.0',characters=None):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    plan={'schema_version':1,'characters':['角色甲','角色乙'],'manual_characters':['角色甲'],
          'sample_percent':10,'sample_seed':'fixed-test-seed','min_chars':80,'min_sources':1,'max_source_age_days':180}
    manifest=template(plan,release,version,characters)
    for character in manifest['characters']:
        for section in SECTIONS:
            identity='item-'+str(len(manifest['entries']))
            points={'机制':'技能效果及触发条件。','武器':'推荐武器选择与替代。','圣遗物':'套装、主词条、副词条。','配队':'队伍成员及适用条件限制。','循环':'施放顺序及充能要求。','天赋':'升级优先顺序及等级。'}
            quote=character+'的'+section+'：'+points[section]+('此段是用于离线测试的公开证据片段，保留适用条件、限制、来源分歧和使用顺序。'*4)
            filename=identity+'.txt';raw=quote.encode();(directory/filename).write_bytes(raw)
            manifest['sources'].append({'id':identity,'title':'原神 '+character+' '+section+' 合成测试来源',
                'url':'https://example.org/'+identity,'file':filename,'sha256':hashlib.sha256(raw).hexdigest(),
                'fetched_at':int(time.time())-60,'kind':'public_document'})
            manifest['entries'].append({'id':identity,'character':character,'section':section,'source_id':identity,
                                       'quote':quote,'applicable_versions':[version]})
    path=directory/'manifest.json';save_manifest(path,manifest)
    approve_required(path,plan,manifest)
    return path,plan,manifest


def save_manifest(path,manifest):Path(path).write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')


def approve_required(path,plan,manifest):
    manifest['reviews']={};save_manifest(path,manifest)
    report=validate_manifest(path,plan).report
    for item in report['entries']:
        if item['review_required']:
            manifest['reviews'][item['id']]={'digest':item['review_digest'],'decision':'approve','reviewer':'offline-reviewer',
                'note':'已核对合成来源原文及条件，本记录仅用于离线测试。','reviewed_at':int(time.time())}
    save_manifest(path,manifest)
