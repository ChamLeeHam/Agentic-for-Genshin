"""Explicit read-only tool allowlist shared by Agent entry points."""
import re
from genshin_assistant.ai.context import AgentError

class ToolRegistry:
    """Only registered read-only tools are selectable; no model-provided capabilities."""
    def __init__(self): self.tools = {}
    def register(self, value, *, readonly):
        if readonly is not True: raise AgentError('当前 Harness 仅允许只读工具。')
        if value.name in self.tools or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', value.name):
            raise AgentError('工具注册无效。')
        self.tools[value.name] = value
    def select(self, names): return [self.tools[name] for name in names if name in self.tools]
