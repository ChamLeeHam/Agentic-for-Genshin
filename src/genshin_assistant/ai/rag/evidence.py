"""Reuse foreground evidence references; only public source text enters the corpus."""
import json,re,time
from genshin_assistant.ai.rag.store import GuideChunk,source_name_aliases

OPEN='<rag_evidence>'
CLOSE='</rag_evidence>'
SECTIONS=('武器','圣遗物','配队','天赋','操作','机制')
INDEX_PROMPT='''
回答结束后，追加一个供程序读取的索引块，不能另写一遍攻略正文：
<rag_evidence>{"evidence":[{"section":"武器|圣遗物|配队|天赋|操作|机制","source_id":"S1","paragraph_ids":[1,2]}]}</rag_evidence>
本次资料按 source_id 和 paragraphs 编号。索引仅引用实际存在的段落编号；对应段落必须支持本节结论，保留条件、例外、版本和来源分歧。最多24项，每项最多8个编号。
target_character 非空时程序自动填写主题，每项不要再输出 topic；否则各项增加 topic 字段，必须是来源已有的主题名，不能填用户昵称、问题或聊天内容。
对完整攻略，尽可能覆盖有资料支持的机制、操作、武器、圣遗物、配队、天赋；资料没有的不能补造。没有可复用事实时 evidence 为空。
索引块只含上述字段，不含生成的攻略文字，不含用户信息。不在普通回答中解释索引。
'''


def source_paragraphs(sources):
    payload=[]
    for source in sources:
        text=source['content'][:12000]
        # Bound both prompt IDs and paragraph sizes. Preserve all received text
        # rather than summarising it a second time or deleting qualifications.
        paragraphs=[];buffer=''
        for line in text.splitlines(keepends=True):
            if len(buffer)+len(line)>700 and buffer:
                paragraphs.append(buffer);buffer=''
            while len(line)>900:
                paragraphs.append(line[:900]);line=line[900:]
            buffer+=line
        if buffer:paragraphs.append(buffer)
        payload.append({k:source[k] for k in ('id','title','url')})
        payload[-1]['paragraphs']={str(i):text for i,text in enumerate(paragraphs,1)}
    return payload


def parse_evidence(content,payload,topic,secrets,*,finished=True,known_names=()):
    """Malformed/truncated metadata never discards an otherwise usable answer."""
    if OPEN not in content:
        # A length-limited response can stop inside the opening tag itself.
        for size in range(len(OPEN)-1,4,-1):
            if content.endswith(OPEN[:size]):
                return content[:-size].rstrip(),[],'incomplete_index'
        # A provider may omit the optional index. A known topic and real cited
        # source IDs still permit caching original public text, never the answer.
        if finished and topic:
            cited=set(re.findall(r'\[(S\d+)\]',content));chunks=[]
            for source in payload:
                if source['id'] not in cited:continue
                text='\n'.join(source['paragraphs'].values())
                if len(text)<80 or any(s and s in text for s in secrets):continue
                chunks.append(GuideChunk(topic+' · 机制\n'+text,source['title'],source['url'],int(time.time()),topic,'机制',
                                         aliases=json.dumps(source_name_aliases(source['url'],known_names),ensure_ascii=False),content_kind='source_unindexed'))
            if chunks:return content,chunks,'cited_source_fallback'
        return content,[],'missing_index'
    answer,tail=content.split(OPEN,1)
    if not finished or CLOSE not in tail:return answer.rstrip(),[],'incomplete_index'
    try:
        data=json.loads(tail.split(CLOSE,1)[0].strip())
        if not isinstance(data,dict) or set(data)!={'evidence'}:raise ValueError()
        rows=data['evidence']
        if not isinstance(rows,list) or len(rows)>24:raise ValueError()
        sources={s['id']:s for s in payload};groups={};rejected=0
        for row in rows:
            try:
                if not isinstance(row,dict) or set(row)-{'topic','section','source_id','paragraph_ids'}:raise ValueError()
                name=row.get('topic',topic);section,sid,ids=(row[k] for k in ('section','source_id','paragraph_ids'))
                if not isinstance(name,str) or not 1<=len(name)<=80 or section not in SECTIONS or sid not in sources:raise ValueError()
                if not isinstance(ids,list) or not 1<=len(ids)<=8 or any(type(i) is not int or str(i) not in sources[sid]['paragraphs'] for i in ids):raise ValueError()
                source=sources[sid]
                if topic and name!=topic:raise ValueError()
                if not topic and name.casefold() not in (' '.join(source['paragraphs'].values())+' '+source['title']).casefold():raise ValueError()
                if any(s and s in name for s in secrets):raise ValueError()
                groups.setdefault((name,section,sid),set()).update(ids)
            except (ValueError,KeyError,TypeError):rejected+=1
        chunks=[]
        for (name,section,sid),ids in groups.items():
            source=sources[sid]
            text='\n'.join(source['paragraphs'][str(i)] for i in sorted(ids))
            if len(text.strip())<40 or any(s and s in text for s in secrets):continue
            chunks.append(GuideChunk(name+' · '+section+'\n'+text,source['title'],source['url'],int(time.time()),name,section,
                                     aliases=json.dumps(source_name_aliases(source['url'],known_names),ensure_ascii=False),content_kind='source'))
        return answer.rstrip(),chunks,('validated_partial' if rejected else 'validated') if chunks else ('invalid_index' if rejected else 'no_evidence')
    except (ValueError,KeyError,TypeError):return answer.rstrip(),[],'invalid_index'
