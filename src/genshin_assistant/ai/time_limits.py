"""Validated, persisted time policy. Values are seconds; callers share absolute deadlines."""

DEFAULTS = {'queue':210, 'total':180, 'connect':10, 'model':120, 'tools':25,
            'intent':60, 'answer':120, 'research':60, 'organize':60, 'format':30}
STAGES = ('intent', 'answer', 'research', 'organize', 'format')
LABELS = {'queue':'排队', 'total':'整次请求', 'connect':'模型连接', 'model':'模型接口',
          'tools':'工具接口', 'intent':'意图', 'answer':'回答', 'research':'检索',
          'organize':'整理', 'format':'排版'}


def validated(value=None):
    if value is None:value={}
    if not isinstance(value,dict) or any(key not in DEFAULTS for key in value):
        raise ValueError('时间预算配置格式无效。')
    result={**DEFAULTS,**value}
    for key,seconds in result.items():
        maximum=60 if key=='connect' else 600
        if type(seconds) is not int or not 1<=seconds<=maximum:
            raise ValueError(f'{LABELS[key]}时限请填写 1 到 {maximum} 之间的整数秒。')
    return result
