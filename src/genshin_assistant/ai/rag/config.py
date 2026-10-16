"""Separate embedding identity and retrieval policy; never inherit chat credentials."""
import math,re
from urllib.parse import urlsplit
from genshin_assistant.tools.providers.local_embeddings import MODEL_ID,DIMENSIONS

DEFAULTS = {'enabled': False, 'provider':'local', 'device':'auto', 'base_url': '', 'model': MODEL_ID,
            'api_key': '', 'dimensions': DIMENSIONS, 'threshold': .70, 'top_k': 3, 'max_age_days': 180,
            'freshness_version': 2}


def validated(value, previous, normalize_url, normalize_model):
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise ValueError('知识库配置格式无效。')
    result = {**DEFAULTS, **previous, **value}
    # Upgrade the old default once; subsequent explicit 30-day settings survive.
    if 'freshness_version' not in value and 'freshness_version' not in previous and result['max_age_days']==30:
        result['max_age_days']=180
    result['freshness_version']=2
    # Existing API settings did not contain a provider selector.
    if 'provider' not in value:
        result['provider']='api' if value.get('base_url') else previous.get('provider', 'api' if previous.get('base_url') else 'local')
    if result['provider'] not in ('local','api'):raise ValueError('Embedding 方式请选择本地或 API。')
    if result['device'] not in ('auto','cpu'):raise ValueError('本地推理设备请选择自动或 CPU。')
    if result['provider']=='local':
        # E5's default cutoff rejects valid BGE Chinese guide passages. Only
        # migrate that old default; preserve deliberately chosen other values.
        if result['model']=='multilingual-e5-base-fp16' and result['threshold']==.80:
            result['threshold']=DEFAULTS['threshold']
        result.update(base_url='',api_key='',model=MODEL_ID,dimensions=DIMENSIONS)
    if type(result['enabled']) is not bool: raise ValueError('知识库开关格式无效。')
    endpoint = normalize_url(result['base_url']) if result['base_url'] else ''
    key = value.get('api_key', '')
    if not isinstance(key, str) or len(key) > 4096 or re.search(r'\s|[\x00-\x1f\x7f]', key):
        raise ValueError('Embedding API Key 格式无效。')
    if not key and endpoint == previous.get('base_url', ''): key = previous.get('api_key', '')
    result.update(base_url=endpoint, api_key=key, model=normalize_model(result['model']))
    for field, maximum in [('dimensions', 4096), ('top_k', 5), ('max_age_days', 365)]:
        if type(result[field]) is not int or not 1 <= result[field] <= maximum:
            raise ValueError(f'知识库 {field} 请填写 1 到 {maximum} 之间的整数。')
    score = result['threshold']
    if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1:
        raise ValueError('知识库相关性阈值请填写 0 到 1 之间的数字。')
    if result['enabled'] and result['provider']=='api' and (not endpoint or not key and urlsplit(endpoint).hostname not in ('localhost', '127.0.0.1', '::1')):
        raise ValueError('启用知识库前请填写独立的 Embedding 接口地址和密钥。')
    return result


def public(value):
    return {**{k: v for k, v in value.items() if k != 'api_key'}, 'has_key': bool(value['api_key'])}
