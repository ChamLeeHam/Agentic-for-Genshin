"""Bounded provider-reported counts; no prompts, model names, prices or estimates."""
from collections import Counter
import copy
import threading

STAGES=('intent','answer','research','organize','format')
TOKENS=('input_tokens','output_tokens','total_tokens','reasoning_tokens')
FINISH_REASONS=('stop','length','tool_calls','content_filter')


def token_count(value):
    return type(value) is int and 0<=value<=10**9


def provider_usage(value):
    result={name:None for name in TOKENS}
    if value is None:return result,'missing'
    if not isinstance(value,dict):return result,'invalid'
    fields={'input_tokens':'prompt_tokens','output_tokens':'completion_tokens','total_tokens':'total_tokens'}
    for name,key in fields.items():
        if value.get(key) is not None:
            if not token_count(value[key]):return {name:None for name in TOKENS},'invalid'
            result[name]=value[key]
    known=[result[name] for name in TOKENS[:3]]
    if all(n is not None for n in known) and known[0]+known[1]!=known[2]:
        return {name:None for name in TOKENS},'invalid'
    if known[2] is not None and any(n is not None and n>known[2] for n in known[:2]):
        return {name:None for name in TOKENS},'invalid'
    details=value.get('completion_tokens_details')
    reasoning=details.get('reasoning_tokens') if isinstance(details,dict) else None
    # Reasoning is included in completion tokens; never add it to the total.
    if token_count(reasoning) and (known[1] is None or reasoning<=known[1]):result['reasoning_tokens']=reasoning
    return result,'reported' if all(n is not None for n in known) else 'partial' if any(n is not None for n in known) else 'missing'


def summarize(calls, tool_calls):
    result={'model_calls':len(calls),'tool_calls':tool_calls,
            'reported_usage_calls':sum(c['usage_status']=='reported' for c in calls),
            'usage_complete':all(c['usage_status']=='reported' for c in calls)}
    known={}
    for field in TOKENS:
        values=[c[field] for c in calls]
        result[field]=sum(values) if all(v is not None and c['usage_final'] for v,c in zip(values,calls)) else None
        present=[v for v in values if v is not None]
        known[field]=sum(present) if present or not calls else None
    result['known_tokens']=known
    return result


class UsageLedger:
    def __init__(self, prefix):
        self.prefix=prefix;self.calls=[];self.tools=Counter();self.lock=threading.RLock()
    def begin(self, stage, call_id=None):
        if stage not in STAGES:raise ValueError('Unknown model stage')
        with self.lock:
            if len(self.calls)>=32:raise ValueError('Model observation limit reached')
            identity=call_id or f'{self.prefix}:model:{len(self.calls)+1}'
            row={'call_id':identity,'stage':stage,'status':'running','finish_reason':None,
                 'transport':'unknown','usage_final':False,'usage_status':'missing',**dict.fromkeys(TOKENS)}
            self.calls.append(row)
            return len(self.calls)-1
    def finish(self, index, *, usage=None, finish_reason=None, transport='unknown', final=False, failed=False):
        counts,status=provider_usage(usage)
        if status=='reported' and not final:status='partial'
        with self.lock:
            row=self.calls[index]
            if row['status']!='running':return
            row.update(counts,status='failed' if failed else 'completed',usage_status=status,usage_final=bool(final),
                       transport=transport if transport in ('json','sse') else 'unknown',
                       finish_reason=finish_reason if finish_reason in FINISH_REASONS else None if finish_reason is None else 'unknown')
    def tool_started(self, stage):
        if stage in STAGES:
            with self.lock:self.tools[stage]+=1
    def snapshot(self):
        with self.lock:
            calls=copy.deepcopy(self.calls)
            return {'usage_version':'1.0','source':'provider','estimated_tokens':None,
                    **summarize(calls,sum(self.tools.values())), 'calls':calls,
                    'stages':{stage:summarize([c for c in calls if c['stage']==stage],self.tools[stage]) for stage in STAGES}}
