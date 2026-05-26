from contextvars import ContextVar
from typing import Any, Optional

current_trace_name: ContextVar[Optional[str]] = ContextVar("langfuse_trace_name", default=None)
current_user_id: ContextVar[Optional[str]] = ContextVar("langfuse_user_id", default=None)
current_session_id: ContextVar[Optional[str]] = ContextVar("langfuse_session_id", default=None)
current_root_observation: ContextVar[Any] = ContextVar("langfuse_root_observation", default=None)


def set_trace_context(
    *,
    trace_name: Optional[str] = None,
    user_id: Optional[str] = None,
    session_id: Optional[str] = None,
    root_observation: Any = None,
) -> None:
    if trace_name is not None:
        current_trace_name.set(trace_name)
    if user_id is not None:
        current_user_id.set(user_id)
    if session_id is not None:
        current_session_id.set(session_id)
    if root_observation is not None:
        current_root_observation.set(root_observation)


def clear_trace_context() -> None:
    current_trace_name.set(None)
    current_user_id.set(None)
    current_session_id.set(None)
    current_root_observation.set(None)
