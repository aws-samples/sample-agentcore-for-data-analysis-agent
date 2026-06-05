# Data Explorer Agent

## Introduction

Enterprises struggle to extract timely, actionable insights from their data. Sales teams want to run ad-hoc analysis to validate strategies but lack the technical skills. Data and analytics teams are perpetually short-staffed and lack visibility across data sources. This results in slow time-to-insight and a perpetually overloaded data team.

This repo is a deep research data analysis agent that closes that gap. It auto-discovers available data sources, and handles complex, multi-step analyses end-to-end — without human hand-holding at each step.

Unlike traditional text-to-SQL approaches, the agent iteratively evaluates its own outputs, adapts its strategy, and loops until it reaches a reliable answer. It is deployed on AWS AgentCore and follows a modular architecture, making it straightforward to plug in the data sources your organization already uses.

## Demo

The demo below shows the agent tackling a complex, open-ended business question: build a fund sales strategy targeting a specific client. Starting from nothing but that prompt, it plans its approach, queries across multiple data sources, and returns a comprehensive, actionable report.

![Demo](images/demo.gif)



## Prerequisites

Before you begin, ensure you have the following installed and configured:

| Prerequisite | Notes |
|---|---|
| [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) | Configured with credentials for your target account |
| Python |  3.13.x is enforced by `pyproject.toml` |
| [uv](https://docs.astral.sh/uv/) | Dependency manager; install instructions below |
| [Docker](https://www.docker.com/) | Required only for CDK deployment, not for local development |
| AWS Account | With Amazon Bedrock model access enabled in your target region |
| At least one supported database | Redshift (serverless), Aurora DSQL, DynamoDB, or Glue Data Catalog |
| S3 bucket | Pre-created bucket to host `data_registry.json` |
| Bedrock Models | The agent uses `global.anthropic.claude-opus-4-6-v1` for task planning, orchestration, and debriefing, and it uses a smaller model `moonshotai.kimi-k2.5` for analytics tool calling. Please see [developer guide][docs/guides/configuration-preference.md] for more details. |

---


## Quick start
⚠️ Please see [docs/index.md](docs/index.md) for detailed documentation. 

### 1. Install uv

[uv](https://docs.astral.sh/uv/) is used to manage Python dependencies.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### 2. Configure environment

The following environment variables are needed: 

| Variable | Description |
|----------|-------------|
| `AWS_ACCOUNT_ID` | Your AWS account ID |
| `AWS_REGION` | Target deployment region (default: `us-west-2`) |
| `AURORA_DSQL_ENDPOINT` | [Optional] Aurora DSQL cluster endpoint (if Aurora DSQL is used as a data source) |
| `SCHEMA_BUCKET` | S3 bucket name for the schema registry |


Copy the example environment file and fill in your values:

```bash
cp .env.example .env
# Edit .env with your AWS account ID, database endpoints, etc.
set -a && source .env && set +a 
```

### 3. Install Dependencies

The root `pyproject.toml` defines the combined frontend + agent dependencies for local development. Run:

```bash
uv sync
```

### 4. Generate data registry

Scan your Aurora DSQL and Redshift databases to build a schema registry that the agent uses to understand your data:

```bash
uv run src/generate_data_registry.py
```

This creates `src/data_registry.json` with table and column metadata. The deployment script uploads it to S3 for the agent to reference at runtime.

Note that this step generates a simple data schema file that helps the agent orient itself within your databases. If you want to build a full ontology layer for the agent to better understand your data landscape, see [this repo](https://github.com/aws-samples/sample-semantic-layer-structured/).

### 5. Deploy infrastructure

Run the deployment script from the project root. This provisions Cognito authentication, AgentCore runtime, MCP servers, an API gateway, and deploys the agent.

```bash
cd infra
./deploy.sh --profile your-profile --region your-region
```

Deployment details are written to `src/agent/config.json`.


### 6. Launch the UI Locally 

```bash
cd src
uv run uvicorn frontend.app:app --reload --port 8501
```

Then open [http://localhost:8501](http://localhost:8501) in your browser.


## Infrastructure Architecture

![Infrastructure Architecture](images/architecture.png)

Infrastructure is managed as CDK (Python) in `infra/`. The deployment creates the following components:

- **Cognito User Pool** — OAuth2 authentication for the AgentCore gateway
- **AgentCore Runtime** — Hosts the deep research multi-agent graph
- **MCP Gateway** — Routes agent tool calls to the appropriate MCP servers
- **MCP Servers** — One per data source (Redshift, Aurora DSQL, DynamoDB, Glue Data Catalog), each with RBAC-scoped access to the underlying database
- **Observability** — CloudWatch-based tracing and logging

Please see [docs/architecture.md](docs/architecture.md) for detailed documentation. 


## Agent Architecture

Please see [docs/guides/agent-graph.md](docs/guides/agent-graph.md) for detailed agent documentation. The high level agent architecture is: 

<img src="images/agent_graph.png" alt="Agent Architecture" width="327">



The agent is built as a multi-agent graph using [LangGraph](https://langchain-ai.github.io/langgraph/). It follows a deep research pattern where a supervisor coordinates multiple analyst sub-agents to answer complex data questions.

1. **Task Debrief & Analysis** — Receives the user's question and breaks it down into specific analysis tasks. It loads the data schema to understand what tables and columns are available.

2. **Analysis Supervisor** — Reviews the findings from analysts. If the results are incomplete or raise follow-up questions, the supervisor requests additional analysis — looping back until the question is fully answered.

3. **Analyst Team** — Multiple analyst sub-agents run in parallel. Each analyst iteratively queries databases through MCP tools, inspects results, and refines its approach until it reaches a conclusion.

4. **Final Report** — Once the supervisor is satisfied, all findings are synthesized into a comprehensive report returned to the user.




## License

This project is licensed under the MIT-0 License. See [LICENSE](LICENSE).
