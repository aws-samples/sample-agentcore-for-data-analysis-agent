# Agent Graph: Nodes, State & Configuration

The Data Explorer Agent is implemented as a LangGraph multi-agent graph that coordinates a **task debrief phase** and a **supervisor review phase**, both of which can invoke parallel data-analyst subgraphs. This document is the complete API reference for every node function, state schema, structured output type, and configuration field in the graph.

---

## Table of Contents

- [Graph Architecture](#graph-architecture)
- [State Schemas](#state-schemas)
  - [AgentInputState](#agentinputstate)
  - [AgentState](#agentstate)
  - [AnalystState](#analyststate)
  - [Reducers](#reducers)
- [Structured Output Types](#structured-output-types)
  - [ConductAnalysis](#conductanalysis)
  - [AnalysisComplete](#analysiscomplete)
  - [AnswerDirectly](#answerdirectly)
  - [DataTaskBrief](#datataskbrief)
  - [SupervisorDecision](#supervisordecision)
- [Node Functions](#node-functions)
  - [task\_debrief](#task_debrief)
  - [debrief\_tools](#debrief_tools)
  - [data\_supervisor](#data_supervisor)
  - [supervisor\_tools](#supervisor_tools)
  - [data\_analyst](#data_analyst)
  - [\_generate\_final\_report (internal)](#_generate_final_report)
  - [add\_cache\_point\_to\_last\_message (internal)](#add_cache_point_to_last_message)
- [Graph Construction](#graph-construction)
  - [Analyst Subgraph](#analyst-subgraph)
  - [Main Data Agent Graph](#main-data-agent-graph)
- [Configuration](#configuration)
  - [Configuration class](#configuration-class)
  - [MCPConfig class](#mcpconfig-class)
  - [SearchAPI enum (legacy)](#searchapi-enum)
  - [from\_runnable\_config](#from_runnable_config)
- [Routing Logic](#routing-logic)

---

## Graph Architecture

The graph uses a **fake-tool pattern**: the model is bound to Pydantic schemas (`ConductAnalysis`, `AnalysisComplete`, `AnswerDirectly`) that act as structured "tool calls". These calls are intercepted by dedicated tool-handler nodes that either dispatch parallel analyst subgraphs or exit the loop.

```mermaid
flowchart TD
    START --> task_debrief
    task_debrief -->|"Command(goto='debrief_tools')"| debrief_tools
    debrief_tools -->|"AnswerDirectly → short circuit"| END
    debrief_tools -->|"ConductAnalysis calls → parallel analysts"| task_debrief
    debrief_tools -->|"AnalysisComplete or no tool calls"| data_supervisor
    data_supervisor -->|"Command(goto='supervisor_tools')"| supervisor_tools
    supervisor_tools -->|"ConductAnalysis calls → parallel analysts"| data_supervisor
    supervisor_tools -->|"AnalysisComplete, max iterations, or no tool calls"| END

    subgraph Analyst Subgraph
        AS_START[START] --> data_analyst
        data_analyst -->|"tool calls → loop"| data_analyst
        data_analyst -->|"no tool calls or max iterations"| AS_END[END]
    end

    debrief_tools -.->|"asyncio.gather"| Analyst Subgraph
    supervisor_tools -.->|"asyncio.gather"| Analyst Subgraph
```

The two top-level loops are:

| Loop | LLM | Purpose |
|------|-----|---------|
| `task_debrief ↔ debrief_tools` | `configurable_model` | Break down the user request, fan out initial parallel analyses |
| `data_supervisor ↔ supervisor_tools` | `configurable_model` | Review findings, commission follow-up analyses, produce final report |

Each analyst executes its own `data_analyst` ReAct loop using `configurable_model_t2s` with real MCP tools bound.

---

## State Schemas

Defined in `src/agent/deep_research_analytics/state.py`.

### AgentInputState

Entry-point state passed when invoking the main graph. It extends `MessagesState` from LangGraph.

```python
class AgentInputState(MessagesState):
    external_tools: Optional[List[Any]] = None
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `messages` | `list[BaseMessage]` | `[]` | Inherited from `MessagesState`. The conversation history. |
| `external_tools` | `Optional[List[Any]]` | `None` | Pre-loaded MCP tool list. If `None`, the graph loads tools automatically on first run. |

`AgentInputState` is declared as the `input` schema of the main `StateGraph`, so it is the type expected by `data_agent.ainvoke(...)`.

---

### AgentState

The full internal state used during graph execution. It also extends `MessagesState`.

```python
class AgentState(MessagesState):
    task_brief: Optional[str]
    notes: Annotated[list[str], override_reducer] = []
    final_report: str
    external_tools: Optional[List[Any]] = None
    supervisor_iterations: int = 0
    debrief_messages: Optional[List[Any]] = None
    supervisor_messages: Optional[List[Any]] = None
```

| Field | Type | Default | Reducer | Description |
|-------|------|---------|---------|-------------|
| `messages` | `list[BaseMessage]` | `[]` | `add` (LangGraph default) | Full conversation history exposed to the caller. |
| `task_brief` | `Optional[str]` | `None` | override | A brief description of the analysis task extracted from `AnalysisComplete.summary` during the debrief phase. |
| `notes` | `list[str]` | `[]` | `override_reducer` | Accumulated analyst findings. Supports `{"type": "override", "value": [...]}` to reset the list (used by `_generate_final_report`). |
| `final_report` | `str` | — | replace | The final markdown report emitted at graph exit. |
| `external_tools` | `Optional[List[Any]]` | `None` | replace | Cached MCP tool objects. Loaded once in `task_debrief` and threaded through the graph to avoid reconnecting. |
| `supervisor_iterations` | `int` | `0` | replace | Tracks how many supervisor review rounds have occurred. Reset to `0` after the report is written. |
| `debrief_messages` | `Optional[List[Any]]` | `None` | replace | Message history for the `task_debrief ↔ debrief_tools` sub-loop. Isolated from the main `messages` channel. |
| `supervisor_messages` | `Optional[List[Any]]` | `None` | replace | Message history for the `data_supervisor ↔ supervisor_tools` sub-loop. Isolated from the main `messages` channel. |

---

### AnalystState

State for individual analyst subgraph instances. Uses `TypedDict` (not `MessagesState`).

```python
class AnalystState(TypedDict):
    analyst_messages: Annotated[list[MessageLikeRepresentation], operator.add]
    tool_call_iterations: int = 0
    analysis_task: str
    compressed_findings: str
    external_tools: Optional[List[Any]]
```

| Field | Type | Default | Reducer | Description |
|-------|------|---------|---------|-------------|
| `analyst_messages` | `list[MessageLikeRepresentation]` | — | `operator.add` | Accumulates the ReAct turn history: system message, user message, AI responses, and `ToolMessage` results. |
| `tool_call_iterations` | `int` | `0` | replace | Number of tool-call rounds executed. Compared against `configurable.max_react_tool_calls`. |
| `analysis_task` | `str` | — | replace | The specific analysis task delegated by `ConductAnalysis.analysis_task`. |
| `compressed_findings` | `str` | — | replace | Final findings returned to the calling node once the analyst loop exits. |
| `external_tools` | `Optional[List[Any]]` | `None` | replace | MCP tool objects passed down from the parent graph; avoids re-connecting to MCP servers. |

---

### Reducers

```python
def override_reducer(current_value, new_value):
    if isinstance(new_value, dict) and new_value.get("type") == "override":
        return new_value.get("value", new_value)
    else:
        return operator.add(current_value, new_value)
```

The `override_reducer` is applied to `AgentState.notes`. By default it appends new values (like `operator.add`). When a node passes `{"type": "override", "value": [...]}` the list is replaced entirely. This is used by `_generate_final_report` to clear notes after the report is written.

---

## Structured Output Types

These Pydantic models act as **fake tools** bound to the LLM. The model emits them as structured tool calls; the tool-handler nodes intercept and dispatch accordingly. None of these models are real MCP tools — they are routing signals.

### ConductAnalysis

```python
class ConductAnalysis(BaseModel):
    analysis_task: str = Field(
        description="A specific, actionable data analysis task. Should describe what data to query, explore, or analyze."
    )
```

Used by both `task_debrief` (initial fan-out) and `data_supervisor` (follow-up tasks). The `analysis_task` string becomes the initial `HumanMessage` content sent to an analyst subgraph instance.

| Field | Type | Description |
|-------|------|-------------|
| `analysis_task` | `str` | Human-readable description of what the analyst should query or investigate. |

---

### AnalysisComplete

```python
class AnalysisComplete(BaseModel):
    summary: str = Field(
        description="Brief summary of what was analyzed and key findings."
    )
```

When the LLM calls `AnalysisComplete`, the tool-handler exits its current loop:

- In `debrief_tools` → advances to `data_supervisor`, populating `task_brief` from `summary`.
- In `supervisor_tools` → triggers `_generate_final_report`.

| Field | Type | Description |
|-------|------|-------------|
| `summary` | `str` | Used as the `task_brief` in the supervisor phase and included in the final report prompt. |

---

### AnswerDirectly

```python
class AnswerDirectly(BaseModel):
    answer: str = Field(
        description="The direct answer based on provided metadata schema"
    )
    reasoning: str = Field(
        description="Why this doesn't require actual data queries"
    )
```

A short-circuit path. When `task_debrief` determines the question can be answered from the data schema metadata alone (e.g. "list all tables in my database"), it calls `AnswerDirectly` and `debrief_tools` routes immediately to `END` without invoking any analyst.

| Field | Type | Description |
|-------|------|-------------|
| `answer` | `str` | The direct answer text, written to `AgentState.final_report` and `messages`. |
| `reasoning` | `str` | Logged internally; explains why no data query was needed. |

---

### DataTaskBrief

```python
class DataTaskBrief(BaseModel):
    task_brief: str
    service_mentioned: Optional[List[str]] = None
```

Internal model (not currently used as a bound tool in the live graph). Kept in `state.py` for forward compatibility.

| Field | Type | Description |
|-------|------|-------------|
| `task_brief` | `str` | A focused task description derived from the user request. |
| `service_mentioned` | `Optional[List[str]]` | AWS services explicitly referenced (e.g. `["Redshift", "Aurora DSQL"]`). |

---

### SupervisorDecision

```python
class SupervisorDecision(BaseModel):
    satisfied: bool
    reasoning: str
    next_task: Optional[str] = None
```

Internal model (not used as a bound tool in the live graph). Kept for forward compatibility.

| Field | Type | Description |
|-------|------|-------------|
| `satisfied` | `bool` | Whether findings are sufficient to answer the user's question. |
| `reasoning` | `str` | Explanation of the decision. |
| `next_task` | `Optional[str]` | Follow-up task description if `satisfied=False`. |

---

## Node Functions

All node functions are defined in `src/agent/deep_research_analytics/deep_researcher.py` and are `async`.

### task_debrief

```python
async def task_debrief(
    state: AgentState,
    config: RunnableConfig
) -> Command[Literal["debrief_tools"]]
```

**Purpose:** Transform the user's conversational messages into structured analysis tasks. Acts as the task coordinator for the initial research phase.

**Behaviour:**

1. Reads `Configuration` from `config`.
2. Loads MCP tools if `state.external_tools` is `None` (cached for subsequent calls).
3. Binds `[ConductAnalysis, AnswerDirectly]` to `configurable_model`.
4. On the first call, builds `debrief_messages` from:
   - A `SystemMessage` containing `transform_messages_into_data_task_prompt` formatted with the full S3 data-registry schema.
   - A `HumanMessage` instructing the model to either answer directly or call `ConductAnalysis`.
5. On subsequent calls (looping back from `debrief_tools`), reuses the existing `debrief_messages` list (the prior AI response + tool results have already been appended).
6. Returns `Command(goto="debrief_tools")` with updated `debrief_messages` and `external_tools`.

**Returns:** Always routes to `debrief_tools`.

**State reads:** `messages`, `external_tools`, `debrief_messages`  
**State writes:** `debrief_messages`, `external_tools`

---

### debrief_tools

```python
async def debrief_tools(
    state: AgentState,
    config: RunnableConfig
) -> Command[Literal["task_debrief", "data_supervisor", "__end__"]]
```

**Purpose:** Execute the tool calls made by `task_debrief`, dispatching parallel analyst subgraphs as needed.

**Decision tree (in priority order):**

| Condition | Action |
|-----------|--------|
| Most recent message calls `AnswerDirectly` | → `END`; write `answer` to `messages` and `final_report` |
| No tool calls | → `data_supervisor`; set `task_brief = ""` |
| `AnalysisComplete` tool call present | → `data_supervisor`; set `task_brief = summary` |
| One or more `ConductAnalysis` calls | Dispatch parallel analysts, collect findings, → `task_debrief` |

**Parallel analyst invocation:**

```python
async def run_analyst(task: str) -> str:
    result = await analyst_subgraph.ainvoke({
        "analyst_messages": [HumanMessage(content=task)],
        "analysis_task": task,
        "external_tools": external_tools,
    }, config)
    return result.get("compressed_findings", "No findings")

results = await asyncio.gather(*analysis_tasks)
```

Up to `configurable.max_concurrent_research_units` analysts run concurrently. Any calls beyond the limit receive an error `ToolMessage` back to the model.

**State reads:** `debrief_messages`, `external_tools`  
**State writes:** `debrief_messages` (appends tool messages), `notes` (appends findings), `task_brief` (on exit), `messages` + `final_report` (AnswerDirectly path)

---

### data_supervisor

```python
async def data_supervisor(
    state: AgentState,
    config: RunnableConfig
) -> Command[Literal["supervisor_tools"]]
```

**Purpose:** Review accumulated analyst findings and decide whether more analysis is needed or if the answer is ready.

**Behaviour:**

1. Reads `notes` (all analyst findings), `task_brief`, and `supervisor_iterations` from state.
2. Binds `[ConductAnalysis, AnalysisComplete]` to `configurable_model`.
3. On the first call, builds `supervisor_messages` as:
   - A `SystemMessage` with the original user request, task brief, and current findings.
   - A `HumanMessage` asking the supervisor to decide.
4. On subsequent calls (looping back from `supervisor_tools`), reuses `supervisor_messages`.
5. Increments `supervisor_iterations`.
6. Always routes to `supervisor_tools`.

**Returns:** Always routes to `supervisor_tools`.

**State reads:** `notes`, `task_brief`, `supervisor_iterations`, `messages`, `supervisor_messages`  
**State writes:** `supervisor_messages`, `supervisor_iterations`

---

### supervisor_tools

```python
async def supervisor_tools(
    state: AgentState,
    config: RunnableConfig
) -> Command[Literal["data_supervisor", "__end__"]]
```

**Purpose:** Execute the supervisor's tool calls. Dispatches follow-up analyst subgraphs or generates the final report.

**Decision tree (in priority order):**

| Condition | Action |
|-----------|--------|
| `supervisor_iterations >= max_researcher_iterations` | → call `_generate_final_report` → `END` |
| No tool calls | → call `_generate_final_report` → `END` |
| `AnalysisComplete` call present | → call `_generate_final_report` → `END` |
| One or more `ConductAnalysis` calls | Dispatch parallel analysts, append findings, → `data_supervisor` |

**State reads:** `supervisor_messages`, `external_tools`, `notes`, `task_brief`, `supervisor_iterations`  
**State writes:** `supervisor_messages` (appends tool messages), `notes` (appends new findings)

---

### data_analyst

```python
async def data_analyst(
    state: AnalystState,
    config: RunnableConfig
) -> Command[Literal["data_analyst", "__end__"]]
```

**Purpose:** A ReAct-style analyst that binds real MCP tools to a language model and executes tool calls in a loop until finished.

**Behaviour:**

1. Checks `tool_call_iterations >= max_react_tool_calls`; if exceeded, extracts findings from the last AI message and exits.
2. Uses `state.external_tools` (passed in from parent); falls back to calling `load_mcp_tools()` if absent.
3. Binds MCP tools to `configurable_model_t2s`.
4. Prepends `data_analyst_system_prompt` as a cached system message.
5. Calls `add_cache_point_to_last_message` to enable Anthropic prompt caching on accumulated history.
6. Invokes the model.
7. If no tool calls → exits with `compressed_findings` set to the response content.
8. If tool calls present → executes each tool, handles errors gracefully (error messages are returned as `ToolMessage` so the model can self-correct), increments `tool_call_iterations`, and loops back.

**Returns:** Loops to `"data_analyst"` while tool calls are present; routes to `END` when finished.

**State reads:** `analyst_messages`, `tool_call_iterations`, `external_tools`  
**State writes:** `analyst_messages` (appends response + tool outputs), `tool_call_iterations`, `compressed_findings` (on exit)

**Error handling:** Tool execution errors are caught per-tool and returned as `ToolMessage(content="Error executing tool: ...")` so the LLM can see and recover from them on the next iteration, rather than crashing the subgraph.

---

### _generate_final_report

```python
async def _generate_final_report(
    state: AgentState,
    config: RunnableConfig,
    findings: str,
    task_brief: str,
) -> Command[Literal["__end__"]]
```

**Purpose:** Private helper called by `supervisor_tools` to produce the final markdown report.

**Behaviour:**

1. Uses `configurable.final_report_model` with `lead_data_supervisor_prompt` as the system message.
2. Sends a `HumanMessage` containing the task brief, original user request, analyst findings, and today's date.
3. Implements retry logic for token-limit errors: on the first token-limit error it sets a character budget of `model_token_limit * 4`; on each subsequent retry it reduces the budget by 10%.
4. Up to 3 retries (`max_retries = 3`).
5. On success: sets `final_report`, appends the AI message to `messages`, clears `notes` via `{"type": "override", "value": []}`, and resets `supervisor_iterations`.
6. On failure: sets an error string as `final_report` and routes to `END`.

**State writes:** `final_report`, `messages`, `notes` (cleared), `supervisor_iterations` (reset to 0)

---

### add_cache_point_to_last_message

```python
def add_cache_point_to_last_message(messages: list) -> list
```

**Purpose:** Insert Anthropic `cache_control: {"type": "ephemeral"}` onto the last `HumanMessage` or `AIMessage` in a list to enable prompt caching on accumulated conversation history.

**Behaviour:**
- Scans the list in reverse, skipping `ToolMessage` and `dict` entries.
- If the target message already has a cache point, returns the list unchanged.
- Creates a new message object with the cache point added to its last content block.
- Returns a new list (does not mutate the original).

**Returns:** A new list with the cache point applied, or the original list if no applicable message is found.

---

## Graph Construction

### Analyst Subgraph

```python
analyst_builder = StateGraph(AnalystState, config_schema=Configuration)
analyst_builder.add_node("data_analyst", data_analyst)
analyst_builder.add_edge(START, "data_analyst")
analyst_subgraph = analyst_builder.compile()
```

A simple single-node subgraph. `data_analyst` manages its own loop via `Command(goto="data_analyst")` returns, so no additional edges are needed. The `config_schema=Configuration` declaration makes configuration values available inside the subgraph nodes.

---

### Main Data Agent Graph

```python
data_agent_builder = StateGraph(
    AgentState,
    input=AgentInputState,
    config_schema=Configuration
)

data_agent_builder.add_node("task_debrief", task_debrief)
data_agent_builder.add_node("debrief_tools", debrief_tools)
data_agent_builder.add_node("data_supervisor", data_supervisor)
data_agent_builder.add_node("supervisor_tools", supervisor_tools)

data_agent_builder.add_edge(START, "task_debrief")

data_agent = data_agent_builder.compile()
```

All inter-node routing (including loops and conditional exits) is expressed via `Command` return values rather than static edges. The only static edge is `START → task_debrief`.

**Entry point:** `data_agent.ainvoke(AgentInputState(messages=[...]))`

**Exit:** Returns an `AgentState` dict containing `final_report` and the updated `messages` list.

---

## Configuration

Defined in `src/agent/deep_research_analytics/configuration.py`.

### Configuration class

The `Configuration` class is a Pydantic `BaseModel` that carries all runtime settings for the agent. Every field includes an `x_oap_ui_config` metadata block that drives the AgentCore runtime's configuration UI.

```python
configurable = Configuration.from_runnable_config(config)
```

#### General fields

| Field | Type | Default | UI Type | Description |
|-------|------|---------|---------|-------------|
| `max_structured_output_retries` | `int` | `3` | `number` (1–10) | Maximum retries when a model returns malformed structured output. |
| `allow_clarification` | `bool` | `True` | `boolean` | Allow the agent to ask clarifying questions before starting analysis. |
| `max_concurrent_research_units` | `int` | `5` | `slider` (1–20) | Maximum parallel analyst subgraphs. Increase for more parallelism; reduce to avoid rate-limit errors. |

#### Analysis / iteration fields

| Field | Type | Default | UI Type | Description |
|-------|------|---------|---------|-------------|
| `search_api` | `SearchAPI` | `SearchAPI.NONE` | `select` | Legacy field; not used in data-agent mode. |
| `max_researcher_iterations` | `int` | `6` | `slider` (1–10) | Maximum supervisor review rounds before forcing the final report. |
| `max_react_tool_calls` | `int` | `10` | `slider` (1–30) | Maximum tool-call iterations per analyst subgraph instance. |

#### Model fields

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `research_model` | `str` | `"bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0"` | Model used by `task_debrief`, `debrief_tools`, `data_supervisor`, and `supervisor_tools`. |
| `research_model_max_tokens` | `int` | `10000` | Maximum output tokens for `research_model`. |
| `summarization_model` | `str` | `"bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0"` | Model for summarising data analysis results. |
| `summarization_model_max_tokens` | `int` | `8192` | Maximum output tokens for `summarization_model`. |
| `compression_model` | `str` | `"bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0"` | Model for compressing analyst findings. |
| `compression_model_max_tokens` | `int` | `8192` | Maximum output tokens for `compression_model`. |
| `final_report_model` | `str` | `"bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0"` | Model that writes the final markdown report. |
| `final_report_model_max_tokens` | `int` | `10000` | Maximum output tokens for the final report. |
| `max_content_length` | `int` | `50000` | Maximum character length of content before summarisation is applied. |

#### AWS fields

| Field | Type | Default | UI Type | Options |
|-------|------|---------|---------|---------|
| `aws_region` | `str` | `"us-east-1"` | `select` | `us-east-1`, `us-west-2`, `ap-southeast-1`, `eu-central-1` |

#### MCP fields

| Field | Type | Default | UI Type | Description |
|-------|------|---------|---------|-------------|
| `mcp_config` | `Optional[MCPConfig]` | `None` | `mcp` | MCP server connection parameters. |
| `mcp_prompt` | `Optional[str]` | `None` | `text` | Additional instructions for the agent about available MCP tools. |

---

### MCPConfig class

```python
class MCPConfig(BaseModel):
    url: Optional[str] = None
    tools: Optional[List[str]] = None
    auth_required: Optional[bool] = False
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `url` | `Optional[str]` | `None` | URL of the MCP server endpoint. |
| `tools` | `Optional[List[str]]` | `None` | Explicit list of tool names to expose. If `None`, all tools are available. |
| `auth_required` | `Optional[bool]` | `False` | Whether the MCP server requires authentication. |

---

### SearchAPI enum

```python
class SearchAPI(Enum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    TAVILY = "tavily"
    NONE = "none"
```

Legacy enum. Currently only `SearchAPI.NONE` is used. Kept for backwards compatibility.

---

### from_runnable_config

```python
@classmethod
def from_runnable_config(
    cls, config: Optional[RunnableConfig] = None
) -> "Configuration"
```

Factory method that constructs a `Configuration` from a LangGraph `RunnableConfig`. Resolution order for each field:

1. Environment variable (field name uppercased, e.g. `RESEARCH_MODEL`)
2. `config["configurable"]["<field_name>"]`
3. Field default

```python
# Example: override research_model via environment variable
os.environ["RESEARCH_MODEL"] = "bedrock:us.anthropic.claude-opus-4-6-v1"

# Example: override via LangGraph configurable
config = {"configurable": {"max_researcher_iterations": 3}}
configurable = Configuration.from_runnable_config(config)
```

---

## Routing Logic

The complete routing table, combining static edges and `Command`-based routing:

| From | Condition | To |
|------|-----------|-----|
| `START` | always | `task_debrief` |
| `task_debrief` | always | `debrief_tools` |
| `debrief_tools` | `AnswerDirectly` tool call | `END` |
| `debrief_tools` | No tool calls | `data_supervisor` |
| `debrief_tools` | `AnalysisComplete` tool call | `data_supervisor` |
| `debrief_tools` | `ConductAnalysis` tool call(s) | `task_debrief` (after running analysts) |
| `data_supervisor` | always | `supervisor_tools` |
| `supervisor_tools` | `supervisor_iterations >= max_researcher_iterations` | `END` (via `_generate_final_report`) |
| `supervisor_tools` | No tool calls | `END` (via `_generate_final_report`) |
| `supervisor_tools` | `AnalysisComplete` tool call | `END` (via `_generate_final_report`) |
| `supervisor_tools` | `ConductAnalysis` tool call(s) | `data_supervisor` (after running analysts) |
| `data_analyst` | No tool calls | `END` (subgraph exit) |
| `data_analyst` | `tool_call_iterations >= max_react_tool_calls` | `END` (subgraph exit) |
| `data_analyst` | Tool calls present | `data_analyst` (loop) |

