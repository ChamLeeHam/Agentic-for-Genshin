"""Purple daily report cards, real QQ avatars and paginated group-ready PNGs."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor,TimeoutError
from datetime import datetime
from io import BytesIO
import threading,time
import requests
from PIL import Image,ImageDraw,ImageFont,ImageOps
from genshin_assistant.common.fonts import font_paths
from genshin_assistant.common.http_deadline import request_timeout,iter_content_until
from .history import avatar_url,identity,TZ

WIDTH=1080;HEIGHT=8000;MARGIN=44;CONTENT=WIDTH-MARGIN*2
PURPLE='#6977ED';INK='#263247';MUTED='#77859A';BORDER='#E2E7F0'
_cache=OrderedDict();_lock=threading.Lock()

class _NoAuth(requests.auth.AuthBase):
    def __call__(self,request):request.headers.pop('Authorization',None);request.headers.pop('Cookie',None);return request

def load_avatars(app,members,*,deadline,guard=lambda:None):
    selected=sorted(members,key=lambda k:-members[k]['count'])[:100];result={}
    def fetch(member):
        guard()
        endpoint=avatar_url(members[member]['avatar']) or f'https://thirdqq.qlogo.cn/qqapp/{app}/{member}/100'
        key=identity(app,member,endpoint)
        with _lock:
            hit=_cache.get(key)
            if hit and time.monotonic()-hit[0]<3600:return hit[1]
        if time.monotonic()>=deadline:return None
        try:
            with requests.Session() as session:
                session.cookies.clear()
                with session.get(endpoint,auth=_NoAuth(),stream=True,allow_redirects=False,timeout=request_timeout(deadline,2,3)) as response:
                    if response.status_code!=200:return None
                    raw=bytearray()
                    for part in iter_content_until(response,16384,deadline,guard):
                        raw.extend(part)
                        if len(raw)>1_000_000:return None
                with Image.open(BytesIO(raw)) as source:
                    if source.width*source.height>4_000_000:return None
                    source.load();avatar=ImageOps.fit(source.convert('RGB'),(112,112))
            guard()
            with _lock:
                _cache[key]=(time.monotonic(),avatar)
                while len(_cache)>512:_cache.popitem(last=False)
            return avatar
        except (requests.RequestException,OSError,ValueError):return None
    pool=ThreadPoolExecutor(max_workers=8,thread_name_prefix='QQ avatar')
    jobs={member:pool.submit(fetch,member) for member in selected}
    try:
        for member,job in jobs.items():
            try:
                value=job.result(timeout=max(.001,deadline-time.monotonic()))
                if value is not None:result[member]=value
            except TimeoutError:pass
            guard()
    finally:pool.shutdown(wait=False,cancel_futures=True)
    return result


def font(size=28,bold=False):
    for path in font_paths('bold' if bold else 'normal'):
        if path.is_file():return ImageFont.truetype(str(path),size)
    return ImageFont.load_default(size=size)
def wrap(text,size,width):
    f=font(size);lines=[]
    for paragraph in str(text).split('\n'):
        current=''
        for char in paragraph:
            if f.getlength(current+char)>width and current:lines.append(current);current=char
            else:current+=char
        lines.append(current)
    return lines or ['']
def text_lines(draw,xy,text,*,size=28,width=900,color=INK,bold=False):
    x,y=xy
    for line in wrap(text,size,width):draw.text((x,y),line,font=font(size,bold),fill=color);y+=size+13
    return y
def avatar(canvas,images,member,xy,size):
    x,y=xy;image=images.get(member)
    if image is not None:
        image=ImageOps.fit(image,(size,size));mask=Image.new('L',(size,size),0);ImageDraw.Draw(mask).ellipse((0,0,size-1,size-1),fill=255)
        canvas.paste(image,(x,y),mask)
    else:
        draw=ImageDraw.Draw(canvas);draw.ellipse((x,y,x+size,y+size),fill='#EDF0F7',outline='#DCE2EC',width=1)
        draw.ellipse((x+size*.35,y+size*.20,x+size*.65,y+size*.50),fill='#A9B4C6')
        draw.rounded_rectangle((x+size*.22,y+size*.55,x+size*.78,y+size*.84),radius=max(2,size//8),fill='#A9B4C6')


class Pages:
    def __init__(self,day,guard):self.day=day;self.guard=guard;self.pages=[];self.start()
    def start(self):
        self.image=Image.new('RGB',(WIDTH,HEIGHT),'#F2F4FA');self.draw=ImageDraw.Draw(self.image)
        self.draw.rounded_rectangle((18,18,WIDTH-18,200),radius=24,fill=PURPLE)
        self.draw.text((55,48),'群聊分析报告',font=font(54,True),fill='white')
        self.draw.text((58,126),self.day+'  ·  原神小助手',font=font(26),fill='#EEF0FF');self.y=228
    def finish(self):
        self.draw.text((MARGIN,self.y+20),f'原神小助手 · 仅统计已采集消息 · 第 {len(self.pages)+1} 页',font=font(20),fill=MUTED)
        output=BytesIO();self.image.crop((0,0,WIDTH,min(HEIGHT,self.y+88))).save(output,'PNG',optimize=True)
        if len(output.getvalue())>6_000_000:raise ValueError('报告图片过大，请稍后再试。')
        self.pages.append(output.getvalue())
    def add(self,block):
        self.guard()
        if self.y+block.height>HEIGHT-110:
            self.finish()
            if len(self.pages)>=3:raise ValueError('报告内容超过三页，请缩短总结模型的输出后再试。')
            self.start()
        self.image.paste(block,(MARGIN,self.y));self.y+=block.height+20
    def title(self,title):
        block=Image.new('RGB',(CONTENT,60),'#F2F4FA');draw=ImageDraw.Draw(block)
        draw.rounded_rectangle((0,8,6,44),radius=3,fill=PURPLE);draw.text((22,2),title,font=font(32,True),fill=INK);self.add(block)


def card(height,*,fill='white'):
    image=Image.new('RGB',(CONTENT,height),'#F2F4FA');draw=ImageDraw.Draw(image)
    draw.rounded_rectangle((0,0,CONTENT-1,height-1),radius=18,fill=fill,outline=BORDER,width=2)
    return image,draw


def render_report(data,*,guard=lambda:None):
    pages=Pages(data['day'],guard);members=data['members'];images=data['avatars'];summary=data.get('summary')
    pages.title('基础统计')
    block,draw=card(128);labels=[('消息总数',data['total']),('参与人数',len(members)),('总字数',data['chars']),('表情标记',data['emoji']),('分享链接',data['links']),('模型提及',data['models'])]
    cell=(CONTENT-30)//6
    for i,(label,value) in enumerate(labels):
        x=15+i*cell;draw.rounded_rectangle((x,14,x+cell-10,113),radius=13,fill=PURPLE)
        draw.text((x+14,27),label,font=font(21),fill='white');draw.text((x+14,62),str(value),font=font(32,True),fill='white')
    pages.add(block)
    peak=data['peak'];start=datetime.fromtimestamp(min(r['stamp'] for r in data['rows']),TZ).strftime('%H:%M')
    coverage=('已收到普通群消息' if data['full_message_seen'] else '尚未收到非@普通群消息，当前覆盖有限')
    note=f'统计日期：{data["day"]}  ·  最早采集：{start}\n最活跃时段：{peak:02d}:00–{peak+1:02d}:00  ·  平均 {data["chars"]/data["total"]:.1f} 字/条\n{coverage}；只覆盖机器人在线时实际采集的消息。'
    if data['dropped']:note+=f'\n采集容量不足，有 {data["dropped"]} 条未入库。'
    if data['missing_names']:note+=f'\n有 {data["missing_names"]} 位成员未返回昵称，使用本群临时编号。'
    block,draw=card(32+len(wrap(note,24,CONTENT-48))*37,fill='#EEF6FF');text_lines(draw,(24,16),note,size=24,width=CONTENT-48);pages.add(block)
    block,draw=card(310,fill=PURPLE);draw.text((24,18),'24小时活跃度分布',font=font(28,True),fill='white')
    maximum=max(data['hours']) or 1;slot=(CONTENT-48)/24
    for h,count in enumerate(data['hours']):
        x=24+h*slot;height=int(175*count/maximum);color='#FF786E' if count==maximum else '#F9B83F' if count>maximum*.5 else '#31C6A5'
        draw.rounded_rectangle((x,240-height,x+slot-7,244),radius=3,fill=color)
        draw.text((x,255),str(h),font=font(17),fill='white')
        if count:draw.text((x,220-height),str(count),font=font(15),fill='white')
    pages.add(block)
    pages.title('聊天总结')
    overview=summary['summary'] if summary else data.get('summary_notice') or '当前没有可用于文字总结的消息。'
    overview+=f'\n主题摘要参考 {data["sample_count"]} 条文字消息；统计指标覆盖全部已入库消息。'
    block,draw=card(38+len(wrap(overview,27,CONTENT-48))*40);text_lines(draw,(24,18),overview,size=27,width=CONTENT-48);pages.add(block)
    if summary:
        pages.title('热门话题')
        for i,topic in enumerate(summary['topics'],1):
            actors=list(dict.fromkeys(data['sample'][ref]['member'] for ref in topic['refs']))
            chips=[];x=24;offset=0
            for member in actors:
                name=members[member]['name'];label=name
                while font(22).getlength(label)>290:label=label[:-2]+'…'
                tag=int(font(22).getlength(label))+48
                if x+tag>CONTENT-24:x=24;offset+=43
                chips.append((member,label,x,offset));x+=tag+14
            names_height=offset+43
            title=f'{i}. {topic["title"]}';height=36+len(wrap(title,30,CONTENT-48))*43+names_height+20+len(wrap(topic['summary'],26,CONTENT-48))*39
            block,draw=card(height);y=text_lines(draw,(24,18),title,size=30,width=CONTENT-48,color=PURPLE,bold=True)
            for member,label,x,offset in chips:
                avatar(block,images,member,(x,y+offset+7),30);draw.text((x+38,y+offset+7),label,font=font(22),fill=MUTED)
            text_lines(draw,(24,y+names_height+20),topic['summary'],size=26,width=CONTENT-48);pages.add(block)
    pages.title('群友榜单')
    ranked=sorted(members,key=lambda member:-members[member]['count'])[:9]
    for start_at in range(0,len(ranked),3):
        cell=CONTENT//3;row_members=ranked[start_at:start_at+3]
        names_height=max(2,max(len(wrap(members[member]['name'],24,cell-30)) for member in row_members));extra=(names_height-2)*31
        block,draw=card(295+extra)
        for column,member in enumerate(ranked[start_at:start_at+3]):
            m=members[member];x=column*cell;avatar(block,images,member,(x+cell//2-45,20),90)
            name=m['name'];name_lines=wrap(name,24,cell-30)
            for j,line in enumerate(name_lines):draw.text((x+16,124+j*31),line,font=font(24,True),fill=PURPLE)
            rank=start_at+column+1;label='活跃之星' if rank==1 else '链接分享者' if m['links'] else '长文分享者' if m['chars']/m['count']>=40 else '表情达人' if m['emoji']>m['count']*.3 else '热心参与者'
            draw.text((x+16,193+extra),f'#{rank} · {label}',font=font(22),fill=INK)
            draw.text((x+16,232+extra),f'{m["count"]} 条 · {m["chars"]} 字',font=font(22),fill=MUTED)
            if member not in images:draw.text((x+16,264+extra),'头像暂未获取',font=font(16),fill=MUTED)
        pages.add(block)
    if summary and summary['quotes']:
        pages.title('群聊语录')
        for quote in summary['quotes']:
            member=quote['member'];signature=members[member]['name']+'  '+datetime.fromtimestamp(quote['stamp'],TZ).strftime('%H:%M')
            signature_lines=len(wrap(signature,22,CONTENT-90))
            body='“'+quote['text']+'”';height=112+len(wrap(body,27,CONTENT-48))*40+len(wrap(quote['reason'],22,CONTENT-48))*35+(signature_lines-1)*35
            block,draw=card(height,fill='#FFFBEB');y=text_lines(draw,(24,18),body,size=27,width=CONTENT-48)
            avatar(block,images,member,(24,y+12),30)
            text_lines(draw,(66,y+12),signature,size=22,width=CONTENT-90,color=MUTED)
            text_lines(draw,(24,y+27+signature_lines*35),quote['reason'],size=22,width=CONTENT-48,color=MUTED);pages.add(block)
    block,draw=card(115,fill='#F7F8FC')
    draw.text((24,18),'生成时间：'+data['generated_at'],font=font(22),fill=MUTED)
    draw.text((24,55),'总结：'+('已缓存结果' if data.get('summary_cached') else data['model'])[:70],font=font(22),fill=MUTED);pages.add(block)
    pages.finish();return pages.pages
