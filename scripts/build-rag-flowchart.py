"""Build an editable RAG diagram as Mermaid and SVG, using the standard library."""
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 1500, 2420
FONT = 'PingFang SC, Microsoft YaHei, Noto Sans CJK SC, sans-serif'
# id, centre x/y, width/height, title, detail lines, shape, palette
NODES = [
    ('input',750,155,440,70,'用户提出中文游戏问题',(), 'rect','blue'),
    ('identity',750,285,600,110,'定位角色或公开主题',('标准名称映射；必要时核对公开身份引文','无法确认身份时请求补充'), 'rect','blue'),
    ('online',750,440,440,100,'主动联网且本轮允许？',(), 'diamond','amber'),
    ('lookup',500,620,700,130,'优先查询本地知识库',('保留问题条件；通用攻略可复用查询向量','主题与相似度筛选；较新来源优先；大库 HNSW','具体问题无种子时，先按已确认主题回退检索'), 'rect','blue'),
    ('hit',500,820,400,100,'命中且覆盖所需维度？',(), 'diamond','amber'),
    ('allow',1100,820,400,100,'本轮允许联网？',(), 'diamond','amber'),
    ('pack',250,1040,420,130,'组织命中证据',('补齐同源相邻分块与适用条件','每类最多两个来源；保留分歧','同源完全相同正文合并标签'), 'rect','green'),
    ('hit_llm',250,1230,420,100,'一次 LLM 生成中文回答',('完整问题 + 公共证据 + 真实引用','不调用联网搜索'), 'rect','green'),
    ('gap',750,1040,330,100,'说明缺口',('禁止联网或没有可用正文','不编造、不入库'), 'rect','gray'),
    ('keywords',1100,1040,420,100,'生成公开搜索关键词',('明确角色时复用程序生成的查询','其他情况调用一次关键词提取'), 'rect','blue'),
    ('search',1100,1230,420,130,'现有搜索工具与正文读取',('Tavily / Brave：前五个结果','优先使用正文，缺失时受控提取 HTML','描述身份时先在前台核对并整理'), 'rect','blue'),
    ('miss_llm',1100,1410,420,100,'生成中文答案并复用本轮处理',('普通未命中：回答 + 来源段落索引','描述分支：复用前台清洗结果'), 'rect','blue'),
    ('validate',1100,1570,420,100,'校验公开来源与引用',('只提取真实公开原文；不缓存聊天','索引或存储出错仍保留可用答案'), 'rect','blue'),
    ('reply',750,1750,500,80,'完成前台回答并返回用户',('桌面可流式预览；附真实来源',), 'rect','green'),
    ('update',750,1900,440,100,'回答完整且有新资料待入库？',(), 'diamond','amber'),
    ('done',250,1900,350,80,'本轮结束',('命中不重复入库',), 'rect','gray'),
    ('writer',750,2100,1000,160,'回答完成后：有界异步更新队列',('核对配置、权限与关闭状态；分块不超过 480 tokens','本地 BGE Embedding：CUDA → Apple Core ML → CPU','同源替换；每角色维度最多 8 来源 / 512 片 / 96,000 字符','记录分块、Embedding、写库耗时；后台 LLM 调用与 token 为 0'), 'rect','purple'),
    ('store',750,2300,600,90,'PostgreSQL + pgvector',('攻略/身份 180 天，剧情 42 天；HNSW 不足回退精确检索',), 'database','purple'),
]
# source, target, label, SVG polyline points, label x/y
EDGES = [
    ('input','identity','',[(750,190),(750,230)],0,0),
    ('identity','online','',[(750,340),(750,390)],0,0),
    ('online','lookup','否',[(750,490),(750,525),(500,525),(500,555)],635,515),
    ('online','keywords','是：主动联网',[(970,440),(1420,440),(1420,1040),(1310,1040)],1180,430),
    ('lookup','hit','',[(500,685),(500,770)],0,0),
    ('hit','pack','是',[(300,820),(250,820),(250,975)],270,905),
    ('hit','allow','否',[(700,820),(900,820)],820,804),
    ('allow','keywords','是',[(1100,870),(1100,990)],1120,936),
    ('allow','gap','否',[(1100,770),(1100,725),(750,725),(750,990)],860,713),
    ('pack','hit_llm','',[(250,1105),(250,1180)],0,0),
    ('keywords','search','',[(1100,1090),(1100,1165)],0,0),
    ('search','miss_llm','有正文',[(1100,1295),(1100,1360)],1142,1333),
    ('search','gap','无正文',[(890,1230),(825,1230),(825,1090)],851,1170),
    ('miss_llm','validate','',[(1100,1460),(1100,1520)],0,0),
    ('validate','reply','',[(1100,1620),(1100,1660),(840,1660),(840,1710)],0,0),
    ('hit_llm','reply','',[(250,1280),(250,1660),(660,1660),(660,1710)],0,0),
    ('gap','reply','',[(750,1090),(750,1710)],0,0),
    ('reply','update','',[(750,1790),(750,1850)],0,0),
    ('update','done','否',[(530,1900),(425,1900)],480,1884),
    ('update','writer','是：仅提交本地工作',[(750,1950),(750,2020)],880,1990),
    ('writer','store','',[(750,2180),(750,2255)],0,0),
    ('store','lookup','后续问题复用',[(450,2300),(22,2300),(22,620),(150,620)],95,608),
]
PALETTES = {'blue':('#eff6ff','#a8c5e5'), 'green':('#edf8f1','#a8cfb5'),
            'amber':('#fff8e7','#d8bf82'), 'purple':('#f4effb','#c6b1dd'), 'gray':('#f5f6f8','#ccd2da')}


def main():
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="title desc">',
           '<title id="title">中文 RAG 检索与懒更新流程</title>',
           '<desc id="desc">游戏问题先查本机 PostgreSQL；命中直接回答。未命中且允许联网时检索正文，复用前台引用并在回答后异步完成本地向量入库。</desc>',
           '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z" fill="#54728d"/></marker></defs>',
           '<rect width="1500" height="2420" fill="white"/>']

    def text(value,x,y,size=18,bold=False,color='#334155'):
        parts.append(f'<text x="{x}" y="{y}" text-anchor="middle" font-family="{FONT}" font-size="{size}" font-weight="{600 if bold else 400}" fill="{color}">{escape(value)}</text>')

    text('中文 RAG · 检索、回答与懒更新',750,56,34,True,'#173653')
    text('当前实现：BGE small FP32 · PostgreSQL 本机持久化 · DeepSeek / GLM 聊天模型可切换',750,94,19)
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
    text('范围：RAG 已启用的文字游戏问题；普通聊天、图片和账号业务走原有独立流程。',750,2370,17)
    text('队列或入库失败保留已完成答案；取消、配置失效及超时按现有请求边界停止。',750,2400,17)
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
