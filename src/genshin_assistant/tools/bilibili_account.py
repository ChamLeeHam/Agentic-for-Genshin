"""LangChain Bilibili account tool; public account identity stays scoped."""
import json,time
from pydantic import BaseModel,Field
from langchain_core.tools import tool
from .providers.bilibili import bilibili_target
from .runtime import ToolRuntime


class BilibiliInput(BaseModel):
    uid:str=Field(strict=True,pattern=r'^[1-9]\d{0,15}$',description='用户给定或真实 B站个人主页中的公开 UID，不能猜测。')


def create_bilibili_account(runtime:ToolRuntime):
    @tool('bilibili_account',args_schema=BilibiliInput)
    def bilibili_account(uid:str)->dict:
        """按真实公开 UID 读取 B站账号、当前直播标题/分区和可读取的近期投稿；不是完整直播历史。"""
        run=runtime.run;run.check()
        result=runtime.bilibili.query(uid,deadline=min(run.budget.deadline,time.monotonic()+14),guard=run.check)
        run.check()
        if any(key in json.dumps(result,ensure_ascii=False) for key in runtime.secrets):return {'status':'failed','results':[],'notice':'资料含有密钥，本次未展示。'}
        rows=[{**row,'source_kind':'bilibili_account'} for row in result.get('results',[])]
        runtime.add_evidence(rows)
        profile=result.get('profile') or {};known=runtime.account_targets.resolve(runtime.scope,runtime.question)
        if profile and (known and known['uid']==uid or bilibili_target(runtime.target_question)==profile.get('name')):
            runtime.account_targets.put(runtime.scope,uid,profile.get('name',''))
        if not rows:run.event('bilibili_unavailable','bilibili_account')
        return {'status':result['status'],'results':rows,'name':profile.get('name',''),
                'recent_videos_status':result.get('recent_videos',{}).get('status','unavailable'),'notice':result['notice']}
    return bilibili_account
