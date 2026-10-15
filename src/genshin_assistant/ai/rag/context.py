"""Lossless public evidence factoring and conservative answer history selection."""
import re


def answer_messages(messages, *, explicit_target=False):
    # Keep user constraints (ownership, budget, desired style). Old generated
    # guides are expensive and are not evidence for a newly named character.
    question=messages[-1]['content']
    refers_back=re.search(r'上面|上述|刚才|之前|前面|第[一二三四五六七八九十\d]|这[把套个些]|那[把套个些]|继续|接着|对比|相比|比较|同样|按照|照着|前者|后者|为什么|为啥',question)
    if explicit_target and not refers_back:
        return [row for row in messages if row['role']=='user']
    return messages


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
                if left['source_id']!=right['source_id']:continue
                text=_combined(left['text'],right['text'])
                if text is None:text=_combined(right['text'],left['text'])
                if text is None:continue
                left.update(text=text,sections=list(dict.fromkeys([*left['sections'],*right['sections']])),
                            fetched_at=min(left['fetched_at'],right['fetched_at']))
                rows.pop(j);changed=True;break
            if changed:break
    return rows
