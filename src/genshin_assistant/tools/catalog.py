"""Explicit tool catalog. Add a factory here; never load arbitrary plugin code."""
from dataclasses import dataclass
from typing import Callable
from genshin_assistant.ai.context import AgentError
from .registry import ToolRegistry
from .runtime import ToolRuntime
from .web_search import create_web_search
from .bilibili_account import create_bilibili_account


@dataclass(frozen=True)
class ToolDefinition:
    name:str
    factory:Callable
    readonly:bool=True
    requires_web:bool=True


DEFAULT_TOOLS=(
    ToolDefinition('web_search',create_web_search),
    ToolDefinition('bilibili_account',create_bilibili_account),
)


def build_registry(runtime:ToolRuntime,*,web_enabled:bool,definitions=None)->ToolRegistry:
    registry=ToolRegistry()
    for definition in DEFAULT_TOOLS if definitions is None else definitions:
        if definition.requires_web and not web_enabled:continue
        if definition.readonly is not True:raise AgentError('当前 Harness 仅允许只读工具。')
        if definition.name in registry.tools:raise AgentError('工具注册无效。')
        value=definition.factory(runtime)
        if value.name!=definition.name:raise AgentError('工具目录名称与实际工具不一致。')
        registry.register(value,readonly=definition.readonly)
    return registry
