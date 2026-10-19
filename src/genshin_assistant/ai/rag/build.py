"""Offline, versioned gameplay corpus builds with evidence and review gates."""
from dataclasses import dataclass,replace
from collections import Counter
from pathlib import Path
import hashlib,json,math,re,time
from genshin_assistant.common.paths import ASSETS
from genshin_assistant.ai.rag.temporal import version as parse_version,review_reason
from genshin_assistant.ai.rag.identity import genshin_source
from genshin_assistant.ai.rag.store import GuideChunk,MAX_FACET_CHUNKS,MAX_FACET_CHARS,MAX_FACET_SOURCES
from genshin_assistant.tools.providers.search import public_link

SECTIONS=('机制','武器','圣遗物','配队','循环','天赋')
STORAGE_SECTION={s:('操作' if s=='循环' else s) for s in SECTIONS}
TERMS={'机制':r'机制|技能|元素|伤害','武器':r'武器|单手剑|双手剑|长柄|法器|弓',
       '圣遗物':r'圣遗物|套装|词条','配队':r'配队|队伍|队友|组队','循环':r'循环|顺序|施放|轮转|操作','天赋':r'天赋|加点|升级|优先'}
GATE_VERSION='base-gate-v1'
POINTS={
    '机制':{'skill_effects':r'技能|战技|爆发|被动','trigger_conditions':r'触发|条件|持续|要求'},
    '武器':{'recommendations':r'推荐|优先|首选|选择','alternatives':r'替代|替换|备选'},
    '圣遗物':{'set':r'套装|件套','main_stats':r'主词条|主属性','sub_stats':r'副词条|副属性'},
    '配队':{'members':r'队伍|队友|配队|成员','constraints':r'限制|条件|要求|不能|兼容'},
    '循环':{'action_order':r'顺序|施放|轮转|操作|循环','energy':r'充能|能量'},
    '天赋':{'priority':r'优先|顺序|加点','levels':r'等级|级|升级'},
}
MAX_MANIFEST_BYTES=8_000_000


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def load_json(path,maximum=MAX_MANIFEST_BYTES):
    path=Path(path)
    if path.stat().st_size>maximum:raise ValueError('清单或策略文件过大。')
    return json.loads(path.read_text(encoding='utf-8'))


def load_plan(path=None):
    plan=load_json(path or ASSETS/'rag-base-plan.json')
    if not isinstance(plan,dict) or set(plan)!={'schema_version','characters','manual_characters','sample_percent','sample_seed','min_chars','min_sources','max_source_age_days'} or plan['schema_version']!=1:
        raise ValueError('基础库覆盖策略格式无效。')
    characters=plan['characters']
    if not isinstance(characters,list) or not 1<=len(characters)<=300 or any(not isinstance(c,str) or not 1<=len(c)<=80 for c in characters) or len(set(characters))!=len(characters):
        raise ValueError('策略角色清单无效。')
    if not isinstance(plan['manual_characters'],list) or any(not isinstance(c,str) for c in plan['manual_characters']) or not set(plan['manual_characters'])<=set(characters):raise ValueError('典型角色须属于覆盖清单。')
    for key,low,high in (('sample_percent',1,100),('min_chars',40,1000),('min_sources',1,8),('max_source_age_days',1,365)):
        if type(plan[key])is not int or not low<=plan[key]<=high:raise ValueError('基础库门禁参数无效。')
    if not isinstance(plan['sample_seed'],str) or not 1<=len(plan['sample_seed'])<=80:raise ValueError('抽检种子无效。')
    return plan


def template(plan,release_id,game_version,characters=None):
    scope=list(characters if characters is not None else plan['characters'])
    return {'schema_version':1,'release_id':release_id,'game_version':game_version,'characters':scope,
            'plan_sha256':digest(plan),'sources':[],'entries':[],'reviews':{}}


@dataclass(frozen=True)
class CheckedBuild:
    report: dict
    chunks: tuple
    manifest_sha256: str
    release_id: str
    game_version: str
    plan_sha256: str
    characters: tuple


def validate_manifest(path,plan=None,now=None):
    """Read source snapshots once. A failed report can never be published."""
    path=Path(path);plan=plan or load_plan();now=int(time.time()) if now is None else now
    manifest=load_json(path);errors=[];item_reports=[];chunks=[];coverage={};covered_points={};sources={}
    def error(code,item=''):errors.append({'code':code,'item':item})
    required={'schema_version','release_id','game_version','characters','plan_sha256','sources','entries','reviews'}
    if not isinstance(manifest,dict) or set(manifest)!=required:raise ValueError('构建清单字段无效。')
    release=manifest['release_id'];version=manifest['game_version'];scope=manifest['characters']
    if manifest['schema_version']!=1 or not isinstance(release,str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}',release):raise ValueError('清单版本或发布编号无效。')
    if not isinstance(version,str) or not re.fullmatch(r'\d{1,2}\.\d{1,2}',version):raise ValueError('适用版本须明确填写，例如 6.0；不能用抓取时间代替。')
    if not isinstance(scope,list) or not scope or any(not isinstance(c,str) for c in scope) or len(set(scope))!=len(scope) or not set(scope)<=set(plan['characters']):raise ValueError('发布角色范围须是覆盖策略的非空子集。')
    if manifest['plan_sha256']!=digest(plan):error('plan_changed')
    if not isinstance(manifest['sources'],list) or len(manifest['sources'])>2000 or not isinstance(manifest['entries'],list) or len(manifest['entries'])>5000 or not isinstance(manifest['reviews'],dict):raise ValueError('来源、条目或复核清单无效。')
    # Sample complete cells, not a publisher-selected subset of documents.
    cells=[(c,s) for c in scope for s in SECTIONS if c not in plan['manual_characters']]
    sampled=set(sorted(cells,key=lambda cell:digest([plan['sample_seed'],version,*cell]))[:math.ceil(len(cells)*plan['sample_percent']/100)])
    total_bytes=0
    for source in manifest['sources']:
        sid=source.get('id','') if isinstance(source,dict) else ''
        try:
            if set(source)-{'id','title','url','file','sha256','fetched_at','kind','source_published_at','source_updated_at'} or not {'id','title','url','file','sha256','fetched_at','kind'}<=set(source) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',sid) or sid in sources:raise ValueError()
            if not isinstance(source['title'],str) or not 1<=len(source['title'])<=300 or not public_link(source['url']) or not source['url'].startswith('https://') or not genshin_source(source):raise ValueError()
            if source['kind'] not in ('public_document','public_excerpt'):raise ValueError()
            stamp=source['fetched_at']
            if type(stamp)is not int or not now-plan['max_source_age_days']*86400<=stamp<=now:raise ValueError()
            for field in ('source_published_at','source_updated_at'):
                value=source.get(field,0)
                if type(value)is not int or not 0<=value<=stamp:raise ValueError()
            if source.get('source_published_at') and source.get('source_updated_at') and source['source_updated_at']<source['source_published_at']:raise ValueError()
            relative=Path(source['file']);snapshot=(path.parent/relative).resolve()
            if relative.is_absolute() or not snapshot.is_relative_to(path.parent.resolve()) or snapshot.stat().st_size>2_000_000:raise ValueError()
            raw=snapshot.read_bytes();total_bytes+=len(raw)
            if total_bytes>32_000_000:raise ValueError()
            if hashlib.sha256(raw).hexdigest()!=source['sha256']:raise ValueError()
            text=raw.decode('utf-8')
            if not text.strip():raise ValueError()
            sources[sid]=(dict(source),text)
        except (ValueError,TypeError,KeyError,OSError,UnicodeError):error('invalid_source_snapshot',sid)
    seen_ids=set();seen_quotes={};facet_chars={}
    for item in manifest['entries']:
        iid=item.get('id','') if isinstance(item,dict) else ''
        start=len(errors)
        try:
            if set(item)-{'id','character','section','source_id','quote','applicable_versions','game_version_from','game_version_to','release_status','update_policy','dependencies'} or not {'id','character','section','source_id','quote','applicable_versions'}<=set(item) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}',iid) or iid in seen_ids:raise ValueError()
            seen_ids.add(iid);character=item['character'];section=item['section'];quote=item['quote'];sid=item['source_id']
            if character not in scope or section not in SECTIONS or sid not in sources:raise ValueError()
            versions=item['applicable_versions']
            if not isinstance(versions,list) or not versions or len(versions)>30 or any(not isinstance(v,str) or not re.fullmatch(r'\d{1,2}\.\d{1,2}',v) for v in versions) or version not in versions:raise ValueError()
            lower=item.get('game_version_from',version);upper=item.get('game_version_to',version)
            if not parse_version(lower) or not parse_version(upper) or not parse_version(lower)<=parse_version(version)<=parse_version(upper):raise ValueError()
            # The declared range is explicit, independent of download chronology.
            release_status=item.get('release_status','unknown');policy=item.get('update_policy','version_environment')
            if release_status not in ('released','unknown') or policy not in ('stable_mechanics','version_environment'):raise ValueError()
            dependencies=item.get('dependencies',[])
            if not isinstance(dependencies,list) or len(dependencies)>100 or any(not isinstance(n,str) or not 1<=len(n)<=80 for n in dependencies):raise ValueError()
            source,text=sources[sid]
            if not isinstance(quote,str) or not plan['min_chars']<=len(quote)<=MAX_FACET_CHARS or quote not in text:raise ValueError()
            if character not in source['title']+quote or not re.search(TERMS[section],quote):raise ValueError()
            if re.search(r'未实装|爆料|预测|泄露|\bstoken\s*=|\bCookie\s*:|\bBearer\s+[A-Za-z0-9]',quote,re.I):raise ValueError()
            fingerprint=digest([character,quote]);previous=seen_quotes.get(fingerprint)
            if previous is not None: error('duplicate_evidence',iid)
            seen_quotes[fingerprint]=section
            cell=(character,section);facet_chars[cell]=facet_chars.get(cell,0)+len(quote)
            if facet_chars[cell]>MAX_FACET_CHARS:error('facet_too_large',iid)
            review_digest=digest({'item':item,'source':source,'version':version,'plan':digest(plan),'gate_version':GATE_VERSION})
            points=[key for key,pattern in POINTS[section].items() if re.search(pattern,quote)]
            human=character in plan['manual_characters'] or cell in sampled
            review=manifest['reviews'].get(iid)
            reviewed=False
            if review is not None:
                reviewed=(isinstance(review,dict) and set(review)=={'digest','decision','reviewer','note','reviewed_at'} and
                          review['digest']==review_digest and review['decision']=='approve' and
                          isinstance(review['reviewer'],str) and 1<=len(review['reviewer'].strip())<=80 and
                          isinstance(review['note'],str) and 4<=len(review['note'].strip())<=1000 and
                          type(review['reviewed_at'])is int and source['fetched_at']<=review['reviewed_at']<=now)
                if not reviewed:error('invalid_or_stale_review',iid)
            if human and not reviewed:error('manual_review_required',iid)
            item_reports.append({'id':iid,'review_digest':review_digest,'review_required':human,'reviewed':reviewed,'coverage_points':points})
            # Missing human approval must not count as stable coverage.
            if len(errors)==start:
                coverage.setdefault(cell,set()).add(source['url'])
                covered_points.setdefault(cell,set()).update(points)
                chunks.append(GuideChunk(quote,source['title'],source['url'],source['fetched_at'],character,STORAGE_SECTION[section],
                    content_kind='source',review_status='stable',release_id=release,applicable_version=version,
                    source_sha256=source['sha256'],entry_id=iid,coverage_points=json.dumps(points),
                    source_published_at=source.get('source_published_at',0),source_updated_at=source.get('source_updated_at',0),
                    verified_at=review['reviewed_at'] if reviewed else 0,game_version_from=lower,game_version_to=upper,
                    release_status=release_status,update_policy=policy,dependencies=json.dumps(dependencies,ensure_ascii=False)))
        except (ValueError,TypeError,KeyError):error('invalid_entry',iid)
    rows=[]
    for character in scope:
        for section in SECTIONS:
            urls=sorted(coverage.get((character,section),()))
            missing=sorted(set(POINTS[section])-covered_points.get((character,section),set()))
            complete=plan['min_sources']<=len(urls)<=MAX_FACET_SOURCES and not missing
            rows.append({'character':character,'section':section,'applicable_version':version,'sources':urls,'missing_points':missing,'complete':complete})
            if not complete:error('coverage_gap',character+'/'+section)
    report={'schema_version':1,'gate_version':GATE_VERSION,'valid':not errors,'release_id':release,'game_version':version,'plan_sha256':digest(plan),
            'min_sources':plan['min_sources'],'scope_characters':len(scope),'target_characters':len(plan['characters']),'scope_cells':len(rows),
            'covered_cells':sum(r['complete'] for r in rows),'unbuilt_characters':sorted(set(plan['characters'])-set(scope)),
            'coverage':rows,'entries':item_reports,'errors':errors,'quality_scope':'structural evidence + required human/sample attestation'}
    return CheckedBuild(report,tuple(chunks),digest(manifest),release,version,digest(plan),tuple(scope))


class BaseBuilder:
    def __init__(self,store,configuration,embedding):
        if configuration.get('_corpus','guides-v4-zh')!='guides-v4-zh':raise ValueError('基础库构建仅适用于攻略空间。')
        self.store=store;self.configuration=configuration;self.embedding=embedding

    def _verify_release(self,collection,release):
        rows=collection.get(where={'$and':[{'review_status':'stable'},{'release_id':release['release_id']}]},include=['metadatas'])
        cutoff=int(time.time())-self.configuration['max_age_days']*86400
        metadata=collection.metadata or {}
        target=metadata.get('current_game_version') or release['game_version']
        counts=Counter(row['entry_id'] for row in rows['metadatas'] if row['fetched_at']>=cutoff and
                       not review_reason(row,metadata,target,int(time.time()),self.configuration['max_age_days']))
        if dict(counts)!=release['entry_chunks'] or len(rows['ids'])!=release['chunk_count']:
            raise ValueError('发布资料缺失或已过期，不能激活或重复发布。')

    def publish(self,build):
        if not isinstance(build,CheckedBuild) or not build.report['valid']:raise ValueError('未通过全部门禁的构建不能发布。')
        with self.store.lock:
            metadata=self.store.collection(self.configuration).metadata or {}
            previous=metadata.get('releases',{}).get(build.release_id)
            if previous:
                if previous['manifest_sha256']!=build.manifest_sha256:raise ValueError('发布编号不可复用到不同清单。')
                if metadata.get('baseline',{}).get('release_id')!=build.release_id:raise ValueError('已有历史发布，请用 activate 显式回滚。')
                self._verify_release(self.store.collection(self.configuration),previous)
                return previous
            if len(metadata.get('releases',{}))>=16:raise ValueError('最多保留 16 个发布，请先 retire 非活动历史版本。')
        chunks=[];vectors=[];counts={};sizes={}
        cutoff=int(time.time())-self.configuration['max_age_days']*86400
        metadata=self.store.collection(self.configuration).metadata or {}
        target=metadata.get('current_game_version') or build.game_version
        if any(c.fetched_at<cutoff or review_reason(c.__dict__,metadata,target,int(time.time()),self.configuration['max_age_days']) for c in build.chunks):
            raise ValueError('来源超过复核期、版本不适用或变更后尚未复核，未发布。')
        for chunk in build.chunks:
            parts=self.embedding.split(chunk.text) if self.configuration.get('provider')=='local' else [chunk.text[i:i+3200] for i in range(0,len(chunk.text),3200)]
            for part in parts:
                cell=(chunk.topic,chunk.section);counts[cell]=counts.get(cell,0)+1;sizes[cell]=sizes.get(cell,0)+len(part)
                if counts[cell]>MAX_FACET_CHUNKS or sizes[cell]>MAX_FACET_CHARS or len(chunks)>=10000:raise ValueError('分块后的基础资料超过容量门禁。')
                chunks.append(replace(chunk,text=part))
        deadline=time.monotonic()+1800
        for start in range(0,len(chunks),32):vectors.extend(self.embedding.embed([c.text for c in chunks[start:start+32]],deadline=deadline))
        if len(vectors)!=len(chunks):raise ValueError('Embedding 返回数量不匹配，未发布。')
        release={'release_id':build.release_id,'game_version':build.game_version,'manifest_sha256':build.manifest_sha256,
                 'plan_sha256':build.plan_sha256,'gate_version':GATE_VERSION,'characters':list(build.characters),'covered_cells':build.report['covered_cells'],
                 'target_characters':build.report['target_characters'],'unbuilt_characters':build.report['unbuilt_characters'],
                 'min_sources':build.report['min_sources'],'chunk_count':len(chunks),'entry_chunks':dict(Counter(c.entry_id for c in chunks)),
                 'entry_cells':{c.entry_id:[c.topic,c.section] for c in chunks},'entry_ids':sorted({c.entry_id for c in chunks}),'published_at':int(time.time())}
        # One transaction: vectors, immutable release record and active pointer.
        # Failed embeddings/SQL cannot expose partial coverage or replace a base.
        with self.store.lock:
            collection=self.store.collection(self.configuration)
            with self.store.client.transaction():
                self.store.client.execute('SELECT 1 FROM ga_rag_spaces WHERE namespace=%s AND name=%s FOR UPDATE',(self.store.namespace,collection.name))
                metadata=dict(collection.metadata or {});releases=dict(metadata.get('releases',{}))
                previous=releases.get(build.release_id)
                if not previous and len(releases)>=16:raise ValueError('发布数量超过上限。')
                if previous:
                    if previous['manifest_sha256']!=build.manifest_sha256:raise ValueError('发布编号不可复用到不同清单。')
                    if metadata.get('baseline',{}).get('release_id')!=build.release_id:raise ValueError('已有历史发布，请用 activate 显式回滚。')
                    self._verify_release(collection,previous)
                    return previous
                self.store.upsert(self.configuration,chunks,vectors)
                releases[build.release_id]=release
                collection.modify({**metadata,'releases':releases,'baseline':release})
            self.store.topic_cache.clear()
        return release

    def activate(self,release_id):
        with self.store.lock:
            collection=self.store.collection(self.configuration)
            with self.store.client.transaction():
                self.store.client.execute('SELECT 1 FROM ga_rag_spaces WHERE namespace=%s AND name=%s FOR UPDATE',(self.store.namespace,collection.name))
                metadata=dict(collection.metadata or {});release=metadata.get('releases',{}).get(release_id)
                if not release:raise ValueError('发布不存在。')
                self._verify_release(collection,release)
                collection.modify({**metadata,'baseline':release})
            self.store.topic_cache.clear()
        return release

    def retire(self,release_id):
        with self.store.lock:
            collection=self.store.collection(self.configuration)
            with self.store.client.transaction():
                self.store.client.execute('SELECT 1 FROM ga_rag_spaces WHERE namespace=%s AND name=%s FOR UPDATE',(self.store.namespace,collection.name))
                metadata=dict(collection.metadata or {});releases=dict(metadata.get('releases',{}))
                if release_id==metadata.get('baseline',{}).get('release_id'):raise ValueError('不能移除当前活动发布。')
                if release_id not in releases:raise ValueError('发布不存在。')
                collection.delete(where={'$and':[{'review_status':'stable'},{'release_id':release_id}]})
                del releases[release_id];collection.modify({**metadata,'releases':releases})
            self.store.topic_cache.clear()
        return {'retired':release_id}


def corpus_status(store,configuration,plan=None):
    """Counts never equate a pending/legacy row with approved base coverage."""
    collection=store.collection(configuration);metadata=collection.metadata or {}
    rows=collection.get(include=['metadatas'])['metadatas'];counts={'pending':0,'legacy':0,'stable':0};active=metadata.get('baseline',{})
    cells={};points={};entries={};cutoff=int(time.time())-configuration['max_age_days']*86400
    for row in rows:
        status=row.get('review_status','legacy');counts[status]=counts.get(status,0)+1
        if status=='stable' and row.get('release_id')==active.get('release_id') and row['fetched_at']>=cutoff and not review_reason(row,metadata,metadata.get('current_game_version') or active.get('game_version',''),int(time.time()),configuration['max_age_days']):
            cell=(row['topic'],row['section']);cells.setdefault(cell,set()).add(row['url'])
            entries[row['entry_id']]=entries.get(row['entry_id'],0)+1
            try:points.setdefault(cell,set()).update(json.loads(row.get('coverage_points','[]')))
            except (ValueError,TypeError):pass
    partial_cells={tuple(active.get('entry_cells',{}).get(entry,())) for entry,count in active.get('entry_chunks',{}).items() if entries.get(entry,0)!=count}
    scope=active.get('characters',[]);gaps=[];plan=plan or load_plan()
    for character in scope:
        for section in SECTIONS:
            cell=(character,STORAGE_SECTION[section]);missing=sorted(set(POINTS[section])-points.get(cell,set()))
            partial=cell in partial_cells
            if len(cells.get(cell,()))<active.get('min_sources',1) or missing or partial:
                gaps.append({'character':character,'section':section,'applicable_version':active.get('game_version',''),'missing_points':missing})
    return {'layers':counts,'active_release':{k:v for k,v in active.items() if k not in ('entry_ids','entry_chunks','entry_cells')},'coverage_gaps':gaps,
            'scope_cells':len(scope)*6,'covered_cells':len(scope)*6-len(gaps),'legacy_is_approved':False,
            'unbuilt_characters':sorted(set(plan['characters'])-set(scope)),
            'target_cells':len(plan['characters'])*6,'plan_matches_current':active.get('plan_sha256')==digest(plan)}
