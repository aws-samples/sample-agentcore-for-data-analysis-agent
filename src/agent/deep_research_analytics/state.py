"""Graph state definitions and data structures for the Data Agent."""

import operator
from typing import Annotated, Any, List, Optional

from langchain_core.messages import MessageLikeRepresentation
from langgraph.graph import MessagesState
from pydantic import BaseModel, Field
from typing_extensions import TypedDict


###################
# Structured Outputs
###################
class DataTaskBrief(BaseModel):
    """Data task brief for guiding analysis."""

    task_brief: str = Field(
        description="A data task brief that will be used to guide the analysis.",
    )
    service_mentioned: Optional[List[str]] = Field(
        default=None,
        description="List of AWS services explicitly mentioned by the user (e.g., 'Redshift', 'Aurora DSQL', 'S3 Tables', 'DynamoDB'). None if no specific service was mentioned.",
    )


class SupervisorDecision(BaseModel):
    """Supervisor's decision after reviewing analyst findings."""

    satisfied: bool = Field(
        description="Whether the analysis findings are sufficient to answer the user's question comprehensively.",
    )
    reasoning: str = Field(
        description="Brief explanation of why the analysis is or isn't sufficient.",
    )
    next_task: Optional[str] = Field(
        default=None,
        description="If not satisfied, the specific follow-up analysis task to assign. Should be actionable and specific.",
    )


class ConductAnalysis(BaseModel):
    """Schema for requesting data analysis (fake tool - intercepted by tool handler nodes)."""

    analysis_task: str = Field(
        description="A specific, actionable data analysis task. Should describe what data to query, explore, or analyze."
    )


class AnalysisComplete(BaseModel):
    """Signal that analysis phase is complete and ready to proceed."""

    summary: str = Field(
        description="Brief summary of what was analyzed and key findings."
    )


class AnswerDirectly(BaseModel):
    """Use when the task can be fully answered from metadata schema.
    Do NOT invoke analysts for simple metadata lookups like listing tables or describing schema."""

    answer: str = Field(
        description="The direct answer based on provided metadata schema"
    )
    reasoning: str = Field(
        description="Why this doesn't require actual data queries"
    )


###################
# State Definitions
###################

def override_reducer(current_value, new_value):
    """Reducer function that allows overriding values in state."""
    if isinstance(new_value, dict) and new_value.get("type") == "override":
        return new_value.get("value", new_value)
    else:
        return operator.add(current_value, new_value)


class AgentInputState(MessagesState):
    """InputState includes messages and optional external tools."""
    external_tools: Optional[List[Any]] = None


class AgentState(MessagesState):
    """Main agent state containing messages and analysis data."""

    task_brief: Optional[str]
    notes: Annotated[list[str], override_reducer] = []
    final_report: str
    external_tools: Optional[List[Any]] = None
    supervisor_iterations: int = 0
    debrief_messages: Optional[List[Any]] = None
    supervisor_messages: Optional[List[Any]] = None


class AnalystState(TypedDict):
    """State for individual data analysts conducting analysis."""

    analyst_messages: Annotated[list[MessageLikeRepresentation], operator.add]
    tool_call_iterations: int = 0
    analysis_task: str
    compressed_findings: str
    external_tools: Optional[List[Any]]
