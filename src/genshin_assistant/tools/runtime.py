"""Per-request dependencies and evidence; no global tool credentials or state."""
from dataclasses import dataclass,field
from datetime import datetime,timedelta,timezone
from typing import Callable
from genshin_assistant.ai.context import AgentError,RunScope


@dataclass(frozen=True)
class ToolRuntime:
    get_run:Callable=field(repr=False)
    search:object=field(repr=False)
    bilibili:object=field(repr=False)
    account_targets:object=field(repr=False)
    scope:RunScope
    question:str=field(repr=False)
    target_question:str=field(repr=False)
    secrets:tuple[str,...]=field(default=(),repr=False)
    search_provider:str='tavily'
    search_api_key:str=field(default='',repr=False)

    @property
    def run(self):
        run=self.get_run()
        if run is None:raise AgentError('工具执行上下文尚未建立。')
        return run

    def add_evidence(self,rows):
        run=self.run
        run.budget.add_sources(rows)
        with run.lock:
            known={r['url'] for r in run.evidence}
            for row in rows:
                existing=next((r for r in run.evidence if r['url']==row['url']),None)
                if existing and existing.get('source_kind')=='bilibili_account' and row.get('source_kind')!='bilibili_account':
                    existing['indexed_excerpt']=(row.get('content') or row['snippet'])[:1500]
                elif existing:existing.update(**row,fetched_at=datetime.now(timezone(timedelta(hours=8))).isoformat())
                elif row['url'] not in known and len(run.evidence)<6:
                    run.evidence.append({'id':'S'+str(len(run.evidence)+1),**row,'fetched_at':datetime.now(timezone(timedelta(hours=8))).isoformat()})
                    known.add(row['url'])
