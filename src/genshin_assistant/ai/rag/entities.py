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
    words=('武器','圣遗物','配队','天赋','命座','操作','循环')
    terms=[word for word in words if word in question]
    if '专武' in question and '武器' not in terms:terms.append('武器')
    if '配装' in question:terms=list(dict.fromkeys([*terms,'武器','圣遗物']))
    for word,translated in (('weapon','武器'),('artifact','圣遗物'),('team','配队'),('talent','天赋'),('rotation','循环'),('build','养成')):
        if word in question.lower() and translated not in terms:terms.append(translated)
    partners=team_partners(question,topic)
    if same_team_question(question) and '配队' not in terms:terms.append('配队')
    if not terms or re.search(r'怎么玩|怎么用|怎么养|怎么培养|如何培养|玩法',question):
        terms=list(dict.fromkeys([*terms,'武器','圣遗物','配队']))
    qualifiers=list(gameplay_terms(question))
    if '专武' in question and re.search(r'叫什么|名称|名字|哪把',question):qualifiers.append('专武名称')
    qualifiers+=re.findall(r'(?:不带|不用|没有|没抽|缺少)[^，,。；;？?！!\s]{1,16}',question)
    current=['当前版本'] if re.search(r'现在|目前|当前|最新',question) else []
    return '原神 '+topic+' '+' '.join([*partners,*qualifiers,*terms,*current])+' 中文攻略'


def same_team_question(question):
    return bool(re.search(r'同队|同一队|一队|组队|搭配|一起.{0,6}(?:配|组)|(?:和|与|跟).{1,16}配队',question))


def team_partners(question,topic):
    if not same_team_question(question):return []
    # Use public names and the preceding user-named topic, never an AI answer.
    names=explicit_names(question)
    names+=re.findall(r'与([\u4e00-\u9fff]{2,12}?)同队',question)
    return list(dict.fromkeys(name for name in names if name!=topic))


def gameplay_terms(question):
    """Public gameplay qualifiers that must survive query rewriting/cache checks."""
    return tuple(word for word in ('超激化','蔓激化','激化','融化','蒸发','冻结','燃烧','绽放','超绽放','烈绽放',
                 '感电','超载','星扩散','星超导','月感电','月绽放','月结晶','四星','锻造','零命','低命','无盾') if word in question)


def retrieval_text(question,topic,limit):
    """Only exact generic guides share a vector; specific conditions survive."""
    if not topic:return question[:limit]
    names={topic,*[alias for alias,name in catalog().items() if name==topic]}
    compact=re.sub(r'[\s?？。.!！]+','',question).casefold()
    generic=('攻略','养成','养成攻略','培养','培养攻略','怎么玩','怎么用','玩法','guide','build','buildguide')
    if any(compact==(name+suffix).replace(' ','').casefold() for name in names for suffix in generic):
        return ('原神 '+topic+' 攻略')[:limit]
    return ('原神 '+topic+' '+question)[:limit]


def constraint_followup(question):
    return bool(re.match(r'^(?:(?:如果|假如|要是|那么|那)\s*)?(?:我(?:没有|只有|有|不想)|没有|没抽|缺少|不带|不用|不放|能用|换成|改成)',question))


def name_hint(question):
    """Recognise a named request without guessing which character it means."""
    text=re.sub(r'^(?:那么|那麼|请问|請問|我想了解|我想知道|原神\s*)', '', question.strip()).strip()
    if constraint_followup(text):return None
    text=re.split(r'[，,。；;？?]',text,maxsplit=1)[0]
    equipment=re.match(r'([\u4e00-\u9fff]{2,12}?)(?:能用|可以用)(?:[三四五345]星|武器|专武|聖遺物|圣遗物)',text)
    if equipment:return equipment[1]
    partner=re.match(r'([\u4e00-\u9fff]{2,12}?)(?:能|可以|适合|是否能)?(?:和|与|跟).{1,24}(?:同队|配队|组队|搭配|一起)',text)
    if partner:return partner[1] if partner[1] not in ('她','他','它') else None
    match=re.match(r'([\u4e00-\u9fff]{2,12}?)(?:在原神(?:里|中)?|的|\s)*(?:能用|可以用|攻略|养成|培养|怎么玩|怎么养|怎么培养|怎么用|怎么样|怎么配队|如何配队|配队|适合什么队伍|现在适合|没有专武|没专武|无专武|(?:用|带|选)什么(?:武器|圣遗物)|(?:武器|圣遗物|配装|配队|天赋|操作|循环|机制|命座)(?:呢|怎么选|怎么用)?|(?:能|可以|适合|是否能)?(?:和|与|跟)|呢)(?=$|[\s？?！!，,。；;、]|还是|有没有|有什么|该|要|更|能|我|和|与|怎么|如何)',text)
    if not match:return None
    name=re.sub(r'(?:(?:零|[0-6一二三四五六])命|现在|目前|当前|零氪|平民)+$','',match[1])
    if len(name)<2:return None
    if re.search(r'原神|角色|圣遗物|武器|配队|天赋|养成|游戏|操作|循环|机制|命座|充能|伤害|四星|五星|锻造|这个|那个|上面|刚才|之前|我们|你们|还有|然后',name):return None
    return name


@lru_cache(maxsize=512)
def phonetic(name):
    from pypinyin import lazy_pinyin
    return tuple(lazy_pinyin(name))


def spelling_candidate(hint,names):
    if not re.fullmatch(r'[\u4e00-\u9fff]{2,12}',hint):return None
    candidates={canonical for alias,canonical in names.items() if alias!=hint and len(alias)==len(hint)
                and re.fullmatch(r'[\u4e00-\u9fff]+',alias) and phonetic(alias)==phonetic(hint)}
    return next(iter(candidates)) if len(candidates)==1 else None


class CharacterResolver:
    def resolve(self,question,configuration,embedding,store,*,deadline,guard):
        # A named opening request defines the target; later teammate mentions
        # and negated ownership must not replace it.
        pair=re.match(r'^([\u4e00-\u9fff]{2,12}?)(?:与|和|、|vs)([\u4e00-\u9fff]{2,12}?)(?=[，,]|二选一|只能抽|怎么选|哪个|谁|相比|比较)',question,re.I)
        if pair and re.search(r'二选一|只能抽|怎么选|比较|哪个|谁',question) and not same_team_question(question):
            return {'status':'multiple','topics':list(pair.groups()),'query':('原神 '+question+' 抽取比较')[:300],'method':'comparison'}
        hint=name_hint(question) if not descriptive(question) else None
        target=hint or question
        named=explicit_names(target)
        if len(named)==1:return {'status':'resolved','topic':named[0],'query':rewritten(question,named[0]),'method':'name'}
        if len(named)>1:return {'status':'multiple','topics':named}
        learned=store.known_topics(configuration)
        named=explicit_names(target,learned) if isinstance(learned,dict) else []
        if len(named)==1:return {'status':'resolved','topic':named[0],'query':rewritten(question,named[0]),'method':'name'}
        if len(named)>1:return {'status':'multiple','topics':named}
        if not descriptive(question):
            # An unrecognised proper-name build request must not retrieve a
            # different role merely because both documents say "guide".
            unknown=name_hint(question)
            english=re.search(r'^(?:genshin(?: impact)?\s+)?([a-z][a-z -]{1,35}?)\s+(?:build|guide)\b',question,re.I)
            generic=r'原神|角色|圣遗物|武器|配队|天赋|养成|游戏|genshin|character|artifact|weapon|team|beginner|healer|shield'
            hint=unknown or (english[1].strip() if english else None)
            if hint and not re.search(generic,hint,re.I):
                name=hint
                resolved=store.resolve_name_hint(configuration,name)
                if isinstance(resolved,str):return {'status':'resolved','topic':resolved,'query':rewritten(question,resolved),'method':'name'}
                candidate=spelling_candidate(name,{**catalog(),**(learned if isinstance(learned,dict) else {})})
                query=rewritten(question,candidate or name)
                return {'status':'unknown_named','name_hint':name,'query':query,**({'search_candidate':candidate} if candidate else {})}
            return {'status':'none'}
        with store.lock:
            profiles=store.learned_profiles(configuration)
            if not profiles:return {'status':'missing'}
            signature=hashlib.sha256(json.dumps(profiles,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            name=space_name(configuration)+'_entities'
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
