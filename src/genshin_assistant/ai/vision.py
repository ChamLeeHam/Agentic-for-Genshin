"""Bounded image inputs and explicit model capability detection; no network or file writes."""
import base64,io,warnings
from PIL import Image,ImageOps

MAX_IMAGES=3
MAX_IMAGE_BYTES=768_000
MAX_DATA_URL_CHARS=1_024_030
MAX_HISTORY_IMAGE_CHARS=4_000_000
MAX_TOTAL_IMAGE_CHARS=32_000_000

def capability(model,mode='auto',advertised=None):
    if mode=='enabled':return {'vision_state':'supported','vision_description':'支持图片（手动选择）'}
    if mode=='disabled':return {'vision_state':'unsupported','vision_description':'仅文字（手动选择）'}
    if advertised is not None:
        return {'vision_state':'supported' if advertised else 'unsupported','vision_description':'支持图片（服务商模型信息）' if advertised else '仅文字（服务商模型信息）'}
    if isinstance(model,str) and model.rsplit('/',1)[-1].lower() in ('glm-5.3-flash','glm-5.3-flashx'):
        return {'vision_state':'supported','vision_description':'支持图片（官方模型资料）'}
    return {'vision_state':'unknown','vision_description':'图片能力尚未确认，可读取模型或按服务商说明选择“支持图片”'}

def advertised_vision(row):
    if not isinstance(row,dict):return None
    for obj,key in ((row,'input_modalities'),(row.get('architecture'),'input_modalities'),(row.get('modalities'),'input')):
        if isinstance(obj,dict) and isinstance(obj.get(key),list) and obj[key] and all(isinstance(x,str) for x in obj[key]):
            return 'image' in {x.lower() for x in obj[key]}
    for obj,key in ((row,'supports_vision'),(row.get('capabilities'),'vision'),(row.get('capabilities'),'image_input')):
        if isinstance(obj,dict) and type(obj.get(key)) is bool:return obj[key]
    return None

def prepare_image(raw):
    if not isinstance(raw,bytes) or not raw or len(raw)>12_000_000:raise ValueError('图片无效或超过 12 MB，请重新发送。')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as source:
                if source.format not in ('PNG','JPEG','WEBP') or source.width*source.height>20_000_000:raise ValueError('只支持 PNG、JPG、WebP，图片不能超过 2000 万像素。')
                source.seek(0);source.load();image=ImageOps.exif_transpose(source)
                image.thumbnail((2048,2048),Image.Resampling.LANCZOS)
                if image.mode in ('RGBA','LA') or 'transparency' in image.info:
                    rgba=image.convert('RGBA');converted=Image.new('RGB',rgba.size,'white');converted.paste(rgba,mask=rgba.getchannel('A'));rgba.close()
                else:converted=image.convert('RGB')
                if image is not source:image.close()
        try:
            for quality in (88,76,60):
                output=io.BytesIO();converted.save(output,format='JPEG',quality=quality,optimize=True)
                encoded=output.getvalue()
                if len(encoded)<=MAX_IMAGE_BYTES:
                    return {'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+base64.b64encode(encoded).decode('ascii')}}
            raise ValueError('图片压缩后仍然过大，请裁剪后再发。')
        finally:converted.close()
    except ValueError:raise
    except (OSError,Image.DecompressionBombError,Image.DecompressionBombWarning):raise ValueError('无法读取图片，请发送有效的 PNG、JPG 或 WebP。') from None

def image_blocks(images):
    if not isinstance(images,list) or not 1<=len(images)<=MAX_IMAGES:raise ValueError('看图每次支持 1 到 3 张图片。')
    clean=[]
    for block in images:
        if not isinstance(block,dict) or block.get('type')!='image_url' or not isinstance(block.get('image_url'),dict):raise ValueError('图片输入格式无效。')
        url=block['image_url'].get('url')
        if not isinstance(url,str) or not url.startswith('data:image/jpeg;base64,') or len(url)>MAX_DATA_URL_CHARS:raise ValueError('图片输入须为本机处理后的图片。')
        try:
            data=base64.b64decode(url.split(',',1)[1],validate=True)
            if not data.startswith(b'\xff\xd8\xff') or len(data)>MAX_IMAGE_BYTES:raise ValueError()
        except (ValueError,TypeError):raise ValueError('图片编码无效。') from None
        clean.append({'type':'image_url','image_url':{'url':url}})
    return clean

def content_cost(content):
    if isinstance(content,str):return len(content),0,0
    if not isinstance(content,list):return 0,0,0
    return (sum(len(p.get('text','')) for p in content if isinstance(p,dict) and p.get('type')=='text'),
            sum(len(p.get('image_url',{}).get('url','')) for p in content if isinstance(p,dict) and p.get('type')=='image_url'),
            sum(isinstance(p,dict) and p.get('type')=='image_url' for p in content))

def messages_cost(messages):
    values=[content_cost(m['content']) for m in messages]
    return tuple(sum(v[i] for v in values) for i in range(3))
