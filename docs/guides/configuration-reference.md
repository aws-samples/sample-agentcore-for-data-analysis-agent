# Configuration Reference

The Data Analysis Agent exposes a rich set of runtime configuration options through its `Configuration` class. These parameters control model selection, concurrency behavior, token budgets, AWS region, and MCP server connectivity. Every parameter can be set via the AgentCore UI, passed as a LangGraph `configurable` dict, or overridden with an environment variable.

---

## Overview


Resolution is performed in `Configuration.from_runnable_config()`:

```python
# src/agent/deep_research_analytis/configuration.py
values = {
    field_name: os.environ.get(field_name.upper(), configurable.get(field_name))
    for field_name in field_names
}
return cls(**{k: v for k, v in values.items() if v is not None})
```

Environment variables take precedence over the `configurable` dict, which takes precedence over coded defaults.


---

## Parameters

### General Behavior

| Field | Type | Default | UI Widget | Description |
|---|---|---|---|---|
| `max_structured_output_retries` | `int` | `3` | `number` (1–10) | How many times the agent retries an LLM call when the response fails structured-output validation. |
| `allow_clarification` | `bool` | `True` | `boolean` | When `True` the agent may ask the user clarifying questions before starting analysis. Set to `False` for fully autonomous operation. |

#### `max_structured_output_retries`

Controls resilience against malformed model responses. On each retry the same prompt is re-sent; if all retries are exhausted the node raises an error.

```python
# Environment variable override
MAX_STRUCTURED_OUTPUT_RETRIES=5
```

#### `allow_clarification`

When enabled, the `task_debrief` node can return an `AnswerDirectly` tool call that asks the user for more information before spawning analyst sub-agents.

```python
# Disable for fully automated batch workloads
ALLOW_CLARIFICATION=False
```

---

### Concurrency & Iteration Limits

These three parameters are the primary levers for tuning throughput vs. API rate-limit exposure.

| Field | Type | Default | UI Widget | Range | Description |
|---|---|---|---|---|---|
| `max_concurrent_research_units` | `int` | `5` | `slider` (1–20) | 1–20 | Maximum analyst sub-agents running in parallel during a single supervisor iteration. |
| `max_researcher_iterations` | `int` | `6` | `slider` (1–10) | 1–10 | Maximum times the Data Supervisor can reflect and delegate additional `ConductAnalysis` tasks. |
| `max_react_tool_calls` | `int` | `10` | `slider` (1–30) | 1–30 | Maximum MCP tool calls an individual data analyst may make in a single analysis step. |

#### `max_concurrent_research_units`

The `debrief_tools` and `supervisor_tools` nodes collect all `ConductAnalysis` tool calls, then fan out to analyst sub-graphs using `asyncio.gather`. This parameter caps how many run simultaneously.

```
Higher value → faster wall-clock time, more Bedrock API calls per second
Lower value  → slower but avoids throttling errors on high-traffic accounts
```

```python
MAX_CONCURRENT_RESEARCH_UNITS=3   # conservative for shared accounts
MAX_CONCURRENT_RESEARCH_UNITS=10  # aggressive for dedicated throughput accounts
```

#### `max_researcher_iterations`

Guards against infinite reflection loops in the `data_supervisor` ↔ `supervisor_tools` cycle. When the iteration counter reaches this limit the supervisor is forced to produce a final report with whatever findings are available.

```python
MAX_RESEARCHER_ITERATIONS=4   # quick / exploratory queries
MAX_RESEARCHER_ITERATIONS=10  # deep investigation tasks
```

#### `max_react_tool_calls`

Each analyst runs a ReAct loop: call a tool → observe the result → decide whether to call another tool. This parameter prevents runaway tool loops within a single analyst invocation.

```python
MAX_REACT_TOOL_CALLS=5   # strict limit for simple lookup tasks
MAX_REACT_TOOL_CALLS=20  # allow thorough multi-step analysis
```

---

### Model Selection

The agent uses **four independent models** assigned to distinct roles. All accept a `bedrock:<model-id>` string.

| Field | Default | Role |
|---|---|---|
| `research_model` | `global.anthropic.claude-opus-4-6-v1` | Supervisor planning + analyst ReAct loops |
| `final_report_model` | `global.anthropic.claude-opus-4-6-v1` | Writes the final structured report |
| `tool_calling_model` | `moonshotai.kimi-k2.5` | Perform tool calling to execute the queries in the analytics node |

Please see [deep_researcher.py](../../src/agent/deep_research_analytics/deep_researcher.py#L75) for more details. 

---

