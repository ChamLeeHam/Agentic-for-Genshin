"""Explicit routing policy and current call caps; never store request text in plans."""
from dataclasses import dataclass
import re

PATHS=frozenset(('chat','knowledge','vision','research','business','clarify','complex','agent'))
REASONS=frozenset(('model','low_confidence','schema_fallback','offline','account','web_request','business_command',
    'greeting','topic','image','image_history','context_missing','account_context_missing','followup','complex','manual_agent'))

def forbids_web(question):
    return bool(re.search(
        r'(?:不要|不用|不需要|无需|禁止|别|不允许|不准|不)(?:再|去)?\s*'
        r'(?:(?:使用|调用|进行)\s*)?(?:联网|上网|网络搜索|网页搜索|搜索|检索|浏览网页|查网页)'
        r'|离线\s*(?:回答|写|解释|分析)|仅凭已有知识|只用已有知识'
        r'|\b(?:do\s+not|don[\x27’]t|without|no)\s+(?:(?:use|using)\s+)?'
        r'(?:web\s+|online\s+|internet\s+)?(?:search(?:ing)?|brows(?:e|ing)|internet|web)\b',question,re.I))

def bare(question):return re.sub(r'[\s，。！？、,.!?…~～：:；;]+','',question).lower()
def vague(question):return bare(question) in ('','那个','这个','它','他','她','继续','然后呢','那个呢','这个呢')
def greeting(question):
    return bool(re.fullmatch(r'(?:你好|您好|嗨|哈喽|早上好|晚上好|晚安|谢谢|谢了|hello|hi)+',bare(question))) or bool(re.fullmatch(r'(?:今天|现在)?(?:有点|很|太)?(?:累|困|难过|开心|无聊|心情不好)',bare(question)))
def topic(question):return bool(re.search(r'双(?:暴|丝)头|暴击率|暴击伤害|圣遗物主词条',question))
def business_command(question):
    return bool(re.fullmatch(r'(?:(?:帮我执行|请执行|帮我|替我|给我|我要|我想|执行|进行|请)\s*)*'
        r'(?:游戏签到|社区签到|树脂|树脂查询|原神便笺|原神便签|便笺|便签|我的账号|抽卡统计|抽卡记录|更新抽卡|识图|圣牌识图|面板|更新面板|危战|剧诗)'
        r'(?:\s+[1-9]\d{0,15})?[。.!！?？]*',question.strip()))
def complex_request(question):
    return bool(re.search(r'多步骤|多来源|交叉核实|逐步查证|先(?:搜索|检索|查找).{0,80}再(?:查|检索|搜索)|综合.{0,12}(?:来源|资料).{0,12}比较',question,re.S))
def explicit_web(question):
    return bool(re.search(r'联网|搜索|查一下|查找|帮我查|查证|核实|最新|实时|现任|新闻|官方来源|攻略|养成(?:建议|方案|指南)|配队(?:建议|推荐|方案)|\b(?:latest|search|verify|today)\b',question,re.I)) or bool(re.search(r'(?:今天|今年|目前|现在).{0,30}(?:天气|公告|活动|版本|价格|直播|开播|新闻|更新)',question))

def identity_subject(question):
    """Explicit named identity requests; never search personal/pronominal identity."""
    if re.search(r'B站|bilibili|哔哩哔哩',question,re.I):return None
    text=re.sub(r'^(?:(?:请问|请告诉我|告诉我|你知道|我想知道|想了解|请|帮我|联网|搜索|查一下|查找|核实)\s*)+','',question.strip())
    match=re.match(r'(?P<name>[^，,。！？?;；\n]{1,60}?)(?:到底|究竟)?(?:是谁|是什么人|是哪(?:位|个)(?:角色|人物))(?=$|[，,。！？?\s])',text)
    if not match:match=re.fullmatch(r'(?i:who (?:is|was))\s+(?P<name>[^?!\n]{2,60})[?!]?',text)
    if not match:
        match=re.fullmatch(r'(?:详细)?(?:介绍|说说|讲讲)(?:一下)?(?P<name>[^，,。！？?;；\n]{1,60}?)(?:的(?:身份|背景|身世|来历|简介){1,2})?[。！？?]*',text)
    if not match:
        match=re.fullmatch(r'(?P<name>[^，,。！？?;；\n]{1,60}?)的(?:身份|背景|身世|来历|简介){1,2}(?:是什么|是怎样的|如何)?[。！？?]*',text)
    if not match:return None
    name=re.sub(r'^原神(?:中(?:的)?|里(?:的)?|的)?\s*','',match['name']).strip(' “”“"')
    if re.search(r'攻略|养成|配队|圣遗物|武器|主词条|原理|算法|编程|代码',name):return None
    if not name or re.search(r'^(?:我|你|您|他|她|它|这(?:个|位|些)?|那(?:个|位|些)?|谁|自己|本人|我们|你们|他们|助手|机器人|i|you|he|she|they|it)$',name,re.I):return None
    return name


def requires_research(question):
    return explicit_web(question) or bool(identity_subject(question))


def needs_classification(question):
    # Keep the existing knowledge/account workflow for requests that actually
    # ask for analysis or an operation. Unfamiliar conversational topics do not
    # need a paid model just to decide whether they are chat.
    from genshin_assistant.ai.business import business_candidate
    return business_candidate(question) or bool(re.search(r'解释|分析|原理|计算|推导|证明|比较|总结|介绍|编程|代码|报错|写(?:一段|个)?程序|'
        r'公告|新闻|攻略|养成|指南|教程|签到|绑定|授权|修改(?:表格|文件)|'
        r'(?:查|了解).{0,15}(?:账号|主播|主页|投稿|视频|直播)|'
        r'(?:账号|主播|主页|投稿|视频|直播).{0,15}(?:呢|什么|怎样|如何|哪个)|'
        r'\b(?:explain|analy[sz]e|calculate|compare|summari[sz]e|code|debug|guide)\b',question,re.I))

def rule_intent(question,*,current_image=False,history_image=False,has_history=False,account=False):
    # Image paths retain their intent call; shortening ordinary text chat must
    # not send the original image down a text-only research path.
    if current_image:return ('answer','offline') if forbids_web(question) else (None,'image')
    if business_command(question):return 'business','business_command'
    if forbids_web(question):
        selected='complex' if complex_request(question) else 'answer' if history_image or account or needs_classification(question) else 'chat'
        return selected,'offline'
    if account:return 'research','account'
    if complex_request(question):return 'complex','complex'
    if requires_research(question):return 'research','web_request'
    if not has_history and re.match(r'^(?:他|她|TA|ta)',question) and re.search(r'直播|主播|账号|主页|投稿|视频',question):return 'clarify','account_context_missing'
    if history_image:return None,'image_history'
    if greeting(question):return 'chat','greeting'
    if topic(question):return 'chat','topic'
    if vague(question):return ('chat','followup') if has_history else ('clarify','context_missing')
    if not needs_classification(question):return 'chat','followup' if has_history else 'topic'
    return None,'model'

def normalize_intent(intent,question,*,current_image=False,history_image=False,has_history=False,reason='model'):
    if current_image:return 'answer','image'
    if reason=='greeting':intent='chat'
    elif reason=='topic' and intent in ('business','research','clarify','complex'):intent='chat'
    elif intent=='clarify' and (history_image or has_history or not vague(question)):intent='chat';reason='followup' if has_history else 'topic'
    if history_image and intent=='chat':return 'answer','image_history'
    return intent,reason

@dataclass(frozen=True)
class RoutePlan:
    path:str
    reason:str
    model_calls:int
    tool_calls:int
    intent_calls:int=0
    answer_calls:int=0
    organize_calls:int=0
    format_calls:int=0
    def snapshot(self):
        if self.path not in PATHS or self.reason not in REASONS:raise ValueError('路由分类无效。')
        return {'path':self.path,'reason':self.reason,'model_calls':self.model_calls,'tool_calls':self.tool_calls,
                'stage_limits':{'intent':self.intent_calls,'answer':self.answer_calls,'research':0,'organize':self.organize_calls,'format':self.format_calls}}

def plan(intent,reason,*,intent_calls=0,has_images=False,web_enabled=True,format_model=False,format_mode='program',review_all=False,model_limit=4,tool_limit=2,tools_available=None,cache_available=False):
    path={'chat':'chat','answer':'vision' if has_images else 'knowledge','research':'research','business':'business','clarify':'clarify','complex':'complex'}[intent]
    answer=3 if path=='complex' else 1 if path in ('chat','knowledge','vision') else 0
    organize=1 if path=='knowledge' or path=='research' and (web_enabled or cache_available) else 0
    tools=2 if path=='research' and web_enabled or path=='complex' and (web_enabled if tools_available is None else tools_available) else 0
    layout=int(format_mode=='model' and bool(format_model) and path not in ('chat','research','business','clarify'))
    return RoutePlan(path,reason,min(model_limit,intent_calls+answer+organize+layout),min(tool_limit,tools),intent_calls,answer,organize,layout)
