"""Configuration management for the Data Agent system."""

import os
from enum import Enum
from typing import Any, List, Optional

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field


class SearchAPI(Enum):
    """Enumeration of available search API providers (legacy, not used)."""

    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    TAVILY = "tavily"
    NONE = "none"


class MCPConfig(BaseModel):
    """Configuration for Model Context Protocol (MCP) servers."""

    url: Optional[str] = Field(
        default=None,
        optional=True,
    )
    """The URL of the MCP server"""
    tools: Optional[List[str]] = Field(
        default=None,
        optional=True,
    )
    """The tools to make available to the LLM"""
    auth_required: Optional[bool] = Field(
        default=False,
        optional=True,
    )
    """Whether the MCP server requires authentication"""


class Configuration(BaseModel):
    """Main configuration class for the Data Agent.

    The Data Agent helps organizations:
    - Explore existing data across multiple platforms (AWS, Databricks, Snowflake, etc.)
    - Investigate data issues and trace data lineage
    - Optimize data latency and cost against SLAs
    - Review data compliance and security posture
    - Make recommendations for data products and ML models
    """

    # General Configuration
    max_structured_output_retries: int = Field(
        default=3,
        metadata={
            "x_oap_ui_config": {
                "type": "number",
                "default": 3,
                "min": 1,
                "max": 10,
                "description": "Maximum number of retries for structured output calls from models"
            }
        }
    )
    allow_clarification: bool = Field(
        default=True,
        metadata={
            "x_oap_ui_config": {
                "type": "boolean",
                "default": True,
                "description": "Whether to allow the agent to ask the user clarifying questions before starting analysis"
            }
        }
    )
    max_concurrent_research_units: int = Field(
        default=5,
        metadata={
            "x_oap_ui_config": {
                "type": "slider",
                "default": 5,
                "min": 1,
                "max": 20,
                "step": 1,
                "description": "Maximum number of analysis units to run concurrently. This allows the supervisor to use multiple sub-agents for parallel data analysis. Note: with more concurrency, you may run into rate limits."
            }
        }
    )
    # Analysis Configuration (legacy search_api kept for compatibility)
    search_api: SearchAPI = Field(
        default=SearchAPI.NONE,
        metadata={
            "x_oap_ui_config": {
                "type": "select",
                "default": "None",
                "description": "Legacy search API setting (not used in data agent mode)",
                "options": [
                    {"label": "None", "value": SearchAPI.NONE.value}
                ]
            }
        }
    )
    max_researcher_iterations: int = Field(
        default=6,
        metadata={
            "x_oap_ui_config": {
                "type": "slider",
                "default": 6,
                "min": 1,
                "max": 10,
                "step": 1,
                "description": "Maximum number of analysis iterations for the Data Supervisor. This is the number of times the supervisor will reflect on findings and delegate follow-up tasks."
            }
        }
    )
    max_react_tool_calls: int = Field(
        default=10,
        metadata={
            "x_oap_ui_config": {
                "type": "slider",
                "default": 10,
                "min": 1,
                "max": 30,
                "step": 1,
                "description": "Maximum number of tool calling iterations to make in a single analyst step."
            }
        }
    )
    # Model Configuration
    summarization_model: str = Field(
        default="bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0",
        metadata={
            "x_oap_ui_config": {
                "type": "text",
                "default": "bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0",
                "description": "Model for summarizing data analysis results"
            }
        }
    )
    summarization_model_max_tokens: int = Field(
        default=8192,
        metadata={
            "x_oap_ui_config": {
                "type": "number",
                "default": 8192,
                "description": "Maximum output tokens for summarization model"
            }
        }
    )
    max_content_length: int = Field(
        default=50000,
        metadata={
            "x_oap_ui_config": {
                "type": "number",
                "default": 50000,
                "min": 1000,
                "max": 200000,
                "description": "Maximum character length for content before summarization"
            }
        }
    )
    research_model: str = Field(
        default="bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0",
        metadata={
            "x_oap_ui_config": {
                "type": "text",
                "default": "bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0",
                "description": "Model for conducting data analysis tasks (used by supervisor and analysts)"
            }
        }
    )
    research_model_max_tokens: int = Field(
        default=10000,
        metadata={
            "x_oap_ui_config": {
                "type": "number",
                "default": 10000,
                "description": "Maximum output tokens for analysis model"
            }
        }
    )
    compression_model: str = Field(
        default="bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0",
        metadata={
            "x_oap_ui_config": {
                "type": "text",
                "default": "bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0",
                "description": "Model for compressing analysis findings from sub-agents"
            }
        }
    )
    compression_model_max_tokens: int = Field(
        default=8192,
        metadata={
            "x_oap_ui_config": {
                "type": "number",
                "default": 8192,
                "description": "Maximum output tokens for compression model"
            }
        }
    )
    final_report_model: str = Field(
        default="bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0",
        metadata={
            "x_oap_ui_config": {
                "type": "text",
                "default": "bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0",
                "description": "Model for writing the final report from all analysis findings"
            }
        }
    )
    final_report_model_max_tokens: int = Field(
        default=10000,
        metadata={
            "x_oap_ui_config": {
                "type": "number",
                "default": 10000,
                "description": "Maximum output tokens for final report model"
            }
        }
    )
    # AWS Configuration
    aws_region: str = Field(
        default="us-east-1",
        metadata={
            "x_oap_ui_config": {
                "type": "select",
                "default": "us-east-1",
                "description": "AWS region for Bedrock models",
                "options": [
                    {"label": "US East (N. Virginia)", "value": "us-east-1"},
                    {"label": "US West (Oregon)", "value": "us-west-2"},
                    {"label": "Asia Pacific (Singapore)", "value": "ap-southeast-1"},
                    {"label": "Europe (Frankfurt)", "value": "eu-central-1"},
                ]
            }
        }
    )
    # MCP server configuration
    mcp_config: Optional[MCPConfig] = Field(
        default=None,
        optional=True,
        metadata={
            "x_oap_ui_config": {
                "type": "mcp",
                "description": "MCP server configuration for connecting to data tools"
            }
        }
    )
    mcp_prompt: Optional[str] = Field(
        default=None,
        optional=True,
        metadata={
            "x_oap_ui_config": {
                "type": "text",
                "description": "Additional instructions for the Agent regarding available MCP tools (database connectors, query tools, etc.)"
            }
        }
    )


    @classmethod
    def from_runnable_config(
        cls, config: Optional[RunnableConfig] = None
    ) -> "Configuration":
        """Create a Configuration instance from a RunnableConfig."""
        configurable = config.get("configurable", {}) if config else {}
        field_names = list(cls.model_fields.keys())
        values: dict[str, Any] = {
            field_name: os.environ.get(field_name.upper(), configurable.get(field_name))
            for field_name in field_names
        }
        return cls(**{k: v for k, v in values.items() if v is not None})

    class Config:
        """Pydantic configuration."""

        arbitrary_types_allowed = True
