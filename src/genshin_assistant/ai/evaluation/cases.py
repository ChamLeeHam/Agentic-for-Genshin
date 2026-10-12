"""Validate case structure and portable fixture references without executing them."""
from dataclasses import dataclass
from functools import lru_cache
import copy
import hashlib
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import re

from genshin_assistant.common.paths import ASSETS

MAX_DOCUMENT_BYTES = 1024 * 1024
MAX_CASES = 200
MAX_DEPTH = 32
SENSITIVE_KEYS = frozenset({
    'api_key', 'apikey', 'authorization', 'cookie', 'set_cookie', 'password',
    'access_token', 'refresh_token', 'stoken', 'stoken_v2', 'ltoken',
    'cookie_token', 'cookie_token_v2', 'qq_openid', 'group_openid', 'user_openid',
})
MASKED = frozenset({'<redacted>', '[redacted]', 'redacted', '***'})
SENSITIVE_COMPACT = frozenset(re.sub(r'[^a-z0-9]', '', key) for key in SENSITIVE_KEYS)
SECRET_TEXT = re.compile(r'(?i)(?<![a-z0-9_-])(?:sk-[a-z0-9_-]{12,}|(?:stoken|cookie_token|access_token|api_key)\s*=\s*[^\s;]{6,}|bearer\s+[a-z0-9._-]{12,})')


@dataclass(frozen=True)
class ValidationIssue:
    path: str
    code: str
    message: str


@dataclass(frozen=True)
class CaseDocument:
    cases: tuple
    issues: tuple[ValidationIssue, ...]

    @property
    def valid(self):
        return not self.issues


def field_path(parts):
    return '$' + ''.join(f'[{part}]' if isinstance(part, int) else f'.{part}' for part in parts)


@lru_cache(maxsize=1)
def _validator():
    from jsonschema import Draft202012Validator
    schema = json.loads((ASSETS / 'ai-evaluation-case.schema.json').read_text(encoding='utf-8'))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def case_schema():
    """A copy of the authoritative schema, usable by editors and other validators."""
    return copy.deepcopy(_validator().schema)


def _privacy_and_depth(value, path=(), depth=0):
    if depth > MAX_DEPTH:
        return [ValidationIssue(field_path(path), 'depth_limit', '嵌套层级过深。')]
    issues = []
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                issues.append(ValidationIssue(field_path(path), 'json_key', 'JSON 字段名必须为文字。'))
                continue
            normalized = re.sub(r'[^a-z0-9]', '', key.lower())
            if normalized in SENSITIVE_COMPACT and child is not None and not (isinstance(child, str) and child.lower() in MASKED):
                issues.append(ValidationIssue(field_path(path + (key,)), 'sensitive_value', '敏感字段需要删除或替换为脱敏占位符。'))
            issues.extend(_privacy_and_depth(child, path + (key,), depth + 1))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            issues.extend(_privacy_and_depth(child, path + (index,), depth + 1))
    elif isinstance(value, str) and SECRET_TEXT.search(value):
        issues.append(ValidationIssue(field_path(path), 'sensitive_value', '发现疑似凭据，请先脱敏。'))
    elif isinstance(value, float) and not math.isfinite(value):
        issues.append(ValidationIssue(field_path(path), 'non_finite', '不允许 NaN 或无限数值。'))
    elif value is not None and not isinstance(value, (str, int, float, bool)):
        issues.append(ValidationIssue(field_path(path), 'json_value', '字段值必须可以表示为 JSON。'))
    return issues


def validate_case(data, *, fixture_root=None, check_files=False):
    """Return safe field-level errors. Never log input values or open transports."""
    issues = _privacy_and_depth(data)
    if any(issue.code in {'depth_limit', 'json_key', 'json_value', 'non_finite'} for issue in issues):
        return tuple(issues)
    for error in _validator().iter_errors(data):
        path = tuple(error.absolute_path)
        if error.validator == 'required':
            for name in error.validator_value:
                if isinstance(error.instance, dict) and name not in error.instance:
                    issues.append(ValidationIssue(field_path(path + (name,)), 'required', '缺少必填字段。'))
        else:
            descriptions = {'type': '字段类型不正确。', 'enum': '取值不在允许范围。', 'const': '字段版本或固定取值不正确。',
                            'additionalProperties': '存在未定义字段。', 'pattern': '字段格式不正确。',
                            'minLength': '文字不能为空。', 'maxLength': '文字超过长度限制。',
                            'minItems': '列表缺少必要项。', 'maxItems': '列表项数超过限制。',
                            'uniqueItems': '列表项不能重复。', 'minimum': '数值低于允许下限。', 'maximum': '数值超过允许上限。'}
            issues.append(ValidationIssue(field_path(path), 'schema_' + error.validator,
                                          descriptions.get(error.validator, '字段不符合该类型的格式要求。')))
    # Cross-field checks only run after the data shape is known to be valid.
    if any(issue.code != 'sensitive_value' for issue in issues):
        return tuple(dict.fromkeys(issues))
    fixtures = data['fixtures']
    known = {}
    for category in ('images', 'models', 'tools'):
        known[category] = {item['id'] for item in fixtures[category]}
        seen = set()
        for index, item in enumerate(fixtures[category]):
            if item['id'] in seen:
                issues.append(ValidationIssue(f'$.fixtures.{category}[{index}].id', 'duplicate_id', '同类夹具编号重复。'))
            seen.add(item['id'])
    requests = [(data['request'], ('request',), data['identity'])]
    session_owners = {}
    additional_ids = set()
    for index, request in enumerate(data.get('concurrent_requests', [])):
        if request['request_id'] == 'primary':
            issues.append(ValidationIssue(f'$.concurrent_requests[{index}].request_id', 'reserved_id', 'primary 为主请求保留编号。'))
        if request['request_id'] in additional_ids:
            issues.append(ValidationIssue(f'$.concurrent_requests[{index}].request_id', 'duplicate_id', '并发请求编号重复。'))
        additional_ids.add(request['request_id'])
        requests.append((request['request'], ('concurrent_requests', index, 'request'), request['identity']))
    for request, path, identity in requests:
        for category in ('images', 'models', 'tools'):
            name = category[:-1] + '_fixture_ids'
            for index, reference in enumerate(request[name]):
                if reference not in known[category]:
                    issues.append(ValidationIssue(field_path(path + (name, index)), 'unknown_fixture', '引用的夹具未在同类夹具中定义。'))
        owner = (identity['origin'], identity['group_alias'], identity['user_alias'])
        previous = session_owners.setdefault(identity['session_alias'], owner)
        if previous != owner:
            issues.append(ValidationIssue(field_path(path[:-1] + ('identity', 'session_alias')), 'session_alias_collision', '不同用户或群不能共用同一会话别名。'))
    root = Path(fixture_root).resolve() if fixture_root is not None else None
    for index, image in enumerate(fixtures['images']):
        path = image['path']; parts = PurePosixPath(path)
        location = f'$.fixtures.images[{index}].path'
        if parts.is_absolute() or PureWindowsPath(path).drive or '..' in parts.parts or '\\' in path or any(ord(char) < 32 for char in path):
            issues.append(ValidationIssue(location, 'fixture_path', '图片路径必须为夹具目录内的相对路径。'))
            continue
        expected_type = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'}.get(parts.suffix)
        if expected_type != image['media_type']:
            issues.append(ValidationIssue(f'$.fixtures.images[{index}].media_type', 'media_type', '图片扩展名与媒体类型不一致。'))
        if check_files:
            if root is None:
                issues.append(ValidationIssue(location, 'fixture_root', '检查图片文件时需要指定夹具目录。'))
            else:
                try:
                    actual = (root / path).resolve()
                    if not actual.is_relative_to(root):
                        issues.append(ValidationIssue(location, 'fixture_path', '图片路径不能跳出夹具目录。'))
                    elif not actual.is_file():
                        issues.append(ValidationIssue(location, 'missing_fixture_file', '引用的图片文件不存在。'))
                except (OSError, ValueError):
                    issues.append(ValidationIssue(location, 'fixture_path', '图片路径无法读取。'))
    seen_checks = set()
    for index, check in enumerate(data['expectations']):
        if check.get('request_id', 'primary') not in {'primary', *additional_ids}:
            issues.append(ValidationIssue(f'$.expectations[{index}].request_id', 'unknown_request', '检查项指定的请求不存在。'))
        if check.get('scope') == 'case' and ('request_id' in check or check['kind'] == 'session_isolation'):
            issues.append(ValidationIssue(f'$.expectations[{index}].scope', 'check_scope', '整例检查不能限定某个请求；隔离检查必须指定请求。'))
        if check['id'] in seen_checks:
            issues.append(ValidationIssue(f'$.expectations[{index}].id', 'duplicate_id', '检查项编号重复。'))
        seen_checks.add(check['id'])
        if check['kind'] == 'event_count' and check['count']['min'] > check['count']['max']:
            issues.append(ValidationIssue(f'$.expectations[{index}].count', 'count_range', '次数下限不能大于上限。'))
    if not any(check['required'] for check in data['expectations']):
        issues.append(ValidationIssue('$.expectations', 'required_check', '至少需要一个必须通过的检查项。'))
    return tuple(dict.fromkeys(issues))


def case_fingerprint(data, fixture_root):
    """Bind execution to exact case definitions and local image contents."""
    images = {}
    for fixture in data['fixtures']['images']:
        file = Path(fixture_root) / fixture['path']
        if file.stat().st_size > 12_000_000:
            raise ValueError('图片夹具超过 12 MB 限制。')
        images[fixture['id']] = hashlib.sha256(file.read_bytes()).hexdigest()
    value = {'case': data, 'image_hashes': images}
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('JSON 对象中存在重复字段。')
        result[key] = value
    return result


def _constant(_value):
    raise ValueError('JSON 不允许 NaN 或无限数值。')


def load_case_document(path, *, check_files=False):
    """Load a single case, JSON array or JSONL; all use the same case schema."""
    path = Path(path)
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_DOCUMENT_BYTES + 1)
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise ValueError('案例文件超过 1 MiB 限制。')
        text = raw.decode('utf-8-sig')
        parse = lambda value: json.loads(value, object_pairs_hook=_unique_object, parse_constant=_constant)
        if path.suffix.lower() == '.jsonl':
            rows = [parse(line) for line in text.splitlines() if line.strip()]
        else:
            value = parse(text); rows = value if isinstance(value, list) else [value]
        if not rows or len(rows) > MAX_CASES:
            raise ValueError('一个案例文件需要包含 1～200 条案例。')
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as error:
        message = str(error) if type(error) is ValueError else '案例文件无法读取为有效的 UTF-8 JSON。'
        return CaseDocument((), (ValidationIssue('$', 'document', message),))
    issues = []; seen = set()
    for index, data in enumerate(rows):
        for issue in validate_case(data, fixture_root=path.parent, check_files=check_files):
            issues.append(ValidationIssue(f'$[{index}]' + issue.path[1:], issue.code, issue.message))
        if isinstance(data, dict) and isinstance(data.get('case_id'), str):
            if data['case_id'] in seen:
                issues.append(ValidationIssue(f'$[{index}].case_id', 'duplicate_id', '文件内案例编号重复。'))
            seen.add(data['case_id'])
    return CaseDocument(tuple(rows), tuple(issues))
