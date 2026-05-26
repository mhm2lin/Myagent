# Langfuse MVP 版 Agent 全链路监控实现思路

## 1. 目标

在现有 AgentChat 对话链路基础上，接入 Langfuse，实现 MVP 级别的 Agent 全链路可观测能力。

核心目标：

- 将一次用户对话抽象为一个 Trace。
- 将 Prompt 拼装、模型调用、工具调用、MCP/Skill 子 Agent 调用、RAG 检索拆分为 Span 或 Generation。
- 记录 Token 消耗、耗时、输入输出、异常信息。
- 不影响原有 SSE 流式返回、消息落库和记忆更新逻辑。
- Langfuse 上报失败时只记录日志，不阻断主对话链路。

MVP 版不追求完整监控平台，优先解决以下问题：

- 一次回答慢，慢在哪一步？
- 工具调用失败，失败在哪个工具？
- RAG 是否召回了有效内容？
- MCP 子 Agent 是否发生多轮工具调用？
- Token 成本主要消耗在哪个模型调用？
- 某次用户反馈差，能否反查完整执行链路？

---

## 2. 当前链路适合埋点的位置

现有主链路：

```text
用户消息
  -> completion.py
  -> Prompt 拼装（短期历史 / 会话总结 / 长期记忆）
  -> General Agent ReAct 流式推理
  -> 工具 / MCP / Skill / RAG
  -> SSE 返回
  -> 助手消息落库
  -> 记忆增量更新
  -> 会话总结更新
```

建议 MVP 监控链路：

```text
Trace: 一次 /completion 请求
  Span: 加载 Agent 配置
  Span: Prompt 拼装
    Span: 短期历史加载
    Span: 会话总结加载
    Span: 长期记忆检索
  Generation: 主模型流式推理
  Span: Tool 调用
    Span: MCP 子 Agent / Skill 子 Agent / RAG 检索
  Span: SSE 输出统计
  Span: 消息落库
  Span: 记忆更新
  Span: 会话总结更新
```

---

## 3. MVP 功能范围

### 3.1 必做

| 能力 | 说明 |
| --- | --- |
| Trace 创建 | 每次 `/completion` 请求创建一个 Trace |
| Prompt 监控 | 记录系统提示词长度、短期历史条数、是否命中长期记忆 |
| 模型调用监控 | 记录模型名称、Token、耗时、异常 |
| 工具调用监控 | 记录工具名称、工具类型、参数摘要、结果摘要、耗时、状态 |
| RAG 监控 | 记录 query、召回数量、最终上下文长度 |
| 异常监控 | 记录主链路、模型、工具、RAG、记忆更新异常 |
| Trace 更新 | 流结束后写入最终 assistant response |

### 3.2 暂不做

| 能力 | 原因 |
| --- | --- |
| 前端用户反馈评分 | 可作为第二阶段 |
| Prompt 版本 A/B 测试 | MVP 阶段成本较高 |
| 采样率策略 | 本地或小规模测试暂不需要 |
| 敏感信息复杂脱敏 | MVP 先做截断和字段黑名单 |
| 完整成本看板 | Langfuse 后台已有基础分析 |

---

## 4. 配置设计

建议在 `config.yaml` 中新增：

```yaml
observability:
  langfuse:
    enabled: false
    public_key: ""
    secret_key: ""
    host: "http://localhost:3000"
    environment: "dev"
    max_input_length: 4000
    max_output_length: 4000
```

说明：

- `enabled` 控制是否启用 Langfuse。
- `host` 支持本地 Docker 部署或云端 Langfuse。
- `max_input_length` / `max_output_length` 用于截断输入输出，避免上传过大内容。
- API Key 不建议直接提交到代码仓库，生产环境应使用环境变量注入。

---

## 5. 新增模块建议

建议新增文件：

```text
agentchat/
  services/
    observability/
      __init__.py
      langfuse_client.py
      context.py
      sanitize.py
```

### 5.1 `langfuse_client.py`

职责：

- 初始化 Langfuse SDK。
- 封装 trace / span / generation 创建。
- 捕获并吞掉上报异常。
- 提供统一的 `flush` 方法。

建议对外暴露：

```python
class LangfuseObserver:
    def enabled(self) -> bool:
        ...

    def create_trace(self, *, name, user_id, session_id, input, metadata):
        ...

    def start_span(self, *, name, input=None, metadata=None):
        ...

    def end_span(self, span, *, output=None, status="success", metadata=None, error=None):
        ...

    def record_generation(self, *, name, model, input, output, usage, metadata):
        ...

    def flush(self):
        ...
```

### 5.2 `context.py`

职责：

- 使用 `contextvars` 保存当前请求的 trace。
- 工具中间件、RAG、模型回调中可以获取当前 trace。
- 避免在函数参数里层层传递 trace 对象。

建议保存：

```text
current_trace
current_trace_id
current_user_id
current_dialog_id
current_agent_name
```

### 5.3 `sanitize.py`

职责：

- 截断长文本。
- 过滤 API Key、Authorization、password、token 等敏感字段。
- 对工具参数和工具结果做摘要。

---

## 6. 关键埋点位置

## 6.1 对话入口 Trace

文件：

```text
agentchat/api/v1/completion.py
```

在 `completion()` 开始阶段创建 Trace。

建议 metadata：

```json
{
  "dialog_id": "...",
  "user_id": "...",
  "agent_name": "...",
  "enable_memory": true,
  "mcp_count": 2,
  "tool_count": 3,
  "knowledge_count": 1
}
```

Trace input：

```json
{
  "user_input": "...",
  "file_url": "..."
}
```

流结束后，在 `stream()` 的 `finally` 中更新 Trace output：

```json
{
  "assistant_response": "...",
  "events_count": 5,
  "response_length": 1024
}
```

---

## 6.2 Prompt 拼装 Span

文件：

```text
agentchat/api/v1/completion.py
```

建议拆成一个 Span：

```text
Span: build_prompt
```

记录：

- 原始用户输入长度。
- 最终用户输入长度。
- 短期历史条数。
- 会话总结长度。
- 是否启用长期记忆。
- 长期记忆召回条数。
- 最终 system prompt 长度。
- 最终 messages 数量。

不建议完整上传所有历史消息，MVP 版只上传摘要和长度，避免隐私与体积问题。

---

## 6.3 长期记忆检索 Span

文件：

```text
agentchat/api/v1/completion.py
agentchat/services/memory/client.py
```

MVP 建议先在 `completion.py` 调用 `memory_client.search` 前后加 Span。

记录：

- query 摘要。
- run_id。
- 返回条数。
- 拼接后的 long_memory 长度。
- 耗时。
- 异常。

---

## 6.4 主模型流式推理 Generation

文件：

```text
agentchat/core/agents/general_agent.py
agentchat/core/callbacks/usage_metadata.py
```

MVP 方案有两种：

### 方案 A：复用现有 callback

在现有 token 统计 callback 中增加 Langfuse generation 记录。

优点：

- 改动集中。
- 已经能拿到模型名和 usage_metadata。

缺点：

- 不一定能完整拿到最终输入输出。

### 方案 B：在 `GeneralAgent.astream` 外层统计

在 `astream` 开始记录时间，累积 `response_content`，结束后记录 Generation。

优点：

- 能拿到最终输出。
- 和 SSE 流式输出一致。

缺点：

- Token 信息仍需要 callback 补充。

MVP 推荐：

- `usage_metadata_callback` 继续负责 Token。
- `GeneralAgent.astream` 或 `completion.stream` 负责最终输出和耗时。

---

## 6.5 工具调用 Span

文件：

```text
agentchat/core/agents/general_agent.py
```

现有 `EmitEventAgentMiddleware.awrap_tool_call` 已经在工具调用开始和结束时发事件，最适合加 Langfuse Span。

建议记录：

```json
{
  "tool_name": "...",
  "tool_type": "MCP / Skill / 工具",
  "display_name": "...",
  "args": "...",
  "result": "...",
  "status": "success / error",
  "latency_ms": 1234
}
```

注意：

- 工具参数可能包含用户隐私或鉴权信息，需要脱敏。
- 工具结果可能很长，需要截断。
- Span 上报失败不能影响工具调用。

---

## 6.6 MCP 子 Agent Span

文件：

```text
agentchat/core/agents/mcp_agent.py
```

现有 `setup_agent_middlewares()` 中也有 `wrap_tool_call`，可记录 MCP 内部工具调用。

建议：

- 外层工具 `call_mcp_agent` 记录为一个 Span。
- MCP 子 Agent 内每个真实 MCP 工具调用记录为子 Span。

示例：

```text
Trace: completion
  Span: tool.call_mcp_agent
    Span: mcp.get_weather
    Span: mcp.search_location
```

如果 Langfuse SDK 不方便自动维护父子关系，MVP 可先记录为同一 Trace 下的平级 Span，面试时说明后续可优化 parent-child 关系。

---

## 6.7 RAG 检索 Span

文件：

```text
agentchat/services/rag/handler.py
```

建议在 `retrieve_ranked_documents` 中记录：

- 原始 query。
- rewritten queries。
- collection_names。
- 召回文档数量。
- rerank 后数量。
- min_score / top_k。
- final_result 长度。
- 是否返回 `No relevant documents found`。
- 总耗时。

RAG Span 价值较高，因为它能帮助分析：

- 是模型问题，还是检索没召回？
- top_k 是否太小？
- min_score 是否太高？
- 重排后是否丢了有效文档？

---

## 6.8 落库与记忆更新 Span

文件：

```text
agentchat/api/v1/completion.py
```

在 `stream()` 的 `finally` 中记录：

```text
Span: memory.add
Span: history.save_assistant
Span: dialog.update_summary
```

记录：

- 是否启用长期记忆。
- assistant response 长度。
- events 数量。
- 更新总结是否执行。
- 每一步耗时与异常。

---

## 7. MVP 实现步骤

### Step 1：安装依赖

```bash
pip install langfuse
```

如果项目使用 Poetry：

```bash
poetry add langfuse
```

### Step 2：新增配置

在 `config.yaml` 增加 `observability.langfuse` 配置。

### Step 3：封装 Observer

新增 `services/observability/langfuse_client.py`。

要求：

- `enabled=false` 时所有方法为空操作。
- SDK 初始化失败时自动降级。
- 所有上报异常只写日志。

### Step 4：接入请求上下文

新增 `services/observability/context.py`，在 `/completion` 开始时设置当前 trace。

### Step 5：对话入口创建 Trace

在 `completion.py` 中：

- 创建 Trace。
- 记录用户输入和 Agent metadata。
- 在 `finally` 中更新最终输出。
- 调用 `flush`。

### Step 6：工具中间件记录 Span

在 `general_agent.py` 的工具中间件中：

- 工具开始：`start_span`
- 工具成功：`end_span(status="success")`
- 工具失败：`end_span(status="error")`

### Step 7：RAG 记录 Span

在 `RagHandler.retrieve_ranked_documents` 中记录召回链路。

### Step 8：模型调用记录 Generation

先复用已有 token callback，记录模型名称与 token。

后续再补充完整 input/output。

---

## 8. 数据脱敏与稳定性原则

### 8.1 必须脱敏

以下字段不能原样上传：

- `api_key`
- `Authorization`
- `token`
- `password`
- `secret`
- MCP 用户鉴权配置
- 文件完整内容

### 8.2 必须截断

以下内容建议截断：

- 用户输入。
- Prompt。
- 工具参数。
- 工具结果。
- RAG 文档内容。
- 最终回答。

### 8.3 不能影响主链路

Langfuse 相关逻辑必须满足：

```text
Langfuse 成功 -> 正常记录
Langfuse 失败 -> 写日志 -> 主对话继续
```

不要因为监控系统不可用导致用户对话失败。

---

## 9. 面试讲法

可以这样描述：

> 原项目能完成 Agent 对话，但复杂链路调试主要依赖日志，遇到回答质量差、工具失败或 RAG 召回不准时，很难快速定位问题。我接入 Langfuse 做了 MVP 版全链路可观测，把每次对话作为一个 Trace，把 Prompt 拼装、主模型调用、RAG 检索、工具调用、MCP 子 Agent 和记忆更新拆成 Span，记录输入输出摘要、Token、耗时和异常。这样可以从一次用户问题反查完整执行链路，判断问题出在 Prompt、模型、工具还是检索阶段。

---

## 10. 简历表述

推荐写法：

> 接入 Langfuse 构建 Agent 全链路可观测能力，将单次对话抽象为 Trace，并对 Prompt 拼装、模型调用、RAG 召回、工具/MCP 调用、Token 消耗、延迟与异常进行 Span 级追踪，提升复杂 Agent 链路的调试与质量分析效率。

更偏工程化写法：

> 基于 Langfuse 实现 Agent 运行时监控与评估闭环，覆盖主对话推理、MCP/Skill 子 Agent、RAG 检索和工具调用链路，支持从用户反馈反查 Trace，为 Prompt 优化、召回策略调整和工具稳定性治理提供数据依据。

---

## 11. 后续增强方向

MVP 完成后，可继续扩展：

- 前端点赞 / 点踩反馈回写 Langfuse Score。
- Prompt 模板版本管理与效果对比。
- RAG 检索测试集评估。
- 工具调用超时、重试、熔断统计。
- 按 Agent / 模型 / 工具维度做错误率和延迟分析。
- 对用户输入和文档内容做更严格的隐私脱敏。
- 对 trace 采样，降低生产环境上报成本。

