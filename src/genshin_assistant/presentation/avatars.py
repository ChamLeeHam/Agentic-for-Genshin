"""Avatar download and cache helpers with no GUI dependency."""
from pathlib import Path
from io import BytesIO
from urllib.parse import urlparse
import json,hashlib
import requests
from PIL import Image,ImageOps,ImageDraw,ImageChops
from genshin_assistant.integrations.miyoushe import SignError

HOSTS={'img-static.mihoyo.com','upload-bbs.miyoushe.com','upload-bbs.mihoyo.com','bbs-static.miyoushe.com','bbs-static.mihoyo.com','webstatic.mihoyo.com'}
MAX_AVATAR=4*1024*1024

def avatar_image(url,session=None):
    parsed=urlparse(url)
    if parsed.scheme!='https' or parsed.hostname not in HOSTS or parsed.username or parsed.password or parsed.port not in (None,443):
        raise SignError('头像图片地址无法确认。','无法确认')
    client=session or requests.Session()
    with client.get(url,timeout=(8,15),allow_redirects=False,stream=True) as response:
        if response.status_code!=200:raise SignError('头像暂时无法获取。','无法确认')
        chunks=[];size=0
        for chunk in response.iter_content(65536):
            size+=len(chunk)
            if size>MAX_AVATAR:raise SignError('头像图片大小异常。','无法确认')
            chunks.append(chunk)
    try:
        with Image.open(BytesIO(b''.join(chunks))) as image:
            if image.width*image.height>4_000_000 or image.format not in ('JPEG','PNG','WEBP'):raise ValueError()
            image.load();return ImageOps.fit(ImageOps.exif_transpose(image).convert('RGBA'),(128,128),Image.Resampling.LANCZOS)
    except Exception:raise SignError('头像图片无法完整读取。','无法确认') from None

class AvatarCache:
    def __init__(self,data):
        self.data=Path(data);self.metadata=self.data/'米游社资料.json';self.image=self.data/'米游社头像.png'
    def load(self,account_id):
        try:
            record=json.loads(self.metadata.read_text(encoding='utf-8'))
            if record['account_id']!=account_id:return None
            if not isinstance(record['nickname'],str) or self.image.stat().st_size>MAX_AVATAR:return None
            raw=self.image.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=record['image_sha256']:return None
            with Image.open(BytesIO(raw)) as image:
                if image.size!=(128,128):return None
                image.load();picture=image.convert('RGBA').copy()
            return record,picture
        except Exception:return None
    def save(self,record,image):
        self.data.mkdir(parents=True,exist_ok=True)
        raw=BytesIO();image.save(raw,format='PNG');payload=raw.getvalue()
        record={**record,'image_sha256':hashlib.sha256(payload).hexdigest()}
        picture=self.image.with_suffix('.tmp');picture.write_bytes(payload);picture.replace(self.image)
        path=self.metadata.with_suffix('.tmp');path.write_text(json.dumps(record,ensure_ascii=False),encoding='utf-8');path.replace(self.metadata)
    def clear(self):
        for path in (self.metadata,self.image,self.metadata.with_suffix('.tmp'),self.image.with_suffix('.tmp')):
            if path.exists():path.unlink()

def badge_picture(image=None):
    if image is None:
        result=Image.new('RGBA',(48,48),(67,55,73,255));pen=ImageDraw.Draw(result)
        pen.ellipse((18,9,30,21),fill='#e5c7b8');pen.ellipse((10,25,38,48),fill='#e5c7b8')
    else:result=ImageOps.fit(image,(48,48),Image.Resampling.LANCZOS).convert('RGBA')
    mask=Image.new('L',(48,48));ImageDraw.Draw(mask).ellipse((1,1,46,46),fill=255);result.putalpha(ImageChops.multiply(result.getchannel('A'),mask))
    return result

