# Adding a New Data Source

This guide walks you through every change required to wire a new AWS data source into the Data Explorer Agent — from writing the MCP server through CDK registration, schema scanning, and agent prompt updates.

---

## Overview

Each data source in this project follows the same four-layer integration pattern:

```mermaid
flowchart LR
    A[MCP Server\n FastMCP container] -->|registered as AgentCore runtime| B[AgentCore Gateway\n target]
    B -->|tool calls routed| C[Agent Graph\n data_analyst node]
    D[generate_data_registry.py\n scan function] -->|writes schema| E[data_registry.json\n on S3]
    E -->|loaded by SchemaLoader| C
    F[prompts.py\n service list] -->|names agent knows| C
```

To add a new data source you must complete **four steps**:

| Step | File(s) Changed | What It Does |
|------|-----------------|--------------|
| 1 | `src/mcp/<service>/` | Create the FastMCP container |
| 2 | `infra/stacks/agentcore_stack.py` | Register the runtime + gateway target |
| 3 | `src/generate_data_registry.py` | Scan and publish the schema |
| 4 | `src/agent/deep_research_analytics/prompts.py` | Tell the agent the service exists |

The remainder of this guide uses **S3 Tables** as a running example. Substitute your own service name throughout.

---

## Prerequisites

- You understand how the existing MCP servers work. Read the reference docs for [MCP Server: Redshift](../api/mcp-redshift.md) and [MCP Server: Aurora DSQL](../api/mcp-aurora-dsql.md) before starting.
- You have read the [Infrastructure: CDK Stack](../api/infrastructure.md) reference so you understand what each CDK construct does.
- Your service is accessible via an AWS SDK (boto3) using IAM role credentials — the AgentCore container uses its assigned role, not static keys.

---

## Step 1: Create the MCP Server

Every MCP server in this project follows an identical FastMCP pattern. Create a new directory at `src/mcp/<service>/` containing four files.

### Directory layout

```
src/mcp/s3_tables/
├── server.py         # FastMCP server — tools live here
├── Dockerfile        # Identical to every other MCP server
├── requirements.txt  # Python dependencies
└── consts.py         # Error strings, SQL snippets, constants (optional)
```

### `server.py` — FastMCP pattern

Create `server.py` for the new MCP server. See the Redshift MCP server or Aurora DSQL MCP server as examples. 

**Critical requirements:**

| Requirement | Why |
|-------------|-----|
| `host="0.0.0.0"` | Binds to all interfaces so AgentCore can reach the container |
| `stateless_http=True` | AgentCore uses streamable-HTTP; stateful connections are not supported |
| `mcp.run(transport="streamable-http")` | Must match the AgentCore protocol |
| `await ctx.error(...)` before raising | Sends structured error back to the calling agent |

### `Dockerfile`

Every MCP server uses an identical Dockerfile. Copy it verbatim:

```dockerfile
FROM --platform=linux/arm64 public.ecr.aws/docker/library/python:3.13-slim

WORKDIR /app
COPY . /app/

RUN pip install --no-cache-dir -r requirements.txt

RUN useradd -m -u 1000 bedrock_agentcore
USER bedrock_agentcore

EXPOSE 8080

CMD ["opentelemetry-instrument", "python", "-m", "server"]
```

Key points:
- `linux/arm64` — AgentCore runs on Graviton. The CDK stack also builds ARM64 images.
- User `bedrock_agentcore` (UID 1000) — do not change; this matches the runtime's expected container user.
- `opentelemetry-instrument` — wraps the server with AWS X-Ray/OTEL instrumentation. This requires `aws-lambda-powertools` in `requirements.txt`.
- `-m server` — Python executes `server.py` as a module (so `server.main()` is called).

### `requirements.txt`

Use the Redshift `requirements.txt` as a starting template and add your service-specific libraries:

```
loguru>=0.7.0
mcp[cli]>=1.23.0
pydantic>=2.10.6
boto3>=1.38.5
botocore>=1.38.5
generative-ai-toolkit
aiohttp>=3.11,<4.0
aws-lambda-powertools[tracer,validation,parser]>=3.10,<4.0
boto3>=1.37,<2.0
generative-ai-toolkit[all]>=0.9.0,<0.13.0
mcp>=1.8,<2.0
strands-agents-tools==0.2.16
strands-agents==1.17.0
uv
bedrock-agentcore==1.0.0
# ── Add your service-specific libraries below ────────────────────────────────
pyathena>=3.0          # example: for S3 Tables via Athena
```

The Aurora DSQL server adds `psycopg[binary]>=3.0` and `httpx>=0.27.0` for its PostgreSQL driver and HTTP proxying respectively. Add whatever your service needs.

---

## Step 2: Register in the CDK Stack

Open `infra/stacks/agentcore_stack.py`. You need to update **four** sections.

### 2a. Add to the `mcp_services` list

```python
# ── BEFORE ───────────────────────────────────────────────────────────────────
mcp_services = ["redshift", "aurora_dsql", "dynamodb", "glue_catalog"]

# ── AFTER ────────────────────────────────────────────────────────────────────
mcp_services = ["redshift", "aurora_dsql", "dynamodb", "glue_catalog", "s3_tables"]
```

This list drives both the IAM role creation loop and the gateway target loop — add to it and both are handled automatically.

### 2b. Add to the `mcp_runtime_names` dict

```python
# ── BEFORE ───────────────────────────────────────────────────────────────────
mcp_runtime_names = {
    "redshift": "mcp_server_redshift",
    "aurora_dsql": "mcp_server_aurora_dsql",
    "dynamodb": "mcp_server_dynamodb",
    "data_catalog": "mcp_server_glue_catalog",
}

# ── AFTER ────────────────────────────────────────────────────────────────────
mcp_runtime_names = {
    "redshift": "mcp_server_redshift",
    "aurora_dsql": "mcp_server_aurora_dsql",
    "dynamodb": "mcp_server_dynamodb",
    "data_catalog": "mcp_server_glue_catalog",
    "s3_tables": "mcp_server_s3_tables",   # ← new entry
}
```

The runtime name becomes the AgentCore runtime identifier — keep it consistent with your service key.

### 2c. Add service-specific IAM permissions

Inside the role-creation loop, add an `elif` branch for your service's required permissions. Look at how the existing services are handled:

```python
for service in mcp_services:
    role = self._create_mcp_runtime_role(service)
    mcp_roles[service] = role

    if service == "redshift":
        role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name("AmazonRedshiftFullAccess")
        )
    elif service == "aurora_dsql":
        role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name("AmazonAuroraDSQLReadOnlyAccess")
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="AuroraDSQLAgentCoreAccess",
                actions=[
                    "dsql:ListClusters", "dsql:ListStreams",
                    "dsql:GetCluster", "dsql:DbConnect", "dsql:DbConnectAdmin",
                ],
                resources=[
                    f"arn:aws:dsql:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:cluster/*",
                    f"arn:aws:dsql:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}:cluster*",
                ],
            )
        )
    elif service == "dynamodb":
        role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name("AmazonDynamoDBReadOnlyAccess")
        )
    elif service == "glue_catalog":
        role.add_to_policy(
            iam.PolicyStatement(
                sid="GlueDataPermissions",
                actions=[
                    "glue:GetDatabases", "glue:GetPartitions",
                    "glue:GetTable", "glue:GetTables", "glue:GetConnection"
                ],
                resources=["*"],
            )
        )
    # ── Add your branch here ─────────────────────────────────────────────────
    elif service == "s3_tables":
        role.add_to_policy(
            iam.PolicyStatement(
                sid="S3TablesAccess",
                actions=[
                    "s3tables:GetTableBucket",
                    "s3tables:ListTableBuckets",
                    "s3tables:ListNamespaces",
                    "s3tables:GetNamespace",
                    "s3tables:ListTables",
                    "s3tables:GetTable",
                ],
                resources=["*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="AthenaQueryAccess",
                actions=[
                    "athena:StartQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetQueryResults",
                    "athena:StopQueryExecution",
                ],
                resources=["*"],
            )
        )
```

The `_create_mcp_runtime_role()` helper always attaches the shared baseline policies (ECR image pull, CloudWatch Logs, X-Ray, Bedrock model invocation, AgentCore identity). Your `elif` branch only needs to add **service-specific** permissions on top of that baseline.

### 2d. Add environment variables

Add an entry to `mcp_env_vars` for any configuration your server reads from the environment:

```python
mcp_env_vars: dict[str, dict[str, str]] = {
    "redshift": {"AWS_REGION": "us-east-1"},
    "aurora_dsql": {
        "AWS_REGION": "us-east-1",
        "AURORA_DSQL_ENDPOINT": dot_env_vars.get("AURORA_DSQL_ENDPOINT", ""),
    },
    "dynamodb": {"AWS_REGION": "us-east-1"},
    "data_catalog": {"AWS_REGION": "us-east-1"},
    # ── Add your entry here ──────────────────────────────────────────────────
    "s3_tables": {
        "AWS_REGION": "us-east-1",
        "S3_TABLES_BUCKET": dot_env_vars.get("S3_TABLES_BUCKET", ""),
    },
}
```

Values sourced via `dot_env_vars.get(...)` come from the project's `.env` file — add the corresponding variable to `.env` (and `.env.example` for documentation purposes).

> **Gateway targets are auto-wired.** The loop at the bottom of `__init__` iterates over `mcp_services` to create one `ManageGatewayTarget` custom resource per service. Because you added `"s3_tables"` to `mcp_services`, no additional code is needed there.

---

## Step 3: Extend `generate_data_registry.py`

The registry scanner must produce a section for your new service so the agent has schema context. Add a scan function and call it in `main()`.

### Add a scan function

Follow the same pattern as the existing `scan_aurora_dsql()` and `scan_redshift()` functions. Each function returns a dictionary in one of two shapes depending on how deeply nested your metadata is:

```python
# ── Schema-level metadata (Aurora DSQL style) ─────────────────────────────
{
    "_meta": {"level": "schema"},
    "<schema_name>": {
        "<schema>.<table>": "col1(str), col2(int), col3(timestamp)"
    }
}

# ── Database-level metadata (Redshift style) ──────────────────────────────
{
    "_meta": {"level": "database"},
    "<database_name>": {
        "<schema>.<table>": "col1(str), col2(int)"
    }
}
```

Example for S3 Tables:

```python
def scan_s3_tables() -> dict:
    """Scan S3 Tables namespaces and return schema metadata."""
    bucket_name = os.environ.get("S3_TABLES_BUCKET", "")
    if not bucket_name:
        print("[S3Tables] Skipping — S3_TABLES_BUCKET not set")
        return {}

    print(f"[S3Tables] Scanning bucket '{bucket_name}'...")
    client = boto3.client("s3tables", region_name=REGION)

    try:
        namespaces_resp = client.list_namespaces(tableBucketARN=bucket_name)
    except Exception as e:
        print(f"[S3Tables] Skipping — could not list namespaces: {e}")
        return {}

    tables: dict[str, dict[str, list[str]]] = {}
    for ns in namespaces_resp.get("namespaces", []):
        ns_name = ns["namespace"][0]
        try:
            tables_resp = client.list_tables(
                tableBucketARN=bucket_name, namespace=ns_name
            )
        except Exception as e:
            print(f"[S3Tables] Skipping namespace '{ns_name}': {e}")
            continue

        for tbl in tables_resp.get("tables", []):
            table_name = tbl["name"]
            # NOTE: S3 Tables schema discovery depends on your query engine.
            # If using Athena, query information_schema.columns here.
            # For this example we record table names without column detail.
            key = f"{ns_name}.{table_name}"
            if ns_name not in tables:
                tables[ns_name] = {}
            tables[ns_name][key] = []  # populate with columns if available

    result = {"_meta": {"level": "schema"}}
    for ns_name, ns_tables in tables.items():
        result[ns_name] = {
            table: ", ".join(cols) if cols else "(schema unavailable)"
            for table, cols in ns_tables.items()
        }

    total = sum(len(t) for t in tables.values())
    print(f"[S3Tables] Found {total} tables across {len(tables)} namespaces")
    return result
```

### Add the type abbreviation mappings

The global `TYPE_MAP` dict drives the `map_type()` helper. Add any types your service returns that aren't already covered:

```python
TYPE_MAP = {
    # existing entries ...
    "string": "str",          # Iceberg / S3 Tables uses "string" not "character varying"
    "long": "int",
    "double": "float",
    "binary": "bytes",
    "struct": "struct",
    "list": "list",
    "map": "map",
}
```

### Call the function in `main()`

```python
async def main():
    registry = {}

    # Scan Aurora DSQL
    dsql_data = await scan_aurora_dsql()
    if dsql_data:
        registry["aurora_dsql"] = dsql_data

    # Scan Redshift
    redshift_data = scan_redshift()
    if redshift_data:
        registry["redshift"] = redshift_data

    # ── Add your scanner ──────────────────────────────────────────────────────
    s3_tables_data = scan_s3_tables()          # sync; use asyncio if needed
    if s3_tables_data:
        registry["s3_tables"] = s3_tables_data
    # ─────────────────────────────────────────────────────────────────────────

    if not registry:
        print("No data sources found. Check your environment variables and AWS credentials.")
        sys.exit(1)

    OUTPUT_PATH.write_text(json.dumps(registry, indent=2) + "\n")
    print(f"\nRegistry written to {OUTPUT_PATH} ({len(registry)} services)")
```

The key used in `registry["s3_tables"]` **must match** the service name the agent will see in tool names. See the naming convention note in Step 4.

After editing, run the scanner and upload the result:

```bash
S3_TABLES_BUCKET=arn:aws:s3tables:us-east-1:123456789012:bucket/my-bucket \
  uv run src/generate_data_registry.py

# Then upload to S3 (replace with your bucket name from config.json)
aws s3 cp src/data_registry.json s3://<your-agentcore-bucket>/data_registry.json
```

See [Data Registry: Schema Generation & Format](data-registry.md) for the full registry JSON schema and S3 upload details.

---

## Step 4: Update Agent Prompts

Two prompts in `src/agent/deep_research_analytics/prompts.py` enumerate the known data services. Update both so the agent knows your new source exists.

### 4a. `clarify_with_user_instructions`

This prompt controls when the agent asks the user for clarification. It lists the known services so the agent doesn't ask "which service do you mean?" when the user mentions a well-known one:

```python
# ── BEFORE ───────────────────────────────────────────────────────────────────
clarify_with_user_instructions = """You are a data agent, helping user answer data related
questions regarding the data assets saved in AWS storage services, including Redshift,
Aurora DSQL, S3 tables, DynamoDB, etc.
...
You already know the available data sources: Redshift, Aurora DSQL, S3 tables, DynamoDB.
...
"""

# ── AFTER (add your service to both sentences) ───────────────────────────────
clarify_with_user_instructions = """You are a data agent, helping user answer data related
questions regarding the data assets saved in AWS storage services, including Redshift,
Aurora DSQL, S3 tables, DynamoDB, S3 Tables, etc.
...
You already know the available data sources: Redshift, Aurora DSQL, S3 tables, DynamoDB,
S3 Tables.
...
"""
```

### 4b. `transform_messages_into_data_task_prompt`

This prompt is shown to the task-debrief node. It tells the supervisor which services to explore when the user doesn't specify one:

```python
# ── BEFORE ───────────────────────────────────────────────────────────────────
transform_messages_into_data_task_prompt = """You lead a data analysis team that analyzes
data in AWS services including 'Redshift', 'Aurora DSQL', 'DynamoDB', 'S3 Tables', etc.
...
If NO specific service is mentioned, then explore all of "Redshift", "Aurora", "S3 Tables",
"DynamoDB" and "Glue Data Catalog".
"""

# ── AFTER (add your service name to both locations) ──────────────────────────
transform_messages_into_data_task_prompt = """You lead a data analysis team that analyzes
data in AWS services including 'Redshift', 'Aurora DSQL', 'DynamoDB', 'S3 Tables', etc.
...
If NO specific service is mentioned, then explore all of "Redshift", "Aurora", "S3 Tables",
"DynamoDB", "Glue Data Catalog" and "S3 Tables".
"""
```

### Tool naming convention

The `data_analyst_system_prompt` contains this rule:

```python
data_analyst_system_prompt = """You are a data analyst. Execute the task using the
available tools.

<rules>
- Use ONLY tools matching the target service in your task
  (e.g., redshift___ for Redshift)
...
"""
```

The agent matches tool names by prefix. The AgentCore gateway names tools as `<service>___<tool_name>` where `<service>` is the **gateway target name** from the CDK stack. In Step 2a you added `"s3_tables"` to `mcp_services`, and the gateway target loop creates a target with `TargetName: service.replace("_", "-")` → `s3-tables`. Check whether the gateway prefixes with hyphens or underscores in your version and ensure the prompt rule matches.

If necessary, add an explicit hint to `data_analyst_system_prompt`:

```python
data_analyst_system_prompt = """You are a data analyst. Execute the task using the
available tools.

<rules>
- Use ONLY tools matching the target service in your task
  (e.g., redshift___ for Redshift, aurora_dsql___ for Aurora DSQL,
         s3_tables___ for S3 Tables)
...
"""
```

---

## End-to-End Checklist

Use this checklist after completing all four steps:

### Build and test locally

```bash
# Build the Docker image
docker build --platform linux/arm64 \
  -t s3-tables-mcp-server \
  src/mcp/s3_tables/

# Run it locally with your environment variables
docker run --rm -p 8080:8080 \
  -e AWS_REGION=us-east-1 \
  -e S3_TABLES_BUCKET=arn:aws:s3tables:us-east-1:123456789012:bucket/my-bucket \
  -e AWS_ACCESS_KEY_ID="$AWS_ACCESS_KEY_ID" \
  -e AWS_SECRET_ACCESS_KEY="$AWS_SECRET_ACCESS_KEY" \
  -e AWS_SESSION_TOKEN="$AWS_SESSION_TOKEN" \
  s3-tables-mcp-server

# In another terminal — verify the tool list is served
curl http://localhost:8080/mcp/tools/list
```

### Deploy to AWS

Follow the [Deployment Guide](deployment.md). Because the CDK stack changes include new Docker images, you need a full CDK deploy:

```bash
cd infra

# Phase 1: deploy infrastructure without agent runtime
cdk deploy --context deploy_agent=false

# Phase 2: generate config.json
python generate_config.py

# Phase 3: deploy agent runtime (picks up new MCP runtime URLs)
cdk deploy --context deploy_agent=true

# Phase 4: update config
python generate_config.py
```

### Generate and upload the registry

```bash
# Set your new environment variable
echo "S3_TABLES_BUCKET=arn:aws:s3tables:..." >> .env

uv run src/generate_data_registry.py

# Upload
BUCKET=$(jq -r '.s3_bucket' src/agent/config.json)
aws s3 cp src/data_registry.json "s3://${BUCKET}/data_registry.json"
```

### Verify agent recognition

Start the frontend and ask the agent a question that targets your new service:

```
"What tables are available in S3 Tables?"
"Describe the schema of my S3 Tables data"
"How many rows are in the orders namespace?"
```

The agent should route tool calls to your new MCP server without being told which service to use.

---

## Troubleshooting

| Symptom | Likely Cause | Fix |
|---------|--------------|-----|
| Docker build fails on ARM64 | Missing ARM64 wheels for a dependency | Pin to a version with ARM64 wheels or add `--build-arg BUILDPLATFORM=linux/amd64` for local testing only |
| Container exits immediately | Missing required env var in `main()` | Check CloudWatch Logs for the runtime; ensure `mcp_env_vars` has all variables |
| Agent doesn't call new tools | Service not in prompt lists | Verify Step 4 changes are deployed |
| Agent calls tools with wrong prefix | Tool naming mismatch | Check gateway target name vs. prompt convention |
| Registry scan returns empty | Env var missing at scan time | Set the env var in `.env` and re-run `generate_data_registry.py` |
| IAM `AccessDenied` in container logs | Missing permissions in CDK role | Add the missing action to the `elif service == "<your_service>"` block and redeploy |

For CloudWatch log access, all MCP runtime logs are written to the log group configured by the `CloudWatchLogs` policy in `_create_mcp_runtime_role()`.

