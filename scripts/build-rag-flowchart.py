"""Build an editable RAG diagram as Mermaid and SVG, using the standard library."""
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 1600, 3590
FONT = 'PingFang SC, Microsoft YaHei, Noto Sans CJK SC, sans-serif'
# id, centre x/y, width/height, title, detail lines, shape, palette
NODES = [
    ('input',800,190,560,80,'适用攻略 RAG 的文字游戏问题',('与可选多 Agent 开关独立',), 'rect','blue'),
    ('protocol',800,330,1100,110,'显式 ModelTask：RAG 与路由协议分离',('rag_query / entity_resolution / evidence_check 等任务使用主聊天模型','只有 route_classification 可选 Jev；stage 只记录阶段统计与预算'), 'rect','purple'),
    ('identity',800,490,760,110,'定位角色或公开主题',('标准名称映射；候选依据真实引文核对 topic / confidence','无法确认身份时说明缺口，不凭记忆猜角色'), 'rect','blue'),
    ('online',800,650,460,100,'主动联网且本轮允许？',(), 'diamond','amber'),
    ('lookup',500,830,700,130,'优先查询 PostgreSQL + pgvector',('活动 stable；未发布前兼容 legacy；排除 pending','补齐同源相邻分块；HNSW 不足回退精确查询','具体问题无种子时，按已确认主题再检索一次'), 'rect','blue'),
    ('hit',500,1030,440,100,'命中且覆盖所需维度？',(), 'diamond','amber'),
    ('allow',1180,1030,440,100,'本轮允许联网？',(), 'diamond','amber'),
    ('sufficient',300,1260,540,170,'缓存覆盖本轮条件？',('必要时主模型检查','sufficient / query；非 Jev'), 'diamond','amber'),
    ('pack',300,1470,480,130,'组织可用缓存证据',('保留条件、例外及来源分歧','同源完全相同正文合并标签','本轮明确目标时精简旧历史'), 'rect','green'),
    ('hit_llm',300,1670,480,100,'主模型生成中文回答',('命中通常一次回答；条件 / 身份检查另计','附真实来源，不调用搜索'), 'rect','green'),
    ('gap',780,1670,360,110,'说明缺口',('禁止联网、身份不明或无正文','不编造、不写入成功问答'), 'rect','gray'),
    ('keywords',1180,1260,440,120,'准备公开搜索关键词',('明确角色或检查返回词时直接复用','其他情况主模型提取 query；非 Jev'), 'rect','blue'),
    ('search',1180,1470,440,120,'现有搜索工具与正文读取',('Tavily / Brave；每次最多五个结果','保留具体条件；必要时按预算核对身份'), 'rect','blue'),
    ('miss_llm',1180,1670,440,120,'生成中文答案及本轮索引',('普通未命中：正文 + 来源段落索引','角色名与游戏归属须有公开依据'), 'rect','blue'),
    ('validate',1180,1870,440,100,'校验公开来源与引用',('只提取真实原文，不缓存私人聊天','索引或写入失败保留可用答案'), 'rect','blue'),
    ('reply',800,2080,600,80,'完成前台回答并返回用户',('桌面可流式预览；提交前检查任务有效性',), 'rect','green'),
    ('update',800,2250,500,100,'回答完整且有合格新资料？',(), 'diamond','amber'),
    ('done',260,2250,350,80,'本轮结束',('命中不重复入库',), 'rect','gray'),
    ('writer',800,2460,1100,170,'回答后：有界异步候选队列',('核对配置、权限与清空代次；正文分块不超过 480 tokens','Embedding 独立配置；本地 BGE 可用 CUDA / Apple Core ML / CPU','攻略强制标记 pending，不覆盖 stable；候选同源替换与容量限制','只做本地处理或 Embedding API；后台聊天模型调用与 token 为 0'), 'rect','purple'),
    ('pending',500,2690,650,110,'待验证增量层 pending',('不参与普通攻略检索，不计基础覆盖','导出保留公开原文；版本、审核不自动认可'), 'database','amber'),
    ('import',1230,2690,530,110,'独立批量资料入口',('角色 × 六维 × 来源 × 适用版本','112角色 / 672格是目标，非已建成'), 'rect','blue'),
    ('manifest',800,2890,1100,130,'构建清单与来源快照',('原文逐字引用、公开URL、SHA256与明确适用版本','可先典型角色试点；每次发布声明完整角色范围','查询候选可导出补齐，不依赖用户逐个提问'), 'rect','blue'),
    ('quality',800,3110,1100,170,'离线门禁 → 人工复核 / 固定抽检 → 重新校验',('六维齐全且含最低细项；来源、时效、引用、容量与版本全部通过','典型角色全部复核；其余单元格固定抽检10%，审核绑定摘要','自动门禁不证明事实正确；不自动填写人工批准','未通过不计算向量、不发布；通过后使用独立Embedding'), 'rect','purple'),
    ('store',800,3350,1100,130,'PostgreSQL 原子发布：stable 与活动指针一起提交',('失败保留旧活动版本；发布编号不可改写，支持显式回滚与历史退役','稳定层按适用版本与有效期检索，过期或缺块形成覆盖缺口','运行时候选更新 / 裁剪不能覆盖稳定基础层'), 'database','green'),
]
# source, target, label, SVG polyline points, label x/y
EDGES = [
    ('input','protocol','',[(800,230),(800,275)],0,0),
    ('protocol','identity','',[(800,385),(800,435)],0,0),
    ('identity','online','',[(800,545),(800,600)],0,0),
    ('identity','gap','身份不明',[(1180,490),(1490,490),(1490,2010),(780,2010),(780,1725)],1360,477),
    ('online','lookup','否',[(800,700),(800,730),(500,730),(500,765)],640,720),
    ('online','keywords','是：主动联网',[(1030,650),(1440,650),(1440,1260),(1400,1260)],1290,638),
    ('lookup','hit','',[(500,895),(500,980)],0,0),
    ('hit','sufficient','是',[(280,1030),(300,1030),(300,1175)],330,1110),
    ('hit','allow','否 / 缺少维度',[(720,1030),(960,1030)],838,1014),
    ('sufficient','pack','是 / 无需额外检查',[(300,1345),(300,1405)],430,1380),
    ('sufficient','allow','否 / 检查无效',[(570,1260),(890,1260),(890,1030),(960,1030)],726,1244),
    ('allow','keywords','是',[(1180,1080),(1180,1200)],1208,1140),
    ('allow','gap','否',[(1180,980),(1180,930),(780,930),(780,1615)],915,917),
    ('pack','hit_llm','',[(300,1535),(300,1620)],0,0),
    ('keywords','search','',[(1180,1320),(1180,1410)],0,0),
    ('search','miss_llm','有可用正文',[(1180,1530),(1180,1610)],1260,1576),
    ('search','gap','无正文',[(960,1470),(930,1470),(930,1575),(780,1575),(780,1615)],885,1564),
    ('miss_llm','validate','',[(1180,1730),(1180,1820)],0,0),
    ('validate','reply','',[(1180,1920),(1180,1980),(950,1980),(950,2040)],0,0),
    ('hit_llm','reply','',[(300,1720),(300,1980),(650,1980),(650,2040)],0,0),
    ('gap','reply','',[(780,1725),(780,2040)],0,0),
    ('reply','update','',[(800,2120),(800,2200)],0,0),
    ('update','done','否',[(550,2250),(435,2250)],490,2234),
    ('update','writer','是',[(800,2300),(800,2375)],830,2344),
    ('writer','pending','',[(800,2545),(800,2580),(500,2580),(500,2635)],0,0),
    ('pending','manifest','导出后补齐',[(500,2745),(500,2825)],590,2790),
    ('import','manifest','',[(1230,2745),(1230,2790),(1100,2790),(1100,2825)],0,0),
    ('manifest','quality','',[(800,2955),(800,3025)],0,0),
    ('quality','store','全部通过',[(800,3195),(800,3285)],885,3245),
    ('store','lookup','后续复用活动基础库',[(250,3350),(22,3350),(22,830),(150,830)],112,735),
]
PALETTES = {'blue':('#eff6ff','#a8c5e5'), 'green':('#edf8f1','#a8cfb5'),
            'amber':('#fff8e7','#d8bf82'), 'purple':('#f4effb','#c6b1dd'), 'gray':('#f5f6f8','#ccd2da')}


def main():
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title desc">',
           '<title id="title">中文 RAG 检索与基础库发布流程</title>',
           '<desc id="desc">攻略先查本机 PostgreSQL，并检查本轮条件证据；需要时按权限补搜。内部结构化任务均用主聊天模型，排除 Jev。回答后只写待验证层，基础资料独立校验、复核并按版本发布。</desc>',
           '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z" fill="#54728d"/></marker></defs>',
           '<rect width="1600" height="3590" fill="white"/>']

    def text(value,x,y,size=18,bold=False,color='#334155'):
        parts.append(f'<text x="{x}" y="{y}" text-anchor="middle" font-family="{FONT}" font-size="{size}" font-weight="{600 if bold else 400}" fill="{color}">{escape(value)}</text>')

    text('中文攻略 RAG · 稳定基础库与待验证增量',800,56,34,True,'#173653')
    text('2026-10-19 · BGE small FP32 · PostgreSQL + pgvector · RAG 内部模型任务排除 Jev',800,98,19)
    for source,target,label,points,lx,ly in EDGES:
        path='M '+' L '.join(f'{x} {y}' for x,y in points)
        dashed=' stroke-dasharray="8 5"' if source=='store' else ''
        parts.append(f'<path d="{path}" fill="none" stroke="#54728d" stroke-width="2.3" stroke-linejoin="round" marker-end="url(#arrow)"{dashed}/>')
        if label:text(label,lx,ly,17)
    for identity,cx,cy,w,h,title,lines,shape,palette in NODES:
        fill,stroke=PALETTES[palette];x,y=cx-w/2,cy-h/2
        if shape=='diamond':
            points=f'{cx},{y} {x+w},{cy} {cx},{y+h} {x},{cy}'
            parts.append(f'<polygon points="{points}" fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>')
        else:
            parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>')
        top=cy-(len(lines)*25)/2+8
        text(title,cx,top,22,True,'#1e3a52')
        for i,line in enumerate(lines):text(line,cx,top+27+i*25,17)
    text('范围：攻略 RAG；人物身份 / 剧情采用独立公开资料复用路径，见项目总览。',800,3500,18)
    text('所有前台分支共享取消、权限与预算；数据库服务、Embedding 和聊天接口各自独立。',800,3540,18)
    parts.append('</svg>')
    svg=ROOT/'docs/images/rag-flow.svg';svg.parent.mkdir(parents=True,exist_ok=True)
    svg.write_text('\n'.join(parts)+'\n',encoding='utf-8')

    mermaid=['flowchart TD']
    for identity,_,_,_,_,title,lines,shape,palette in NODES:
        label='<br/>'.join((title,*lines)).replace('"','&quot;')
        opening,closing=('{','}') if shape=='diamond' else ('[',']')
        mermaid.append(f'    {identity}{opening}"{label}"{closing}:::{palette}')
    for source,target,label,_,_,_ in EDGES:
        arrow='-.->' if source=='store' else '-->'
        suffix=f'|"{label}"|' if label else ''
        mermaid.append(f'    {source} {arrow}{suffix} {target}')
    for name,(fill,stroke) in PALETTES.items():
        mermaid.append(f'    classDef {name} fill:{fill},stroke:{stroke},color:#173653')
    (ROOT/'docs/rag-flow.mmd').write_text('\n'.join(mermaid)+'\n',encoding='utf-8')
    print(svg)


if __name__=='__main__':main()
