"""
Step 2 connectivity check.

Run from src/backend:
  python -m agentchat.services.observability.check_langfuse
"""

import asyncio

from loguru import logger

from agentchat.settings import init_app_settings
from agentchat.services.observability.langfuse_client import langfuse_observer


async def main() -> None:
  await init_app_settings("agentchat/config.yaml")
  langfuse_observer.configure(force=True)

  if not langfuse_observer.enabled:
    logger.error(
      "Langfuse is not enabled. Set langfuse.enabled=true in config.yaml "
      "and provide public_key/secret_key."
    )
    return

  with langfuse_observer.trace(
    name="agentchat-mvp-check",
    user_id="mvp-check-user",
    session_id="mvp-check-session",
    input={"message": "langfuse connectivity test"},
    metadata={"source": "check_langfuse"},
  ):
    with langfuse_observer.span(
      name="ping",
      input={"step": "hello"},
      metadata={"status": "ok"},
    ) as span:
      if span is not None:
        span.update(output={"message": "pong"})

    langfuse_observer.update_current_trace(
      output={"message": "connectivity test finished"},
      metadata={"result": "success"},
    )

  langfuse_observer.flush()
  logger.info(
    "Langfuse check finished. Open your Langfuse project and look for trace "
    "'agentchat-mvp-check'."
  )


if __name__ == "__main__":
  asyncio.run(main())
