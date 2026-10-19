"""Bounded public item-data enrichment, independent of chat/search credentials."""
from concurrent.futures import ThreadPoolExecutor,TimeoutError
from pathlib import Path
import json,os,re,threading,time
from urllib.parse import urlencode
import requests
from genshin_assistant.common.http_deadline import request_timeout,iter_content_until
from genshin_assistant.tools.providers.search import _NoAuth
from genshin_assistant.ai.context import AgentError

BASE='https://genshin-db-api.vercel.app/api/v5/'
FOLDERS={'武器':'weapons','圣遗物':'artifacts'}


def rarity_conflicts(sources,names,rarity):
    result=[]
    for source in sources:
        group=None;found=False
        for line in source.get('content',source.get('text','')).splitlines():
            heading=re.fullmatch(r'[*#\s]*(?:推荐|推薦|其他|替代)?([三四五345])星(?:武器|法器|选择|選擇|替代|推荐|推薦|则可以选|則可以選|可选|可選|实用|實用|：|:|[*#\s])*',line)
            if heading:group={'三':3,'四':4,'五':5,'3':3,'4':4,'5':5}[heading[1]]
            elif len(line)<60 and (re.search(r'圣遗物|聖遺物|配队|配隊|天赋|天賦|命座',line) or re.search(r'[三四五345]星',line)):group=None
            if group is not None and group!=rarity and any(n in line for n in names):found=True;break
        if found:result.append({'来源':source.get('url') or source.get('title',''),'来源分组星级':group,'数据星级':rarity})
        if len(result)>=6:break
    return result


class EquipmentReferences:
    def __init__(self,directory,session_factory=requests.Session):
        self.path=Path(directory)/'equipment.json';self.session_factory=session_factory
        self.lock=threading.RLock();self.cache={};self.generation=0
        try:
            if self.path.stat().st_size<=2*1024*1024:
                data=json.loads(self.path.read_text())
                if isinstance(data,dict) and len(data)<=128:self.cache={k:v for k,v in data.items() if isinstance(v,dict) and type(v.get('stamp')) is int}
        except (OSError,ValueError):pass

    def clear(self):
        with self.lock:
            deleted=sum(isinstance(v.get('value'),dict) for v in self.cache.values())
            self.generation+=1;self.cache.clear()
            self.path.unlink(missing_ok=True)
            return deleted

    def _save(self,key,value,generation):
        with self.lock:
            if generation!=self.generation:return
            self.cache[key]={'stamp':int(time.time()),'value':value}
            while len(self.cache)>128:
                items=[k for k in self.cache if not isinstance(self.cache[k].get('value'),list)]
                oldest=min(items or self.cache,key=lambda k:self.cache[k].get('stamp',0));del self.cache[oldest]
            try:
                self.path.parent.mkdir(parents=True,exist_ok=True)
                temporary=self.path.with_suffix('.partial')
                temporary.write_text(json.dumps(self.cache,ensure_ascii=False))
                os.replace(temporary,self.path)
            except OSError:pass

    def _fetch(self,folder,query,language,deadline,guard):
        params={'query':query,'queryLanguages':'ChineseSimplified,ChineseTraditional,English','resultLanguage':language}
        if query=='names':params['matchCategories']='true'
        try:
            with self.session_factory() as session:
                session.trust_env=True;session.cookies.clear()
                with session.get(BASE+folder,params=params,headers={'Accept':'application/json'},
                                 auth=_NoAuth(),allow_redirects=False,stream=True,
                                 timeout=request_timeout(deadline,2,3)) as response:
                    if response.status_code!=200:return None
                    raw=bytearray()
                    for part in iter_content_until(response,8192,deadline,guard):
                        guard();raw.extend(part)
                        if len(raw)>1024*1024 or time.monotonic()>deadline:return None
            return json.loads(raw)
        except AgentError:raise
        except (requests.RequestException,ValueError,TypeError,AttributeError):return None

    def _read(self,folder,query,language,deadline,guard,allow_network,generation):
        guard();key=json.dumps([folder,query,language],ensure_ascii=False)
        with self.lock:
            if generation!=self.generation:return None
            entry=self.cache.get(key)
        lifetime=(42 if query=='names' else 180)*86400
        if isinstance(entry,dict) and type(entry.get('stamp')) is int and 0<=time.time()-entry['stamp'] and (time.time()-entry['stamp']<=lifetime or query=='names' and not allow_network):
            return entry.get('value')
        if not allow_network or time.monotonic()>=deadline:return None
        value=self._fetch(folder,query,language,deadline,guard)
        if query=='names':
            if not isinstance(value,list) or len(value)>2000 or any(not isinstance(n,str) or not 2<=len(n)<=100 for n in value):return None
            if len(json.dumps(value,ensure_ascii=False).encode())>128*1024:return None
        else:
            if not isinstance(value,dict) or type(value.get('id')) is not int or not isinstance(value.get('name'),str) or not 2<=len(value['name'])<=100:return None
            # Never persist narrative, stats curves or unrelated account data.
            clean={'id':value['id'],'name':value['name']}
            if folder=='weapons':
                if type(value.get('rarity')) is not int or not 1<=value['rarity']<=5:return None
                clean['rarity']=value['rarity']
                if isinstance(value.get('mainStatText'),str):clean['mainStatText']=value['mainStatText'][:80]
                if isinstance(value.get('weaponText'),str):clean['weaponText']=value['weaponText'][:80]
                for rank in ('r1','r5'):
                    refinement=value.get(rank);description=refinement.get('description') if isinstance(refinement,dict) else None
                    if isinstance(description,str) and len(description)<=700:clean[rank]={'description':description}
            else:
                if not all(isinstance(value.get(k),str) and len(value[k])<=700 for k in ('effect2Pc','effect4Pc')):return None
                clean.update({k:value[k] for k in ('effect2Pc','effect4Pc')})
            value=clean
        self._save(key,value,generation);return value

    def _parallel(self,jobs,deadline):
        pool=ThreadPoolExecutor(max_workers=2);futures=[pool.submit(job) for job in jobs]
        result=[]
        try:
            for future in futures:
                try:result.append(future.result(timeout=max(.001,deadline-time.monotonic())))
                except TimeoutError:result.append(None)
        finally:pool.shutdown(wait=False,cancel_futures=True)
        return result

    def sources(self,text,sections,*,deadline,guard,allow_network,context_sources=()):
        folders=[FOLDERS[s] for s in sections if s in FOLDERS]
        if not folders:return []
        with self.lock:generation=self.generation
        deadline=min(deadline,time.monotonic()+7)
        requests_=[(folder,language) for folder in dict.fromkeys(folders) for language in ('ChineseSimplified','ChineseTraditional','English')]
        lists=self._parallel([lambda f=f,l=l:self._read(f,'names',l,deadline,guard,allow_network,generation) for f,l in requests_],deadline)
        candidates={}
        for (folder,_),names in zip(requests_,lists):
            for name in names if isinstance(names,list) else []:
                if not isinstance(name,str) or not 2<=len(name)<=100:continue
                position=text.casefold().find(name.casefold())
                if position>=0:candidates[(folder,name)]=position
        chosen=sorted(candidates,key=lambda k:(candidates[k],-len(k[1])))[:6]
        values=self._parallel([lambda f=f,n=n:self._read(f,n,'ChineseSimplified',deadline,guard,allow_network,generation) for f,n in chosen],deadline)
        result=[];seen=set();size=0
        for (folder,name),value in zip(chosen,values):
            guard()
            if not isinstance(value,dict) or type(value.get('id')) is not int or not isinstance(value.get('name'),str) or (folder,value['id']) in seen:continue
            if folder=='weapons':
                if type(value.get('rarity')) is not int or not 1<=value['rarity']<=5:continue
                fields={'名称':value['name'],'星级':value['rarity'],'武器类型':value.get('weaponText','')}
                if value.get('mainStatText'):fields['副属性']=value['mainStatText']
                conflicts=rarity_conflicts(context_sources,{name,value['name']},value['rarity'])
                if conflicts:fields['来源分组冲突核对']=conflicts
                for rank in ('r1','r5'):
                    refinement=value.get(rank);description=refinement.get('description') if isinstance(refinement,dict) else None
                    if isinstance(description,str):fields['精炼'+rank[1]+'效果']=description[:700]
            else:
                if not all(isinstance(value.get(k),str) for k in ('effect2Pc','effect4Pc')):continue
                fields={'名称':value['name'],'二件套效果':value['effect2Pc'][:700],'四件套效果':value['effect4Pc'][:700]}
            body='装备数据核对（'+('武器' if folder=='weapons' else '圣遗物')+'固有属性，不是角色配队依据）：\n'+json.dumps(fields,ensure_ascii=False)
            if size+len(body)>4000:continue
            size+=len(body);seen.add((folder,value['id']))
            result.append({'title':'原神装备数据：'+value['name'],
                           'url':BASE+folder+'?'+urlencode({'query':name,'queryLanguages':'ChineseSimplified,ChineseTraditional,English','resultLanguage':'ChineseSimplified'}),
                           'content':body,'reference_data':True})
        return result
