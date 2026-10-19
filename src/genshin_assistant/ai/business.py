"""Typed business proposals; only the trusted QQ dispatcher executes a command."""
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal
import json,re
from genshin_assistant.common.paths import ASSETS

BusinessAction=Literal['none','game_sign','community_sign','daily_note','account_info','gacha_stats','gacha_records','gacha_update',
                       'panel_view','panel_refresh','battle_onslaught','battle_theater','card_ocr','group_report','bind','help']
ACTION_COMMANDS={'game_sign':'游戏签到','community_sign':'社区签到','daily_note':'树脂','account_info':'我的账号','gacha_stats':'抽卡统计',
    'gacha_records':'抽卡记录','gacha_update':'更新抽卡','panel_view':'面板','panel_refresh':'更新面板',
    'battle_onslaught':'危战','battle_theater':'剧诗','card_ocr':'识图','group_report':'群聊报告','bind':'绑定','help':'帮助'}
ACTION_CRITERIA={
    'game_sign':'明确要求为本人执行原神游戏签到/打卡，不是社区签到，也不是询问签到方法。',
    'community_sign':'明确要求为本人执行米游社原神社区签到，不是游戏角色签到。',
    'daily_note':'请求查询本人原神树脂、体力或实时便笺及回满时间；不是树脂使用攻略或原理解释。',
    'account_info':'请求查看本人已绑定的账号或UID，不查询其他成员。',
    'gacha_stats':'请求查看本人的抽卡/祈愿统计、抽数、保底或欧非情况。',
    'gacha_records':'请求查看本人最近的抽卡/祈愿记录，不是统计汇总。',
    'gacha_update':'明确请求同步或更新本人的抽卡/祈愿记录，不是查询已有统计。',
    'panel_view':'请求查询或生成本人角色面板/圣遗物评分图片；分析、评价配装、培养建议和图片内容解读属于answer。',
    'panel_refresh':'明确请求刷新本人公开展柜或面板缓存，不分析配装。',
    'battle_onslaught':'请求本人幽境危战战绩图片，不是危战攻略或队伍建议。',
    'battle_theater':'请求本人幻想真境剧诗战绩图片，不是剧诗攻略或建议。',
    'card_ocr':'要求识别月谕圣牌截图/库存；不是角色面板分析或普通图片描述。',
    'group_report':'请求本群今天或昨天的聊天报告，不是对某段话做普通总结。',
    'bind':'请求开始绑定本人的米游社账号，只进入原配对授权流程，不代表授权已经完成。',
    'help':'请求机器人的功能菜单、帮助或指令列表。',
}

@dataclass(frozen=True)
class BusinessRequest:
    command:str
    argument:str=''
    epoch:int|None=None

BLOCKED=re.compile(r'不要|不用|不想|不需要|别帮|别给|别执行|取消|停止|撤销|解除|删除|清空|移除|重置|导入|导出|迁移|其他人|别人|朋友|他人|她的|他的|所有人|大家|'
    r'怎么|如何|教程|是什么|什么意思|解释|讨论|介绍|了解|原理|概率|机制|区别|格式|模板|示例|示范|代码|脚本|假如|如果|例如|比如|模拟|测试|转发|引用|翻译|说一句|回复一句|发送一句|'
    r'[“”「」『』`"\n\r]')
PANEL_ANALYSIS=re.compile(r'分析|评价|评估|建议|培养|配装|优化|词条|充能|双暴|伤害|提升|改进|合格|好不好|怎么样|解读|解说')
REQUEST=re.compile(r'^(?:请|麻烦|帮|替我|给我|我要|我想|我需要|查|看|生成|发|来|刷新|更新|同步|执行|进行|签到|打卡|领取|领一下|绑定|菜单|帮助|能不能帮|能否帮|能帮|可以帮)')
MARKERS={
 'game_sign':r'(?:游戏|原神).{0,18}(?:签到|打卡|签个到|签一下|每日奖励)|(?:签到|打卡).{0,8}(?:游戏|原神)',
 'community_sign':r'(?:社区|米游社).{0,18}(?:签到|打卡|每日奖励)|(?:签到|打卡).{0,8}(?:社区|米游社)',
 'daily_note':r'树脂|原神体力|(?:实时|原神)?便[笺签]',
 'account_info':r'账号|帐号|UID|uid|绑定信息',
 'gacha_stats':r'抽卡|祈愿|保底|欧非', 'gacha_records':r'抽卡|祈愿', 'gacha_update':r'抽卡|祈愿',
 'panel_view':r'面板|圣遗物评分|圣遗物.{0,5}打分', 'panel_refresh':r'面板|展柜',
 'battle_onslaught':r'幽境|危战','battle_theater':r'剧诗|幻想真境',
 'card_ocr':r'圣牌|识图', 'group_report':r'群聊|本群|群消息|群报告', 'bind':r'绑定|授权', 'help':r'帮助|菜单|指令|功能列表',
}

@lru_cache(maxsize=1)
def _characters():
    aliases=json.loads((ASSETS/'search-character-aliases.json').read_text(encoding='utf-8'))['aliases']
    return {**{name:name for name in aliases},**{alias:name for name,alias in aliases.items() if len(alias)>1}}

def business_candidate(text):
    """Only request-like business vocabulary bypasses the ordinary chat shortcut."""
    return isinstance(text,str) and len(text)<=500 and not BLOCKED.search(text) and bool(
        REQUEST.search(text) or re.search(r'请|麻烦|帮我|替我|给我',text)) and any(re.search(p,text) for p in MARKERS.values())

def panel_analysis_request(text):
    return isinstance(text,str) and bool(re.search(r'面板|圣遗物',text) and PANEL_ANALYSIS.search(text))

def business_request(text,proposed=None,*,model=False,has_images=False):
    if not isinstance(text,str) or not text.strip() or len(text)>500 or BLOCKED.search(text):return None
    text=text.strip().lstrip('/#').strip()
    if proposed in (None,'help') and re.fullmatch(r'(?:你(?:都)?(?:有|会|能)(?:什么|哪些)(?:功能|操作)|有什么功能|能做什么|能干什么)[？?]*',text):
        return BusinessRequest('帮助') if not has_images else None
    if not model and not REQUEST.search(text) and text.split(maxsplit=1)[0] not in ACTION_COMMANDS.values():return None
    if model and not business_candidate(text):return None
    if proposed is not None and proposed not in ACTION_COMMANDS:return None
    # A panel analysis remains an AI task, including future data-backed advice.
    if panel_analysis_request(text):return None
    if re.search(MARKERS['daily_note'],text) and re.search(r'攻略|方案|建议|规划|分析|评价|机制|原理|用途|效率',text):return None
    if re.search(r'幽境|危战|剧诗|幻想真境',text) and re.search(r'攻略|配队|打法|阵容建议|推荐阵容|分析|评价|建议|养成|机制|通关建议|奖励规则',text):return None
    if '授权' in text and '绑定' not in text:return None
    if re.search(r'是否|签过|签了没|签了吗|做了吗|签到了吗|成功了吗|会不会',text):return None
    if re.search(r'签到|打卡|每日奖励',text) and re.search(r'知道|有没有|请问|能不能|能否',text) and not re.search(r'帮我|替我|给我',text):return None
    actions=[]
    community=bool(re.search(MARKERS['community_sign'],text))
    if community:actions.append('community_sign')
    if re.search(MARKERS['game_sign'],text) and (not community or re.search(r'(?:原神|游戏)(?:的)?(?:每日)?(?:签到|打卡)',text)):
        actions.append('game_sign')
    if re.search(r'抽卡|祈愿|保底|欧非',text):
        actions.append('gacha_update' if re.search(r'更新|同步|刷新|拉取|重新获取|重新拉|拉下来|拉一下|获取最新',text) else 'gacha_records' if re.search(r'记录|历史|最近.{0,4}抽|明细',text) and not re.search(r'统计|汇总|保底|欧非',text) else 'gacha_stats')
    if re.search(r'面板|展柜|圣遗物评分|圣遗物.{0,5}打分',text):actions.append('panel_refresh' if re.search(r'更新|刷新|同步|重拉|重新读取',text) else 'panel_view')
    for action in ('daily_note','battle_onslaught','battle_theater','card_ocr','group_report','help'):
        if re.search(MARKERS[action],text):actions.append(action)
    if re.search(r'绑定|授权',text):
        querying=bool(re.search(r'查|看|列出|显示|信息',text))
        binding=bool(re.search(r'重新绑定|开始绑定|我要绑定|我想绑定|请绑定|帮我绑定|给我绑定',text))
        actions.append('account_info' if querying and not binding else 'bind')
    elif re.search(r'账号|帐号|UID|uid',text) and not actions:actions.append('account_info')
    if not actions:return None
    # Do not turn a compound request into a partial mutation.
    if len(set(actions))!=1:return None
    action=proposed or actions[0]
    read_gacha={'gacha_stats','gacha_records'}
    model_read_choice=model and action in read_gacha and actions[0] in read_gacha and not re.search(r'统计|汇总|保底|欧非|记录|历史|明细',text)
    if action!=actions[0] and not model_read_choice or not re.search(MARKERS[action],text):return None
    if has_images and action!='card_ocr':return None
    numbers=re.findall(r'(?<!\d)[1-9]\d{5,14}(?!\d)',text)
    if len(numbers)>1 or re.search(r'\d',re.sub(r'(?<!\d)[1-9]\d{5,14}(?!\d)','',text)):return None
    uid=numbers[0] if numbers else ''
    if uid and action in ('community_sign','bind','help','card_ocr','group_report'):return None
    args=[uid] if uid else []
    if action=='panel_view':
        names=set()
        for alias,name in _characters().items():
            if re.search(r'[A-Za-z]',alias):match=re.search(r'(?<![A-Za-z])'+re.escape(alias)+r'(?![A-Za-z])',text,re.I)
            else:match=len(alias)>1 and alias in text
            if match:names.add(name)
        if len(names)>1:return None
        args=([next(iter(names))] if names else [])+args
    if action in ('battle_onslaught','battle_theater'):
        phases=[value for value in ('上期','本期') if value in text]
        if len(phases)>1:return None
        args+=phases
        if action=='battle_onslaught':
            modes=[value for value in ('单人','联机') if value in text]
            if len(modes)>1:return None
            args+=modes
    if action=='group_report':
        days=[day for day in ('昨天','今天') if day in text]
        if len(days)>1:return None
        args=days
    return BusinessRequest(ACTION_COMMANDS[action],' '.join(args))
