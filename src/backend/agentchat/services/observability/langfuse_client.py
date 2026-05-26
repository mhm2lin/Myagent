from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator, Optional

from loguru import logger

from agentchat.services.observability.context import (
    clear_trace_context,
    set_trace_context,
)
from agentchat.services.observability.sanitize import sanitize_metadata, truncate_text


def _load_dotenv_files() -> None:
  """Load .env from project root and src/backend if present."""
  try:
    from dotenv import load_dotenv
  except ImportError:
    return

  backend_dir = Path(__file__).resolve().parents[3]
  project_root = backend_dir.parent.parent
  load_dotenv(project_root / ".env", override=False)
  load_dotenv(backend_dir / ".env", override=False)


class LangfuseObserver:
  """
  MVP Langfuse wrapper.

  - Reads config from app_settings.langfuse (config.yaml) and LANGFUSE_* env vars.
  - Never raises to callers: failures downgrade to disabled/no-op.
  """

  def __init__(self) -> None:
    self._client: Any = None
    self._enabled = False
    self._configured = False
    self._trace_name = "agentchat-mvp"
    self._host = "https://cloud.langfuse.com"
    self._max_text_length = 4000

  @property
  def enabled(self) -> bool:
    return self._enabled

  def configure(self, force: bool = False) -> None:
    if self._configured and not force:
      return

    _load_dotenv_files()
    self._configured = True

    cfg: dict[str, Any] = {}
    try:
      from agentchat.settings import app_settings

      cfg = app_settings.langfuse or {}
    except Exception:
      cfg = {}

    self._enabled = bool(cfg.get("enabled", False))
    self._trace_name = cfg.get("trace_name") or "agentchat-mvp"
    self._host = (
      os.getenv("LANGFUSE_HOST")
      or cfg.get("host")
      or "https://cloud.langfuse.com"
    )
    self._max_text_length = int(cfg.get("max_text_length", 4000))

    public_key = os.getenv("LANGFUSE_PUBLIC_KEY") or cfg.get("public_key")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY") or cfg.get("secret_key")

    if not self._enabled:
      logger.info("Langfuse observability is disabled (langfuse.enabled=false).")
      return

    if not public_key or not secret_key:
      logger.warning(
        "Langfuse enabled but keys are missing. Set LANGFUSE_PUBLIC_KEY / "
        "LANGFUSE_SECRET_KEY or config.yaml langfuse keys."
      )
      self._enabled = False
      return

    try:
      from langfuse import Langfuse

      self._client = Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        host=self._host,
      )
      logger.info("Langfuse observability enabled (host={}).", self._host)
    except Exception as err:
      logger.warning("Langfuse init failed, observability disabled: {}", err)
      self._client = None
      self._enabled = False

  @contextmanager
  def trace(
    self,
    *,
    name: Optional[str] = None,
    user_id: Optional[str] = None,
    session_id: Optional[str] = None,
    input: Any = None,
    metadata: Optional[dict[str, Any]] = None,
  ) -> Generator[Any, None, None]:
    """
    Root trace for one /completion request.
    Uses Langfuse v4 observation API.
    """
    self.configure()

    if not self._enabled or self._client is None:
      yield None
      return

    trace_name = name or self._trace_name
    safe_input = truncate_text(input, self._max_text_length)
    safe_metadata = sanitize_metadata(metadata, max_length=self._max_text_length)

    observation = None
    try:
      from langfuse import propagate_attributes

      with self._client.start_as_current_observation(
        as_type="span",
        name=trace_name,
        input=safe_input,
        metadata=safe_metadata,
      ) as observation:
        with propagate_attributes(
          user_id=user_id,
          session_id=session_id,
        ):
          set_trace_context(
            trace_name=trace_name,
            user_id=user_id,
            session_id=session_id,
            root_observation=observation,
          )
          yield observation
    except Exception as err:
      logger.warning("Langfuse trace failed: {}", err)
      yield None
    finally:
      clear_trace_context()

  @contextmanager
  def span(
    self,
    *,
    name: str,
    input: Any = None,
    metadata: Optional[dict[str, Any]] = None,
  ) -> Generator[Any, None, None]:
    """Child span under current trace."""
    self.configure()

    if not self._enabled or self._client is None:
      yield None
      return

    safe_input = truncate_text(input, self._max_text_length)
    safe_metadata = sanitize_metadata(metadata, max_length=self._max_text_length)

    try:
      with self._client.start_as_current_observation(
        as_type="span",
        name=name,
        input=safe_input,
        metadata=safe_metadata,
      ) as observation:
        yield observation
    except Exception as err:
      logger.warning("Langfuse span '{}' failed: {}", name, err)
      yield None

  def update_current_trace(
    self,
    *,
    output: Any = None,
    metadata: Optional[dict[str, Any]] = None,
  ) -> None:
    if not self._enabled or self._client is None:
      return

    try:
      from agentchat.services.observability.context import current_root_observation

      observation = current_root_observation.get()
      if observation is None:
        return

      payload: dict[str, Any] = {}
      if output is not None:
        payload["output"] = truncate_text(output, self._max_text_length)
      if metadata:
        payload["metadata"] = sanitize_metadata(metadata, max_length=self._max_text_length)
      if payload:
        observation.update(**payload)
    except Exception as err:
      logger.warning("Langfuse update_current_trace failed: {}", err)

  def flush(self) -> None:
    if not self._enabled or self._client is None:
      return

    try:
      self._client.flush()
    except Exception as err:
      logger.warning("Langfuse flush failed: {}", err)


langfuse_observer = LangfuseObserver()
