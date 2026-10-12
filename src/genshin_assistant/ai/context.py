"""Trusted invocation identity; never populated from model-generated arguments."""
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib

AGENT_DEADLINE = ContextVar('agent_deadline', default=None)
RUN_SCOPE = ContextVar('harness_scope', default=None)
ACTIVE_RUN = ContextVar('harness_active_run', default=None)
RUN_AUTH_GUARD = ContextVar('harness_auth_guard', default=None)


@dataclass(frozen=True)
class RunScope:
    origin: str
    owner: str
    session_id: str


def owner_key(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


class AgentError(ValueError):
    code = 'agent_error'
    def __init__(self,message,*,failure_category=None):
        super().__init__(message);self.failure_category=failure_category


class RunCancelled(AgentError):
    code = 'cancelled'


class RunInvalidated(AgentError):
    code = 'config_changed'


class BudgetExceeded(AgentError):
    code = 'budget_exceeded'


class PermissionChanged(AgentError):
    code = 'permission_changed'
