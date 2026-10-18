"""Fixed failure categories and public hints; never journal exception text or URLs."""
import time
import requests
from urllib3.exceptions import ReadTimeoutError

STAGES = ('receive','queue','route','intent','answer','research','organize','format','presentation','send')
HINTS = {
    'queue_timeout':'这条指令排队时间过长，本次未执行。请重新发送指令。',
    'queue_rejected':'当前等待处理的问题较多，请稍后再试。',
    'connect_timeout':'连接 AI 服务超时，请稍后重试，或请管理员检查网络和接口地址。',
    'connection_failed':'暂时无法连接 AI 服务，请稍后重试，或请管理员检查网络和接口地址。',
    'read_timeout':'AI 服务回复等待超时，没能完成回答。请稍后重新提问。',
    'model_timeout':'这次等待模型回复超时了，没能完成回答。请稍后重新提问。',
    'total_budget':'这次任务的总等待时间已用完，请缩小问题后重新提问。',
    'stage_timeout':'本次处理阶段已超时，请缩小问题后重新提问。',
    'call_budget':'这次任务已达到调用次数上限，请缩小问题后重新提问。',
    'context_budget':'这次问题或资料超过处理上限，请缩短问题后重新提问。',
    'token_budget':'这次任务的用量预算已用完，请缩小问题后重新提问。',
    'output_limit':'模型已用尽本次输出额度，尚未生成正文。请管理员提高输出上限后再试。',
    'rate_limit':'AI 服务暂时限流或额度不足，请稍后重试，或请管理员检查剩余额度。',
    'model_not_found':'AI 接口地址或模型不存在，请管理员核对接口地址和模型名称。',
    'authentication':'AI 服务鉴权或权限检查未通过，请管理员核对配置后再试。',
    'invalid_response':'AI 服务返回的数据格式不正确，没能完成回答。请稍后重试。',
    'http_error':'AI 服务暂时未接受请求，请稍后重试，或请管理员核对配置。',
    'tool_timeout':'这次搜索等待超时，没能拿到资料。请稍后重新提问。',
    'tool_connection':'这次没能连接搜索服务，请稍后重试。',
    'tool_rate_limit':'搜索服务暂时限流或额度不足，请稍后重试。',
    'tool_authentication':'搜索服务鉴权未通过，请管理员核对搜索配置。',
    'tool_configuration':'搜索服务尚未正确配置，请管理员核对搜索配置。',
    'tool_insufficient':'这次没有拿到足够的可用资料，请补充具体名字或链接后再试。',
    'cancelled':'本次 AI 任务已取消，没有自动重复调用。',
    'config_changed':'AI 配置已改变，请重新提问。',
    'permission_changed':'本次 AI 使用权限已改变，请联系管理员。',
    'send_failed':'回复发送未完成，请稍后重试。',
    'service_error':'这次任务暂时未能完成，请稍后重新提问。',
}
CATEGORIES = frozenset(HINTS)
LEGACY = {'network_error':'connection_failed','invalid_response':'invalid_response',
    'budget_exceeded':'total_budget','model_timeout':'model_timeout','http_error':'http_error',
    'queue_rejected':'queue_rejected','cancelled':'cancelled','config_changed':'config_changed',
    'permission_changed':'permission_changed','send_failed':'send_failed',
    'stage_output_invalid':'invalid_response','search_timeout':'tool_timeout',
    'search_network':'tool_connection','search_auth':'tool_authentication',
    'search_rate_limit':'tool_rate_limit','search_quota':'tool_rate_limit',
    'search_not_configured':'tool_configuration','search_config':'tool_configuration',
    'search_response':'invalid_response','search_failed':'tool_insufficient',
    'search_http':'tool_insufficient','search_secret':'tool_configuration'}


def category(error):
    selected=getattr(error,'failure_category',None)
    return selected if isinstance(selected,str) and selected in CATEGORIES else LEGACY.get(getattr(error,'code',''),'service_error')


def public_hint(value):
    return HINTS.get(value,HINTS['service_error'])


def transport_category(error):
    if isinstance(error,requests.ConnectTimeout):return 'connect_timeout'
    # Requests wraps streaming urllib3 read timeouts in ConnectionError.
    pending=[error];seen=set()
    while pending and len(seen)<16:
        item=pending.pop()
        if id(item) in seen:continue
        seen.add(id(item))
        if isinstance(item,(requests.ReadTimeout,ReadTimeoutError)):return 'read_timeout'
        pending.extend(v for v in (getattr(item,'__cause__',None),getattr(item,'__context__',None),*getattr(item,'args',())) if isinstance(v,BaseException))
    return 'model_timeout' if isinstance(error,requests.Timeout) else 'connection_failed'


def remaining_budget(budget=None,deadline=None):
    if budget is None:
        return {'time_ms':max(0,round((deadline-time.monotonic())*1000)) if deadline is not None else None,
                'model_calls':None,'tool_calls':None,'input_chars':None,'reported_tokens':None}
    with budget.lock:
        limits=budget.limits
        return {'time_ms':max(0,round((budget.deadline-time.monotonic())*1000)),
                'model_calls':max(0,limits.model_calls-budget.calls),
                'tool_calls':max(0,limits.tool_calls-budget.tools),
                'input_chars':max(0,limits.total_input_chars-budget.input_chars),
                'reported_tokens':max(0,limits.total_reported_tokens-budget.reported_tokens)}


def failure_record(value,stage,*,budget=None,deadline=None,http_status=None):
    # All accepted fields are fixed enums or bounded numeric observations.
    return {'category':value if isinstance(value,str) and value in CATEGORIES else 'service_error',
            'stage':stage if stage in STAGES else 'route','retry_count':0,
            'http_status':http_status if type(http_status) is int and 400<=http_status<=599 else None,
            'remaining_budget':remaining_budget(budget,deadline)}
