"""Reuse foreground evidence references; only public source text enters the corpus."""
import json,re,time
from genshin_assistant.ai.rag.store import GuideChunk,source_name_aliases
from genshin_assistant.ai.rag.identity import equipment_data_source
from genshin_assistant.ai.rag.temporal import source_metadata

OPEN='<rag_evidence>'
CLOSE='</rag_evidence>'
SECTIONS=('武器','圣遗物','配队','天赋','操作','机制')
INDEX_PROMPT='''
回答结束后，追加一个供程序读取的索引块，不能另写一遍攻略正文：
<rag_evidence>{"gameplay_available":true,"evidence":[{"section":"武器","source_id":"S1","paragraph_ids":[1,2]}]}</rag_evidence>
section 每项只选一个：武器、圣遗物、配队、天赋、操作、机制；需要多个维度时分别列项。
reference_data=true 的装备字段仅用于核对，不列入角色攻略索引。
本次资料按 source_id 和 paragraphs 编号。索引仅引用实际存在的段落编号；对应段落必须支持本节结论，保留条件、例外、版本和来源分歧。最多24项，每项最多8个编号。
target_character 非空时程序自动填写主题，每项不要再输出 topic；否则各项增加 topic 字段，必须是来源已有的主题名，不能填用户昵称、问题或聊天内容。
对完整攻略，尽可能覆盖有资料支持的机制、操作、武器、圣遗物、配队、天赋；资料没有的不能补造。没有可复用事实时 evidence 为空。
索引块只含上述字段，不含生成的攻略文字，不含用户信息。不在普通回答中解释索引。
gameplay_available 表示本次来源是否提供已实装角色玩法依据。剧情身份、爆料、预测及未实装玩法推测不属于攻略证据；没有已实装玩法依据时该字段为 false 且 evidence 为空。
'''


def source_paragraphs(sources):
    payload=[]
    for source in sources:
        text=source['content'][:12000]
        # Bound both prompt IDs and paragraph sizes. Preserve all received text
        # rather than summarising it a second time or deleting qualifications.
        paragraphs=[];buffer=''
        for line in re.split(r'(?<=[。！？!?；;\n])',text):
            if len(buffer)+len(line)>240 and buffer:
                paragraphs.append(buffer);buffer=''
            while len(line)>400:
                paragraphs.append(line[:400]);line=line[400:]
            buffer+=line
        if buffer:paragraphs.append(buffer)
        payload.append({k:source[k] for k in ('id','title','url')})
        if source.get('reference_data') or equipment_data_source(source):payload[-1]['reference_data']=True
        payload[-1].update(source_metadata(source))
        declared=sorted(set(a or b for a,b in re.findall(r'(?:\bV|版本\s*)(\d{1,2}\.\d{1,2})(?!\d)|(\d{1,2}\.\d{1,2})\s*版本',source['title'],re.I)))
        payload[-1]['source_declared_versions']=declared
        payload[-1]['version_notice']='来源标题声明的版本仅是作者声称，适用范围、核验时间和实装状态未独立核验；有声明时按原版本注明，不要称未标注版本，禁止从抓取时间推断。'
        payload[-1]['paragraphs']={str(i):text for i,text in enumerate(paragraphs,1)}
    return payload


def declines_gameplay(content):
    opening=content.split(OPEN,1)[0][:500]
    return bool(re.search(r'(?:无法|不能|没法|无从|暂不)(?:给出|提供|推荐|确定|制定|构建|作为可(?:操作|玩)角色).{0,20}(?:配队|阵容)|'
                          r'(?:没有|未提供|缺乏|缺少|尚无).{0,45}(?:可操作|可玩|已实装|配队依据|配队方案|技能.{0,6}资料)',opening))


def index_object(raw):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('duplicate index field')
            result[key]=value
        return result
    try:return json.loads(raw,object_pairs_hook=unique),False
    except json.JSONDecodeError:
        # A complete response can have a broken outer brace or one broken row.
        # Recover only independently valid JSON objects under an explicit true
        # header. Never synthesize a field, source ID, paragraph or closing tag.
        header=re.match(r'^\s*\{\s*"gameplay_available"\s*:\s*(true|false)\s*,\s*"evidence"\s*:\s*\[',raw)
        if not header or len(re.findall(r'"gameplay_available"\s*:',raw))!=1:raise ValueError('invalid index header')
        if header[1]=='false':return {'gameplay_available':False,'evidence':[]},True
        fragments=re.findall(r'\{[^{}]{1,2048}\}',raw[header.end():])
        if not 1<=len(fragments)<=24:raise ValueError('invalid recovered index size')
        rows=[]
        for fragment in fragments:
            try:rows.append(json.loads(fragment,object_pairs_hook=unique))
            except json.JSONDecodeError:continue
        if not rows:raise ValueError('no complete index rows')
        return {'gameplay_available':True,'evidence':rows},True


def parse_evidence(content,payload,topic,secrets,*,finished=True,known_names=(),allow_source_fallback=False):
    """Malformed/truncated metadata never discards an otherwise usable answer."""
    if declines_gameplay(content):return content.split(OPEN,1)[0].rstrip(),[],'no_gameplay'
    if OPEN not in content:
        # A length-limited response can stop inside the opening tag itself.
        for size in range(len(OPEN)-1,4,-1):
            if content.endswith(OPEN[:size]):
                return content[:-size].rstrip(),[],'incomplete_index'
        # A provider may omit the optional index. A known topic and real cited
        # source IDs still permit caching original public text, never the answer.
        if finished and topic and allow_source_fallback:
            cited=set(re.findall(r'\[(S\d+)(?:-\d+)?\]',content));chunks=[]
            for source in payload:
                if source['id'] not in cited or source.get('reference_data'):continue
                text='\n'.join(source['paragraphs'].values())
                if len(text)<80 or any(s and s in text for s in secrets):continue
                sections=[section for section in SECTIONS if section in text] or ['机制']
                for section in sections:
                    chunks.append(GuideChunk(topic+' · '+section+'\n'+text,source['title'],source['url'],int(time.time()),topic,section,
                                             aliases=json.dumps(source_name_aliases(source['url'],known_names),ensure_ascii=False),content_kind='source_unindexed',**source_metadata(source)))
            if chunks:return content,chunks,'cited_source_fallback'
        return content,[],'missing_index'
    answer,tail=content.split(OPEN,1)
    if not finished or CLOSE not in tail:return answer.rstrip(),[],'incomplete_index'
    try:
        data,recovered=index_object(tail.split(CLOSE,1)[0].strip())
        if not isinstance(data,dict) or 'evidence' not in data or set(data)-{'evidence','gameplay_available'}:raise ValueError()
        if 'gameplay_available' in data and type(data['gameplay_available']) is not bool:raise ValueError()
        if data.get('gameplay_available') is False:return answer.rstrip(),[],'no_gameplay'
        rows=data['evidence']
        if not isinstance(rows,list) or len(rows)>24:raise ValueError()
        sources={s['id']:s for s in payload};groups={};rejected=0;normalized=False
        for row in rows:
            try:
                if not isinstance(row,dict) or set(row)-{'topic','section','source_id','paragraph_ids'}:raise ValueError()
                name=row.get('topic',topic);section,sid,ids=(row[k] for k in ('section','source_id','paragraph_ids'))
                sections=section.split('|') if isinstance(section,str) else []
                if not isinstance(name,str) or not 1<=len(name)<=80 or not 1<=len(sections)<=len(SECTIONS) or any(s not in SECTIONS for s in sections) or sid not in sources:raise ValueError()
                if not isinstance(ids,list) or not 1<=len(ids)<=8 or any(type(i) is not int or str(i) not in sources[sid]['paragraphs'] for i in ids):raise ValueError()
                source=sources[sid]
                if source.get('reference_data'):continue
                if topic and name!=topic:raise ValueError()
                if not topic and name.casefold() not in (' '.join(source['paragraphs'].values())+' '+source['title']).casefold():raise ValueError()
                if any(s and s in name for s in secrets):raise ValueError()
                for section in sections:groups.setdefault((name,section,sid),set()).update(ids)
                normalized=normalized or len(sections)>1
            except (ValueError,KeyError,TypeError):rejected+=1
        chunks=[]
        for (name,section,sid),ids in groups.items():
            source=sources[sid]
            # A selected effect can start just after its weapon/header name,
            # or end just before a restriction. Keep one original paragraph on
            # either side instead of attaching an orphan effect to the next item.
            ids={neighbor for i in ids for neighbor in (i-1,i,i+1) if str(neighbor) in source['paragraphs']}
            text='\n'.join(source['paragraphs'][str(i)] for i in sorted(ids))
            if len(text.strip())<40 or any(s and s in text for s in secrets):continue
            chunks.append(GuideChunk(name+' · '+section+'\n'+text,source['title'],source['url'],int(time.time()),name,section,
                                     aliases=json.dumps(source_name_aliases(source['url'],known_names),ensure_ascii=False),content_kind='source',**source_metadata(source)))
        return answer.rstrip(),chunks,('validated_recovered' if recovered else 'validated_partial' if rejected else 'validated_normalized' if normalized else 'validated') if chunks else ('invalid_index' if rejected else 'no_evidence')
    except (ValueError,KeyError,TypeError):return answer.rstrip(),[],'invalid_index'
