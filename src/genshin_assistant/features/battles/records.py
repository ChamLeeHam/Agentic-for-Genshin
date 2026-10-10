"""Mainland MYS endgame records and independently drawn shareable reports.

Protocol/schema references: seriaati/genshin.py chronicle models and DS,
BTMuli/TeyvatGuide recordReq. No source/templates copied, no visibility changes.
"""
from pathlib import Path
from datetime import datetime,timezone,timedelta
from urllib.parse import urlencode,urlparse
from concurrent.futures import ThreadPoolExecutor,wait
from PIL import Image,ImageDraw,ImageFont,ImageOps
import hashlib,io,json,re,secrets,threading,time,uuid
import requests
from genshin_assistant.integrations.miyoushe import SignError,Authorization,MiyousheClient
from genshin_assistant.common.concurrency import RESOURCE_LOCKS

CN=timezone(timedelta(hours=8));API='https://api-takumi-record.mihoyo.com/game_record/app/genshin/api/'
KINDS={'abyss':'深境螺旋','onslaught':'幽境危战','theater':'幻想真境剧诗'}
ENDPOINTS={'abyss':'spiralAbyss','onslaught':'hard_challenge','theater':'role_combat'}
IMAGE_HOSTS={'upload-bbs.mihoyo.com','upload-bbs.miyoushe.com','upload-os-bbs.mihoyo.com','act-upload.mihoyo.com','webstatic.mihoyo.com','act-webstatic.mihoyo.com'}
class BattleError(ValueError):pass
class BattleVerificationRequired(SignError):
    def __init__(self,code):
        super().__init__(f'本次软件战绩查询需要人工验证（代码 {code}）。手机 App 的查看状态不能代替这次验证，请点击“验证本次查询”。','需验证',code,'读取米游社战绩')
def text(value,limit=80):return ''.join(c for c in str(value or '') if c.isprintable())[:limit]
def number(value):
    if isinstance(value,bool):return None
    if isinstance(value,int) and 0<=value<=10**12:return value
    if isinstance(value,str) and re.fullmatch(r'\d{1,12}',value):return int(value)
    return None
def shown(value,suffix=''):return '—' if number(value) is None else str(number(value))+suffix
def duration(value):
    n=number(value)
    return '—' if n is None else f'{n//60}分{n%60:02d}秒'
def date(value):
    n=number(value)
    if not n:return '—'
    try:return datetime.fromtimestamp(n,CN).strftime('%Y.%m.%d')
    except (ValueError,OSError,OverflowError):return '—'
def items(value,limit):
    if value is None:return []
    if not isinstance(value,list) or len(value)>limit or any(not isinstance(v,dict) for v in value):raise BattleError('战绩格式发生变化，请稍后重试。')
    return value
def selection(kind,phase,mode):
    if kind not in KINDS or phase not in ('current','previous') or mode not in ('single','mp'):raise BattleError('战绩类型或期数无效。')
    return kind,phase,mode
def image_url(value):
    if not isinstance(value,str) or len(value)>2048:return ''
    try:
        p=urlparse(value)
        return value if p.scheme=='https' and p.hostname in IMAGE_HOSTS and not p.username and not p.password and p.port in (None,443) else ''
    except ValueError:return ''
def avatar(v):
    return {'id':shown(v.get('id',v.get('avatar_id'))),'name':text(v.get('name')) or '角色 '+shown(v.get('id',v.get('avatar_id'))),
            'level':shown(v.get('level')),'rank':shown(v.get('rank')) if 'rank' in v else '',
            'rarity':number(v.get('rarity')),'icon':image_url(v.get('icon') or v.get('image') or v.get('avatar_icon'))}
def team(values):return [avatar(v) for v in items(values,8)]
def signed_query(params,stamp=None,random=None):
    query=urlencode(sorted(params.items()));stamp=str(stamp or int(time.time()));random=str(random or (100001+secrets.randbelow(100000)))
    digest=hashlib.md5(f'salt=xV8v4Qu54lUKrEYFZkJhB8cuOh9Asafs&t={stamp}&r={random}&b=&q={query}'.encode()).hexdigest()
    return query,stamp+','+random+','+digest

class RecordClient:
    def __init__(self,auth,session=None):self.auth=auth.validate();self.session=session or requests.Session()
    def fetch(self,role,kind,phase='current',mode='single',verify=True):
        selection(kind,phase,mode)
        if verify and (role.uid,role.region) not in {(r.uid,r.region) for r in MiyousheClient(self.auth).roles()}:raise BattleError('只能查询当前登录账号绑定的角色。')
        if not re.fullmatch(r'\d{6,15}',role.uid) or role.region not in ('cn_gf01','cn_qd01'):raise BattleError('请选择国服原神角色。')
        params={'role_id':role.uid,'server':role.region}
        if kind=='abyss':params['schedule_type']='2' if phase=='previous' else '1'
        else:params['need_detail']='true'
        query,ds=signed_query(params)
        headers={'Cookie':self.auth.cookie,'DS':ds,'x-rpc-app_version':'2.114.0','x-rpc-client_type':'5',
                 'x-rpc-device_id':self.auth.device_id,'x-requested-with':'com.mihoyo.hyperion','Referer':'https://webstatic.mihoyo.com/',
                 'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) miHoYoBBS/2.114.0','Accept':'application/json'}
        from genshin_assistant.features.battles.verification import take_headers
        headers.update(take_headers(self.auth,role.uid,kind,phase,mode))
        try:
            with self.session.get(API+ENDPOINTS[kind]+'?'+query,headers=headers,stream=True,timeout=(8,20),allow_redirects=False) as response:
                if response.status_code!=200:raise BattleError(f'战绩服务暂时不可用（HTTP {response.status_code}）。')
                raw=bytearray();began=time.monotonic()
                for chunk in response.iter_content(65536):
                    raw.extend(chunk)
                    if len(raw)>4_000_000 or time.monotonic()-began>30:raise BattleError('战绩响应过大或过慢，请稍后重试。')
                body=json.loads(raw)
                aigis=bool(response.headers.get('x-rpc-aigis'))
            if not isinstance(body,dict) or type(body.get('retcode')) is not int:raise BattleError('战绩返回格式无法确认。')
            code=body['retcode']
            if code in (10102,10103):raise BattleError('米游社未开放此战绩，请在米游社检查战绩展示设置。')
            if code in (1034,5003,10035,10041,-3101,-3102):raise BattleVerificationRequired(code)
            if aigis and code!=0:raise BattleVerificationRequired(code)
            if code in (-100,-111,10001,-10001):raise SignError('战绩登录已过期，请重新扫码登录。','登录过期')
            if code in (10101,1008):raise BattleError('战绩查询次数已受限，请稍后再试。')
            if code!=0:raise BattleError(f'米游社战绩暂时无法读取（代码 {code}）。')
            data=body.get('data')
            if not isinstance(data,dict):raise BattleError('战绩数据格式无法确认。')
            return normalize(data,role,kind,phase,mode)
        except (BattleError,SignError):raise
        except Exception:raise BattleError('战绩网络请求未完成，请检查网络后重试。') from None

def normalize(data,role,kind,phase='current',mode='single'):
    selection(kind,phase,mode)
    result={'kind':kind,'title':KINDS[kind],'uid':role.uid,'nickname':text(role.nickname),'phase':phase,'mode':mode,
            'period':'本期' if phase=='current' else '上期','schedule_id':'','dates':'','metrics':[],'sections':[],
            'empty':'','fetched_at':datetime.now(CN).isoformat(timespec='seconds'),'source':'米游社战绩数据 · 原神小助手生成'}
    def metric(label,value):result['metrics'].append({'label':label,'value':str(value)})
    def section(title,detail='',avatars=None):result['sections'].append({'title':text(title,120),'detail':text(detail,180),'avatars':avatars or []})
    if kind=='abyss':
        result['schedule_id']=shown(data.get('schedule_id'));result['dates']=date(data.get('start_time'))+' — '+date(data.get('end_time'))
        if data.get('is_unlock') is False:result['empty']='尚未解锁深境螺旋';return result
        if data.get('is_unlock') is not True:raise BattleError('米游社未提供可靠的深渊开放状态。')
        metric('获得星数',shown(data.get('total_star'),' 星'));metric('最深抵达',text(data.get('max_floor')) or '—');metric('战斗次数',shown(data.get('total_battle_times')))
        if 'floors' not in data:raise BattleError('深渊楼层数据格式无法确认。')
        floors=items(data.get('floors'),20)
        if not floors:result['empty']='本期暂无楼层战绩' if phase=='current' else '上期暂无楼层战绩'
        for floor in floors:
            label='第 '+shown(floor.get('index'))+' 层'
            section(label,shown(floor.get('star'))+' / '+shown(floor.get('max_star'))+' 星')
            for level in items(floor.get('levels'),5):
                for battle in items(level.get('battles'),2):
                    half='上半' if number(battle.get('index'))==1 else '下半' if number(battle.get('index'))==2 else '未知半场'
                    section('第 '+shown(level.get('index'))+' 间 · '+half,shown(level.get('star'))+' / '+shown(level.get('max_star'))+' 星',team(battle.get('avatars')))
    else:
        entries=items(data.get('data'),20)
        if kind=='theater' and data.get('is_unlock') is False:result['empty']='尚未解锁幻想真境剧诗';return result
        if not entries:result['empty']='米游社暂无此项战绩';return result
        for entry in entries:
            if not isinstance(entry.get('schedule'),dict) or number(entry['schedule'].get('schedule_id')) is None:raise BattleError('战绩期数无法确认，请稍后再试。')
        if len({number(e['schedule']['schedule_id']) for e in entries})!=len(entries):raise BattleError('战绩期数重复，无法确认本期与上期。')
        entries=sorted(entries,key=lambda v:(number(v['schedule'].get('start_time')) or 0,number(v['schedule'].get('schedule_id'))),reverse=True)
        index=1 if phase=='previous' else 0
        if index>=len(entries):result['empty']='米游社未提供上期战绩';return result
        chosen=entries[index];schedule=chosen['schedule'];result['schedule_id']=shown(schedule.get('schedule_id'))
        result['dates']=date(schedule.get('start_time'))+' — '+date(schedule.get('end_time'))
        if schedule.get('is_valid') is False:result['empty']='此期尚未开放或米游社未提供有效战绩';return result
        if kind=='onslaught':
            details=chosen.get(mode)
            if not isinstance(details,dict):raise BattleError('危战单人或联机数据格式无法确认。')
            if details.get('has_data') is False:result['empty']=result['period']+'暂无'+('单人' if mode=='single' else '联机')+'危战记录';return result
            if details.get('has_data') is not True:raise BattleError('米游社未提供可靠的危战记录状态。')
            best=details.get('best') or {}
            if not isinstance(best,dict):raise BattleError('危战最佳记录无法确认。')
            metric('挑战模式','单人' if mode=='single' else '联机');metric('最佳难度','难度 '+shown(best.get('difficulty')));metric('总用时',duration(best.get('second')))
            for i,challenge in enumerate(items(details.get('challenge'),6),1):
                enemy=challenge.get('monster') or {}
                if not isinstance(enemy,dict):raise BattleError('危战敌人资料无法确认。')
                section(text(challenge.get('name')) or '挑战 '+str(i),text(enemy.get('name'))+' · '+duration(challenge.get('second')),team(challenge.get('teams')))
        else:
            if chosen.get('has_data') is False:result['empty']=result['period']+'暂无幻想真境剧诗记录';return result
            if chosen.get('has_data') is not True:raise BattleError('米游社未提供可靠的剧诗记录状态。')
            stat=chosen.get('stat') or {};detail=chosen.get('detail') or {}
            if not isinstance(stat,dict) or not isinstance(detail,dict):raise BattleError('剧诗统计格式无法确认。')
            difficulty={1:'轻简',2:'普通',3:'困难',4:'卓越',5:'月谕挑战'}.get(number(stat.get('difficulty_id')),'未知难度')
            metric('难度',difficulty);metric('最高幕次','第 '+shown(stat.get('max_round_id'))+' 幕');metric('明星勋章',shown(stat.get('medal_num')))
            if 'tarot_finished_cnt' in stat:metric('月谕挑战',shown(stat.get('tarot_finished_cnt')))
            fight=detail.get('fight_statisic') or {}
            if isinstance(fight,dict) and 'total_use_time' in fight:metric('总用时',duration(fight['total_use_time']))
            if chosen.get('has_detail_data') is False:
                section('暂无详细阵容','米游社尚未提供此期详细数据');return result
            for round in items(detail.get('rounds_data'),30):
                medal='获得明星勋章' if round.get('is_get_medal') is True else '未获得明星勋章' if round.get('is_get_medal') is False else '勋章状态未知'
                title='第 '+shown(round.get('round_id'))+' 幕'
                if round.get('is_tarot') is True:title+=' · 月谕 '+shown(round.get('tarot_serial_no'))
                section(title,medal,team(round.get('avatars')))
    if len(result['sections'])>100:raise BattleError('战绩详情过多，请稍后重试。')
    return result

class PortraitCache:
    def __init__(self,directory,session=None):self.directory=Path(directory);self.session=session;self.lock=threading.Lock()
    def path(self,url):return self.directory/(hashlib.sha256(url.encode()).hexdigest()+'.png')
    def get(self,url,network=True):
        url=image_url(url)
        if not url:return None
        path=self.path(url)
        try:
            if path.exists():
                with Image.open(path) as image:return image.convert('RGBA').copy()
            if not network:return None
            http=self.session or requests.Session()
            with http.get(url,stream=True,timeout=(3,5),allow_redirects=False,headers={'Accept':'image/*'}) as r:
                if r.status_code!=200:return None
                raw=bytearray();began=time.monotonic()
                for chunk in r.iter_content(65536):
                    raw.extend(chunk)
                    if len(raw)>4_000_000 or time.monotonic()-began>8:return None
            with Image.open(io.BytesIO(raw)) as image:
                if image.width*image.height>8_000_000 or image.format not in ('PNG','JPEG','WEBP'):return None
                result=image.convert('RGBA').copy()
            self.directory.mkdir(parents=True,exist_ok=True);tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
            try:result.save(tmp,format='PNG');tmp.replace(path)
            finally:tmp.unlink(missing_ok=True)
            return result
        except Exception:return None
    def prepare(self,urls,network=True):
        urls=list(dict.fromkeys(u for u in urls if image_url(u)))[:64]
        if not network:return {u:self.get(u,False) for u in urls}
        pool=ThreadPoolExecutor(max_workers=4);futures={pool.submit(self.get,u):u for u in urls}
        try:
            done,_=wait(futures,timeout=14)
            return {futures[f]:f.result() for f in done}
        finally:pool.shutdown(wait=False,cancel_futures=True)

def font(size,bold=False):
    # System Chinese fonts are read in place; no fonts are installed or copied.
    for path in (Path('C:/Windows/Fonts/msyhbd.ttc' if bold else 'C:/Windows/Fonts/msyh.ttc'),Path('C:/Windows/Fonts/simhei.ttf')):
        if path.exists():return ImageFont.truetype(str(path),size)
    return ImageFont.load_default(size=size)
def fit(draw,value,typeface,width):
    value=text(value,180)
    while value and draw.textlength(value,font=typeface)>width:value=value[:-1]
    return value
def render(report,cache,destination,network=True):
    urls=[a['icon'] for s in report['sections'] for a in s['avatars']];portraits=cache.prepare(urls,network)
    heights=[240 if s['avatars'] else 98 for s in report['sections']]
    metrics=report['metrics'];metric_rows=(len(metrics)+2)//3
    height=330+metric_rows*130+(130 if report['empty'] else 0)+sum(h+16 for h in heights)+100
    if height>30000:raise BattleError('战绩图片过长，已停止生成。')
    image=Image.new('RGB',(1200,height),'#101C31');draw=ImageDraw.Draw(image)
    titlefont=font(54,True);namefont=font(24,True);bodyfont=font(25);small=font(21);numberfont=font(40,True)
    draw.rounded_rectangle((28,28,1172,220),radius=24,fill='#223A57')
    draw.text((60,50),report['title'],font=titlefont,fill='#F1D396')
    draw.text((62,125),fit(draw,report['nickname'],bodyfont,560)+'  ·  UID '+report['uid'],font=bodyfont,fill='#F4F7FC')
    draw.text((62,171),report['period']+'  ·  '+report['dates']+'  ·  期数 '+report['schedule_id'],font=small,fill='#AFBED2')
    y=240
    for row in range(metric_rows):
        for col,metric in enumerate(metrics[row*3:row*3+3]):
            x=28+col*387;draw.rounded_rectangle((x,y,x+370,y+114),radius=16,fill='#20344E')
            draw.text((x+22,y+13),metric['label'],font=small,fill='#AABDD4')
            draw.text((x+22,y+44),fit(draw,metric['value'],numberfont,330),font=numberfont,fill='#FFE0A3')
        y+=130
    if report['empty']:
        draw.rounded_rectangle((28,y,1172,y+110),radius=16,fill='#20344E');draw.text((52,y+36),report['empty'],font=bodyfont,fill='#CED9E9');y+=130
    for section,h in zip(report['sections'],heights):
        draw.rounded_rectangle((28,y,1172,y+h),radius=18,fill='#1B2E47')
        draw.text((52,y+13),fit(draw,section['title'],namefont,510),font=namefont,fill='#F5DFC0')
        draw.text((580,y+15),fit(draw,section['detail'],small,562),font=small,fill='#ADBED4')
        avatars=section['avatars'];count=len(avatars);step=min(260,1090/max(count,1))
        for i,a in enumerate(avatars):
            x=52+int(i*step);top=y+59;portrait=portraits.get(a['icon']);color='#AD8444' if a['rarity']==5 else '#8473A8' if a['rarity']==4 else '#577A94'
            draw.rounded_rectangle((x,top,x+92,top+92),radius=12,fill=color)
            if portrait:
                scaled=ImageOps.contain(portrait,(88,88));image.paste(scaled,(x+(92-scaled.width)//2,top+(92-scaled.height)//2),scaled)
            else:draw.text((x+24,top+25),'?',font=numberfont,fill='#E8F0FB')
            draw.text((x,top+99),fit(draw,a['name'],small,step-8),font=small,fill='#F0F4FC')
            level='Lv.'+a['level']+(' · '+a['rank']+'命' if a['rank'] not in ('','—') else '')
            draw.text((x,top+129),fit(draw,level,small,step-8),font=small,fill='#B7C6D9')
        y+=h+16
    draw.line((30,height-80,1170,height-80),fill='#344B67',width=1)
    draw.text((42,height-63),'原神小助手  ·  Ricardo.CHEN',font=small,fill='#B9C8DB')
    source='示例数据' if report.get('source','').startswith('示例') else '米游社数据'
    draw.text((630,height-64),source+' · '+report['fetched_at'].replace('T',' ')[:19],font=small,fill='#8DA4BF')
    destination=Path(destination);destination.parent.mkdir(parents=True,exist_ok=True);temp=destination.with_name(destination.name+'.'+uuid.uuid4().hex+'.tmp')
    try:image.save(temp,format='PNG',optimize=True);temp.replace(destination)
    finally:temp.unlink(missing_ok=True)
    return destination

class BattleService:
    def __init__(self,data):
        self.directory=Path(data)/'战绩图片';self.portraits=PortraitCache(self.directory/'角色图片')
    def path(self,account,uid,kind,phase,mode):
        if not re.fullmatch(r'\d{1,20}',account) or not re.fullmatch(r'\d{6,15}',uid):raise BattleError('战绩账号无效。')
        selection(kind,phase,mode);return self.directory/account/uid/(kind+'_'+phase+'_'+mode+'.png')
    def fetch(self,auth,role,kind,phase='current',mode='single',verify=True):
        path=self.path(auth.account_id,role.uid,kind,phase,mode)
        with RESOURCE_LOCKS.hold(('battle-report',str(path.resolve()))):
            report=RecordClient(auth).fetch(role,kind,phase,mode,verify)
            render(report,self.portraits,path);metadata=path.with_suffix('.json');temp=metadata.with_suffix('.tmp')
            temp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(metadata)
        return {'image':str(path),'report':report,'cached':False}
    def cached(self,auth,role,kind,phase='current',mode='single'):
        path=self.path(auth.account_id,role.uid,kind,phase,mode)
        with RESOURCE_LOCKS.hold(('battle-report',str(path.resolve()))):
            if not path.exists() or not path.with_suffix('.json').exists():return {'image':'','report':{},'cached':False}
            try:
                report=json.loads(path.with_suffix('.json').read_text('utf-8'))
                if (report.get('uid'),report.get('kind'),report.get('phase'),report.get('mode'))!=(role.uid,kind,phase,mode):return {'image':'','report':{},'cached':False}
                return {'image':str(path),'report':report,'cached':True}
            except (ValueError,OSError):return {'image':'','report':{},'cached':False}
    @staticmethod
    def qq_image(path):
        with Image.open(path) as image:
            raw=io.BytesIO();image.convert('RGB').save(raw,format='JPEG',quality=88,optimize=True)
        if len(raw.getvalue())>6_000_000:raise BattleError('战绩图片过大，请在软件里查看。')
        return raw.getvalue()
