"""Bound raw public text around query matches instead of keeping navigation only."""
import re


def excerpt(text,query,limit=3500):
    if len(text)<=limit:return text
    generic={'原神','genshin','impact','中文攻略','攻略','怎么玩','怎么用','中文','guide','build'}
    facets={'武器','圣遗物','配队','天赋','操作','循环','机制'}
    terms=list(dict.fromkeys(t.casefold() for t in re.findall(r'[\u4e00-\u9fff]{2,12}|[A-Za-z]{3,}',query) if t.casefold() not in generic))
    if not terms:return text[:limit]
    # Complete lines where possible, with bounded windows for giant paragraphs.
    blocks=[];buffer=''
    for line in text.splitlines(keepends=True):
        if buffer and len(buffer)+len(line)>400:blocks.append(buffer);buffer=''
        while len(line)>400:blocks.append(line[:400]);line=line[400:]
        buffer+=line
    if buffer:blocks.append(buffer)
    scores=[sum((1 if term in facets else 10) for term in terms if term in block.casefold()) for block in blocks]
    # If all matches occur in the opening excerpt, retain the original text.
    if not any(score and sum(map(len,blocks[:i]))>=limit for i,score in enumerate(scores)):return text[:limit]
    chosen={0};budget=len(blocks[0])+60
    for i in sorted(range(len(blocks)),key=lambda i:(-scores[i],i)):
        if not scores[i]:break
        window=set(range(max(0,i-1),min(len(blocks),i+2)))
        if not window-chosen:continue
        additional=sum(len(blocks[j]) for j in window-chosen)+20
        if budget+additional>limit:continue
        chosen.update(window);budget+=additional
    pieces=[];previous=-2
    for i in sorted(chosen):
        if pieces and i!=previous+1:pieces.append('\n[中间网页内容省略]\n')
        pieces.append(blocks[i]);previous=i
    return ''.join(pieces)[:limit]
