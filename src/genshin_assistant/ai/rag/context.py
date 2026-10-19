"""Lossless public evidence factoring and conservative answer history selection."""
import re
from genshin_assistant.ai.rag.temporal import FIELDS


def source_references(text,sources):
    """Canonicalize source/paragraph labels against this response's sources."""
    valid={r['id'] for r in sources if 'id' in r}
    if not valid:return text
    def replace(match):
        names=list(dict.fromkeys(re.findall(r'S\d+',match[0])))
        return ''.join('['+name+']' for name in names if name in valid)
    return re.sub(r'\[(?:[SC]\d+)(?:\s*[,，-]\s*(?:[SC])?\d+)*\]',replace,text)


def requested_rarity_headings(text,question):
    # A generic alternatives heading must not classify a mixed list as all
    # four-star weapons while the body correctly identifies a three-star item.
    if re.search(r'[一二三四五六123456]星|星级',question):return text
    return re.sub(r'(?m)^((?:#{1,6}\s*|\*\*)?)[三四五345]星(?=[^\n。！？]{0,24}(?:替代|选择|武器|推荐))',r'\1',text)


def answer_messages(messages, *, explicit_target=False, current_question=None):
    # Keep user constraints (ownership, budget, desired style). Old generated
    # guides are expensive and are not evidence for a newly named character.
    question=messages[-1]['content']
    refers_back=re.search(r'上面|上述|刚才|之前|前面|第[一二三四五六七八九十\d]|这[把套个些]|那[把套个些]|继续|接着|对比|相比|比较|同样|按照|照着|前者|后者|为什么|为啥',question)
    if explicit_target and not refers_back:
        if current_question is not None:
            from genshin_assistant.ai.rag.entities import constraint_followup
            # The resolved question already carries target and gameplay flow.
            # Keep prior ownership/budget constraints, not past user tasks that
            # can cause the answer to repeat an obsolete team question.
            rows=[]
            for row in messages[:-1]:
                if row['role']!='user':continue
                clauses=re.split(r'[，,。；;？?\n]',row['content'])
                constraints=[c.strip() for c in clauses if constraint_followup(c.strip()) or re.match(r'^(?:预算|只考虑|仅考虑|零命|低命|四星|没专武)',c.strip())]
                if constraints:rows.append({'role':'user','content':'；'.join(constraints)})
            return [*rows,{'role':'user','content':current_question}]
        return [row for row in messages if row['role']=='user']
    rows=[]
    for row in messages:
        if row['role']=='assistant':
            body=re.split(r'\n+(?:#{1,6}\s*)?参考来源[：:]\s*\n',row['content'],maxsplit=1)[0]
            body=re.sub(r'\[S\d+(?:-\d+)?\]','',body).rstrip()
            rows.append({**row,'content':body})
        else:rows.append(row)
    return rows


def _combined(first, second):
    if second in first:return first
    if first in second:return second
    # Only join an exact suffix/prefix of complete paragraphs. Each original
    # passage remains contiguous and in order, including repeated conditions.
    left=first.split('\n');right=second.split('\n')
    for size in range(min(len(left),len(right)),0,-1):
        if left[-size:]==right[:size] and any(left[-size:]):
            return '\n'.join(left+right[size:])
    return None


def compact_evidence(evidence):
    """Merge contained/overlapping public passages without deleting any facts.

    Distinct sources and disjoint passages remain separate. No semantic summary,
    sentence truncation or condition filtering is used. In every merge both
    input texts survive verbatim as contiguous substrings of the merged text.
    """
    rows=[{**row,'sections':list(row['sections'])} for row in evidence]
    changed=True
    while changed:
        changed=False
        for i,left in enumerate(rows):
            for j in range(i+1,len(rows)):
                right=rows[j]
                if left['source_id']!=right['source_id'] or any(left.get(k)!=right.get(k) for k in (*FIELDS,'applicable_version','release_id','review_status')):continue
                text=_combined(left['text'],right['text'])
                if text is None:text=_combined(right['text'],left['text'])
                if text is None:continue
                left.update(text=text,sections=list(dict.fromkeys([*left['sections'],*right['sections']])),
                            fetched_at=min(left['fetched_at'],right['fetched_at']))
                rows.pop(j);changed=True;break
            if changed:break
    return rows
