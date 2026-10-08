"""Public mainland-China launcher themes; no account credentials are used."""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from io import BytesIO
import hashlib,json,re
import requests
from PIL import Image,ImageOps

API='https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getAllGameBasicInfo'
PARAMS={'launcher_id':'jGHBHlcOq1','language':'zh-cn'}
IMAGE_HOSTS={'launcher-webstatic.mihoyo.com','webstatic.mihoyo.com'}
MAX_BYTES=20*1024*1024
class ThemeError(RuntimeError):pass
@dataclass
class Theme:
    image:object
    url:str
    checked_at:str
    cached:bool=False

def check_url(url):
    parsed=urlparse(url)
    if parsed.scheme!='https' or parsed.hostname not in IMAGE_HOSTS or parsed.username or parsed.password or parsed.port not in (None,443):
        raise ThemeError('启动器图片地址无法确认。')
    return url

def select_theme(body):
    if not isinstance(body,dict) or body.get('retcode')!=0 or not isinstance(body.get('data'),dict):raise ThemeError('启动器主题暂时无法读取。')
    entries=body['data'].get('game_info_list')
    if not isinstance(entries,list):raise ThemeError('启动器主题格式发生变化。')
    matches=[item for item in entries if isinstance(item,dict) and item.get('game',{}).get('biz')=='hk4e_cn']
    if len(matches)!=1:raise ThemeError('未找到国服原神主题。')
    backgrounds=matches[0].get('backgrounds')
    if not isinstance(backgrounds,list):raise ThemeError('原神主题图片暂时为空。')
    for background in backgrounds:
        if not isinstance(background,dict):continue
        # The launcher supplies a still image even when its theme has a video.
        url=background.get('background',{}).get('url')
        if isinstance(url,str) and url:return check_url(url)
    raise ThemeError('原神主题图片暂时为空。')

def decode_image(raw):
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.width<320 or image.height<180 or image.width*image.height>32_000_000:raise ValueError()
            if image.format not in ('JPEG','PNG','WEBP'):raise ValueError()
            image.load();return ImageOps.exif_transpose(image).convert('RGB').copy()
    except Exception:raise ThemeError('主题图片无法完整读取。') from None

class ThemeClient:
    def __init__(self,cache,session=None):
        self.cache=Path(cache);self.cache.mkdir(parents=True,exist_ok=True)
        self.session=session or requests.Session()
    def cached(self):
        try:
            record=json.loads((self.cache/'theme.json').read_text(encoding='utf-8'))
            check_url(record['url']);name=record['file']
            if not re.fullmatch(r'theme_[0-9a-f]{64}\.img',name):raise ValueError()
            raw=(self.cache/name).read_bytes()
            if len(raw)>MAX_BYTES or hashlib.sha256(raw).hexdigest()!=record['sha256']:raise ValueError()
            return Theme(decode_image(raw),record['url'],record['checked_at'],True)
        except Exception:return None
    def refresh(self):
        try:
            with self.session.get(API,params=PARAMS,timeout=(8,15),allow_redirects=False,stream=True) as response:
                if response.status_code!=200:raise ThemeError('启动器主题服务暂时不可用。')
                chunks=[];size=0
                for chunk in response.iter_content(65536):
                    size+=len(chunk)
                    if size>2*1024*1024:raise ThemeError('启动器主题信息异常。')
                    chunks.append(chunk)
                url=select_theme(json.loads(b''.join(chunks)))
            cached=self.cached()
            stamp=datetime.now().astimezone().isoformat(timespec='seconds')
            if cached and cached.url==url:
                cached.cached=False;cached.checked_at=stamp
                record=json.loads((self.cache/'theme.json').read_text(encoding='utf-8'));record['checked_at']=stamp
                self.atomic('theme.json',json.dumps(record,ensure_ascii=False).encode('utf-8'))
                return cached
            with self.session.get(url,timeout=(8,20),allow_redirects=False,stream=True) as response:
                if response.status_code!=200:raise ThemeError('主题图片暂时无法获取。')
                chunks=[];size=0
                for chunk in response.iter_content(65536):
                    size+=len(chunk)
                    if size>MAX_BYTES:raise ThemeError('主题图片超过大小限制。')
                    chunks.append(chunk)
                raw=b''.join(chunks)
            image=decode_image(raw)
            name='theme_'+hashlib.sha256(url.encode()).hexdigest()+'.img'
            self.atomic(name,raw)
            record={'url':url,'file':name,'sha256':hashlib.sha256(raw).hexdigest(),'checked_at':stamp}
            self.atomic('theme.json',json.dumps(record,ensure_ascii=False).encode('utf-8'))
            return Theme(image,url,stamp)
        except ThemeError:raise
        except Exception:raise ThemeError('主题更新暂未完成，将保留已有图片。') from None
    def atomic(self,name,raw):
        path=self.cache/name;temporary=path.with_suffix('.tmp')
        temporary.write_bytes(raw);temporary.replace(path)
