"""Persisted bounds for the current provider, individual models and bot queue."""

DEFAULTS={'provider':2,'model':2,'queue':256,'member':16}
MAXIMUMS={'provider':6,'model':6,'queue':1024,'member':64}
LABELS={'provider':'服务商并行请求','model':'单模型接口并行','queue':'机器人队列容量','member':'每位成员待处理上限'}

def validated(value=None):
    if value is None:value={}
    if not isinstance(value,dict) or any(key not in DEFAULTS for key in value):raise ValueError('并发配置格式无效。')
    result={**DEFAULTS,**value}
    for key,number in result.items():
        if type(number) is not int or not 1<=number<=MAXIMUMS[key]:raise ValueError(f'{LABELS[key]}请填写 1 到 {MAXIMUMS[key]} 之间的整数。')
    return result
