"""Bounded anonymous Bilibili account/live reads and per-conversation public UID targets."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor,TimeoutError
from datetime import datetime,timezone,timedelta
import json,re,threading,time
from urllib.parse import urlsplit
import requests
from genshin_assistant.common.http_deadline import request_timeout,iter_content_until
from genshin_assistant.tools.providers.search import _NoAuth,plain,bilibili_target,exact_bilibili_profile

class BilibiliError(ValueError):pass

def uid_value(value):
    if type(value) is int:value=str(value)
    if not isinstance(value,str) or not re.fullmatch(r'[1-9]\d{0,15}',value):raise BilibiliError('B站 UID 须为 1 到 16 位正整数。')
    return value

def profile_uid(url):
    try:
        p=urlsplit(url)
        if p.scheme not in ('http','https') or p.username or p.password:return ''
        path=p.path if p.hostname=='space.bilibili.com' else p.path[6:] if p.hostname=='m.bilibili.com' and p.path.startswith('/space/') else ''
        return uid_value(path.strip('/')) if path else ''
    except (ValueError,TypeError):return ''

def wants_account(question):return bool(re.search(r'直播|开播|下播|在播|播什么|主播|UP主|up主|投稿|视频|录播|粉丝|个人资料|简介|签名|做什么|干什么|账号|主页',question))

class AccountTargets:
    def __init__(self):self.rows=OrderedDict();self.lock=threading.RLock()
    def put(self,scope,uid,name=''):
        uid=uid_value(uid)
        with self.lock:
            key=(scope.owner,scope.session_id);self.rows[key]=(time.monotonic(),{'uid':uid,'name':name[:80]})
            self.rows.move_to_end(key)
            while len(self.rows)>256:self.rows.popitem(last=False)
    def resolve(self,scope,question):
        link=re.search(r'https?://(?:space\.bilibili\.com/\d+|m\.bilibili\.com/space/\d+)',question)
        if link:return {'uid':profile_uid(link[0]),'name':''}
        if re.search(r'b\s*站|bilibili|哔哩哔哩',question,re.I):
            explicit=re.search(r'UID\s*[:：]?\s*([1-9]\d{0,15})(?!\d)',question,re.I)
            if explicit:return {'uid':explicit[1],'name':''}
        named=bilibili_target(question)
        with self.lock:
            key=(scope.owner,scope.session_id);entry=self.rows.get(key)
            if not entry or time.monotonic()-entry[0]>21600:return None
            target=entry[1]
            if named:return dict(target) if named==target['name'] else None
            if wants_account(question) and (re.match(r'^(?:他|她|TA|ta|这位|这个|该主播|该账号)',question) or target['name'] and target['name'] in question):return dict(target)
        return None
    def remember_search(self,scope,question,rows):
        name=bilibili_target(question)
        matched=[r for r in rows if exact_bilibili_profile(r,name)]
        identities={profile_uid(r['url']) for r in matched};identities.discard('')
        if len(identities)==1:self.put(scope,next(iter(identities)),name)

class BilibiliClient:
    def __init__(self,session_factory=requests.Session):
        self.session_factory=session_factory;self.cache=OrderedDict();self.lock=threading.RLock()
    def _get(self,url,params,deadline,guard):
        guard();remaining=deadline-time.monotonic()
        if remaining<=0:raise BilibiliError('读取 B站资料超时。')
        try:
            with self.session_factory() as session:
                session.headers.clear();session.cookies.clear();session.trust_env=True
                with session.get(url,params=params,headers={'User-Agent':'GenshinAssistant/1.0','Accept':'application/json'},
                                 auth=_NoAuth(),allow_redirects=False,stream=True,timeout=request_timeout(deadline,3,4)) as response:
                    guard()
                    if response.status_code!=200:raise BilibiliError('B站公开接口暂时不可访问。')
                    raw=bytearray()
                    for chunk in iter_content_until(response,16384,deadline,guard):
                        guard();raw.extend(chunk)
                        if len(raw)>512000 or time.monotonic()>deadline:raise BilibiliError('B站资料过大或读取超时。')
            try:body=json.loads(raw)
            except (ValueError,UnicodeError):raise BilibiliError('B站公开接口没有返回有效 JSON。') from None
            if not isinstance(body,dict) or type(body.get('code')) is not int or body.get('code')!=0 or not isinstance(body.get('data'),dict):raise BilibiliError('B站公开资料读取受限或接口暂不可用。')
            guard();return body['data']
        except requests.RequestException:raise BilibiliError('无法连接 B站公开接口。') from None
    def query(self,uid,*,deadline=None,guard=lambda:None):
        uid=uid_value(uid);guard();deadline=min(deadline or time.monotonic()+14,time.monotonic()+14)
        with self.lock:
            entry=self.cache.get(uid)
            if entry and time.monotonic()-entry[0]<60:return json.loads(json.dumps(entry[1],ensure_ascii=False))
        calls={'profile':('https://api.bilibili.com/x/web-interface/card',{'mid':uid}),
               'live':('https://api.live.bilibili.com/room/v1/Room/getRoomInfoOld',{'mid':uid}),
               'videos':('https://api.bilibili.com/x/space/wbi/arc/search',{'mid':uid,'ps':5,'pn':1})}
        pool=ThreadPoolExecutor(3);jobs={name:pool.submit(self._get,url,params,deadline,guard) for name,(url,params) in calls.items()}
        found={};errors={}
        try:
            for name,job in jobs.items():
                try:found[name]=job.result(timeout=max(.001,deadline-time.monotonic()))
                except (BilibiliError,TimeoutError):errors[name]='公开接口未能读取，不能据此认为资料不存在。'
        finally:pool.shutdown(wait=False,cancel_futures=True)
        guard();profile={};live={};videos={'status':'unavailable','items':[]}
        card=(found.get('profile') or {}).get('card') or {}
        if isinstance(card,dict) and str(card.get('mid'))==uid and isinstance(card.get('name'),str):
            profile={'uid':uid,'name':plain(card['name'],80),'signature':plain(card.get('sign') if isinstance(card.get('sign'),str) else '',500)}
            for key in ('follower','archive_count'):
                value=found['profile'].get(key)
                if type(value) is int and value>=0:profile[key]=value
        mapping=found.get('live') or {};room=mapping.get('roomid')
        if type(room) is int and room>0:
            try:
                detail=self._get('https://api.live.bilibili.com/room/v1/Room/get_info',{'room_id':str(room)},deadline,guard)
                canonical=detail.get('room_id')
                if str(detail.get('uid'))!=uid or type(canonical) is not int or canonical<=0:raise BilibiliError('直播间 UID 或房间号未匹配。')
                live={'room_id':canonical,'status':{0:'未开播',1:'直播中',2:'轮播中'}.get(detail.get('live_status'),'未知'),
                      'title':plain(detail.get('title') if isinstance(detail.get('title'),str) else '',200),
                      'category':plain(detail.get('area_name') if isinstance(detail.get('area_name'),str) else '',80),
                      'parent_category':plain(detail.get('parent_area_name') if isinstance(detail.get('parent_area_name'),str) else '',80),
                      'description':plain(detail.get('description') if isinstance(detail.get('description'),str) else '',800),
                      'tags':plain(detail.get('tags') if isinstance(detail.get('tags'),str) else '',200)}
            except BilibiliError:errors['live']='直播间明细未能核对，暂不展示未验证内容。'
        elif 'live' in found:errors['live']='公开接口本次没有返回直播间。'
        listing=(found.get('videos') or {}).get('list') or {};items=listing.get('vlist') if isinstance(listing,dict) else None
        if isinstance(items,list):
            usable=[]
            for item in items[:5]:
                if not isinstance(item,dict) or str(item.get('mid'))!=uid or not isinstance(item.get('title'),str):continue
                bvid=item.get('bvid')
                if not isinstance(bvid,str) or not re.fullmatch(r'BV[0-9A-Za-z]{10}',bvid):continue
                usable.append({'title':plain(item['title'],180),'url':'https://www.bilibili.com/video/'+bvid,
                               'published_timestamp':item.get('created') if type(item.get('created')) is int else None})
            videos={'status':'ok' if usable else 'empty' if not items else 'unverified','items':usable}
        fetched=datetime.now(timezone(timedelta(hours=8))).isoformat()
        result={'status':'ok' if profile or live or videos['items'] else 'failed','uid':uid,'profile':profile,'live':live,
                'recent_videos':videos,'unavailable':errors,'fetched_at':fetched,
                'notice':'直播分区和标题只代表本次查询的当前状态；近期投稿不是完整直播历史，不能据此断言长期直播类型。'}
        rows=[]
        if profile or videos['items']:
            data={'profile':profile,'recent_videos':videos,'unavailable':errors,'fetched_at':fetched}
            rows.append({'title':(profile.get('name') or 'B站账号')+' · 公开账号资料','url':'https://space.bilibili.com/'+uid,
                         'snippet':'已按 UID 核对账号资料与可读取的近期投稿。','content':json.dumps(data,ensure_ascii=False)[:3500]})
        if live:rows.append({'title':(profile.get('name') or 'B站主播')+' · 直播间资料','url':'https://live.bilibili.com/'+str(live['room_id']),
                             'snippet':'当前分区：'+live['category']+'；状态：'+live['status'],
                             'content':json.dumps({'live':live,'uid':uid,'fetched_at':fetched,'notice':result['notice']},ensure_ascii=False)})
        result['results']=rows;guard()
        if rows:
            with self.lock:
                self.cache[uid]=(time.monotonic(),result);self.cache.move_to_end(uid)
                while len(self.cache)>64:self.cache.popitem(last=False)
        return json.loads(json.dumps(result,ensure_ascii=False))
