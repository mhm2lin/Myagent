import json
from typing import List, Callable
from fastapi import APIRouter, Depends
from langchain_core.messages import HumanMessage, SystemMessage, BaseMessage

from agentchat.core.agents.general_agent import GeneralAgent, AgentConfig
from agentchat.api.services.history import HistoryService
from agentchat.api.services.dialog import DialogService
from agentchat.api.responses.streaming import WatchedStreamingResponse
from agentchat.api.services.user import UserPayload, get_login_user
from agentchat.prompts.completion import SYSTEM_PROMPT
from agentchat.schemas.completion import CompletionReq
from agentchat.services.memory.client import memory_client
from agentchat.utils.common import count_tokens_usage
from agentchat.utils.contexts import set_user_id_context, set_agent_name_context
from agentchat.utils.helpers import build_completion_system_prompt, build_completion_user_input
from agentchat.services.observability.langfuse_client import langfuse_observer

router = APIRouter(tags=["Completion"])

@router.post("/completion", description="对话接口")    
async def completion(
    *,
    req: CompletionReq,
    login_user: UserPayload = Depends(get_login_user)
):
    """
    实时对话接口（SSE流式）     
    """

    # Agent 初始化
    db_config = await DialogService.get_agent_by_dialog_id(req.dialog_id)
    agent_config = AgentConfig(**db_config)
    agent_config.user_id = login_user.user_id

    # 设置上下文信息
    set_user_id_context(login_user.user_id)
    set_agent_name_context(agent_config.name)

    chat_agent = GeneralAgent(agent_config)
    await chat_agent.init_agent()

    # 输入处理
    raw_input = req.user_input

    user_input = build_completion_user_input(
        file_url=req.file_url,
        user_input=raw_input
    )

    # Prompt 构建
    system_prompt = agent_config.system_prompt.strip() or SYSTEM_PROMPT

    short_history = await HistoryService.get_short_term_messages(
        req.dialog_id, login_user.user_id
    )
    history_summary = await DialogService.get_dialog_history_summary(req.dialog_id)

    long_memory = None
    if agent_config.enable_memory:
        memories = await memory_client.search(
            query=raw_input,
            run_id=req.dialog_id
        )
        long_memory = "\n".join(
            m.get("memory", "") for m in memories.get("results", [])
        )

    system_prompt = build_completion_system_prompt(
        system_prompt,
        history_summary,
        long_memory
    )

    messages: List[BaseMessage] = [
        SystemMessage(content=system_prompt),
        *short_history,
        HumanMessage(content=user_input),
    ]

    prompt_observability = {
        "short_history_count": len(short_history),
        "history_summary_length": len(history_summary or ""),
        "long_memory_enabled": agent_config.enable_memory,
        "long_memory_length": len(long_memory or "") if long_memory else 0,
        "system_prompt_length": len(system_prompt),
        "user_input_length": len(user_input),
        "message_count": len(messages),
    }

    trace_metadata = {
        "dialog_id": req.dialog_id,
        "agent_name": agent_config.name,
        "enable_memory": agent_config.enable_memory,
        "mcp_count": len(agent_config.mcp_ids or []),
        "tool_count": len(agent_config.tool_ids or []),
        "knowledge_count": len(agent_config.knowledge_ids or []),
    }

    # 事件 & 流式响应
    events: list = []

    async def stream():
        response_content = " "
        # SSE 在 HTTP 返回后才开始执行，因此 Trace 放在 stream() 内
        with langfuse_observer.trace(
            name="completion",
            user_id=login_user.user_id,
            session_id=req.dialog_id,
            input={"user_input": raw_input, "file_url": req.file_url},
            metadata=trace_metadata,
        ):
            with langfuse_observer.span(
                name="build_prompt",
                input=prompt_observability,
            ):
                pass

            try:
                with langfuse_observer.span(
                    name="agent.stream",
                    input={"message_count": len(messages)},
                ):
                    async for event in chat_agent.astream(messages):
                        if event.get("type") == "response_chunk":
                            chunk = event["data"].get("chunk", "")
                            response_content += chunk
                        else:
                            events.append(event)

                        yield f"data: {json.dumps(event)}\n\n"

            finally:
                langfuse_observer.update_current_trace(
                    output={
                        "assistant_response": response_content,
                        "events_count": len(events),
                        "response_length": len(response_content),
                    },
                    metadata={"status": "completed"},
                )

                if agent_config.enable_memory:
                    with langfuse_observer.span(name="memory.add"):
                        await memory_client.add(
                            messages=[
                                {"role": "user", "content": raw_input},
                                {"role": "assistant", "content": response_content}
                            ],
                            run_id=req.dialog_id
                        )

                with langfuse_observer.span(name="history.save_assistant"):
                    await HistoryService.save_chat_history(
                        role="assistant",
                        content=response_content,
                        events=events,
                        dialog_id=req.dialog_id,
                        token_usage=count_tokens_usage(response_content),
                        memory_enable=agent_config.enable_memory
                    )

                with langfuse_observer.span(name="dialog.update_summary"):
                    await DialogService.update_dialog_summary(
                        dialog_id=req.dialog_id,
                        user_id=login_user.user_id,
                    )

                langfuse_observer.flush()

    # 用户消息先落库
    await HistoryService.save_chat_history(
        role="user",
        content=raw_input,
        events=events,
        dialog_id=req.dialog_id,
        token_usage=count_tokens_usage(raw_input),
        memory_enable=agent_config.enable_memory
    )

    # 返回流式响应
    return WatchedStreamingResponse(
        content=stream(),
        callback=chat_agent.stop_streaming_callback,
        media_type="text/event-stream"
    )
