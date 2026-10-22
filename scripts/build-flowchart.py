"""Build the editable overview SVG using only Python's standard library."""
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'docs/images/project-flow.svg'
W, H = 1600, 1580
FONT = 'Microsoft YaHei, PingFang SC, Noto Sans CJK SC, sans-serif'
parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-labelledby="title description">',
    '<title id="title">原神小助手整体项目流程</title>',
    '<desc id="description">桌面 JSON 与 QQ 网关进入本机服务，调用六类业务，分别返回原请求。AI 优先检查适用的本机 RAG；人物和剧情资料采用独立公开来源复用；普通路由先走本地规则，需要分类时选择聊天模型或 Jev。攻略 RAG 内部结构化任务使用主聊天接口。Harness 统一管理预算与取消，内存会话与脱敏摘要分离。</desc>',
    '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#3b6aab"/></marker><marker id="gray" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#94a3b8"/></marker><marker id="purple" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#8b74ba"/></marker></defs>',
    '<rect width="1600" height="1580" fill="#fff"/>']

def text(value, x, y, size=18, color='#334155', bold=False, anchor='middle'):
    parts.append(f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" font-weight="{600 if bold else 400}" fill="{color}" text-anchor="{anchor}">{escape(value)}</text>')

def path(points, dashed=False, arrow=True, color='#3b6aab', marker=None):
    d = 'M ' + ' L '.join(f'{x} {y}' for x, y in points)
    marker = marker or ('gray' if dashed else 'arrow')
    extra = f' marker-end="url(#{marker})"' if arrow else ''
    dash = ' stroke-dasharray="6 5"' if dashed else ''
    parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2.2" stroke-linejoin="round"{dash}{extra}/>')

def node(x, y, w, h, title, lines=(), fill='#f4f8fd', stroke='#b9cce5', size=22, dashed=False):
    dash = ' stroke-dasharray="7 5"' if dashed else ''
    parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" stroke="{stroke}" stroke-width="1.5"{dash}/>')
    if lines:
        text(title, x+w/2, y+33, size, '#1e3a5f', True)
        for i, line in enumerate(lines): text(line, x+w/2, y+61+i*24, 17)
    else: text(title, x+w/2, y+h/2+7, size, '#1e3a5f', True)

def section(number, title, y):
    text(f'{number:02d}  {title}', 60, y, 20, '#475569', True, 'start')

text('原神小助手 · 整体项目流程', 60, 64, 36, '#18334f', True, 'start')
text('桌面与群聊入口 → 本机调度 → 业务处理 → 原请求结果', 60, 101, 19, '#64748b', anchor='start')
text('Ricardo.CHEN', 1540, 66, 20, '#475569', anchor='end')
text('2026-10-19 · 基础库发布 / 待验证增量 / Jev 边界', 1540, 100, 16, '#64748b', anchor='end')

section(1, '用户入口', 139)
node(160, 157, 480, 84, '桌面操作', ['WinUI 3 / SwiftUI · 页面 / 文件 / 对话'])
node(880, 157, 480, 84, '群成员请求', ['真实 @ / 明确指令 · 账号功能需本人绑定'])
section(2, '本机调度与账号范围', 276)
node(160, 307, 480, 84, 'NativeClient · 本地 JSON 通道', ['事件类型 / 请求 ID 分流 · 通道故障即拒绝新请求'])
node(880, 295, 480, 62, 'QQ 官方 WebSocket')
node(880, 384, 480, 74, 'QQBot · 消息门禁与有界队列', ['群权限 / 去重 · 不同成员并行 / 同一成员 FIFO'])
path([(400, 241), (400, 307)])
path([(1120, 241), (1120, 295)])
path([(1120, 357), (1120, 384)])
node(550, 502, 500, 84, 'Python 本地功能服务', ['AssistantService · 共用业务模块 · QQBot 在本机运行'], size=25)
path([(400, 391), (400, 478), (745, 478), (745, 502)])
path([(1120, 458), (1120, 478), (855, 478), (855, 502)])
node(160, 502, 305, 84, '桌面米游社授权', ['本人扫码 · 按业务需要使用'], fill='#f8fafc', stroke='#d5dde6', size=20)
node(1135, 502, 305, 84, '群成员授权', ['每人独立绑定 · 校验允许的 UID'], fill='#f8fafc', stroke='#d5dde6', size=20)
path([(465, 544), (550, 544)], dashed=True, color='#94a3b8')
path([(1135, 544), (1050, 544)], dashed=True, color='#94a3b8')

section(3, '业务功能', 626)
modules = [
    ('圣牌识图', ['截图 → OCR → 核对', '数量 / UID / 表格']),
    ('签到 / 树脂', ['游戏 / 原神社区', '桌面 / 群内本人树脂']),
    ('抽卡记录', ['获取 → 去重 → 统计', '按 UID 合并存档']),
    ('角色评分', ['展柜 → 权重 → 图片', '圣遗物参考评分']),
    ('战绩图片', ['幽境危战 / 剧诗', '本期 / 上期']),
    ('AI / Harness Agent', ['攻略 / 身份剧情 / 看图', '普通路由可选 Jev']),
]
xs = [60+250*i for i in range(6)]
centers = [x+115 for x in xs]
path([(800, 586), (800, 640)], arrow=False)
path([(centers[0], 640), (centers[-1], 640)], arrow=False)
for x, center, (title, lines) in zip(xs, centers, modules):
    node(x, 664, 230, 124, title, lines, '#f3f9f7', '#b7d8ce')
    path([(center, 640), (center, 664)])
    path([(center, 788), (center, 818)], arrow=False)

# Outputs join the result bus; dependencies are separate gray dashed branches.
path([(centers[0], 818), (centers[-1], 818)], arrow=False)
path([(800, 818), (800, 1003)])
section(4, '数据来源（虚线为依赖，非结果必经路径）', 853)
sources = [
    ('截图与库存表格', ['Excel / 腾讯文档', '群识图不写表格']),
    ('米游社 / 原神接口', ['本人绑定的角色', '签到与只读便笺']),
    ('账号 / 缓存 / 链接', ['官方祈愿历史', '导入 / 导出 UIGF']),
    ('Enka 公开展柜', ['公开角色资料', '本地评分权重']),
    ('米游社 / 原神接口', ['危战 / 剧诗数据', '深境螺旋暂时禁用']),
    ('模型 / RAG / 搜索', ['主聊天 / Jev 独立接口', 'PostgreSQL / Embedding']),
]
for x, (title, lines) in zip(xs, sources):
    node(x, 877, 230, 106, title, lines, '#fafbfc', '#d7e0e8', size=18)
    path([(x+20, 788), (x+20, 877)], dashed=True, color='#94a3b8')
node(550, 1003, 500, 78, '业务结果 · 按原请求返回', ['页面展示 · 文字 / 图片回复 · 文件导出'], '#edf4ff', '#b9cce5', size=24)
section(5, '结果返回', 1113)
node(180, 1134, 500, 84, '软件页面 / 保存与导出', ['返回原桌面请求'], '#f4f8fd', '#b9cce5')
node(920, 1134, 500, 84, '@ 原发起人 / 群文字与图片', ['关联原群消息与回复期限'], '#f4f8fd', '#b9cce5')
path([(800, 1081), (800, 1128), (430, 1128), (430, 1134)])
path([(800, 1081), (800, 1128), (1170, 1128), (1170, 1134)])

section(6, '状态保存与演进方向', 1260)
node(60, 1290, 710, 204, '各平台本地数据 · 按业务需要保存', [
    'Windows DPAPI / macOS 本机文件密钥加密',
    '祈愿存档 · 战绩 / 评分图片 · 身份剧情独立复用',
    '攻略：清单 / 版本 / 六维门禁 → 原子发布稳定基础层',
    '查询新资料 → 待验证层；672格为目标，不是已完成',
    'PostgreSQL 不存私人聊天；账号授权独立管理'], '#f8fafc', '#d7e0e8', size=23)
node(850, 1290, 690, 80, 'AI 内存会话', ['按群 / 成员隔离 · 不持久化聊天历史'], '#f8fafc', '#d7e0e8', size=22)
node(850, 1397, 690, 97, '只有 route_classification 可选 Jev', ['显式 ModelTask 选择协议；RAG 内部任务用主模型', '人物 / 剧情单独复用；共享预算、并发与取消'], '#faf8fd', '#ac9bc8', size=23)
path([(1540, 726), (1560, 726), (1560, 1445), (1540, 1445)], color='#8b74ba', marker='purple')
parts.append(f'<text x="1574" y="1207" font-family="{FONT}" font-size="15" fill="#8b74ba" transform="rotate(-90 1574 1207)">AI 执行管理</text>')
text('实线：请求 / 结果 / 执行管理    灰色虚线：数据依赖', 60, 1531, 16, '#64748b', anchor='start')
text('数据库服务单独运行 · 前台用量与后台入库分开记录', 1540, 1531, 16, '#64748b', anchor='end')
parts.append('</svg>')
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text('\n'.join(parts)+'\n', encoding='utf-8')
print(OUT)
