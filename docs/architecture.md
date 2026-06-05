# Architecture Overview

The Data Explorer Agent is an autonomous deep-research data analysis system deployed on Amazon Bedrock AgentCore. It accepts natural-language questions, orchestrates a multi-agent LangGraph workflow, and returns comprehensive analytical reports sourced directly from your AWS databases.

---

## Table of Contents

- [System Overview](#system-overview)
- [High-Level Component Map](#high-level-component-map)
- [Infrastructure Layer](#infrastructure-layer)
  - [Cognito Authentication](#cognito-authentication)
  - [AgentCore Gateway](#agentcore-gateway)
  - [MCP Server Runtimes](#mcp-server-runtimes)
  - [Agent Runtime](#agent-runtime)
  - [CDK Custom Resource Lambda](#cdk-custom-resource-lambda)
- [Agent Layer: LangGraph Multi-Agent Graph](#agent-layer-langgraph-multi-agent-graph)
  - [Graph Topology](#graph-topology)
  - [Node Reference](#node-reference)
  - [Analyst Subgraph](#analyst-subgraph)
  - [State Schemas](#state-schemas)
  - [Fake-Tool Pattern](#fake-tool-pattern)
  - [Prompt Caching Strategy](#prompt-caching-strategy)
- [Data Flow: End-to-End Request](#data-flow-end-to-end-request)
- [Observability](#observability)

---

## System Overview
![Infrastructure Architecture](images/architecture.png)

---

## High-Level Component Map

| Component | Technology | Location | Role |
|-----------|-----------|----------|------|
| **Frontend** | FastAPI + vanilla JS | `src/frontend/` | Local web UI; proxies user messages to the agent runtime |
| **Agent Runtime** | LangGraph + BedrockAgentCoreApp | `src/agent/` | Hosts the multi-agent deep-research graph |
| **MCP Gateway** | AgentCore Gateway | AWS | Routes tool calls from the agent to the correct MCP server runtime |
| **MCP Server: Redshift** | FastMCP + Boto3 Redshift Data API | `src/mcp/redshift/` | Queries Amazon Redshift clusters |
| **MCP Server: Aurora DSQL** | FastMCP + psycopg | `src/mcp/aurora_dsql/` | Executes read-only queries against Aurora DSQL clusters |
| **MCP Server: DynamoDB** | FastMCP + Boto3 | `src/mcp/dynamodb/` | Reads and models DynamoDB tables |
| **MCP Server: Glue Data Catalog** | FastMCP + Boto3 | `src/mcp/data_catalog/` | Queries Glue metadata and runs Athena queries |
| **Cognito User Pool** | Amazon Cognito | AWS | Issues OAuth2 machine-to-machine (M2M) tokens for gateway auth |
| **Data Registry** | JSON + S3 | `src/data_registry.json` / S3 | Schema catalog loaded by the agent at query time |
| **CDK Stack** | AWS CDK (Python) | `infra/` | Provisions all AWS resources |

---

## Infrastructure Layer

All cloud resources are defined in `infra/stacks/agentcore_stack.py` as a single CDK stack (`AgentCoreInfraStack`). Because the AgentCore APIs are not natively supported by CloudFormation, a Custom Resource Lambda bridges the gap.

### Cognito Authentication

```
Cognito User Pool: mcp-agentcore-runtime-pool
  └── Resource Server: ac_gateway_mcp_server-xxxx
        Scopes: invoke  |  gateway:read  |  gateway:write
  └── M2M Client: aurora-mcp-agentcore-runtime-client
        Grant: client_credentials
  └── Domain: agentcore-mcp-{ACCOUNT_ID}.auth.{REGION}.amazoncognito.com
```

**Purpose:** The frontend requests a short-lived JWT from Cognito's `/oauth2/token` endpoint using the M2M client's `client_id` / `client_secret`. This JWT is forwarded as a `Bearer` token to every call to the AgentCore agent runtime.

The gateway enforces the same Cognito identity provider on every MCP tool call, ensuring only authenticated callers can invoke database queries.

Token URL pattern:
```
https://agentcore-mcp-{ACCOUNT_ID}.auth.{REGION}.amazoncognito.com/oauth2/token
```

### AgentCore Gateway

The **AgentCore Gateway** (`ac-gateway-mcp-server`) acts as a single authenticated endpoint that the LangGraph agent connects to via the `MultiServerMCPClient`. When the agent calls a database tool, the request travels:

```
Agent Runtime → MCP Gateway → Gateway Target → MCP Server Runtime → AWS Data Service
```

Each **Gateway Target** maps a logical tool namespace (e.g. `redshift`, `aurora_dsql`) to the runtime URL of the corresponding MCP server. Targets are configured with OAuth2 scopes from the Cognito resource server.

### MCP Server Runtimes

Four MCP server runtimes are deployed, one per data source:

| Runtime Name | Service | IAM Policy |
|---|---|---|
| `mcp_server_redshift` | Amazon Redshift | `AmazonRedshiftFullAccess` |
| `mcp_server_aurora_dsql` | Aurora DSQL | `AmazonAuroraDSQLReadOnlyAccess` + custom `dsql:*` |
| `mcp_server_dynamodb` | DynamoDB | `AmazonDynamoDBReadOnlyAccess` |
| `mcp_server_glue_catalog` | Glue data catalog | Glue data catalog |

Each runtime:
- Runs in a Docker container built from `src/mcp/{service}/Dockerfile`
- Uses the `MCP` protocol when registered with the gateway (HTTP streamable transport)
- Has its own IAM role with least-privilege database permissions
- All roles share a common base policy set (ECR pull, CloudWatch Logs, X-Ray tracing, AgentCore identity APIs)

### Agent Runtime

The agentcore runtime (`agent_deep_researcher`) hosts the LangGraph graph. It differs from MCP runtimes:

- Uses the `HTTP` protocol (not MCP)
- Runs `deep_researcher_fastapi.py` as its entry point via `BedrockAgentCoreApp`
- Has an IAM role with `AmazonBedrockFullAccess`, `BedrockAgentCoreFullAccess`, `AWSXrayFullAccess`, and Redshift access
- Receives the full `.env` file contents as environment variables at runtime

The agent runtime entry point:

```python
# src/agent/deep_researcher_fastapi.py
from bedrock_agentcore.runtime import BedrockAgentCoreApp
app = BedrockAgentCoreApp()

@app.entrypoint
async def deep_researcher(payload):
    user_input = payload.get("prompt")
    async for event in data_agent.astream(
        {"messages": [HumanMessage(content=user_input)]},
        stream_mode="updates",
    ):
        for node_name, node_output in event.items():
            yield {"type": "progress", "node": node_name}
    yield {"type": "final_report", "content": final_report}
```

Streaming SSE events keep the connection alive past the 15-minute synchronous timeout.

### CDK Custom Resource Lambda

Because the AgentCore API (`bedrock-agentcore:*`) is not available as a native CloudFormation resource, a Python Lambda (`infra/lambda/agentcore_cr_handler/`) handles four custom resource types:

| Action | What it creates/updates/deletes |
|---|---|
| `ManageIdentityProvider` | AgentCore OAuth2 identity provider backed by the Cognito user pool |
| `ManageGateway` | AgentCore MCP gateway |
| `ManageRuntime` | AgentCore agent or MCP runtime (Docker container) |
| `ManageGatewayTarget` | Gateway → runtime routing target with OAuth2 scopes |

---

## Agent Layer: LangGraph Multi-Agent Graph

The core intelligence is a **multi-agent graph** built with [LangGraph](https://langchain-ai.github.io/langgraph/). It follows a deep-research pattern: a task planner breaks down a question, multiple analyst sub-agents query databases in parallel, and a supervisor reviews findings — looping until it has enough information to write a final report.

### Graph Topology

```mermaid
graph TD
    START --> task_debrief

    task_debrief -->|always| debrief_tools

    debrief_tools -->|AnswerDirectly| END
    debrief_tools -->|ConductAnalysis calls| task_debrief
    debrief_tools -->|AnalysisComplete| data_supervisor

    data_supervisor -->|always| supervisor_tools

    supervisor_tools -->|AnalysisComplete / max iterations| _generate_final_report
    supervisor_tools -->|ConductAnalysis calls| data_supervisor

    _generate_final_report --> END

    subgraph analyst_subgraph [Analyst Subgraph - runs N times in parallel]
        data_analyst -->|tool calls| data_analyst
        data_analyst -->|no more tool calls| END_analyst[END]
    end

    debrief_tools -.->|asyncio.gather| analyst_subgraph
    supervisor_tools -.->|asyncio.gather| analyst_subgraph
```

### Node Reference

#### `task_debrief`

**File:** `src/agent/deep_research_analytics/deep_researcher.py`

Receives the user's question and transforms it into one or more concrete analysis tasks. It:

1. Loads MCP tools once into `AgentState.external_tools` (shared with all subsequent nodes to avoid redundant connections)
2. Loads the full data schema from S3 via `get_all_services_full_schema()`
3. Calls the research model with `ConductAnalysis` and `AnswerDirectly` as bound tools
4. Routes to `debrief_tools`

The schema is embedded in the system prompt using Anthropic prompt caching (`cache_control: ephemeral`) to avoid redundant token costs across iterations.

#### `debrief_tools`

Executes the tool calls produced by `task_debrief`:

- **`AnswerDirectly`** → short-circuits the graph, returns directly to `END` without querying any database (used for metadata-only questions)
- **`ConductAnalysis`** → spawns analyst subgraphs in parallel (up to `max_concurrent_research_units`, default 5); returns findings as `ToolMessage` objects; loops back to `task_debrief` for another model call
- **`AnalysisComplete`** → advances the graph to `data_supervisor`

Overflow analysis calls (beyond the concurrency limit) receive an error tool message, giving the model the opportunity to retry with fewer parallel tasks.

#### `data_supervisor`

Reviews the accumulated analyst findings (`AgentState.notes`) and decides whether the evidence is sufficient. It binds `ConductAnalysis` and `AnalysisComplete` as tools and:

- Calls `ConductAnalysis` to request additional targeted queries when gaps exist
- Calls `AnalysisComplete` when satisfied, triggering final report generation
- Tracks `supervisor_iterations` against the `max_researcher_iterations` limit (default 6)

#### `supervisor_tools`

Mirrors `debrief_tools` for the supervisor phase: executes parallel analyst subgraphs for any `ConductAnalysis` calls, or triggers `_generate_final_report` when the supervisor is done.

#### `_generate_final_report` (internal helper)

Synthesizes all analyst `notes` into a final Markdown report using the `final_report_model`. It includes retry logic for token-limit errors: if the context is too long, it progressively truncates the findings and retries up to 3 times.

### Analyst Subgraph

Each analyst is a minimal LangGraph subgraph:

```
START → data_analyst ⟲ (tool calls) → END
```

The `data_analyst` node is a ReAct-style loop that:

1. Binds the MCP tools (passed via state to avoid reconnecting)
2. Calls the research model with accumulated `analyst_messages`
3. Executes any tool calls against the MCP gateway (Redshift, Aurora DSQL, DynamoDB, Glue)
4. Loops back until there are no more tool calls or `max_react_tool_calls` (default 10) is reached
5. Returns `compressed_findings` (the last AI message text) to the parent graph

Multiple analyst subgraphs run concurrently via `asyncio.gather`:

```python
results = await asyncio.gather(*[
    run_analyst(tc["args"]["analysis_task"])
    for tc in allowed_calls
])
```

### State Schemas

| Schema | Used by | Key fields |
|---|---|---|
| `AgentInputState` | Graph entry | `messages`, `external_tools` |
| `AgentState` | Main graph | `messages`, `task_brief`, `notes` (append-only), `final_report`, `external_tools`, `supervisor_iterations`, `debrief_messages`, `supervisor_messages` |
| `AnalystState` | Analyst subgraph | `analyst_messages`, `tool_call_iterations`, `analysis_task`, `compressed_findings`, `external_tools` |

The `notes` field uses a custom `override_reducer` that supports both append (default) and override semantics:

```python
# Append (default)
notes: Annotated[list[str], override_reducer] = []

# Override (used to clear notes after report generation)
update={"notes": {"type": "override", "value": []}}
```

### Fake-Tool Pattern

The graph uses **fake tools** — Pydantic models registered as LangChain tools that are never actually invoked as external calls. Instead, the tool handler nodes (`debrief_tools`, `supervisor_tools`) intercept the tool call arguments and use them to control graph routing:

| Fake Tool | Produced by | Handled by | Effect |
|---|---|---|---|
| `ConductAnalysis` | `task_debrief`, `data_supervisor` | `debrief_tools`, `supervisor_tools` | Spawns analyst subgraphs |
| `AnalysisComplete` | `task_debrief`, `data_supervisor` | `debrief_tools`, `supervisor_tools` | Advances to next graph phase |
| `AnswerDirectly` | `task_debrief` | `debrief_tools` | Short-circuits to `END` |

This pattern avoids LangGraph's conditional edges for complex routing while keeping the model in control of the workflow.

### Prompt Caching Strategy

The agent uses Anthropic prompt caching throughout to reduce latency and token cost on long iterative conversations:

- **Schema prompt** (`task_debrief`): the full data registry schema is cached in the system message
- **Analyst conversation history** (`data_analyst`): `add_cache_point_to_last_message()` adds `cache_control: ephemeral` to the last Human or AI message before each model call, caching the growing conversation context

---

## Data Flow: End-to-End Request

```mermaid
sequenceDiagram
    participant U as User Browser
    participant FE as Frontend (FastAPI)
    participant Cog as Cognito
    participant AR as Agent Runtime
    participant GW as MCP Gateway
    participant MCP as MCP Server
    participant DB as AWS Database

    U->>FE: POST /api/chat {message, session_id}
    FE->>Cog: POST /oauth2/token (client_credentials)
    Cog-->>FE: access_token (JWT)

    FE->>AR: POST /runtimes/{arn}/invocations (SSE stream)
    Note over FE,AR: Authorization: Bearer {JWT}

    AR->>AR: data_agent.astream({messages})

    loop task_debrief → debrief_tools
        AR->>AR: Load schema from S3
        AR->>AR: Call research model → ConductAnalysis
        par parallel analysts
            AR->>GW: MCP tool call (e.g. execute_query)
            Note over AR,GW: Authorization: Bearer {MCP JWT from AgentCore identity}
            GW->>MCP: Forward tool call to runtime
            MCP->>DB: Run SQL / DynamoDB query
            DB-->>MCP: Query results
            MCP-->>GW: Tool response
            GW-->>AR: Tool response
        end
    end

    loop data_supervisor → supervisor_tools
        AR->>AR: Review notes, call more analysts if needed
    end

    AR->>AR: _generate_final_report
    AR-->>FE: SSE: {type: progress, node: ...} (repeated)
    AR-->>FE: SSE: {type: final_report, content: "..."}

    FE-->>U: ChatResponse {response, session_id}
    FE->>FE: Log interaction (background task)
```

**Token flow detail for MCP calls:** The agent runtime holds a workload identity in the AgentCore identity directory. When it calls the gateway, AgentCore exchanges this identity for a scoped Cognito JWT (`gateway:read` / `gateway:write`), which the gateway validates before forwarding the call to the MCP runtime.

---

## Frontend Layer

The frontend (`src/frontend/app.py`) is a FastAPI application that acts as a thin proxy between the browser and the AgentCore agent runtime.

**Key responsibilities:**

| Responsibility | Implementation |
|---|---|
| Serve the single-page chat UI | `GET /` → `index.html` |
| Proxy user messages to AgentCore | `POST /api/chat` → streams SSE from agent runtime |
| Manage Cognito token lifecycle | In-memory token cache with 60-second expiry buffer |
| Construct AgentCore runtime URL | Built from `agent_arn` in `config.json` |
| Log chat interactions | Background task writes JSONL trace files |

**Cognito token caching** (`get_auth_token`):

```python
_token_cache = {"access_token": None, "expires_at": 0.0}

def get_auth_token() -> str:
    if time.time() < _token_cache["expires_at"] - 60:
        return _token_cache["access_token"]
    # fetch fresh token from Cognito...
```

**AgentCore runtime URL construction:**

```python
def get_agent_url() -> str:
    agent_arn = config.get("agent_runtime.agent_arn", "")
    escaped = agent_arn.replace(":", "%3A").replace("/", "%2F")
    return f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{escaped}/invocations?qualifier=DEFAULT"
```

The frontend reads all connection details from `src/agent/config.json` via the `ConfigManager` class.


## Observability

All runtime components emit telemetry to AWS:

| Signal | Service | Configured by |
|---|---|---|
| Structured logs | Amazon CloudWatch Logs | All IAM roles include `logs:*` permissions |
| Distributed traces | AWS X-Ray | All roles include `xray:PutTraceSegments` / `xray:PutTelemetryRecords` |
| Metrics | Amazon CloudWatch Metrics | `cloudwatch:PutMetricData` scoped to `bedrock-agentcore` namespace |
| Chat interaction traces | Local JSONL files | `src/frontend/chat_logger.py` → `src/frontend/chat_logs/` |

The frontend logs each conversation as a JSONL trace (session ID, user prompt, final output, node trajectory) using a background task that does not block the HTTP response.


