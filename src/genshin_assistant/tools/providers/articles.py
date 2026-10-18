"""Small public article excerpts for search synthesis; no login, images or arbitrary hosts."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor,TimeoutError
from html.parser import HTMLParser
from urllib.parse import urlsplit
import re,threading,time
import requests
from genshin_assistant.common.http_deadline import request_timeout,iter_content_until
from genshin_assistant.tools.providers.search import _NoAuth

CONTENT_LIMIT=3500
MAX_ARTICLES=2

def article_target(url):
    if not isinstance(url,str):return None
    try:
        p=urlsplit(url)
        if p.scheme!='https' or p.username or p.password or p.port not in (None,443) or p.query:return None
        host=p.hostname;path=p.path
        if host in ('www.gamersky.com','gamersky.com') and re.fullmatch(r'/handbook/\d{6}/\d+(?:_\d+)?\.shtml',path):
            return 0,'https://www.gamersky.com'+path
        if host=='genshin-builds.com' and re.fullmatch(r'/(?:cn|en)/character/[A-Za-z0-9_-]+',path):
            return 1,'https://genshin-builds.com'+path
        if host=='game8.co' and re.fullmatch(r'/games/Genshin-Impact/archives/\d+',path):
            return 1,'https://game8.co'+path
        if host=='www.miyoushe.com' and re.fullmatch(r'/ys/article/\d+',path):
            return 2,'https://www.miyoushe.com'+path
    except ValueError:pass
    return None

class ArticleHTML(HTMLParser):
    """Read article/main containers, excluding navigation, scripts and advertisements."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[];self.active=0;self.ignored=0;self.parts=[]
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag in ('img','br','hr','meta','link','input','source','wbr','area','embed','param'):
            if tag in ('br','hr') and self.active and not self.ignored:self.parts.append('\n')
            return
        skip=tag in ('script','style','nav','header','footer','aside','form','noscript','template')
        self.stack.append((tag,skip));self.ignored+=skip
        classes=(attrs.get('class','')+' '+attrs.get('id','')).lower().split()
        if not self.active and not self.ignored and (tag in ('article','main') or any(c in ('mid2l_con','article-content','post-content','archive-style-wrapper') for c in classes)):
            self.active=len(self.stack)
    def handle_endtag(self,tag):
        if self.active and not self.ignored and tag in ('p','div','li','h1','h2','h3','h4','tr'):self.parts.append('\n')
        elif self.active and not self.ignored and tag in ('td','th'):self.parts.append(' | ')
        index=next((i for i in range(len(self.stack)-1,-1,-1) if self.stack[i][0]==tag),None)
        if index is None:return
        removed=self.stack[index:];del self.stack[index:];self.ignored-=sum(skip for _,skip in removed)
        if self.active>len(self.stack):self.active=0
    def handle_data(self,data):
        if self.active and not self.ignored:self.parts.append(data)
    def text(self):
        return '\n'.join(line for line in (re.sub(r'\s+',' ',s).strip() for s in ''.join(self.parts).splitlines()) if line)

class ArticleReader:
    def __init__(self,session_factory=requests.Session):
        self.session_factory=session_factory;self.cache=OrderedDict();self.lock=threading.RLock()
    def read(self,url,deadline,guard):
        guard();target=article_target(url)
        if not target:return ''
        endpoint=target[1]
        with self.lock:
            entry=self.cache.get(endpoint)
            if entry and time.monotonic()-entry[0]<600:
                self.cache.move_to_end(endpoint);return entry[1]
        remaining=deadline-time.monotonic()
        if remaining<=0:return ''
        try:
            with self.session_factory() as session:
                # Keep the user's network routing, while _NoAuth strips website
                # authorization/cookies and overrides any .netrc authentication.
                session.trust_env=True;session.cookies.clear()
                with session.get(endpoint,headers={'User-Agent':'GenshinAssistant/1.0','Accept':'text/html'},
                                 timeout=request_timeout(deadline,2,3),allow_redirects=False,stream=True,auth=_NoAuth()) as response:
                    if response.status_code!=200 or 'text/html' not in response.headers.get('Content-Type','').lower():return ''
                    raw=bytearray()
                    for chunk in iter_content_until(response,1024,deadline,guard):
                        guard();raw.extend(chunk)
                        if len(raw)>1024*1024 or time.monotonic()>deadline:return ''
                    encoding=response.encoding
                    if not encoding or encoding.lower()=='iso-8859-1':encoding='utf-8'
            parser=ArticleHTML();parser.feed(bytes(raw).decode(encoding,errors='replace'));text=parser.text()
            if len(text)<80:return ''
            text=text[:CONTENT_LIMIT]
            with self.lock:
                self.cache[endpoint]=(time.monotonic(),text);self.cache.move_to_end(endpoint)
                while len(self.cache)>32:self.cache.popitem(last=False)
            return text
        except (requests.RequestException,UnicodeError,LookupError):return ''
    def enrich(self,rows,*,deadline,guard,secret='',secrets=()):
        guard();result=[dict(row) for row in rows]
        candidates=sorted((target[0],i) for i,row in enumerate(rows) if not row.get('content') and (target:=article_target(row.get('url'))))[:MAX_ARTICLES]
        if not candidates:return result
        deadline=min(deadline,time.monotonic()+7)
        pool=ThreadPoolExecutor(max_workers=MAX_ARTICLES)
        jobs=[(i,pool.submit(self.read,rows[i]['url'],deadline,guard)) for _,i in candidates]
        try:
            for i,job in jobs:
                try:text=job.result(timeout=max(.001,deadline-time.monotonic()))
                except TimeoutError:continue
                guard()
                if text and not any(key and key in text for key in (secret,*secrets)):
                    result[i]['content']=text
                    result[i]['content_notice']='网页文字节选；图片、视频和后续分页未读取。'
        finally:pool.shutdown(wait=False,cancel_futures=True)
        guard();return result
