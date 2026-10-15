"""Character identity candidates from sourced corpus quotes; no built-in descriptions."""
import hashlib,json,re
from functools import lru_cache
from genshin_assistant.common.paths import ASSETS
from genshin_assistant.ai.rag.store import space_name


@lru_cache(maxsize=1)
def catalog():
    aliases=json.loads((ASSETS/'search-character-aliases.json').read_text(encoding='utf-8'))['aliases']
    names={name:name for name in aliases}
    names.update({alias:name for name,alias in aliases.items() if len(alias)>1})
    return names


def explicit_names(question, names=None):
    found=set()
    for alias,name in sorted((catalog() if names is None else names).items(),key=lambda item:len(item[0]),reverse=True):
        if len(alias)==1:match=re.search(r'(?:^|[\s，、])'+re.escape(alias)+r'(?:$|[的怎么如何配队，、\s])',question)
        elif re.search(r'[A-Za-z]',alias):match=re.search(r'(?<![A-Za-z])'+re.escape(alias)+r'(?![A-Za-z])',question,re.I)
        else:match=alias in question
        if match:found.add(name)
    return sorted(found)


def descriptive(question):
    appearance=bool(re.search(r'衣服|发色|头发|外观|穿|戴|服装|袜|hair|wear|outfit|appearance|dressed',question,re.I))
    role=bool(re.search(r'角色|character',question,re.I))
    gameplay=bool(re.search(r'怎么用|怎么玩|怎么养|配队|攻略|养成|武器|圣遗物|build|play|team|guide',question,re.I))
    return appearance and (role or gameplay) or bool(re.search(r'角色(?:怎么用|怎么玩|怎么养)',question))


def rewritten(question,topic):
    words=('武器','圣遗物','配队','天赋','命座','操作','循环','怎么用','怎么玩','养成')
    terms=[word for word in words if word in question]
    for word,translated in (('weapon','武器'),('artifact','圣遗物'),('team','配队'),('talent','天赋'),('rotation','循环'),('build','养成')):
        if word in question.lower() and translated not in terms:terms.append(translated)
    return '原神 '+topic+' 中文攻略 '+' '.join(terms)


def retrieval_text(question,topic,limit):
    """Only exact generic guides share a vector; specific conditions survive."""
    if not topic:return question[:limit]
    names={topic,*[alias for alias,name in catalog().items() if name==topic]}
    compact=re.sub(r'[\s?？。.!！]+','',question).casefold()
    generic=('攻略','养成','养成攻略','培养','培养攻略','怎么玩','怎么用','玩法','guide','build','buildguide')
    if any(compact==(name+suffix).replace(' ','').casefold() for name in names for suffix in generic):
        return ('原神 '+topic+' 攻略')[:limit]
    return ('原神 '+topic+' '+question)[:limit]


class CharacterResolver:
    def resolve(self,question,configuration,embedding,store,*,deadline,guard):
        named=explicit_names(question)
        if len(named)==1:return {'status':'resolved','topic':named[0],'query':rewritten(question,named[0]),'method':'name'}
        if len(named)>1:return {'status':'multiple','topics':named}
        learned=store.known_topics(configuration)
        named=explicit_names(question,learned) if isinstance(learned,dict) else []
        if len(named)==1:return {'status':'resolved','topic':named[0],'query':rewritten(question,named[0]),'method':'name'}
        if len(named)>1:return {'status':'multiple','topics':named}
        if not descriptive(question):
            # An unrecognised proper-name build request must not retrieve a
            # different role merely because both documents say "guide".
            unknown=re.search(r'^([\u4e00-\u9fff]{2,12})(?:攻略|怎么玩|怎么培养)',question.strip())
            english=re.search(r'^(?:genshin(?: impact)?\s+)?([a-z][a-z -]{1,35}?)\s+(?:build|guide)\b',question,re.I)
            generic=r'原神|角色|圣遗物|武器|配队|天赋|养成|游戏|genshin|character|artifact|weapon|team|beginner|healer|shield'
            hint=(unknown or english)
            if hint and not re.search(generic,hint[1],re.I):
                name=hint[1].strip()
                resolved=store.resolve_name_hint(configuration,name)
                if isinstance(resolved,str):return {'status':'resolved','topic':resolved,'query':rewritten(question,resolved),'method':'name'}
                query=rewritten(question,name)
                return {'status':'unknown_named','name_hint':name,'query':query}
            return {'status':'none'}
        profiles=store.learned_profiles(configuration)
        if not profiles:return {'status':'missing'}
        signature=hashlib.sha256(json.dumps(profiles,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        name=space_name(configuration)+'_entities'
        with store.lock:
            store.collection(configuration)
            collection=store.client.get_or_create_collection(name=name,embedding_function=None,configuration={'hnsw':{'space':'cosine'}})
            if (collection.metadata or {}).get('catalog')!=signature:
                existing=collection.get(include=['documents'])
                documents=dict(zip(existing['ids'],existing['documents']))
                changed=[p for p in profiles if documents.get(p['name'])!=p['description']]
                if changed:
                    texts=[p['description'] for p in changed];vectors=[]
                    for start in range(0,len(texts),32):vectors.extend(embedding.embed(texts[start:start+32],deadline=deadline,guard=guard))
                    guard()
                    collection.upsert(ids=[p['name'] for p in changed],documents=texts,embeddings=vectors,
                                      metadatas=[{'name':p['name'],'source':p['source']} for p in changed])
                old=collection.get(include=[])['ids'];remove=[i for i in old if i not in {p['name'] for p in profiles}]
                if remove:collection.delete(ids=remove)
                collection.modify(metadata={'catalog':signature})
        vector=embedding.embed([question[:400]],deadline=deadline,guard=guard,query=True)[0]
        with store.lock:result=collection.query(query_embeddings=[vector],n_results=min(5,len(profiles)),include=['metadatas','distances'])
        by_name={p['name']:p for p in profiles}
        candidates=[]
        for meta,distance in zip(result['metadatas'][0],result['distances'][0]):
            if 1-distance<configuration['threshold']:continue
            profile=by_name[meta['name']]
            candidates.append({'topic':profile['name'],'quote':profile.get('quote',profile['description']),
                               'url':profile['url'],'score':1-distance})
        # A vector score is only a candidate. The current model must check the
        # actual quoted facts rather than guessing the role from its own memory.
        return {'status':'candidates','candidates':candidates} if candidates else {'status':'missing'}
