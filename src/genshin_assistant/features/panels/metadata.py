"""Versioned public game metadata. No account headers or downloaded executable code.

Enka provides canonical data. MIT miao data supplements names/elements/talents
and equipment IDs only. Scoring weights never come from miao's JS engine.
"""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json,re,time,uuid,requests

ELEMENT_MAP={'pyro':'Fire','hydro':'Water','cryo':'Ice','electro':'Electric','anemo':'Wind','geo':'Rock','dendro':'Grass'}
SLOT_ORDER=('EQUIP_BRACER','EQUIP_NECKLACE','EQUIP_SHOES','EQUIP_RING','EQUIP_DRESS')
WEIGHT_KEYS=('hp','atk','def','cpct','cdmg','mastery','recharge')
ROOT='https://raw.githubusercontent.com/'
SOURCES={
 'characters':ROOT+'EnkaNetwork/API-docs/master/store/characters.json',
 'loc':ROOT+'EnkaNetwork/API-docs/master/store/loc.json',
 'affixes':ROOT+'EnkaNetwork/API-docs/master/store/gi/affixes.json',
 'supplement':ROOT+'yoimiya-kokomi/miao-plugin/master/resources/meta-gs/character/data.json',
 'artifacts':ROOT+'yoimiya-kokomi/miao-plugin/master/resources/meta-gs/artifact/data.json',
 'weights':ROOT+'SkeathyTomas/genshin_artifact_auxiliary/main/src/character.json',
 **{kind:ROOT+'yoimiya-kokomi/miao-plugin/master/resources/meta-gs/weapon/'+kind+'/data.json' for kind in ('sword','bow','polearm','claymore','catalyst')}}

def label(value):
    if not isinstance(value,str) or not value or len(value)>100 or any(not c.isprintable() for c in value):raise ValueError('资料名称无法确认。')
    return value

def table(value,maximum=50000):
    if not isinstance(value,dict) or not value or len(value)>maximum:raise ValueError('资料表结构无法确认。')
    return value

def atomic_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');temp.replace(path)
    finally:temp.unlink(missing_ok=True)

def read_json(path,limit=8_000_000):
    path=Path(path)
    if path.stat().st_size>limit:raise ValueError('资料文件过大。')
    return json.loads(path.read_text('utf-8'))

def get_public_json(url):
    # Only predeclared public metadata URLs, with an independent anonymous request.
    if url not in SOURCES.values():raise ValueError('资料来源不受支持。')
    with requests.get(url,headers={'User-Agent':'GenshinAssistant/PublicGameMetadata','Accept':'application/json'},timeout=(5,10),stream=True,allow_redirects=False) as response:
        if response.status_code!=200:raise ValueError('资料更新未完成。')
        raw=bytearray();start=time.monotonic()
        for chunk in response.iter_content(65536):
            raw.extend(chunk)
            if len(raw)>6_000_000 or time.monotonic()-start>15:raise ValueError('资料读取超时或过大。')
    return table(json.loads(raw))

def supplement(raw_characters,raw_artifacts,weapon_tables):
    chars={};pieces={};weapons={}
    for key,row in table(raw_characters,1000).items():
        if not re.fullmatch(r'1\d{7}',str(key)) or not isinstance(row,dict):continue
        name=label(row.get('name'));elem=ELEMENT_MAP.get(row.get('elem'))
        if not elem:continue # Traveller needs its canonical elemental depot metadata.
        skill=table(row.get('talentId'),30);order=[];candidates=[]
        for kind in ('a','e','q'):
            ids=[int(k) for k,v in skill.items() if v==kind and re.fullmatch(r'\d{1,8}',str(k))]
            if not 1<=len(ids)<=20:raise ValueError('角色天赋顺序无法确认。')
            order.append(ids[0]);candidates.append(ids)
        cons=row.get('talentCons',{})
        if not isinstance(cons,dict) or any(type(v) is not int or not 0<=v<=6 for v in cons.values()):raise ValueError('命座资料无法确认。')
        chars[str(key)]={'name':name,'Element':elem,'SkillOrder':order,'SkillCandidates':candidates,'TalentCons':{k:cons.get(k,0) for k in ('a','e','q')}}
    for row in table(raw_artifacts,500).values():
        if not isinstance(row,dict):raise ValueError('套装资料无法确认。')
        name=label(row.get('name'));idxs=table(row.get('idxs'),5)
        for index,slot in enumerate(SLOT_ORDER,1):
            item=idxs.get(str(index))
            if item is None:continue # Tiara-only sets have a single part.
            identity=item.get('id')
            if type(identity) is not int or not 1000<=identity<=999999:raise ValueError('圣遗物编号无法确认。')
            pieces[str(identity//10)]={'name':label(item.get('name')),'set':name,'slot':slot}
    for data in weapon_tables:
        for key,row in table(data,1000).items():
            if re.fullmatch(r'\d{5}',str(key)) and isinstance(row,dict):weapons[str(key)]=label(row.get('name'))
    if len(chars)<50 or len(pieces)<100 or len(weapons)<100:raise ValueError('补充资料不完整。')
    return {'characters':chars,'artifacts':pieces,'weapons':weapons}

def reference_weights(raw):
    names={'生命值':'hp','攻击力':'atk','防御力':'def','暴击率':'cpct','暴击伤害':'cdmg','元素精通':'mastery','元素充能效率':'recharge'}
    result={}
    for name,row in table(raw,1000).items():
        if not row or name.startswith('----') or ('-' in name and not name.startswith('旅行者-')):continue
        label(name)
        if not isinstance(row,dict) or set(row)!=set(names):raise ValueError('参考权重资料无法确认。')
        values={names[k]:v*100 for k,v in row.items() if type(v) in (int,float) and 0<=v<=2}
        if len(values)!=7:raise ValueError('参考权重数值无法确认。')
        result[name]=values
    if len(result)<50:raise ValueError('参考权重资料不完整。')
    return result

def validate_bundle(value):
    if not isinstance(value,dict) or value.get('schema')!=1:raise ValueError('资料版本不受支持。')
    for name in ('characters','loc','affixes','weights','supplement'):table(value.get(name))
    for k,row in value['characters'].items():
        if not re.fullmatch(r'1\d{7}(?:-\d{1,8})?',k) or not isinstance(row,dict):raise ValueError('角色资料编号无法确认。')
        order=row.get('SkillOrder',[])
        if not isinstance(order,list) or len(order)>10 or any(type(i) is not int or not 0<=i<10**8 for i in order):raise ValueError('天赋资料无法确认。')
    for k,v in value['loc'].items():
        if not isinstance(k,str) or not (re.fullmatch(r'(\d{1,14}|FIGHT_PROP_[A-Z_]+)',k) or k in ('abyss','theater','stygian','achievements','level')):raise ValueError('名称索引无法确认。')
        label(v)
    for k,row in value['affixes'].items():
        if not re.fullmatch(r'\d{1,8}',k) or not isinstance(row,dict) or type(row.get('Value')) not in (int,float) or not 0<=row['Value']<=1000000 or type(row.get('PropType')) is not int:raise ValueError('强化档位资料无法确认。')
    for name,row in value['weights'].items():
        label(name)
        if not isinstance(row,dict) or set(row)!=set(WEIGHT_KEYS) or any(type(v) not in (int,float) or not 0<=v<=200 for v in row.values()):raise ValueError('参考权重资料无法确认。')
    extra=value['supplement']
    for key in ('characters','artifacts','weapons'):table(extra.get(key),5000)
    for k,row in extra['characters'].items():
        if not re.fullmatch(r'1\d{7}',k) or not isinstance(row,dict) or row.get('Element') not in ELEMENT_MAP.values():raise ValueError('补充角色资料无法确认。')
        label(row.get('name'))
        if not isinstance(row.get('SkillOrder'),list) or len(row['SkillOrder'])!=3 or any(type(i) is not int or not 0<i<10**8 for i in row['SkillOrder']):raise ValueError('补充天赋资料无法确认。')
        candidates=row.get('SkillCandidates',[ [i] for i in row['SkillOrder'] ])
        if not isinstance(candidates,list) or len(candidates)!=3 or any(not isinstance(group,list) or not 1<=len(group)<=20 or any(type(i) is not int or not 0<i<10**8 for i in group) for group in candidates):raise ValueError('补充天赋变体无法确认。')
        if not isinstance(row.get('TalentCons'),dict) or any(type(v) is not int or not 0<=v<=6 for v in row['TalentCons'].values()):raise ValueError('补充命座资料无法确认。')
    for k,row in extra['artifacts'].items():
        if not re.fullmatch(r'\d{3,5}',k) or not isinstance(row,dict) or row.get('slot') not in SLOT_ORDER:raise ValueError('补充圣遗物资料无法确认。')
        label(row.get('name'));label(row.get('set'))
    for k,v in extra['weapons'].items():
        if not re.fullmatch(r'\d{5}',k):raise ValueError('补充武器资料无法确认。')
        label(v)
    if type(value.get('updated_at')) not in (int,float) or not 0<=value['updated_at']<=time.time()+86400:raise ValueError('资料更新时间无法确认。')
    return value

class MetadataStore:
    def __init__(self,assets,folder=None):
        self.assets=Path(assets);self.folder=Path(folder) if folder else None;self.last_attempt=0
    def load(self):
        bundled=validate_bundle(read_json(self.assets/'panel-metadata.json'))
        if self.folder:
            try:
                cached=validate_bundle(read_json(self.folder/'metadata-v1.json'))
                if cached['updated_at']>=bundled['updated_at']:return cached
            except (OSError,ValueError,KeyError,TypeError):pass
        return bundled
    def refresh(self,force=False):
        old=self.load();now=time.time()
        if not force and (now-old['updated_at']<86400 or now-self.last_attempt<900):return old,'已使用本地最新资料。'
        self.last_attempt=now
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                data=dict(zip(SOURCES,pool.map(get_public_json,SOURCES.values())))
            loc=table(data['loc'].get('zh-cn'));extra=supplement(data['supplement'],data['artifacts'],[data[k] for k in ('sword','bow','polearm','claymore','catalyst')])
            new=validate_bundle({'schema':1,'updated_at':now,'characters':data['characters'],'loc':loc,'affixes':data['affixes'],'weights':reference_weights(data['weights']),'supplement':extra})
            # Never replace a richer snapshot with an incomplete public response.
            if any(len(new[k])<len(old[k]) for k in ('characters','loc','affixes','weights')) or any(len(new['supplement'][k])<len(old['supplement'][k]) for k in extra):raise ValueError('资料更新不完整。')
            if self.folder:atomic_json(self.folder/'metadata-v1.json',new)
            return new,'角色、装备与参考权重资料已更新。'
        except Exception:return old,'资料更新未完成，已继续使用本地资料；可稍后重试。'
