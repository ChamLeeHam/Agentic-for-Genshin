"""Public Character Showcase -> independently drawn artifact appraisal cards.

EnkaNetwork/API-docs defines the protocol and game metadata. Default character
weights follow the public Teyvat-reference snapshot in 刻晴办公桌 (Apache-2.0).
Score coefficients are independent from average-roll counts. Skirk was checked
against two user supplied mini-app screenshots; other characters use a public
snapshot, not a claim of synchronization with the closed-source mini-app.
This service reads public showcases. Authenticated roster data is kept in the
separate miyoushe_panels module and shares only the scoring/rendering engine.
"""
from pathlib import Path
from datetime import datetime
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from PIL import Image,ImageDraw,ImageOps
import copy,hashlib,io,json,math,re,sys,threading,time,uuid
import requests
from genshin_assistant.features.battles.records import font,BattleService
from genshin_assistant.features.panels.metadata import MetadataStore,atomic_json,read_json,WEIGHT_KEYS
from genshin_assistant.common.concurrency import RESOURCE_LOCKS
from urllib.parse import quote,urlparse

from genshin_assistant.common.paths import ASSETS
UA='GenshinAssistant/1.0 (CharacterShowcase; Ricardo.CHEN)'
LOCK=threading.RLock()
class PanelError(ValueError):pass

class NoAmbientAuth(requests.auth.AuthBase):
    """Keep system proxy routing without acquiring netrc credentials."""
    def __call__(self,request):return request

PROPS={2:'HP',3:'HP_PERCENT',5:'ATTACK',6:'ATTACK_PERCENT',8:'DEFENSE',9:'DEFENSE_PERCENT',20:'CRITICAL',22:'CRITICAL_HURT',23:'CHARGE_EFFICIENCY',28:'ELEMENT_MASTERY'}
PROPS={k:'FIGHT_PROP_'+v for k,v in PROPS.items()}
KEYS={'HP':'hp','HP_PERCENT':'hp','ATTACK':'atk','ATTACK_PERCENT':'atk','DEFENSE':'def','DEFENSE_PERCENT':'def',
      'CRITICAL':'cpct','CRITICAL_HURT':'cdmg','CHARGE_EFFICIENCY':'recharge','ELEMENT_MASTERY':'mastery'}
FLAT={'FIGHT_PROP_HP':('hp','1'),'FIGHT_PROP_ATTACK':('atk','4'),'FIGHT_PROP_DEFENSE':('def','7')}
SLOTS={'EQUIP_BRACER':'生之花','EQUIP_NECKLACE':'死之羽','EQUIP_SHOES':'时之沙','EQUIP_RING':'空之杯','EQUIP_DRESS':'理之冠'}
ELEMENTS={'Fire':('火','#FFB078'),'Water':('水','#71BDFF'),'Ice':('冰','#A8E5F3'),'Electric':('雷','#D9B4FF'),'Wind':('风','#6EE0C6'),'Rock':('岩','#EFCB78'),'Grass':('草','#B5DD77')}
# Percentage values here are display units (10.5%, not 0.105).
# Fixed coefficients: public reference doc.py. Average values: score.py.
# Flat effective entries use 0.3 average rolls, confirmed by both screenshots.
SCORE_COEFFICIENTS=dict(zip(PROPS.values(),(0.01716,1.33,0.199,1.33,0.2211,1.06,2,1,1.1979,0.33)))
AVERAGE_ROLLS=dict(zip(PROPS.values(),(254,4.975,16.75,4.975,19.75,6.2,3.3,6.6,5.5,19.75)))
SCORING_VERSION='提瓦特参考 v2'

def display_round(value,places=0):
    # All scores are nonnegative; use ordinary half-up, not Python bankers rounding.
    factor=10**places
    result=math.floor(value*factor+0.5)/factor
    return int(result) if places==0 else result

def weight_text(weights):
    names={'atk':'攻击','hp':'生命','def':'防御','cpct':'暴击','cdmg':'暴伤','mastery':'精通','recharge':'充能'}
    return ' / '.join(names[k]+' '+f'{weights.get(k,0):g}%' for k in names if weights.get(k,0)>0) or '暂无权重'
PRESETS={
 '自动':None,
 '攻击双暴':{'atk':75,'cpct':100,'cdmg':100,'recharge':35},
 '生命双暴':{'hp':100,'cpct':100,'cdmg':100,'recharge':55},
 '防御双暴':{'def':100,'cpct':100,'cdmg':100,'recharge':35},
 '精通双暴':{'mastery':100,'cpct':100,'cdmg':100,'recharge':35},
 '精通辅助':{'mastery':100,'recharge':75},
 '生命辅助':{'hp':100,'recharge':100},
 '防御辅助':{'def':100,'recharge':100},
 '攻击辅助':{'atk':100,'recharge':100},
}

def uid_check(value):
    value=str(value or '')
    if not re.fullmatch(r'[1-9]\d{8,9}',value):raise PanelError('请输入 9 或 10 位原神 UID。')
    return value
def finite(value,minimum=0,maximum=10**9):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not minimum<=value<=maximum:raise PanelError('角色面板数值无法确认，请重新获取。')
    return float(value)
def integer(value,low=0,high=10**10):
    if isinstance(value,str) and re.fullmatch(r'\d{1,12}',value):value=int(value)
    n=finite(value,low,high)
    if int(n)!=n:raise PanelError('角色面板编号无法确认。')
    return int(n)
def safe_text(value,limit=45):return ''.join(c for c in str(value or '') if c.isprintable())[:limit]
def icon_name(value):
    if isinstance(value,str) and len(value)<=2048:
        try:
            parsed=urlparse(value)
            if parsed.scheme=='https' and parsed.hostname in ('act-webstatic.mihoyo.com','upload-bbs.miyoushe.com') and parsed.port in (None,443) and not parsed.username and not parsed.password:return value
        except ValueError:pass
    return value if isinstance(value,str) and (re.fullmatch(r'(UI_|Skill_)[A-Za-z0-9_]{1,145}',value) or re.fullmatch(r'MIAO_CHAR_1\d{7}',value)) else ''
def array(value,limit):
    if not isinstance(value,list) or len(value)>limit:raise PanelError('角色面板结构发生变化，请重新获取。')
    return value
def public_json(url,limit,session=None):
    try:
        with (session or requests.Session()).get(url,headers={'User-Agent':UA,'Accept':'application/json'},timeout=(8,20),stream=True,allow_redirects=False) as response:
            if response.status_code!=200:
                message={400:'UID 格式不受支持。',404:'未找到此 UID。',424:'展柜服务暂不可用，可能正在维护。',429:'查询过于频繁，请稍后再试。',500:'展柜服务暂时异常。',503:'展柜服务暂不可用。'}.get(response.status_code,'展柜查询未完成，请稍后再试。')
                raise PanelError(message)
            raw=bytearray();started=time.monotonic()
            for chunk in response.iter_content(65536):
                raw.extend(chunk)
                if len(raw)>limit or time.monotonic()-started>30:raise PanelError('展柜返回内容过大或读取超时。')
        result=json.loads(raw)
        if not isinstance(result,dict):raise PanelError('展柜返回格式无法确认。')
        return result
    except PanelError:raise
    except Exception:raise PanelError('展柜网络请求未完成，请检查网络后再试。') from None

class Metadata:
    def __init__(self,folder=None):
        self.store=MetadataStore(ASSETS,folder)
        self.guide=json.loads((ASSETS/'panel-guide-weights.json').read_text('utf-8'))
        self.pieces=json.loads((ASSETS/'panel-artifact-names.json').read_text('utf-8'))
        self.apply(self.store.load())
    def apply(self,value):
        self.characters={k:dict(v) for k,v in value['characters'].items()}
        self.loc=dict(value['loc']);self.weights=value['weights'];self.extra=value['supplement'];self.affixes=value['affixes']
        self.updated_at=value['updated_at']
        for key,extra in self.extra['characters'].items():
            if key not in self.characters:
                info=dict(extra);info['NameTextMapHash']='supplement-'+key;info['PortraitKey']='MIAO_CHAR_'+key
                self.characters[key]=info;self.loc['supplement-'+key]=extra['name']
        self.maximum={}
        for identity,roll in self.affixes.items():
            prop=PROPS.get(roll['PropType'])
            if identity.startswith('5') and prop:
                value=roll['Value']*(100 if percent(prop) else 1)
                self.maximum[prop]=max(self.maximum.get(prop,0),value)
    def reload(self):self.apply(self.store.load())
    def refresh(self,force=False):
        value,message=self.store.refresh(force);self.apply(value)
        return {'message':message,'updated_at':datetime.fromtimestamp(self.updated_at).isoformat(timespec='seconds')}
    def override_path(self):return self.store.folder/'角色权重.json' if self.store.folder else None
    def overrides(self):
        try:
            value=read_json(self.override_path(),200_000)
            if not isinstance(value,dict) or len(value)>500:return {}
            for k,row in value.items():
                if not re.fullmatch(r'1\d{7}(?:-\d{1,8})?',k) or not isinstance(row,dict) or row.get('source') not in ('提瓦特小助手','养成参考','自定义'):return {}
                weights=row.get('weights')
                if not isinstance(weights,dict) or set(weights)!=set(WEIGHT_KEYS):return {}
                for v in weights.values():finite(v,0,200)
            return value
        except (OSError,TypeError,ValueError):return {}
    def weight_key(self,raw):
        key=str(integer(raw.get('avatarId'),10000000,19999999))
        if raw['avatarId'] in (10000005,10000007):key+='-'+str(integer(raw.get('skillDepotId'),0,10**8-1))
        return key
    def name(self,identity,fallback):return safe_text(self.loc.get(str(identity),fallback))
    def character(self,raw):
        identity=str(integer(raw.get('avatarId'),10000000,19999999))
        depot=raw.get('skillDepotId')
        info=dict(self.characters.get(identity+'-'+str(depot),self.characters.get(identity,{})))
        candidates=info.get('SkillCandidates')
        if candidates:
            skills=raw.get('skillLevelMap',{})
            info['SkillOrder']=[next((i for i in group if str(i) in skills),group[0]) for group in candidates]
        return identity,info

def percent(prop):return prop not in (*FLAT,'FIGHT_PROP_ELEMENT_MASTERY','FIGHT_PROP_BASE_ATTACK')
def prop_display(prop,value,meta):
    name=meta.name(prop,prop.replace('FIGHT_PROP_','')).replace('元素充能效率','充能效率').replace('元素伤害加成','伤害加成')
    return name,format(value,'.1f')+'%' if percent(prop) else str(round(value))
def choose_weights(raw,name,strategy,meta):
    if strategy not in PRESETS:raise PanelError('评分方案不存在，请选择列表中的方案。')
    if strategy!='自动':return dict(PRESETS[strategy]),'手动 · '+strategy,''
    personal=meta.overrides().get(meta.weight_key(raw))
    if personal:return dict(personal['weights']),personal['source']+'（手动录入） · '+name,'当前使用你保存的角色权重；该角色所有 UID 共用，可在“调整角色权重”中修改或恢复默认。'
    _,info=meta.character(raw)
    lookup='旅行者-'+ELEMENTS.get(info.get('Element'),('未知',''))[0] if raw.get('avatarId') in (10000005,10000007) else name
    weights=meta.weights.get(lookup)
    if weights is None:
        guide=meta.guide.get(str(raw.get('avatarId')))
        if guide:return dict(guide['weights']),guide['label']+' · '+name,guide['note']
        return {},'未配置','此角色尚无默认权重，请选择评分方案或录入小程序权重；当前不计算分数。'
    return dict(weights),'提瓦特参考权重 · '+lookup,'公开权重快照；丝柯克已按两张提瓦特小助手截图校验。其他角色及不同配装可能有版本差异，可切换方案。'
def artifact(raw,weights,base,meta):
    flat=raw.get('flat');detail=raw.get('reliquary')
    if not isinstance(flat,dict) or not isinstance(detail,dict):raise PanelError('圣遗物结构无法确认。')
    slot=flat.get('equipType')
    if slot not in SLOTS:raise PanelError('圣遗物部位无法确认。')
    level=integer(detail.get('level'),1,21)-1;rarity=integer(flat.get('rankLevel'),1,5)
    main=flat.get('reliquaryMainstat')
    if not isinstance(main,dict) or not isinstance(main.get('mainPropId'),str):raise PanelError('圣遗物主属性缺失。')
    main_prop=main['mainPropId'];main_value=finite(main.get('statValue'))
    main_name,main_text=prop_display(main_prop,main_value,meta)
    subs=[];seen=set();total=0
    for stat in array(flat.get('reliquarySubstats',[]),4):
        if not isinstance(stat,dict):raise PanelError('圣遗物副词条无法确认。')
        prop=stat.get('appendPropId');value=finite(stat.get('statValue'))
        if prop not in meta.maximum or prop in seen or prop==main_prop:raise PanelError('圣遗物词条重复或类型无法确认。')
        seen.add(prop);key=KEYS[prop.replace('FIGHT_PROP_','')];weight=weights.get(key,0)/100
        score=value*SCORE_COEFFICIENTS[prop]*weight;total+=score
        # Count effective average rolls, not upgrades, and do not apply score
        # weights a second time. A flat stat contributes 0.3 of an average roll.
        entries=value/AVERAGE_ROLLS[prop]*(0.3 if prop in FLAT else 1) if weight>0 else 0
        label,display=prop_display(prop,value,meta)
        subs.append({'prop':prop,'name':label,'value':value,'text':display,'weight':weight,'effective':weight>0,'score':round(score,4),'entries_raw':entries,'group':key})
    counts=Counter();sums=Counter();valid=True;rolls=detail.get('appendPropIdList')
    if not isinstance(rolls,list) or not rolls or len(rolls)>9:valid=False
    else:
        for identity in rolls:
            roll=meta.affixes.get(str(identity));prop=PROPS.get(roll['PropType']) if roll else None
            if prop not in seen or not str(identity).startswith(str(rarity)):valid=False;break
            counts[prop]+=1;sums[prop]+=roll['Value']*(100 if percent(prop) else 1)
        for stat in subs:
            if not counts[stat['prop']] or abs(sums[stat['prop']]-stat['value'])>(0.2 if percent(stat['prop']) else 2):valid=False
    for stat in subs:
        stat['upgrades']=counts[stat['prop']]-1 if valid else None
    effective_raw=sum(s['entries_raw'] for s in subs)
    effective_rolls=sum(counts[s['prop']] for s in subs if s['effective']) if valid else None
    # The verified example uses a full-level five-star crit circlet: +20.
    # Avoid extrapolating this adjustment to other mains, rarities or levels.
    main_bonus=20 if weights and slot=='EQUIP_DRESS' and rarity==5 and level==20 and main_prop in ('FIGHT_PROP_CRITICAL','FIGHT_PROP_CRITICAL_HURT') and weights.get(KEYS[main_prop.replace('FIGHT_PROP_','')],0)==100 else 0
    total+=main_bonus
    set_name=meta.name(flat.get('setNameTextMapHash',flat.get('setNameTextHashMap')),'未知套装')
    part_name=meta.pieces.get(set_name,{}).get(slot,SLOTS[slot])
    extra=meta.extra['artifacts'].get(str(integer(raw.get('itemId',0))//10),{})
    if extra.get('slot')==slot:
        if set_name=='未知套装':set_name=extra['set']
        part_name=extra['name']
    return {'slot':slot,'slot_name':SLOTS[slot],'name':meta.name(flat.get('nameTextMapHash',flat.get('nameTextHashMap')),part_name),
            'set':set_name,'level':level,'rarity':rarity,'icon':icon_name(flat.get('icon')),
            'main':{'prop':main_prop,'name':main_name,'text':main_text},'substats':subs,'score':display_round(total) if weights else None,'score_raw':total if weights else None,'main_bonus':main_bonus,
            'effective':display_round(effective_raw,1) if weights else None,'effective_raw':effective_raw if weights else None,'effective_rolls':effective_rolls if weights else None,
            'rolls':len(rolls) if valid else None,'effective_types':sum(s['effective'] for s in subs) if weights else None}

def normalize(raw,uid,nickname,strategy,meta):
    if not isinstance(raw,dict):raise PanelError('角色面板结构无法确认。')
    identity,info=meta.character(raw);name=meta.name(info.get('NameTextMapHash'),'角色 '+identity)
    props=raw.get('propMap',{});fight=raw.get('fightPropMap',{})
    if not isinstance(props,dict) or not isinstance(fight,dict):raise PanelError('角色属性结构无法确认。')
    level=integer(props.get('4001',{}).get('val',0),0,100)
    base={k:finite(v) for k,v in fight.items() if k in ('1','4','7')}
    weights,rule,notice=choose_weights(raw,name,strategy,meta)
    arts={};weapon=None
    for equip in array(raw.get('equipList',[]),6):
        if not isinstance(equip,dict):raise PanelError('角色装备结构无法确认。')
        if 'reliquary' in equip:
            piece=artifact(equip,weights,base,meta)
            if piece['slot'] in arts:raise PanelError('同一部位出现多件圣遗物。')
            arts[piece['slot']]=piece
        elif 'weapon' in equip:
            if weapon is not None:raise PanelError('角色武器重复。')
            flat=equip.get('flat',{});details=equip['weapon'];affix=details.get('affixMap',{})
            weapon={'name':meta.name(flat.get('nameTextMapHash',flat.get('nameTextHashMap')),meta.extra['weapons'].get(str(integer(equip.get('itemId',0))),'武器')),'icon':icon_name(flat.get('icon')),
                    'level':integer(details.get('level'),1,100),'refinement':integer(next(iter(affix.values()),0),0,4)+1}
    stats=[]
    for key,label,fraction in (('2000','生命值',False),('2001','攻击力',False),('2002','防御力',False),('28','元素精通',False),('20','暴击率',True),('22','暴击伤害',True),('23','元素充能',True)):
        value=finite(fight[key],-1 if key=='20' else 0) if key in fight else None
        stats.append({'name':label,'text':'—' if value is None else f'{value*100:.1f}%' if fraction else str(round(value))})
    element=info.get('Element','');damage_id={'Fire':'40','Water':'42','Ice':'46','Electric':'41','Wind':'44','Rock':'45','Grass':'43'}.get(element,'30')
    value=finite(fight[damage_id]) if damage_id in fight else None
    stats.append({'name':ELEMENTS.get(element,('物理',''))[0]+'伤害加成','text':f'{value*100:.1f}%' if value is not None else '—'})
    talents=[];skill_map=raw.get('skillLevelMap',{});extra=raw.get('proudSkillExtraLevelMap',{})
    for i,key in enumerate(info.get('SkillOrder',[])[:3]):
        skill=skill_map.get(str(key));plus=extra.get(str(info.get('ProudMap',{}).get(str(key))),0)
        if 'TalentCons' in info and not extra:
            threshold=info['TalentCons'].get(('a','e','q')[i],0)
            plus=3 if threshold and len(array(raw.get('talentIdList',[]),6))>=threshold else 0
        talents.append(str(integer(skill,1,15)+integer(plus,0,3)) if skill is not None else '—')
    pieces=[arts.get(slot) for slot in SLOTS];complete=bool(weights) and len(arts)==5
    score=display_round(sum(a['score_raw'] for a in arts.values())) if complete else None
    groups=Counter()
    for art in arts.values():
        for stat in art['substats']:
            groups['crit' if stat['group'] in ('cpct','cdmg') else stat['group']]+=stat['entries_raw']
    return {'uid':uid,'character_id':identity,'name':name,'nickname':safe_text(nickname),'level':level,
            'cons':len(array(raw.get('talentIdList',[]),6)),'talents':talents,'element':element,
            'icon':icon_name(info.get('PortraitKey',info.get('SideIconName','').replace('_Side_','_'))),'weapon':weapon,'stats':stats,'artifacts':pieces,
            'strategy':strategy,'rule':rule,'weights':weights,'weight_text':weight_text(weights),'notice':notice,'score':score,
            'effective':display_round(sum(a['effective_raw'] for a in arts.values()),1) if complete else None,
            'effective_groups':{k:display_round(v,1) for k,v in groups.items() if v>0} if complete else {},
            'fetched_at':datetime.now().isoformat(timespec='seconds'),'source':'Enka.Network · 游戏公开角色展柜','version':SCORING_VERSION}

class IconCache:
    def __init__(self,folder,metadata=None):self.folder=Path(folder);self.folder.mkdir(parents=True,exist_ok=True);self.meta=metadata
    def get(self,name,network=True):
        name=icon_name(name)
        if not name:return None
        path=self.folder/(hashlib.sha256(name.encode()).hexdigest()+'.png')
        try:
            if path.is_file():
                with Image.open(path) as image:
                    if image.width*image.height<=8_000_000:return image.convert('RGBA')
            if name.startswith('MIAO_CHAR_'):
                bundled=ASSETS/'panel-portraits'/(name[10:]+'.webp')
                if bundled.is_file():
                    with Image.open(bundled) as image:
                        if image.width*image.height<=8_000_000:return image.convert('RGBA')
            if not network:return None
            if name.startswith('https://'):url=name
            elif name.startswith('MIAO_CHAR_'):
                identity=name[10:]
                row=(self.meta.extra['characters'].get(identity,{}) if self.meta else {})
                title=row.get('name','')
                if not re.fullmatch(r'[A-Za-z0-9\u4e00-\u9fff·]{1,40}',title):return None
                url='https://raw.githubusercontent.com/yoimiya-kokomi/miao-plugin/master/resources/meta-gs/character/'+quote(title,safe='')+'/imgs/face.webp'
            else:url='https://enka.network/ui/'+name+'.png'
            with requests.get(url,headers={'User-Agent':UA},auth=NoAmbientAuth(),timeout=(5,10),stream=True,allow_redirects=False) as response:
                if response.status_code!=200:return None
                raw=bytearray();start=time.monotonic()
                for chunk in response.iter_content(65536):
                    raw.extend(chunk)
                    if len(raw)>3_000_000 or time.monotonic()-start>15:return None
            with Image.open(io.BytesIO(raw)) as image:
                if image.format not in ('PNG','WEBP','JPEG') or image.width*image.height>8_000_000:return None
                result=image.convert('RGBA')
            temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
            try:result.save(temp,format='PNG');temp.replace(path)
            finally:temp.unlink(missing_ok=True)
            return result
        except Exception:return None

def render(report,cache,destination,network=True):
    image=Image.new('RGB',(1500,1140),'#101B2C');draw=ImageDraw.Draw(image)
    accent=ELEMENTS.get(report['element'],('', '#D4BF85'))[1]
    def box(bounds,fill='#1D2B40'):draw.rounded_rectangle(bounds,radius=20,fill=fill,outline='#34465E',width=2)
    def write(x,y,text,size=23,color='#E8EDF6',bold=False,width=None):
        text=safe_text(text,220);f=font(size,bold)
        if width:
            while text and draw.textlength(text,font=f)>width:text=text[:-2]+'…' if not text.endswith('…') else text[:-2]+'…'
        draw.text((x,y),text,font=f,fill=color)
    names=[report['icon'],(report['weapon'] or {}).get('icon','')]+[a['icon'] for a in report['artifacts'] if a]
    icons={}
    if network:
        with ThreadPoolExecutor(max_workers=3) as pool:
            icons=dict(zip(names,pool.map(cache.get,names)))
    else:icons={name:cache.get(name,False) for name in names}
    def picture(name,bounds):
        icon=icons.get(name)
        if icon:
            resized=ImageOps.contain(icon,(bounds[2]-bounds[0],bounds[3]-bounds[1]),Image.Resampling.LANCZOS)
            image.paste(resized,(bounds[0]+(bounds[2]-bounds[0]-resized.width)//2,bounds[1]+(bounds[3]-bounds[1]-resized.height)//2),resized)
            return True
        return False
    box((30,30,1470,356));draw.rounded_rectangle((46,46,314,340),radius=16,fill='#263D51')
    if not picture(report['icon'],(40,50,320,330)):
        write(83,147,report['name'],32,accent,True,210);write(88,207,'角色图标暂不可用',18,'#91A7C2')
    write(340,49,report['name'],43,accent,True,510)
    write(340,110,f"Lv.{report['level']}   {report['cons']} 命   天赋 {' / '.join(report['talents'])}",23,width=660)
    write(340,153,f"{report['nickname']} · UID {report['uid']}",20,'#91A7C2',width=660)
    for i,stat in enumerate(report['stats']):
        x=340+(i%4)*190;y=205+(i//4)*63
        write(x,y,stat['name'],17,'#91A7C2');write(x,y+24,stat['text'],25,bold=True)
    box((1130,49,1452,338),'#24394A');write(1153,67,'圣遗物参考总分',23,accent,True)
    write(1153,109,'—' if report['score'] is None else str(report['score']),57,accent,True)
    write(1153,187,'有效词条 '+('—' if report['effective'] is None else f"{report['effective']:.1f}")+' 条',23,bold=True)
    groups=report['effective_groups'];labels={'atk':'攻击','hp':'生命','def':'防御','crit':'双暴','mastery':'精通','recharge':'充能'}
    write(1153,223,' / '.join(labels[k]+f' {v:.1f}' for k,v in groups.items()),16,'#A7BBD2',width=275)
    weapon=report['weapon']
    if weapon:
        picture(weapon['icon'],(1145,263,1200,320));write(1205,266,weapon['name'],17,'#F2C988',True,230);write(1205,294,f"Lv.{weapon['level']} · 精{weapon['refinement']}",17,'#A7BBD2')
    for index,art in enumerate(report['artifacts']):
        x=30+index*291;box((x,381,x+276,951))
        write(x+18,399,list(SLOTS.values())[index],21,accent,True)
        if not art:write(x+18,560,'未装备 / 未返回',21,'#A7BBD2',width=240);continue
        write(x+18,439,art['name'],19,bold=True,width=240)
        picture(art['icon'],(x+76,478,x+200,602))
        write(x+18,613,art['set'],18,'#91A7C2',width=240);write(x+18,645,f"{'★'*art['rarity']}   +{art['level']}",18,'#F1C87C')
        write(x+18,683,art['main']['name'],20,bold=True,width=120);write(x+153,683,art['main']['text'],20,bold=True,width=110)
        for n,stat in enumerate(art['substats']):
            color='#75DCC4' if stat['effective'] else '#8192AB';y=728+n*34
            write(x+18,y,stat['name'],18,color,stat['effective'],126);write(x+152,y,stat['text'],19,color,stat['effective'],110)
        draw.line((x+18,873,x+258,873),fill='#34465E')
        write(x+18,887,'评分 '+('—' if art['score'] is None else str(art['score']))+('  含头冠+20' if art['main_bonus'] else ''),20,accent,True)
        write(x+18,921,'有效 '+('—' if art['effective'] is None else f"{art['effective']:.1f}")+' 条 · '+('—' if art['effective_types'] is None else str(art['effective_types']))+' 类',16,'#A7BBD2')
    write(32,973,report['rule']+'：'+report['weight_text'],20,accent,True,width=1420)
    write(32,1010,'数值 × 评分系数 × 角色权重；五星满级双暴头（该主属性权重100%）加20分。总分由未取整单件分相加再四舍五入。',18,'#A7BBD2',width=1430)
    write(32,1043,'有效词条按平均档位折算，小生命/攻击/防御按0.3条折算。参考规则与权重快照，不提供伤害评级或排名。',18,'#A7BBD2',width=1430)
    write(32,1084,'原神小助手 · Ricardo.CHEN',18,'#91A7C2');write(675,1084,report['source']+' · '+report['fetched_at'].replace('T',' '),16,'#91A7C2',width=790)
    target=Path(destination);target.parent.mkdir(parents=True,exist_ok=True);temp=target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp')
    try:image.save(temp,format='PNG',optimize=True);temp.replace(target)
    finally:temp.unlink(missing_ok=True)
    return target

class PanelService:
    def __init__(self,data,session=None):
        self.folder=Path(data)/'角色面板';self.folder.mkdir(parents=True,exist_ok=True)
        self.meta=Metadata(self.folder/'资料');self.icons=IconCache(self.folder/'图标',self.meta);self.session=session
    def path(self,uid):return self.folder/(uid_check(uid)+'.json')
    def cached(self,uid):
        path=self.path(uid)
        try:
            if path.stat().st_size>3_000_000:return None
            value=json.loads(path.read_text('utf-8'))
            if value['uid']!=uid or not isinstance(value['raw'],dict):return None
            return value
        except (OSError,ValueError,KeyError,TypeError):return None
    def resource_key(self,uid):return ('panel-uid',str(self.folder.resolve()),uid_check(uid))
    def metadata_snapshot(self,network=False):
        if network:
            with RESOURCE_LOCKS.hold(('panel-metadata',str(self.folder.resolve()))):
                value,_=self.meta.store.refresh()
        else:value=self.meta.store.load()
        with LOCK:
            self.meta.apply(value)
            return copy.copy(self.meta)
    def summary(self,value,metadata=None):
        metadata=metadata or self.meta
        raw=value['raw'];player=raw.get('playerInfo',{});characters=[]
        for char in array(raw.get('avatarInfoList',[]),20):
            identity,meta=metadata.character(char)
            characters.append({'id':identity,'name':metadata.name(meta.get('NameTextMapHash'),'角色 '+identity)})
        return {'uid':value['uid'],'nickname':safe_text(player.get('nickname','旅行者')),'characters':characters,
                'fetched_at':value['fetched_at'],'ttl_remaining':max(0,math.ceil(value['retry_at']-time.time())),'strategies':list(PRESETS)}
    def view(self,uid):
        with RESOURCE_LOCKS.hold(self.resource_key(uid)):
            metadata=self.metadata_snapshot()
            value=self.cached(uid)
            return self.summary(value,metadata) if value else {'uid':uid,'characters':[],'strategies':list(PRESETS),'fetched_at':''}
    def fetch(self,uid):
        uid=uid_check(uid)
        with RESOURCE_LOCKS.hold(self.resource_key(uid)):
            metadata=self.metadata_snapshot(True)
            old=self.cached(uid)
            if old and time.time()<old['retry_at']:return {**self.summary(old,metadata),'cached':True}
            raw=public_json('https://enka.network/api/uid/'+uid,3_000_000,self.session)
            returned=raw.get('uid')
            if returned is not None and str(returned)!=uid:raise PanelError('返回 UID 不匹配，未保存角色面板。')
            if not isinstance(raw.get('playerInfo'),dict):raise PanelError('展柜玩家信息缺失。')
            characters=array(raw.get('avatarInfoList',[]),20)
            if not characters:raise PanelError('未读取到公开角色详情。请在原神个人资料中展示角色，并开启“显示角色详情”，退出游戏后稍候再获取。')
            for character in characters:normalize(character,uid,raw['playerInfo'].get('nickname','旅行者'),'自动',metadata)
            ttl=integer(raw.get('ttl',60),0,86400)
            # Only a single requested UID. Retain equipment fields; exclude owner/signature and unneeded profile data.
            clean={'playerInfo':{'nickname':safe_text(raw['playerInfo'].get('nickname','旅行者'))},'avatarInfoList':characters}
            value={'uid':uid,'raw':clean,'fetched_at':datetime.now().isoformat(timespec='seconds'),'retry_at':time.time()+max(60,ttl)}
            temp=self.path(uid).with_suffix('.tmp')
            try:temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');temp.replace(self.path(uid))
            finally:temp.unlink(missing_ok=True)
            return {**self.summary(value,metadata),'cached':False}
    def report(self,uid,character,strategy='自动',network=True):
        uid=uid_check(uid)
        with RESOURCE_LOCKS.hold(self.resource_key(uid)):
            metadata=self.metadata_snapshot(network)
            value=self.cached(uid)
            if not value:raise PanelError('请先更新这个 UID 的角色展柜。')
            if strategy not in PRESETS:raise PanelError('评分方案不存在。')
            chosen=None
            for raw in value['raw'].get('avatarInfoList',[]):
                identity,meta=metadata.character(raw);name=metadata.name(meta.get('NameTextMapHash'),'角色 '+identity)
                if str(character) in (identity,name):chosen=raw;break
            if chosen is None:raise PanelError('这个角色不在当前公开展柜中，请先在游戏里展示并更新面板。')
            report=normalize(chosen,uid,value['raw']['playerInfo']['nickname'],strategy,metadata);report['fetched_at']=value['fetched_at']
            path=self.folder/uid/(report['character_id']+'_'+hashlib.sha256((SCORING_VERSION+':metadata2:'+strategy).encode()).hexdigest()[:12]+'.png')
            render(report,IconCache(self.icons.folder,metadata),path,network)
            return {'image':str(path),'report':report}
    def weight_view(self,uid,character):
        with RESOURCE_LOCKS.hold(self.resource_key(uid)):
            metadata=self.metadata_snapshot();value=self.cached(uid_check(uid))
            if not value:raise PanelError('请先更新角色展柜。')
            for raw in value['raw'].get('avatarInfoList',[]):
                identity,info=metadata.character(raw);name=metadata.name(info.get('NameTextMapHash'),'角色 '+identity)
                if str(character)==identity:
                    weights,rule,note=choose_weights(raw,name,'自动',metadata)
                    return {'name':name,'key':metadata.weight_key(raw),'weights':{k:weights.get(k,0) for k in WEIGHT_KEYS},'rule':rule,'note':note}
            raise PanelError('这个角色不在已保存的展柜中。')
    def configure_weights(self,uid,character,weights=None,source='自定义',reset=False):
        with RESOURCE_LOCKS.hold_many([self.resource_key(uid),('panel-weights',str(self.folder.resolve()))]):
            view=self.weight_view(uid,character);path=self.meta.override_path();values=self.meta.overrides()
            if reset:values.pop(view['key'],None)
            else:
                if not isinstance(weights,dict) or set(weights)!=set(WEIGHT_KEYS):raise PanelError('请填写七项角色权重。')
                clean={k:finite(v,0,200) for k,v in weights.items()}
                if source not in ('提瓦特小助手','养成参考','自定义'):raise PanelError('权重来源无法确认。')
                values[view['key']]={'weights':clean,'source':source}
            atomic_json(path,values)
            return self.weight_view(uid,character)
    def refresh_metadata(self):
        with RESOURCE_LOCKS.hold(('panel-metadata',str(self.folder.resolve()))):
            value,message=self.meta.store.refresh(force=True)
        with LOCK:self.meta.apply(value)
        return {'message':message,'updated_at':datetime.fromtimestamp(value['updated_at']).isoformat(timespec='seconds')}
    @staticmethod
    def qq_image(path):return BattleService.qq_image(path)
