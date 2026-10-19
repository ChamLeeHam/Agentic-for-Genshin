"""Bounded text evidence recovery when search results are video directories."""
from urllib.parse import urlsplit


def media_source(source):
    host=(urlsplit(source.get('url','')).hostname or '').removeprefix('www.')
    path=urlsplit(source.get('url','')).path
    return host in ('youtube.com','youtu.be') or host in ('bilibili.com','m.bilibili.com') and path.startswith('/video/')


def needs_text_search(sources):
    # A video description may contain useful words, but repeated video titles
    # cannot substitute for the unread frames, tables or narration.
    return len(sources)>=3 and sum(media_source(s) for s in sources)>=3


def merge_text_sources(sources,additional,limit=5):
    merged={}
    for source in [*sources,*additional]:
        previous=merged.get(source['url'])
        if previous is None or len(source.get('content',''))>len(previous.get('content','')):
            merged[source['url']]=source
    ordered=sorted(merged.values(),key=media_source)
    return [{**s,'id':'S'+str(i)} for i,s in enumerate(ordered[:limit],1)]


def missing_comparison_targets(sources,targets):
    # A passing mention of the other character in a teammate paragraph does
    # not establish that both independent roles have been researched.
    return [name for name in targets if not any(name in s.get('title','') and not media_source(s) for s in sources)]


def merge_comparison_sources(sources,additional,targets):
    all_rows=merge_text_sources(sources,additional,limit=10)
    selected=[]
    for name in targets:
        match=next((s for s in all_rows if name in s.get('title','') and not media_source(s)),None)
        if match and match not in selected:selected.append(match)
    return [{**s,'id':'S'+str(i)} for i,s in enumerate((selected+[s for s in all_rows if s not in selected])[:5],1)]
