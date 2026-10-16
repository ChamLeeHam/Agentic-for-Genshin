"""Explicit OpenAI-compatible chat calls; no game credentials or passive group traffic."""
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit
import hashlib,json,re,threading,time,uuid
import requests
from genshin_assistant.common.secure_store import protected_bytes
from genshin_assistant.common.http_deadline import request_timeout,iter_content_until
from genshin_assistant.ai.sessions import Conversations
from genshin_assistant.ai.agent import AgentRunner,AgentError
from genshin_assistant.ai.context import ACTIVE_RUN,AGENT_DEADLINE,RUN_SCOPE,RUN_AUTH_GUARD,RunScope,RunInvalidated,owner_key
from genshin_assistant.ai.harness import RunManager
from genshin_assistant.ai.pipeline import PipelineOptions
from genshin_assistant.ai.stream import ChatStream,StreamError
from genshin_assistant.tools.providers.search import PROVIDERS,SearchError
from genshin_assistant.ai.vision import image_blocks,messages_cost,MAX_IMAGES,MAX_HISTORY_IMAGE_CHARS
from genshin_assistant.ai import capabilities as model_caps
from genshin_assistant.ai import time_limits as time_policy
from genshin_assistant.ai import concurrency_limits as parallel_policy
from genshin_assistant.ai.rag import config as rag_policy
from genshin_assistant.ai.rag.service import KnowledgeBase
from genshin_assistant.common.concurrency import ResizableSlots,ModelSlots,CapacityTimeout
from genshin_assistant.ai.telemetry import CURRENT_REQUEST,request_context
from genshin_assistant.ai.usage import provider_usage
from genshin_assistant.ai.failures import category, public_hint, transport_category
from genshin_assistant.ai.diagnostics import RunDiagnostics
from genshin_assistant.ai.jev import DEFAULT_BASE_URL as JEV_BASE_URL

class LLMError(ValueError):
    def __init__(self,message,*,code='llm_error',failure_category=None,http_status=None):
        super().__init__(message);self.code=code;self.failure_category=failure_category;self.http_status=http_status

DEFAULT_OUTPUT_TOKENS=8192

def output_tokens(value):
    if type(value) is not int or not 256<=value<=32768:raise LLMError('输出上限请填写 256 到 32768 之间的整数。')
    return value

def model_name(value):
    if not isinstance(value,str) or not value.strip() or len(value)>200 or re.search(r'[\x00-\x1f\x7f]',value):raise LLMError('请选择或填写服务商提供的准确 Model 名称。')
    value=value.strip()
    if value in ('服务商支持的模型名称','选择或输入模型','读取模型或填写准确ID','模型名称'):raise LLMError('这里是输入提示，请点击“读取模型”选择真实模型，或填写服务商给出的模型 ID。')
    return value

def base_url(value):
    if not isinstance(value,str) or not value.strip() or len(value)>2000:
        raise LLMError('请填写 Base URL，例如服务商提供的 https://.../v1。')
    value=value.strip()
    if re.search(r'\s|[\\\x00-\x1f\x7f]',value):raise LLMError('Base URL 不能包含空格或控制字符。')
    try:
        parts=urlsplit(value);host=parts.hostname;port=parts.port
        if not host or parts.username is not None or parts.password is not None or parts.query or parts.fragment:raise ValueError()
        if parts.scheme!='https' and not (parts.scheme=='http' and host.lower() in ('localhost','127.0.0.1','::1')):raise ValueError()
        authority=('['+host+']' if ':' in host else host.encode('idna').decode('ascii').lower())+((':'+str(port)) if port else '')
        path=parts.path.rstrip('/')
        if path.endswith('/chat/completions'):path=path[:-len('/chat/completions')]
        return urlunsplit((parts.scheme,authority,path,'',''))
    except (ValueError,UnicodeError):raise LLMError('Base URL 请使用 HTTPS；本机接口可使用 http://localhost:端口/v1。不要填写密钥或查询参数。') from None

class LLMClient:
    def __init__(self,data,session_factory=requests.Session):
        self.path=Path(data)/'大模型API'/'配置.bin';self.guard=threading.RLock();self.slots=ResizableSlots(2);self.model_slots=ModelSlots()
        self.session_factory=session_factory;self.restore_error='';self.epoch=0
        self.config={'base_url':'','model':'','api_key':'','group_enabled':False,'remember':True,'output_tokens':DEFAULT_OUTPUT_TOKENS,'vision_mode':'auto','web_enabled':True,
                     'multi_agent_enabled':False,'intent_provider':'chat','jev_base_url':JEV_BASE_URL,'jev_model':'jev-latest','jev_api_key':'','intent_model':'','review_model':'','format_model':'','format_mode':'program','review_mode':'auto','stream_enabled':True,'fast_mode':True,'search_provider':'tavily','search_keys':{},'capability_profiles':[],'time_limits':dict(time_policy.DEFAULTS),'concurrency_limits':dict(parallel_policy.DEFAULTS),'rag':dict(rag_policy.DEFAULTS)}
        self.knowledge=KnowledgeBase(Path(data)/'知识库'/'postgres',session_factory)
        self.model_capabilities={};self.agent=AgentRunner(manager=RunManager(Path(data)/'大模型API'/'Harness'))
        self.desktop_owner=owner_key(uuid.uuid4().hex);self.desktop_session=uuid.uuid4().hex
        self.sessions=Conversations(lambda messages:self.chat(messages,group=True))
        if self.path.exists():
            try:
                value=json.loads(protected_bytes(self.path.read_bytes(),True))
                self.config=self._validated(value,{})
            except Exception:self.restore_error='保存的 API 配置无法读取，请重新填写并保存。'
        self.slots.configure(self.config['concurrency_limits']['provider'])
    @staticmethod
    def _connection(p,previous):
        endpoint=base_url(p.get('base_url',previous.get('base_url','')));key=p.get('api_key','')
        if not isinstance(key,str) or len(key)>4096 or re.search(r'\s|[\x00-\x1f\x7f]',key):raise LLMError('API Key 格式无效，请核对后重新填写。')
        if not key and endpoint==previous.get('base_url'):key=previous.get('api_key','')
        local=urlsplit(endpoint).hostname in ('localhost','127.0.0.1','::1')
        if not key and not local:raise LLMError('请填写 API Key；更换 Base URL 后需要重新输入密钥。')
        return endpoint,key
    @staticmethod
    def _validated(p,previous):
        model=model_name(p.get('model',''));endpoint,key=LLMClient._connection(p,previous)
        try:
            rag=rag_policy.validated(p.get('rag',{}),previous.get('rag',{}),base_url,model_name)
            limits=time_policy.validated(p.get('time_limits',previous.get('time_limits')))
            parallel=parallel_policy.validated(p.get('concurrency_limits',previous.get('concurrency_limits')))
            profiles=model_caps.profiles(p.get('capability_profiles',previous.get('capability_profiles',[])),base_url,model_name)
            profile=model_caps.get_profile(profiles,endpoint,model)
        except ValueError as exc:raise LLMError(str(exc)) from None
        vision=p.get('vision_mode',profile['modes']['vision'])
        if vision not in ('auto','enabled','disabled'):raise LLMError('图片能力请选择自动判断、支持图片或仅文字。')
        profile['modes']['vision']=vision
        try:profiles=model_caps.put_profile(profiles,profile)
        except ValueError as exc:raise LLMError(str(exc)) from None
        roles={}
        for field in ('intent_model','review_model','format_model'):
            value=p.get(field,previous.get(field,''))
            if not isinstance(value,str):raise LLMError('阶段模型名称格式无效。')
            roles[field]=model_name(value) if value.strip() else ''
        review_mode=p.get('review_mode',previous.get('review_mode','auto'))
        if review_mode not in ('auto','all'):raise LLMError('审核方式请选择按意图或全部审核。')
        format_mode=p.get('format_mode',previous.get('format_mode','program'))
        if format_mode not in ('program','model'):raise LLMError('回复排版请选择程序排版或模型规划。')
        enabled=p.get('multi_agent_enabled',previous.get('multi_agent_enabled',False))
        if type(enabled) is not bool:raise LLMError('多 Agent 开关格式无效。')
        toggles={}
        for field in ('stream_enabled','fast_mode'):
            value=p.get(field,previous.get(field,True))
            if type(value) is not bool:raise LLMError('响应模式开关格式无效。')
            toggles[field]=value
        provider=p.get('search_provider',previous.get('search_provider','tavily'))
        if not isinstance(provider,str) or provider not in PROVIDERS:raise LLMError('搜索提供商请选择 Tavily 或 Brave Search。')
        stored=p.get('search_keys',previous.get('search_keys',{}))
        if not isinstance(stored,dict) or any(k not in PROVIDERS for k in stored):raise LLMError('搜索配置格式无效。')
        keys=dict(stored)
        new_key=p.get('search_api_key','')
        for search_secret_value in [new_key,*keys.values()]:
            if not isinstance(search_secret_value,str) or len(search_secret_value)>4096 or re.search(r'[\s\x00-\x1f\x7f]',search_secret_value):raise LLMError('搜索 API Key 格式无效。')
        clear=p.get('search_clear_key',False)
        if type(clear) is not bool:raise LLMError('清除搜索密钥开关格式无效。')
        if clear:keys.pop(provider,None)
        elif new_key:keys[provider]=new_key
        intent_provider=p.get('intent_provider',previous.get('intent_provider','chat'))
        if not isinstance(intent_provider,str) or intent_provider not in ('chat','jev'):raise LLMError('意图识别方式请选择原有方式或 TypeSafe Jev。')
        jev_url=base_url(p.get('jev_base_url',previous.get('jev_base_url',JEV_BASE_URL)))
        if jev_url.endswith('/systemone'):jev_url=jev_url[:-len('/systemone')]
        if not urlsplit(jev_url).path:jev_url+='/v1'
        jev_key=p.get('jev_api_key','')
        if not isinstance(jev_key,str) or len(jev_key)>4096 or re.search(r'[\s\x00-\x1f\x7f]',jev_key):raise LLMError('Jev API Key 格式无效。')
        clear_jev=p.get('jev_clear_key',False)
        if type(clear_jev) is not bool:raise LLMError('清除 Jev 密钥开关格式无效。')
        jev_key='' if clear_jev else jev_key or (previous.get('jev_api_key','') if jev_url==previous.get('jev_base_url',JEV_BASE_URL) else '')
        jev_model=model_name(p.get('jev_model',previous.get('jev_model','jev-latest')))
        if intent_provider=='jev' and not jev_key:raise LLMError('请填写独立的 Jev API Key，或切换为原有意图识别方式。')
        return {'base_url':endpoint,'model':model,'api_key':key,'group_enabled':p.get('group_enabled') is True,'remember':p.get('remember',True) is True,
                'output_tokens':output_tokens(p.get('output_tokens',previous.get('output_tokens',DEFAULT_OUTPUT_TOKENS))),'vision_mode':vision,'web_enabled':p.get('web_enabled',previous.get('web_enabled',True)) is True,
                'multi_agent_enabled':enabled,'intent_provider':intent_provider,'jev_base_url':jev_url,'jev_api_key':jev_key,'jev_model':jev_model,'review_mode':review_mode,'format_mode':format_mode,'search_provider':provider,'search_keys':keys,'capability_profiles':profiles,'time_limits':limits,'concurrency_limits':parallel,'rag':rag,**roles,**toggles}
    @staticmethod
    def _cap_key(endpoint,key,model):return (endpoint,hashlib.sha256(key.encode()).hexdigest(),model)
    def _capabilities(self,c,model=None):
        name=model or c['model']
        return model_caps.states(c['capability_profiles'],c['base_url'],name,c['api_key'],self.model_capabilities.get(self._cap_key(c['base_url'],c['api_key'],name)))
    def _vision(self,c):
        value=self._capabilities(c)['vision']
        return {'vision_state':value['state'],'vision_description':value['description']}
    def capabilities(self,p=None):
        with self.guard:
            c=self.config;name=model_name((p or {}).get('model',c['model']))
            if not c['base_url']:raise LLMError('请先保存接口配置，再设置本服务商的模型能力。')
            return {'base_url':c['base_url'],'model':name,'capabilities':self._capabilities(c,name)}
    def capabilities_configure(self,p):
        with self.guard:
            if not self.config['base_url'] or not self.config['model']:raise LLMError('请先保存接口配置，再设置本服务商的模型能力。')
            name=model_name(p.get('model',self.config['model']))
            profile=model_caps.get_profile(self.config['capability_profiles'],self.config['base_url'],name)
            try:
                profile['modes']=model_caps.modes(p.get('modes'),profile['modes'])
                profiles=model_caps.put_profile(self.config['capability_profiles'],profile)
            except ValueError as exc:raise LLMError(str(exc)) from None
            draft={**self.config,'capability_profiles':profiles};draft.pop('vision_mode',None)
            configuration=self.configure(draft)
            return {**self.capabilities({'model':name}),'configuration':configuration}
    def snapshot(self):
        with self.guard:
            c=self.config
            return {'base_url':c['base_url'],'model':c['model'],'has_key':bool(c['api_key']),
                    'configured':bool(c['base_url'] and c['model']),'group_enabled':c['group_enabled'],
                    'remember':c['remember'],'saved':self.path.exists(),'restore_error':self.restore_error,'output_tokens':c['output_tokens'],'vision_mode':c['vision_mode'],'web_enabled':c['web_enabled'],'agent_enabled':True,'harness_enabled':True,
                    **{key:c[key] for key in ('multi_agent_enabled','intent_model','review_model','format_model','format_mode','review_mode','stream_enabled','fast_mode','search_provider')},
                    'has_search_key':bool(c['search_keys'].get(c['search_provider'])),
                    'intent_provider':c['intent_provider'],'jev_base_url':c['jev_base_url'],'jev_model':c['jev_model'],'has_jev_key':bool(c['jev_api_key']),
                    'search_key_states':{provider:bool(c['search_keys'].get(provider)) for provider in PROVIDERS},
                    'capabilities':self._capabilities(c),
                    'rag':rag_policy.public(c['rag']),
                    'time_limits':dict(c['time_limits']),'concurrency_limits':dict(c['concurrency_limits']),'concurrency_usage':{'requests':self.slots.running()},
                    'capability_profiles':[{'base_url':r['base_url'],'model':r['model'],'modes':dict(r['modes'])} for r in c['capability_profiles']],
                    **self._vision(c)}
    def configure(self,p):
        with self.guard:
            value=self._validated(p,self.config)
            selected={value['model'],value['intent_model'],value['review_model'],value['format_model']} - {''}
            selected.update(r['model'] for r in value['capability_profiles'] if r['base_url']==value['base_url'])
            for name in selected:
                observed=self.model_capabilities.get(self._cap_key(value['base_url'],value['api_key'],name))
                if observed is not None:
                    profile=model_caps.get_profile(value['capability_profiles'],value['base_url'],name)
                    fingerprint=model_caps.credential_hash(value['api_key'])
                    if profile['credential_hash']!=fingerprint:profile['advertised']={}
                    profile['advertised'].update(observed);profile['credential_hash']=fingerprint
                    try:value['capability_profiles']=model_caps.put_profile(value['capability_profiles'],profile)
                    except ValueError as exc:raise LLMError(str(exc)) from None
            if value['remember']:
                self.path.parent.mkdir(parents=True,exist_ok=True);temporary=self.path.with_name(self.path.name+'.'+uuid.uuid4().hex+'.tmp')
                try:
                    temporary.write_bytes(protected_bytes(json.dumps(value,ensure_ascii=False).encode('utf-8')));temporary.replace(self.path)
                finally:temporary.unlink(missing_ok=True)
            else:self.path.unlink(missing_ok=True)
            if any(value[k]!=self.config[k] for k in ('base_url','model','api_key','group_enabled','vision_mode','web_enabled','multi_agent_enabled','intent_provider','jev_base_url','jev_api_key','jev_model','intent_model','review_model','format_model','format_mode','review_mode','stream_enabled','fast_mode','search_provider','search_keys','capability_profiles','time_limits','concurrency_limits','rag')):
                self.epoch+=1;self.agent.manager.cancel(code='config_changed');self.sessions.clear()
            if any(value[k]!=self.config[k] for k in ('base_url','api_key')):
                owner=self._cap_key(value['base_url'],value['api_key'],'')[:2]
                self.model_capabilities={k:v for k,v in self.model_capabilities.items() if k[:2]==owner}
            self.config=value;self.slots.configure(value['concurrency_limits']['provider']);self.restore_error=''
            return self.snapshot()
    def forget(self):
        with self.guard:
            self.path.unlink(missing_ok=True)
            self.config={'base_url':'','model':'','api_key':'','group_enabled':False,'remember':True,'output_tokens':DEFAULT_OUTPUT_TOKENS,'vision_mode':'auto','web_enabled':True,
                         'multi_agent_enabled':False,'intent_provider':'chat','jev_base_url':JEV_BASE_URL,'jev_model':'jev-latest','jev_api_key':'','intent_model':'','review_model':'','format_model':'','format_mode':'program','review_mode':'auto','stream_enabled':True,'fast_mode':True,'search_provider':'tavily','search_keys':{},'capability_profiles':[],'time_limits':dict(time_policy.DEFAULTS),'concurrency_limits':dict(parallel_policy.DEFAULTS),'rag':dict(rag_policy.DEFAULTS)};self.restore_error='';self.model_capabilities.clear()
            self.slots.configure(parallel_policy.DEFAULTS['provider'])
            self.epoch+=1;self.agent.manager.cancel(code='config_changed');self.sessions.clear()
            return self.snapshot()
    def redact(self,text):
        with self.guard:keys=[self.config['api_key'],self.config['rag']['api_key'],self.config['jev_api_key'],*self.config['search_keys'].values()]
        result=str(text)
        for key in sorted(set(keys),key=len,reverse=True):
            if key:result=result.replace(key,'[密钥已隐藏]')
        return result
    def rag_install(self,emit=None):
        from genshin_assistant.ai.rag.install import install
        return install(self.knowledge.store.directory.parent/'embedding',emit=emit)
    def rag_status(self):
        with self.guard: configuration=dict(self.config['rag'])
        result={**rag_policy.public(configuration), 'writer':self.knowledge.writer.snapshot(), 'storage':'PostgreSQL + pgvector'}
        from genshin_assistant.ai.rag.store import MAX_FACET_SOURCES,MAX_FACET_CHUNKS,MAX_FACET_CHARS
        result['facet_limits']={'sources':MAX_FACET_SOURCES,'chunks':MAX_FACET_CHUNKS,'characters':MAX_FACET_CHARS}
        result['freshness_days']={'guides':configuration['max_age_days'],'identity':min(configuration['max_age_days'],180),'story':min(configuration['max_age_days'],42)}
        result['vector_search']='HNSW for spaces with at least 1024 chunks (up to 2000 dimensions); exact fallback'
        if configuration.get('provider')=='local':
            from genshin_assistant.tools.providers.local_embeddings import locate
            try:result['local_installed']=locate(self.knowledge.store.directory.parent/'embedding').is_dir()
            except ValueError:result['local_installed']=False
            from genshin_assistant.tools.providers.local_embeddings import LocalEmbeddings
            embedding=getattr(self.knowledge,'last_embedding',None)
            result['local_runtime']=embedding.status() if isinstance(embedding,LocalEmbeddings) else {'loaded':False,'configured_device':configuration.get('device','auto')}
        if configuration['enabled']:
            try:
                from genshin_assistant.ai.rag.public import fact_configuration,CORPORA
                result['guide_chunks']=self.knowledge.store.collection(configuration).count()
                result['vector_index']='HNSW' if self.knowledge.store.collection(configuration).has_index() else 'exact'
                result['public_chunks']=sum(self.knowledge.store.collection(fact_configuration(configuration,section)).count() for section in CORPORA)
                result['chunks']=result['guide_chunks']+result['public_chunks']
            except Exception: result['storage_error']='PostgreSQL 知识库暂不可用，请检查本机数据库服务、pgvector 扩展和连接配置。'
        return result
    def rag_clear(self):
        deleted=self.knowledge.clear()
        return {**self.rag_status(),**deleted}
    def close(self):
        self.knowledge.writer.close()
        self.knowledge.store.close()
        from genshin_assistant.tools.providers.embedding_probe import stop_probes
        stop_probes()
    def time_limits(self):
        with self.guard:return dict(self.config['time_limits'])
    def search_test(self,p=None):
        query=(p or {}).get('query','原神 官方')
        with self.guard:c=dict(self.config);epoch=self.epoch;keys=list(c['search_keys'].values())
        if not isinstance(query,str) or any(key and key in query for key in [c['api_key'],*keys]):raise LLMError('搜索关键词格式无效或包含密钥，本次未发送。')
        if not self.slots.acquire(blocking=False):raise LLMError('AI 或搜索正在处理其他问题，请稍后测试。')
        def guard():
            with self.guard:
                if self.epoch!=epoch:raise RunInvalidated('搜索配置已改变，本次结果不再显示。')
        started=time.monotonic()
        try:
            result=self.agent.search.search(query,3,provider=c['search_provider'],api_key=c['search_keys'].get(c['search_provider'],''),guard=guard,
                                            deadline=started+min(c['time_limits']['total'],c['time_limits']['tools']))
            rows=[]
            for row in result['results']:
                if any(key and key in json.dumps(row,ensure_ascii=False) for key in [c['api_key'],*keys]):continue
                rows.append({k:row[k] for k in ('title','url','snippet')})
            guard();return {'provider':c['search_provider'],'status':result['status'] if rows else 'empty','results':rows,'elapsed_ms':round((time.monotonic()-started)*1000)}
        except SearchError as exc:raise LLMError(str(exc),code=exc.code) from None
        except AgentError as exc:raise LLMError(str(exc),code=exc.code) from None
        finally:self.slots.release()
    def models(self,p=None):
        # Discovery never saves connection drafts. Confirmed metadata for saved models is persisted.
        with self.guard:previous=dict(self.config);epoch=self.epoch
        endpoint,key=self._connection(p or {},previous)
        if not self.slots.acquire(blocking=False):raise LLMError('AI 正在处理其他问题，请稍后再读取模型。')
        headers={'Accept':'application/json'}
        if key:headers['Authorization']='Bearer '+key
        try:
            with self.session_factory() as session:
                with session.get(endpoint+'/models',headers=headers,timeout=(10,20),allow_redirects=False,stream=True) as response:
                    code=response.status_code
                    if not 200<=code<300:
                        hints={401:'API Key 无效或已过期',403:'密钥没有读取模型的权限',404:'这个地址未提供模型列表，请按服务商说明手动填写 Model',429:'请求过多，请稍后再试'}
                        raise LLMError('读取模型返回 HTTP '+str(code)+'：'+hints.get(code,'请求未完成，请核对服务商状态')+'。')
                    raw=bytearray();started=time.monotonic()
                    for chunk in response.iter_content(16384):
                        raw.extend(chunk)
                        if len(raw)>1024*1024 or time.monotonic()-started>30:raise LLMError('模型列表过大或响应过慢，请按服务商说明手动填写 Model。')
            try:
                body=json.loads(raw);data=body['data']
                if not isinstance(data,list):raise ValueError()
                ids=sorted({row['id'].strip() for row in data if isinstance(row,dict) and isinstance(row.get('id'),str)
                            and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}',row['id']) and (not key or key not in row['id'])})
                if not ids or len(ids)>2000:raise ValueError()
            except (ValueError,KeyError,TypeError):raise LLMError('接口没有返回可用模型清单，请按服务商说明手动填写 Model。') from None
            advertised={row['id'].strip():model_caps.advertised(row) for row in data if isinstance(row,dict) and isinstance(row.get('id'),str) and row['id'].strip() in ids}
            with self.guard:
                # Ignore discovery that finished after credentials changed.
                if self.epoch==epoch:
                    for name,state in advertised.items():
                        self.model_capabilities[self._cap_key(endpoint,key,name)]=state
                    if self.config['base_url']==endpoint and self.config['api_key']==key and self.config['model']:
                        draft=dict(self.config);draft.pop('vision_mode',None);self.configure(draft)
                rows=[]
                for name in ids:
                    states=model_caps.states(self.config['capability_profiles'],endpoint,name,key,advertised.get(name))
                    rows.append({'id':name,'capabilities':states,'vision_state':states['vision']['state'],'vision_description':states['vision']['description']})
            return {'models':ids,'base_url':endpoint,'model_capabilities':rows}
        except requests.Timeout:raise LLMError('读取模型超时，请核对网络和 Base URL。') from None
        except requests.RequestException:raise LLMError('无法读取模型，请核对网络、证书和 Base URL。') from None
        finally:self.slots.release()
    def chat(self,messages,group=False,expected_epoch=None,web=None,session_id=None,pipeline=None,emit=None,*,_model=None):
        if session_id is not None and (not isinstance(session_id,str) or not re.fullmatch(r'[0-9a-f]{32}',session_id)):
            raise LLMError('会话标识无效，请开始新对话。')
        scope=(RUN_SCOPE.get() if group else None) or RunScope('group' if group else 'desktop',self.desktop_owner,session_id or self.desktop_session)
        trace=CURRENT_REQUEST.get();owned=trace is None
        if owned:trace=self.agent.manager.traces.begin(scope.origin,scope.owner)
        try:
            trace.bind(scope)
            with request_context(trace):
                result=self._chat(messages,group,expected_epoch,web,session_id,pipeline,emit,_model)
            if result.get('commit_allowed') is False:trace.status='fallback'
            trace.event('answer_ready',stage='answer')
            after_answer=result.pop('_after_answer',None)
            if after_answer:
                # Queue only after the answer and its foreground usage are final.
                # A queue/storage error must never discard a successful answer.
                try:result['rag']['update']=after_answer()
                except Exception:result['rag']['update']='failed'
            return {**result,'request_id':trace.request_id}
        except Exception as exc:
            trace.fail(getattr(exc,'code','backend_error'));raise
        finally:
            if owned:trace.finish()
    def _chat(self,messages,group=False,expected_epoch=None,web=None,session_id=None,pipeline=None,emit=None,model_override=None):
        # Only this member's conversation and explicitly requested image data. No QQ URLs/IDs or game authorization.
        with self.guard:
            if expected_epoch is not None and expected_epoch!=self.epoch:raise LLMError('AI 配置已改变，本次未发送问题，请重新提问。')
            c=dict(self.config);epoch=self.epoch
            if model_override is not None:c['model']=model_name(model_override)
            vision=self._vision(c)
        if group and not c['group_enabled']:raise LLMError('群 AI 尚未开启。请在软件“AI 助手”中启用并保存配置。')
        if not c['base_url'] or not c['model']:raise LLMError('请先在“AI 助手”中填写并保存 API 配置。')
        if not isinstance(messages,list) or not 1<=len(messages)<=12:raise LLMError('聊天记录过长，请开始新对话。')
        clean=[];total=0
        for item in messages:
            if not isinstance(item,dict) or item.get('role') not in ('user','assistant'):raise LLMError('聊天内容格式无效。')
            content=item.get('content');blocks=None
            if isinstance(content,list) and item['role']=='user':
                if not content or not isinstance(content[0],dict) or content[0].get('type')!='text' or not isinstance(content[0].get('text'),str):raise LLMError('图片问题格式无效。')
                try:blocks=image_blocks(content[1:])
                except ValueError as exc:raise LLMError(str(exc)) from None
                text=content[0]['text'].strip()
            elif isinstance(content,str):text=content.strip()
            else:raise LLMError('聊天内容格式无效。')
            total+=len(text)
            if not text or len(text)>12000:raise LLMError('请填写问题，每条消息不超过 12000 字。')
            clean.append({'role':item['role'],'content':[{'type':'text','text':text},*blocks] if blocks is not None else text})
        if total>24000 or clean[-1]['role']!='user' or group and any(row['role']!=('user' if i%2==0 else 'assistant') for i,row in enumerate(clean)):raise LLMError('聊天内容过长或格式无效，请开始新对话。')
        _,encoded,image_count=messages_cost(clean)
        if image_count:
            self._require_vision(vision)
            if image_count>MAX_IMAGES or encoded>MAX_HISTORY_IMAGE_CHARS:raise LLMError('本次图片上下文过大，请开始新对话后再发。')
        if not self.slots.acquire(blocking=False):raise LLMError('AI 正在处理其他问题，已达到服务商并发上限，请稍后再试。',code='queue_rejected',failure_category='queue_rejected')
        started=time.monotonic()
        trace=CURRENT_REQUEST.get()
        request_deadline=min(AGENT_DEADLINE.get() or float('inf'),(trace.started if trace else started)+c['time_limits']['total'])
        deadline_token=AGENT_DEADLINE.set(request_deadline)
        permission_guard=RUN_AUTH_GUARD.get()
        def guard():
            with self.guard:
                if epoch!=self.epoch:raise RunInvalidated('AI 配置已改变，本次未发送后续请求，请重新提问。')
            active=ACTIVE_RUN.get()
            if active:active.check_cancelled();active.check_time()
            if permission_guard:permission_guard()
        def write_guard():
            # An async writer cannot use the finished request's deadline/context.
            # It can still be invalidated by explicit settings/permission changes.
            with self.guard:
                if epoch!=self.epoch:raise RunInvalidated('知识库配置已改变。')
            if permission_guard:permission_guard()
        def complete(rows,tools,deadline):
            active=ACTIVE_RUN.get();stage=active.stage if active else 'answer'
            role=None if getattr(active,'rag',False) else {'intent':'intent_model','organize':'review_model','format':'format_model'}.get(stage)
            settings={**c,'model':c.get(role) or c['model']} if role else c
            if stage=='intent' and c['intent_provider']=='jev':
                settings={**settings,'base_url':c['jev_base_url'],'api_key':c['jev_api_key'],'model':c['jev_model'],'_jev_intent':True}
            if stage in ('intent','format'):settings={**settings,'output_tokens':min(c['output_tokens'],2048)}
            images=any(isinstance(row.get('content'),list) and any(p.get('type')=='image_url' for p in row['content']) for row in rows)
            return self._agent_completion(rows,tools,deadline,settings,int(images),guard)
        try:
            if session_id is not None and (not isinstance(session_id,str) or not re.fullmatch(r'[0-9a-f]{32}',session_id)):
                raise LLMError('会话标识无效，请开始新对话。')
            scope=RUN_SCOPE.get() if group else None
            scope=scope or RunScope('group' if group else 'desktop',self.desktop_owner,session_id or self.desktop_session)
            result=self.agent.invoke(c['model'],clean,complete,web_enabled=c['web_enabled'] if web is None else web,
                                     secret=c['api_key'],guard=guard,scope=scope,emit=emit,
                                     time_limits=c['time_limits'],
                                     knowledge=self.knowledge if model_override is None else None,rag_configuration=c['rag'],rag_write_guard=write_guard,
                                     search_provider=c['search_provider'],search_api_key=c['search_keys'].get(c['search_provider'],''),search_secrets=tuple([*c['search_keys'].values(),c['rag']['api_key'],c['jev_api_key']]),
                                     pipeline=PipelineOptions(enabled=c['multi_agent_enabled'] if pipeline is None else pipeline,
                                         intent_provider=c['intent_provider'],intent_model=c['jev_model'] if c['intent_provider']=='jev' else c['intent_model'],review_model=c['review_model'],format_model=c['format_model'],format_mode=c['format_mode'],review_mode=c['review_mode']))
            content=result['text'].strip()
            for key in sorted(set([c['api_key'],c['rag']['api_key'],c['jev_api_key'],*c['search_keys'].values()]),key=len,reverse=True):
                if key:content=content.replace(key,'[密钥已隐藏]')
            exhausted=result['finish_reason']=='length';limit=12000;clipped=len(content)>limit
            suffix='\n（回复过长，已截断；可发送“继续”）' if clipped else '\n（模型已达到本次输出上限，回复未完成；可发送“继续”或提高输出上限）' if exhausted else ''
            content=content[:limit-len(suffix)]+suffix if suffix else content
            return {'text':content,'model':c['model'],'elapsed_ms':round((time.monotonic()-started)*1000),
                    'output_tokens':c['output_tokens'],'truncated':exhausted or clipped,'agent':True,
                    'model_calls':result['model_calls'],'web_queries':result['web_queries'],'sources':result['sources'],
                    'harness':True,'run_id':result['run_id'],'reported_tokens':result['reported_tokens'],
                    'usage_complete':result['usage_complete'],'usage':result['usage'],'context_compacted':result['context_compacted'],
                    **({'rag':result['rag']} if 'rag' in result else {}),
                    **({'_after_answer':result['_after_answer']} if '_after_answer' in result else {}),
                    **{key:result[key] for key in ('pipeline','intent','review_status','format_status','stage_calls','commit_allowed','route')}}
        except AgentError as exc:raise LLMError(str(exc),code=exc.code,failure_category=category(exc)) from None
        except LLMError:raise
        except Exception:raise LLMError('AI 本机处理未完成，请重新打开软件后再试；没有自动重复调用。',code='backend_error',failure_category='service_error') from None
        finally:
            AGENT_DEADLINE.reset(deadline_token)
            self.slots.release()
    def _agent_completion(self,messages,tools,deadline,c,image_count,guard):
        wait_deadline=min(deadline,time.monotonic()+c['time_limits']['queue'])
        def check():
            guard()
            active=ACTIVE_RUN.get()
            if active:active.check()
        try:
            # Lazy cleaning has no foreground conversation slot, but its actual
            # HTTP call must still share provider and per-model capacity.
            with self.model_slots.hold(('provider',c['base_url'],''),c['concurrency_limits']['provider'],wait_deadline,check):
                with self.model_slots.hold((c['base_url'],c['model']),c['concurrency_limits']['model'],wait_deadline,check):
                    if c.get('_jev_intent'):
                        from genshin_assistant.ai.jev import completion
                        return completion(self.session_factory,messages,deadline,c,guard)
                    return self._model_completion(messages,tools,deadline,c,image_count,guard)
        except CapacityTimeout:
            check()
            raise LLMError('等待模型并发名额超时，本次没有发送模型接口请求，请稍后再试。',code='queue_timeout',failure_category='queue_timeout') from None
    def _model_completion(self,messages,tools,deadline,c,image_count,guard):
        guard();remaining=deadline-time.monotonic()
        if remaining<=0:raise LLMError(public_hint('total_budget'),code='budget_exceeded',failure_category='total_budget')
        capabilities=self._capabilities(c)
        if image_count:self._require_vision(self._vision(c))
        if tools and capabilities['tools']['state']=='unsupported':raise LLMError('此模型已配置为不支持工具调用。请切换模型，或在“能力”中按服务商说明更新本模型配置。')
        stream=c['stream_enabled'] and capabilities['streaming']['state']!='unsupported'
        headers={'Content-Type':'application/json','Accept':'text/event-stream, application/json' if stream else 'application/json'}
        if c['api_key']:headers['Authorization']='Bearer '+c['api_key']
        reasoning=bool(re.match(r'(?:gpt-[56](?:[.-]|$)|o[1-9](?:[.-]|$))',c['model'].rsplit('/',1)[-1].lower()))
        modern=reasoning or urlsplit(c['base_url']).hostname=='api.openai.com'
        payload={'model':c['model'],'messages':messages,'stream':stream,('max_completion_tokens' if modern else 'max_tokens'):c['output_tokens']}
        if stream:payload['stream_options']={'include_usage':True}
        name=c['model'].rsplit('/',1)[-1].lower()
        if c['fast_mode']:
            if re.fullmatch(r'deepseek-(?:v4-(?:flash|pro)|flash)(?:-\d{4})?',name):payload['thinking']={'type':'disabled'}
            elif re.fullmatch(r'glm-5\.3(?:-flash)?',name):payload['reasoning_effort']='low'
        if tools:payload.update(tools=tools,tool_choice='auto')
        active=ACTIVE_RUN.get()
        policy=c['time_limits']
        interface_deadline=min(deadline,time.monotonic()+policy['model'])
        remaining=interface_deadline-time.monotonic()
        def check_interface():
            guard()
            if time.monotonic()>=interface_deadline:
                cause='stage_timeout' if active and time.monotonic()>=active.effective_deadline() else 'model_timeout'
                if not active and time.monotonic()>=deadline:cause='total_budget'
                raise failure(public_hint(cause),'budget_exceeded' if cause in ('total_budget','stage_timeout') else 'model_timeout',cause=cause)
        def failure(message,code,http_status=None,*,cause=None):
            error=LLMError(message,code=code,failure_category=cause,http_status=http_status)
            if active:
                active.record_error(error)
                active.event(code,http_status=http_status)
            return error
        observation=None;reader=None;body=None;completed=False
        try:
            with self.session_factory() as session:
                check_interface()
                if active:
                    call_id=None
                    if active.trace:
                        with active.trace.lock:call_id=active.trace.call_ids.get((active.stage,'model'))
                    observation=active.usage.begin(active.stage,call_id)
                with session.post(c['base_url']+'/chat/completions',headers=headers,json=payload,
                        timeout=request_timeout(interface_deadline,policy['connect'],remaining),allow_redirects=False,stream=True) as response:
                    check_interface()
                    code=response.status_code
                    if not 200<=code<300:
                        bad='模型或接口不支持工具调用，请核对服务商，或取消“允许联网查询”后再试' if tools else '服务商未接受图片输入，请确认该接口开放了模型的图片能力' if image_count else 'Model 或请求参数不受支持，请核对兼容聊天接口'
                        if 'thinking' in payload or 'reasoning_effort' in payload:bad+='；若中转接口不接受快速模式参数，可关闭“优先快速响应”后手动重试'
                        if 'stream_options' in payload:bad+='；若接口不接受流式用量参数，可关闭“流式响应”后手动重试'
                        hints={400:bad,401:'API Key 无效或已过期',403:'接口权限不足',404:'Base URL 或 Model 不正确',429:'调用过多或额度不足'}
                        cause={401:'authentication',403:'authentication',404:'model_not_found',429:'rate_limit'}.get(code,'http_error')
                        raise failure('AI 接口返回 HTTP '+str(code)+'：'+hints.get(code,'请求未完成，请核对服务商状态')+'。','http_error',code,cause=cause)
                    reader=ChatStream();first_byte=False;first_content=False;mode_recorded=False
                    for chunk in iter_content_until(response,256,interface_deadline,active.check if active else guard):
                        check_interface()
                        if chunk and not first_byte:
                            first_byte=True
                            if active:active.event('response_started')
                        try:reader.feed(chunk)
                        except StreamError as exc:raise failure(str(exc),'invalid_response') from None
                        if reader.mode and not mode_recorded:
                            mode_recorded=True
                            if active:active.event('sse_response' if reader.mode=='sse' else 'json_response')
                        if reader.content_started and not first_content:
                            first_content=True
                            if active:active.event('first_content')
                        check_interface()
                        if active and active.stage=='answer' and hasattr(active,'answer_preview'):
                            active.answer_preview.publish(''.join(reader.text))
            try:
                body=reader.result();choice=body['choices'][0]
                if not isinstance(choice,dict) or not isinstance(choice.get('message'),dict):raise ValueError()
                if not first_content and choice['message'].get('content') and active:active.event('first_content')
            except (ValueError,TypeError,KeyError,IndexError):raise failure('接口没有返回聊天文本，请核对 OpenAI 兼容接口和 Model。','invalid_response') from None
            check_interface()
            usage,status=provider_usage(body.get('usage'))
            if status=='reported':
                metadata={k:usage[k] for k in ('input_tokens','output_tokens','total_tokens')}
                if usage['reasoning_tokens'] is not None:metadata['output_token_details']={'reasoning':usage['reasoning_tokens']}
                choice={**choice,'_usage':metadata}
            completed=True
            return choice
        except requests.RequestException as exc:
            if active and time.monotonic()>=active.budget.deadline:cause='total_budget'
            elif active and time.monotonic()>=active.effective_deadline():cause='stage_timeout'
            elif time.monotonic()>=interface_deadline:cause='model_timeout'
            else:cause=transport_category(exc)
            if not active and time.monotonic()>=deadline:cause='total_budget'
            code='budget_exceeded' if cause in ('total_budget','stage_timeout') else 'model_timeout' if cause.endswith('timeout') else 'network_error'
            raise failure(public_hint(cause),code,cause=cause) from None
        finally:
            if active and observation is not None:
                # A complete JSON body may already contain final usage when a
                # deadline/cancellation rejects the answer before decoding it.
                # Retain those observed counts without returning its content.
                if body is None and reader and reader.mode=='json':
                    try:
                        observed=reader.result()
                        if isinstance(observed,dict):body=observed
                    except StreamError:pass
                value=body.get('usage') if isinstance(body,dict) else reader.usage if reader else None
                transport=reader.mode if reader else 'unknown'
                reason=None
                if transport=='sse':reason=reader.finish_reason
                elif isinstance(body,dict):
                    choices=body.get('choices')
                    if isinstance(choices,list) and choices and isinstance(choices[0],dict):reason=choices[0].get('finish_reason')
                final=bool(reader and (transport=='json' and isinstance(body,dict) or transport=='sse' and (reader.done or reader.finish_reason is not None)))
                active.usage.finish(observation,usage=value,finish_reason=reason,transport=transport,final=final,failed=not completed)
                counts,status=provider_usage(value)
                if final and status=='reported':active.budget.usage(counts)
    def test(self):return self.chat([{'role':'user','content':'请只回复：连接成功'}],web=False,pipeline=False)
    def summarize_group(self,prompt,scope):
        # Dedicated ephemeral run; no member conversation is read or committed.
        with self.guard:
            self._group_enabled();epoch=self.epoch;model=self.config['review_model'] or self.config['model']
        token=RUN_SCOPE.set(scope)
        try:return self.chat([{'role':'user','content':prompt}],group=True,expected_epoch=epoch,web=False,pipeline=False,_model=model)
        finally:RUN_SCOPE.reset(token)
    def concurrency_limits(self):
        with self.guard:return dict(self.config['concurrency_limits'])
    def _group_enabled(self):
        with self.guard:
            if not self.config['group_enabled']:raise LLMError('群 AI 尚未开启。请在软件“AI 助手”中启用并保存配置。')
            if not self.config['base_url'] or not self.config['model']:raise LLMError('请先填写并保存 AI 配置。')
    def group_chat(self,key,question):
        with self.guard:self._group_enabled();epoch=self.epoch
        try:return self.sessions.converse(key,question,lambda messages:self.chat(messages,group=True,expected_epoch=epoch))
        except ValueError as exc:
            if isinstance(exc,LLMError):raise
            raise LLMError(str(exc)) from None
    @staticmethod
    def _require_vision(state):
        if state['vision_state']=='unsupported':raise LLMError('当前模型仅支持文字。请在 AI 助手切换支持图片的模型。')
        if state['vision_state']!='supported':raise LLMError('当前模型的图片能力尚未确认。请在 AI 助手读取模型，或按服务商说明把“图片能力”选择为“支持图片”后保存。')
    def image_epoch(self):
        with self.guard:
            self._group_enabled();self._require_vision(self._vision(self.config));return self.epoch
    def group_chat_images(self,key,question,images,expected_epoch=None):
        epoch=self.image_epoch() if expected_epoch is None else expected_epoch
        with self.guard:
            self._group_enabled()
            if epoch!=self.epoch:raise LLMError('AI 配置已改变，本次未发送图片，请重新提问。')
            self._require_vision(self._vision(self.config))
        try:return self.sessions.converse(key,question,lambda messages:self.chat(messages,group=True,expected_epoch=epoch),images=images)
        except ValueError as exc:
            if isinstance(exc,LLMError):raise
            raise LLMError(str(exc)) from None
    def group_session(self,key,reset=False):
        self._group_enabled()
        try:return self.sessions.info(key,reset)
        except ValueError as exc:raise LLMError(str(exc)) from None
    def cancel_group(self,key):
        self._group_enabled()
        if not isinstance(key,str) or not key or len(key)>256:raise LLMError('会话标识无效。')
        count=self.agent.manager.cancel(origin='group',owner=owner_key(key))
        return {'cancelled':count,'message':'已请求停止你的 AI 任务；正在进行的网络请求会在返回或超时后结束。' if count else '你当前没有正在执行的 AI 任务。'}
    def runs(self):return {**self.agent.manager.snapshot(),'requests':self.agent.manager.traces.snapshot()}
    @property
    def diagnostics(self):
        # Tests and integrations may replace the Harness manager after construction.
        if not hasattr(self,'_diagnostics') or self._diagnostics.manager is not self.agent.manager:self._diagnostics=RunDiagnostics(self.agent.manager)
        return self._diagnostics
