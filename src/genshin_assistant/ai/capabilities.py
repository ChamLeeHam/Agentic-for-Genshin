"""Explicit per-endpoint/model capabilities, without inferring flags from model names."""
import copy
import hashlib
from genshin_assistant.ai.vision import advertised_vision

FEATURES = ('vision', 'tools', 'structured_output', 'streaming')
MODES = ('auto', 'enabled', 'disabled')
LABELS = {'vision':'图片输入', 'tools':'工具调用', 'structured_output':'结构化输出', 'streaming':'流式响应'}
MAX_PROFILES = 128


def credential_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def advertised(row):
    result = {}
    vision = advertised_vision(row)
    if vision is not None:
        result['vision'] = vision
    nested = row.get('capabilities') if isinstance(row, dict) else None
    for feature, aliases in {
        'tools': ('tool_calling', 'tools', 'function_calling'),
        'structured_output': ('structured_output', 'structured_outputs', 'json_mode'),
        'streaming': ('streaming', 'stream'),
    }.items():
        for obj, keys in ((nested, aliases), (row, tuple('supports_' + a for a in aliases))):
            if not isinstance(obj, dict):
                continue
            found = next((obj[k] for k in keys if type(obj.get(k)) is bool), None)
            if found is not None:
                result[feature] = found
                break
    return result


def modes(value, previous=None):
    if not isinstance(value, dict) or set(value) - set(FEATURES):
        raise ValueError('模型能力配置格式无效。')
    result = {f:'auto' for f in FEATURES}
    result.update(previous or {})
    for feature, mode in value.items():
        if not isinstance(mode, str) or mode not in MODES:
            raise ValueError('模型能力请选择服务商信息、支持或不支持。')
        result[feature] = mode
    return result


def profiles(value, normalize_endpoint, normalize_model):
    if not isinstance(value, list) or len(value) > MAX_PROFILES:
        raise ValueError('模型能力配置最多保存128个服务商与模型组合。')
    result = []; seen = set()
    for row in value:
        if not isinstance(row, dict) or set(row) - {'base_url','model','modes','advertised','credential_hash'}:
            raise ValueError('模型能力配置格式无效。')
        endpoint = normalize_endpoint(row.get('base_url'))
        model = normalize_model(row.get('model'))
        identity = (endpoint, model)
        if identity in seen:
            raise ValueError('同一服务商和模型的能力配置不能重复。')
        seen.add(identity)
        metadata = row.get('advertised', {})
        fingerprint = row.get('credential_hash', '')
        if not isinstance(metadata, dict) or set(metadata) - set(FEATURES) or any(type(v) is not bool for v in metadata.values()):
            raise ValueError('服务商模型能力信息格式无效。')
        if not isinstance(fingerprint, str) or fingerprint and (len(fingerprint) != 64 or any(c not in '0123456789abcdef' for c in fingerprint)):
            raise ValueError('服务商模型能力绑定格式无效。')
        result.append({'base_url':endpoint,'model':model,'modes':modes(row.get('modes',{})),
                       'advertised':dict(metadata),'credential_hash':fingerprint})
    return result


def get_profile(rows, endpoint, model):
    return copy.deepcopy(next((r for r in rows if r['base_url'] == endpoint and r['model'] == model),
        {'base_url':endpoint,'model':model,'modes':modes({}),'advertised':{},'credential_hash':''}))


def put_profile(rows, profile):
    result = [copy.deepcopy(r) for r in rows if (r['base_url'],r['model']) != (profile['base_url'],profile['model'])]
    if len(result) >= MAX_PROFILES:
        raise ValueError('模型能力配置最多保存128个服务商与模型组合。')
    result.append(copy.deepcopy(profile))
    return sorted(result, key=lambda r:(r['base_url'],r['model']))


def states(rows, endpoint, model, key, observed=None):
    row = get_profile(rows, endpoint, model)
    metadata = dict(row['advertised']) if row['credential_hash'] == credential_hash(key) else {}
    metadata.update(observed or {})
    result = {}
    for feature in FEATURES:
        mode = row['modes'][feature]
        state = 'supported' if mode == 'enabled' else 'unsupported' if mode == 'disabled' else (
            'supported' if metadata.get(feature) is True else 'unsupported' if metadata.get(feature) is False else 'unknown')
        source = 'manual' if mode != 'auto' else 'provider' if feature in metadata else 'unknown'
        description = ('支持' if state == 'supported' else '不支持' if state == 'unsupported' else '尚未确认') + LABELS[feature]
        if source != 'unknown':
            description += '（手动配置）' if source == 'manual' else '（服务商信息）'
        result[feature] = {'mode':mode,'state':state,'source':source,'description':description}
    return result
