# Data Analysis Agent — Documentation


## Developer Guide

- [Developer Setup](guides/developer-setup.md) — Step-by-step guide: installing uv, configuring `.env`, generating the data registry, launching the frontend, and running the test suite.

- [Configuration Reference](guides/configuration-reference.md) — Complete reference for all runtime `Configuration` parameters: model selection, concurrency limits, token budgets, AWS region, MCP connectivity, and environment variable overrides.

- The Semantic Information of Data Landscape: Data Registry - `generate_data_registry.py` scans your databases and writes a `data_registry.json` schema file, which is uploaded to S3. At runtime, the agent reads this file to understand your data landscape. The file format is flexible — you can structure it however suits your schema, as long as it captures the table and column metadata the agent needs to orient itself.

- [Adding a New Data Source](guides/adding-data-source.md) — Step-by-step guide for wiring a new database connector: FastMCP server, CDK IAM role and runtime registration, registry scanner function, and agent prompt updates.

- [Agent Graph: Nodes, State & Configuration](guides/agent-graph.md) — LangGraph node functions, state schemas (`AgentState`, `AnalystState`), structured tool types (`ConductAnalysis`, `AnalysisComplete`, `AnswerDirectly`), and the full `Configuration` field reference.

## Architecture

- [Architecture Overview](architecture.md) — System design, component relationships, and data flow from user query to final report

