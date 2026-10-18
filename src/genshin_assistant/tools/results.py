"""Keep structured search evidence usable when model-facing output is bounded."""
import copy,json


def bounded_search_result(value,limit):
    def size(item):return len(json.dumps(item,ensure_ascii=False))
    if size(value)<=limit:return value
    result=copy.deepcopy(value)
    rows=result.get('results',[])
    originals=[row.pop('content','') for row in rows]
    for row in rows:row.pop('content_notice',None)
    result['content_truncated']=True
    result['notice']='资料经过长度压缩；标题和链接保留，摘要或正文可能缩短。只依据实际返回的文字回答。'
    # Preserve all source identities before allocating any article body. Very
    # long URLs are never cut into invented links; omit an entire last row if
    # even the metadata cannot fit, and report that explicitly.
    while rows and size(result)>limit:
        longest=max(rows,key=lambda r:len(r.get('snippet','')))
        snippet=longest.get('snippet','')
        if len(snippet)>32:longest['snippet']=snippet[:len(snippet)//2]
        else:
            rows.pop();originals.pop()
            result['omitted_results']=result.get('omitted_results',0)+1
    if not rows:
        return {'status':'empty','results':[],'notice':'本次结果超出资料预算，未向模型传入可核实来源。'}
    low=0;high=max(map(len,originals),default=0)
    best=copy.deepcopy(result)
    while low<=high:
        middle=(low+high)//2
        candidate=copy.deepcopy(result)
        for row,text in zip(candidate['results'],originals):
            if text and middle:row['content']=text[:middle]
        if size(candidate)<=limit:best=candidate;low=middle+1
        else:high=middle-1
    return best
