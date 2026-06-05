"""Main LangGraph implementation for the Data Agent.

This module implements a multi-agent data analysis system that can:
- Explore existing data across multiple platforms (AWS, Databricks, Snowflake, etc.)
- Investigate data issues and trace data lineage
- Optimize data latency and cost against SLAs
- Review data compliance and security posture
- Make recommendations for data products and ML models
"""

import asyncio
import json
import logging
import os
from typing import Literal

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
from langchain_aws import ChatBedrockConverse, ChatAnthropicBedrock
# from langchain_aws.chat_models.anthropic import 
from langchain.chat_models import init_chat_model
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
    filter_messages,
    get_buffer_string,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
# from langgraph.prebuilt import create_react_agent  # No longer used - using manual tool binding
from langgraph.types import Command

from deep_research_analytics.configuration import (
    Configuration,
)
from deep_research_analytics.prompts import (
    data_analyst_system_prompt,
    lead_data_supervisor_prompt,
    transform_messages_into_data_task_prompt,
)
from deep_research_analytics.state import (
    AgentInputState,
    AgentState,
    AnalystState,
    AnalysisComplete,
    AnswerDirectly,
    ConductAnalysis,
    DataTaskBrief,
    SupervisorDecision,
)
from deep_research_analytics.utils import (
    extract_text_from_content,
    get_api_key_for_model,
    get_bedrock_kwargs,
    get_model_token_limit,
    get_today_str,
    is_token_limit_exceeded,
    load_mcp_tools,
)
# Initialize a configurable model that we will use throughout the agent
print("[MODULE_INIT] Initializing ChatBedrockConverse...")
# configurable_model = ChatBedrockConverse(
#     model_id="global.anthropic.claude-opus-4-6-v1",
#     region_name=os.getenv('AWS_REGION', 'us-west-2'),
#     max_tokens=10000,
#     additional_model_request_fields={
#         "thinking": {"type": "enabled", "budget_tokens": 5000},
#     },
# )

configurable_model = ChatAnthropicBedrock(
    model_name="global.anthropic.claude-opus-4-6-v1",
    region_name=os.getenv('AWS_REGION', 'us-west-2'),
    max_tokens=10000,
    thinking={"type": "adaptive"},
)

configurable_model_t2s = ChatBedrockConverse(
    model_id="moonshotai.kimi-k2.5",
    region_name=os.getenv('AWS_REGION', 'us-west-2'),
    max_tokens=10000,
)
print("[MODULE_INIT] ChatBedrockConverse initialized")

async def task_debrief(state: AgentState, config: RunnableConfig) -> Command[Literal["debrief_tools"]]:
    """Transform user messages into task brief and request initial analyses.

    This function invoke LLM to break down the task based on user's general ask. 
    Routes to debrief_tools to execute analyst subgraphs in parallel

    Args:
        state: Current agent state containing user messages
        config: Runtime configuration with model settings

    Returns:
        Command to proceed to debrief_tools
    """
    logger.info("=" * 50)
    logger.info("NODE: task_debrief - STARTED")
    logger.info(f"Messages count: {len(state.get('messages', []))}")
    logger.info("=" * 50)

    configurable = Configuration.from_runnable_config(config)
    model_config = {
        "model": configurable.research_model,
        "max_tokens": configurable.research_model_max_tokens,
        "api_key": get_api_key_for_model(configurable.research_model, config),
        "tags": ["langsmith:nostream"],
        **get_bedrock_kwargs(configurable.research_model, config)
    }

    # Load MCP tools once for all analysts
    external_tools = state.get("external_tools")
    if not external_tools:
        logger.info("NODE: task_debrief - Loading MCP tools...")
        external_tools = await load_mcp_tools()
        logger.info(f"NODE: task_debrief - Loaded {len(external_tools)} tools")
        logger.info(f"NODE: task_debrief - Tool names: {[tool.name for tool in external_tools]}")

    # Bind fake tools: ConductAnalysis and AnswerDirectly
    debrief_tools = [ConductAnalysis, AnswerDirectly]
    debrief_model = (
        configurable_model
        .bind_tools(debrief_tools)
        .with_config(model_config)
    )

    # Get or initialize debrief messages
    debrief_messages = state.get("debrief_messages")
    if not debrief_messages:
        user_messages = get_buffer_string(state.get("messages", []))

        # Load schema dynamically from S3 - include column names
        logger.info("NODE: task_debrief - Loading schema from S3...")
        from deep_research_analytics.schema_loader import get_all_services_full_schema
        schema_info = get_all_services_full_schema()
        logger.info(f"NODE: task_debrief - Schema loaded successfully ({len(schema_info)} chars)")
        prompt_with_schema = transform_messages_into_data_task_prompt.format(schema_info=schema_info)
        logger.info(f"NODE: task_debrief - Schema info passed to prompt:\n{prompt_with_schema[:500]}...")
        
        system_prompt = f"""You are a data task coordinator.

{prompt_with_schema}

User Request:
{user_messages}
"""
        cached_system_message = SystemMessage(
            content=[
                {"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}
            ]
        )
        debrief_messages = [
            cached_system_message,
            HumanMessage(content="Analyze this request. Use AnswerDirectly if answerable from schema metadata, or ConductAnalysis for tasks requiring actual data queries.")
        ]

    response = await debrief_model.ainvoke(debrief_messages)

    logger.info("NODE: task_debrief - Model response received")
    logger.info(f"Tool calls: {len(response.tool_calls) if response.tool_calls else 0}")
    logger.info("=" * 50)

    return Command(
        goto="debrief_tools",
        update={
            "debrief_messages": debrief_messages + [response],
            "external_tools": external_tools
        }
    )


async def debrief_tools(state: AgentState, config: RunnableConfig) -> Command[Literal["task_debrief", "data_supervisor", "__end__"]]:
    """Execute tools called by task_debrief, including parallel analyst invocation.

    This node:
    1. Checks for AnswerDirectly (short-circuit to END)
    2. Checks for exit conditions (no tool calls or AnalysisComplete)
    3. Extracts ConductAnalysis tool calls
    4. Executes analyst subgraphs in parallel via asyncio.gather
    5. Returns tool messages to task_debrief or proceeds to data_supervisor

    Args:
        state: Current agent state with debrief_messages and external_tools
        config: Runtime configuration

    Returns:
        Command to END (AnswerDirectly), loop back to task_debrief, or proceed to data_supervisor
    """
    logger.info("=" * 50)
    logger.info("NODE: debrief_tools - STARTED")

    configurable = Configuration.from_runnable_config(config)
    debrief_messages = state.get("debrief_messages", [])
    external_tools = state.get("external_tools")
    most_recent_message = debrief_messages[-1]

    # Check for AnswerDirectly (short-circuit path - skip analysts entirely)
    answer_directly_call = next(
        (tc for tc in (most_recent_message.tool_calls or []) if tc["name"] == "AnswerDirectly"),
        None
    )

    if answer_directly_call:
        answer = answer_directly_call["args"].get("answer", "")
        reasoning = answer_directly_call["args"].get("reasoning", "")
        logger.info(f"NODE: debrief_tools - AnswerDirectly called, short-circuiting to END")
        logger.info(f"Reasoning: {reasoning}")
        logger.info("=" * 50)
        return Command(
            goto=END,
            update={
                "messages": [AIMessage(content=answer)],
                "final_report": answer,
            }
        )

    # Check exit conditions
    no_tool_calls = not most_recent_message.tool_calls
    analysis_complete = any(
        tc["name"] == "AnalysisComplete"
        for tc in (most_recent_message.tool_calls or [])
    )

    if no_tool_calls or analysis_complete:
        # Extract task_brief from AnalysisComplete summary
        task_brief = ""
        if analysis_complete:
            for tc in most_recent_message.tool_calls:
                if tc["name"] == "AnalysisComplete":
                    task_brief = tc["args"].get("summary", "")
                    break

        logger.info(f"NODE: debrief_tools - Analysis complete, proceeding to supervisor")
        logger.info("=" * 50)

        return Command(
            goto="data_supervisor",
            update={"task_brief": task_brief}
        )

    # Extract ConductAnalysis tool calls
    analysis_calls = [
        tc for tc in most_recent_message.tool_calls
        if tc["name"] == "ConductAnalysis"
    ]

    logger.info(f"NODE: debrief_tools - Found {len(analysis_calls)} ConductAnalysis calls")

    tool_messages = []
    notes = []

    if analysis_calls:
        # Limit concurrent analysts
        max_concurrent = configurable.max_concurrent_research_units
        allowed_calls = analysis_calls[:max_concurrent]
        overflow_calls = analysis_calls[max_concurrent:]

        logger.info(f"NODE: debrief_tools - Running {len(allowed_calls)} analysts in parallel")

        # Execute analysts in parallel
        async def run_analyst(task: str) -> str:
            result = await analyst_subgraph.ainvoke({
                "analyst_messages": [HumanMessage(content=task)],
                "analysis_task": task,
                "external_tools": external_tools,
            }, config)
            return result.get("compressed_findings", "No findings")

        analysis_tasks = [
            run_analyst(tc["args"]["analysis_task"])
            for tc in allowed_calls
        ]
        results = await asyncio.gather(*analysis_tasks)

        # Create tool messages with results
        for result, tc in zip(results, allowed_calls):
            tool_messages.append(ToolMessage(
                content=result,
                name=tc["name"],
                tool_call_id=tc["id"]
            ))
            if result and result != "No findings":
                notes.append(result)

        # Handle overflow with error messages
        for tc in overflow_calls:
            tool_messages.append(ToolMessage(
                content=f"Error: Exceeded max concurrent analysts ({max_concurrent}). Try again with fewer tasks.",
                name=tc["name"],
                tool_call_id=tc["id"]
            ))

        logger.info(f"NODE: debrief_tools - Completed, {len(notes)} findings collected")

    logger.info("=" * 50)

    # Append tool messages to full conversation history (model needs to see its previous response)
    return Command(
        goto="task_debrief",
        update={
            "debrief_messages": debrief_messages + tool_messages,
            "notes": notes
        }
    )


def add_cache_point_to_last_message(messages: list) -> list:
    """Add a cache point to the last Human or AI message in the list.

    This caches the accumulated conversation history, not individual tool results.
    Skips ToolMessages since they should not be cached individually.

    Args:
        messages: List of messages (can include dicts, HumanMessage, AIMessage, ToolMessage)

    Returns:
        New list with cache point added to the last Human/AI message
    """
    if not messages:
        return messages

    # Find the last Human or AI message (skip Tool messages and dict system messages)
    target_index = -1
    for i in range(len(messages) - 1, -1, -1):
        msg = messages[i]
        if isinstance(msg, dict):
            continue
        if isinstance(msg, ToolMessage):
            continue
        if isinstance(msg, (HumanMessage, AIMessage)):
            target_index = i
            break

    if target_index == -1:
        return messages

    target_message = messages[target_index]

    # Check if cache point already exists
    if isinstance(target_message.content, list):
        has_cache_point = any(
            isinstance(item, dict) and "cache_control" in item
            for item in target_message.content
        )
        if has_cache_point:
            return messages

    # Create new content with cache control on the last content block
    if isinstance(target_message.content, list):
        new_content = list(target_message.content)
        if new_content and isinstance(new_content[-1], dict):
            new_content[-1] = {**new_content[-1], "cache_control": {"type": "ephemeral"}}
        else:
            new_content.append({"type": "text", "text": "", "cache_control": {"type": "ephemeral"}})
    elif isinstance(target_message.content, str):
        new_content = [
            {"type": "text", "text": target_message.content, "cache_control": {"type": "ephemeral"}}
        ]
    else:
        return messages

    # Create NEW message with cache point (preserve all attributes)
    if isinstance(target_message, HumanMessage):
        new_message = HumanMessage(
            content=new_content,
            **{k: v for k, v in target_message.dict().items() if k not in {"content", "type"}}
        )
    elif isinstance(target_message, AIMessage):
        new_message = AIMessage(
            content=new_content,
            **{k: v for k, v in target_message.dict().items() if k not in {"content", "type"}}
        )
    else:
        return messages

    return messages[:target_index] + [new_message] + messages[target_index + 1:]


async def data_analyst(state: AnalystState, config: RunnableConfig) -> Command[Literal["data_analyst", "__end__"]]:
    """Data analyst that calls model with bound MCP tools and executes tool calls.

    This merged analyst loads MCP tools once, calls the model, executes any tool calls,
    and loops until no more tool calls or iteration limit is reached.

    Args:
        state: Current analyst state with messages and task context
        config: Runtime configuration with model settings and tool availability

    Returns:
        Command to either loop back for more tool calls or end
    """
    logger.info("=" * 50)
    logger.info("NODE: data_analyst - STARTED")

    configurable = Configuration.from_runnable_config(config)
    analyst_messages = state.get("analyst_messages", [])
    tool_call_iterations = state.get("tool_call_iterations", 0)

    logger.info(f"Analyst messages count: {len(analyst_messages)}")
    logger.info(f"Tool call iterations: {tool_call_iterations}")
    logger.info("=" * 50)

    # Check iteration limit before processing
    if tool_call_iterations >= configurable.max_react_tool_calls:
        logger.info("NODE: data_analyst - EXITING (exceeded iterations)")
        # Extract findings from accumulated messages
        last_ai_msg = next((m for m in reversed(analyst_messages) if hasattr(m, 'content') and not hasattr(m, 'tool_call_id')), None)
        # Handle both string and list content formats (Bedrock can return list of content blocks)
        if last_ai_msg:
            findings = extract_text_from_content(last_ai_msg.content)
        else:
            findings = "Analysis incomplete - iteration limit reached"
        return Command(
            goto=END,
            update={"compressed_findings": findings}
        )

    # Use cached MCP tools from state to avoid creating multiple connections
    # Only load if not passed through state (fallback for backwards compatibility)
    mcp_tools = state.get("external_tools")
    if not mcp_tools:
        logger.info("NODE: data_analyst - Loading MCP tools (not cached)")
        mcp_tools = await load_mcp_tools()
    tools_by_name = {tool.name: tool for tool in mcp_tools}

    # Configure the model with bound tools
    model_config = {
        "model": configurable.research_model,
        "max_tokens": configurable.research_model_max_tokens,
        "api_key": get_api_key_for_model(configurable.research_model, config),
        "tags": ["langsmith:nostream"],
        **get_bedrock_kwargs(configurable.research_model, config)
    }

    model_with_tools = (
        configurable_model_t2s
        .bind_tools(mcp_tools)
        .with_config(model_config)
    )

    # Build messages with system prompt and cache point for prompt caching
    system_msg_with_cache = {
        "role": "user",
        "content": [
            {"type": "text", "text": data_analyst_system_prompt, "cache_control": {"type": "ephemeral"}}
        ]
    }
    messages = [system_msg_with_cache] + analyst_messages

    # Add cache point to the last Human/AI message (caches accumulated conversation)
    messages = add_cache_point_to_last_message(messages)

    # Call the model
    response = await model_with_tools.ainvoke(messages)

    logger.info(f"NODE: data_analyst - Model response received")
    tool_calls = response.tool_calls if response.tool_calls else []
    logger.info(f"Tool calls: {len(tool_calls)}")

    # If no tool calls, we're done - extract findings from response
    if not tool_calls:
        logger.info("NODE: data_analyst - No tool calls, EXITING")
        # Use the AI response content as the compressed findings
        if hasattr(response, 'content'):
            findings = extract_text_from_content(response.content)
        else:
            findings = str(response)
        return Command(
            goto=END,
            update={
                "analyst_messages": [response],
                "compressed_findings": findings
            }
        )

    # Execute tool calls
    logger.info("NODE: data_analyst - Executing tool calls")
    tool_outputs = []
    for tc in tool_calls:
        tool_name = tc["name"]
        tool_args = tc["args"]
        tool_id = tc["id"]
        logger.info(f"  -> Executing: {tool_name}")

        try:
            if tool_name in tools_by_name:
                result = await tools_by_name[tool_name].ainvoke(tool_args)
                tool_outputs.append(ToolMessage(
                    content=str(result),
                    name=tool_name,
                    tool_call_id=tool_id
                ))
            else:
                tool_outputs.append(ToolMessage(
                    content=f"Error: Tool '{tool_name}' not found",
                    name=tool_name,
                    tool_call_id=tool_id
                ))
        except Exception as e:
            logger.error(f"Error executing tool {tool_name}: {e}")
            tool_outputs.append(ToolMessage(
                content=f"Error executing tool: {str(e)}",
                name=tool_name,
                tool_call_id=tool_id
            ))

    # Errors are kept in message history - LLM will self-correct on next iteration
    logger.info("NODE: data_analyst - Tools executed, looping back")
    logger.info("=" * 50)

    # Loop back with tool results
    return Command(
        goto="data_analyst",
        update={
            "analyst_messages": [response] + tool_outputs,
            "tool_call_iterations": tool_call_iterations + 1
        }
    )


# analyst_tools function removed - merged into data_analyst


async def data_supervisor(state: AgentState, config: RunnableConfig) -> Command[Literal["supervisor_tools"]]:
    """Review analyst findings and request more analysis if needed using fake tool pattern.

    This supervisor:
    1. Reviews analyst findings from notes
    2. Calls model with ConductAnalysis and AnalysisComplete tools bound
    3. Routes to supervisor_tools for tool execution

    Args:
        state: Agent state containing analyst findings in 'notes'
        config: Runtime configuration with model settings

    Returns:
        Command to proceed to supervisor_tools
    """
    logger.info("=" * 50)
    logger.info("NODE: data_supervisor - STARTED")

    configurable = Configuration.from_runnable_config(config)
    notes = state.get("notes", [])
    task_brief = state.get("task_brief", "")
    supervisor_iterations = state.get("supervisor_iterations", 0)

    logger.info(f"Notes count: {len(notes)}")
    logger.info(f"Supervisor iterations: {supervisor_iterations}")
    logger.info("=" * 50)

    model_config = {
        "model": configurable.research_model,
        "max_tokens": configurable.research_model_max_tokens,
        "api_key": get_api_key_for_model(configurable.research_model, config),
        "tags": ["langsmith:nostream"],
        **get_bedrock_kwargs(configurable.research_model, config)
    }

    # Bind fake tools
    supervisor_tools_list = [ConductAnalysis, AnalysisComplete]
    supervisor_model = (
        configurable_model
        .bind_tools(supervisor_tools_list)
        .with_config(model_config)
    )

    # Get or initialize supervisor messages
    supervisor_messages = state.get("supervisor_messages")
    if not supervisor_messages:
        user_request = get_buffer_string(state.get("messages", []))
        findings = "\n\n".join(notes)
        system_prompt = f"""You are a data supervisor reviewing analysis findings.

        ## Original User Request
        {user_request}

        ## Task Brief
        {task_brief}

        ## Current Findings
        {findings}

        Review these findings. If you need more data, call ConductAnalysis with specific tasks.
        You can call ConductAnalysis multiple times in parallel for different aspects.
        When you have enough information to answer the user's question, call AnalysisComplete with a summary."""

        supervisor_messages = [
            SystemMessage(content=[
                {"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}
            ]),
            HumanMessage(content="Review the findings and decide if more analysis is needed.")
        ]

    response = await supervisor_model.ainvoke(supervisor_messages)

    logger.info(f"NODE: data_supervisor - Model response received")
    logger.info(f"Tool calls: {len(response.tool_calls) if response.tool_calls else 0}")
    logger.info("=" * 50)

    return Command(
        goto="supervisor_tools",
        update={
            "supervisor_messages": supervisor_messages + [response],
            "supervisor_iterations": supervisor_iterations + 1
        }
    )


async def supervisor_tools(state: AgentState, config: RunnableConfig) -> Command[Literal["data_supervisor", "__end__"]]:
    """Execute tools called by supervisor, including parallel analyst invocation.

    This node:
    1. Checks for exit conditions (no tool calls, AnalysisComplete, or max iterations)
    2. Extracts ConductAnalysis tool calls
    3. Executes analyst subgraphs in parallel via asyncio.gather
    4. Returns tool messages to data_supervisor or generates final report

    Args:
        state: Current agent state with supervisor_messages and external_tools
        config: Runtime configuration

    Returns:
        Command to loop back to data_supervisor or proceed to END with final report
    """
    logger.info("=" * 50)
    logger.info("NODE: supervisor_tools - STARTED")

    configurable = Configuration.from_runnable_config(config)
    supervisor_messages = state.get("supervisor_messages", [])
    external_tools = state.get("external_tools")
    notes = state.get("notes", [])
    task_brief = state.get("task_brief", "")
    supervisor_iterations = state.get("supervisor_iterations", 0)
    most_recent_message = supervisor_messages[-1]

    # Check exit conditions
    max_iterations = configurable.max_researcher_iterations
    exceeded_iterations = supervisor_iterations >= max_iterations
    no_tool_calls = not most_recent_message.tool_calls
    analysis_complete = any(
        tc["name"] == "AnalysisComplete"
        for tc in (most_recent_message.tool_calls or [])
    )

    if exceeded_iterations or no_tool_calls or analysis_complete:
        logger.info(f"NODE: supervisor_tools - Exiting (exceeded={exceeded_iterations}, no_tools={no_tool_calls}, complete={analysis_complete})")
        findings = "\n\n".join(notes)
        return await _generate_final_report(state, config, findings, task_brief)

    # Extract ConductAnalysis tool calls
    analysis_calls = [
        tc for tc in most_recent_message.tool_calls
        if tc["name"] == "ConductAnalysis"
    ]

    logger.info(f"NODE: supervisor_tools - Found {len(analysis_calls)} ConductAnalysis calls")

    tool_messages = []
    additional_notes = []

    if analysis_calls:
        # Limit concurrent analysts
        max_concurrent = configurable.max_concurrent_research_units
        allowed_calls = analysis_calls[:max_concurrent]
        overflow_calls = analysis_calls[max_concurrent:]

        logger.info(f"NODE: supervisor_tools - Running {len(allowed_calls)} analysts in parallel")

        # Execute analysts in parallel
        async def run_analyst(task: str) -> str:
            result = await analyst_subgraph.ainvoke({
                "analyst_messages": [HumanMessage(content=task)],
                "analysis_task": task,
                "external_tools": external_tools,
            }, config)
            return result.get("compressed_findings", "No findings")

        analysis_tasks = [
            run_analyst(tc["args"]["analysis_task"])
            for tc in allowed_calls
        ]
        results = await asyncio.gather(*analysis_tasks)

        # Create tool messages with results
        for result, tc in zip(results, allowed_calls):
            tool_messages.append(ToolMessage(
                content=result,
                name=tc["name"],
                tool_call_id=tc["id"]
            ))
            if result and result != "No findings":
                additional_notes.append(result)

        # Handle overflow
        for tc in overflow_calls:
            tool_messages.append(ToolMessage(
                content=f"Error: Exceeded max concurrent analysts ({max_concurrent}).",
                name=tc["name"],
                tool_call_id=tc["id"]
            ))

        logger.info(f"NODE: supervisor_tools - Completed, {len(additional_notes)} new findings")

    logger.info("=" * 50)

    # Append tool messages to full conversation history (model needs to see its previous response)
    return Command(
        goto="data_supervisor",
        update={
            "supervisor_messages": supervisor_messages + tool_messages,
            "notes": additional_notes
        }
    )


async def _generate_final_report(
    state: AgentState,
    config: RunnableConfig,
    findings: str,
    task_brief: str,
) -> Command[Literal["__end__"]]:
    """Generate the final report from analyst findings.

    Args:
        state: Agent state
        config: Runtime configuration
        findings: Combined analyst findings
        task_brief: Original task brief

    Returns:
        Command to END with final report
    """
    configurable = Configuration.from_runnable_config(config)
    writer_model_config = {
        "model": configurable.final_report_model,
        "max_tokens": configurable.final_report_model_max_tokens,
        "api_key": get_api_key_for_model(configurable.final_report_model, config),
        "tags": ["langsmith:nostream"],
        **get_bedrock_kwargs(configurable.final_report_model, config)
    }

    max_retries = 3
    current_retry = 0
    findings_token_limit = None

    while current_retry <= max_retries:
        try:
            human_message_content = f"""## Task Brief
{task_brief}

## Original User Request
{get_buffer_string(state.get("messages", []))}

## Analyst Findings
{findings}

## Today's Date
{get_today_str()}"""

            final_report = await configurable_model.with_config(writer_model_config).ainvoke([
                SystemMessage(content=lead_data_supervisor_prompt),
                HumanMessage(content=human_message_content)
            ])

            logger.info("NODE: data_supervisor - Report generated successfully")
            logger.info("=" * 50)

            return Command(
                goto=END,
                update={
                    "final_report": extract_text_from_content(final_report.content),
                    "messages": [final_report],
                    "notes": {"type": "override", "value": []},
                    "supervisor_iterations": 0  # Reset for next run
                }
            )

        except Exception as e:
            if is_token_limit_exceeded(e, configurable.final_report_model):
                current_retry += 1
                if current_retry == 1:
                    model_token_limit = get_model_token_limit(configurable.final_report_model)
                    if not model_token_limit:
                        logger.error(f"Token limit exceeded, cannot determine model limit: {e}")
                        return Command(
                            goto=END,
                            update={
                                "final_report": f"Error generating final report: Token limit exceeded. {e}",
                                "messages": [AIMessage(content="Report generation failed")],
                                "notes": {"type": "override", "value": []}
                            }
                        )
                    findings_token_limit = model_token_limit * 4
                else:
                    findings_token_limit = int(findings_token_limit * 0.9)

                findings = findings[:findings_token_limit]
                logger.info(f"Retrying with truncated findings ({findings_token_limit} chars)")
                continue
            else:
                logger.error(f"Error generating report: {e}")
                return Command(
                    goto=END,
                    update={
                        "final_report": f"Error generating final report: {e}",
                        "messages": [AIMessage(content="Report generation failed")],
                        "notes": {"type": "override", "value": []}
                    }
                )

    logger.error("Maximum retries exceeded for report generation")
    return Command(
        goto=END,
        update={
            "final_report": "Error generating final report: Maximum retries exceeded",
            "messages": [AIMessage(content="Report generation failed")],
            "notes": {"type": "override", "value": []}
        }
    )


# async def compress_findings(state: AnalystState, config: RunnableConfig):
#     """Compress and synthesize analysis findings into a concise, structured summary.

#     This function takes all the analysis findings, tool outputs, and AI messages from
#     an analyst's work and distills them into a clean, comprehensive summary while
#     preserving all important information and data.

#     Args:
#         state: Current analyst state with accumulated analysis messages
#         config: Runtime configuration with compression model settings

#     Returns:
#         Dictionary containing compressed findings summary and raw notes
#     """
#     print("=" * 50, flush=True)
#     print("NODE: compress_findings - STARTED", flush=True)
#     print(f"Analyst messages count: {len(state.get('analyst_messages', []))}", flush=True)
#     print("=" * 50, flush=True)

#     # Step 1: Configure the compression model
#     configurable = Configuration.from_runnable_config(config)
#     synthesizer_model = configurable_model.with_config({
#         "model": configurable.compression_model,
#         "max_tokens": configurable.compression_model_max_tokens,
#         "api_key": get_api_key_for_model(configurable.compression_model, config),
#         "tags": ["langsmith:nostream"],
#         **get_bedrock_kwargs(configurable.compression_model, config)
#     })

#     # Step 2: Prepare messages for compression
#     analyst_messages = state.get("analyst_messages", [])

#     # Add instruction to switch from analysis mode to compression mode
#     analyst_messages.append(HumanMessage(content=compress_findings_simple_human_message))

#     # Step 3: Attempt compression with retry logic for token limit issues
#     synthesis_attempts = 0
#     max_attempts = 3

#     while synthesis_attempts < max_attempts:
#         try:
#             # Create system prompt focused on compression task
#             compression_prompt = compress_findings_system_prompt.format(date=get_today_str())
#             messages = [SystemMessage(content=compression_prompt)] + analyst_messages

#             # Execute compression
#             response = await synthesizer_model.ainvoke(messages)

#             # Extract raw notes from all tool and AI messages
#             raw_notes_content = "\n".join([
#                 str(message.content)
#                 for message in filter_messages(analyst_messages, include_types=["tool", "ai"])
#             ])

#             # Return successful compression result
#             return {
#                 "compressed_findings": str(response.content),
#                 "raw_notes": [raw_notes_content]
#             }

#         except Exception as e:
#             synthesis_attempts += 1

#             # Handle token limit exceeded by removing older messages
#             if is_token_limit_exceeded(e, configurable.research_model):
#                 analyst_messages = remove_up_to_last_ai_message(analyst_messages)
#                 continue

#             # For other errors, continue retrying
#             continue

#     # Step 4: Return error result if all attempts failed
#     raw_notes_content = "\n".join([
#         str(message.content)
#         for message in filter_messages(analyst_messages, include_types=["tool", "ai"])
#     ])

#     return {
#         "compressed_findings": "Error synthesizing analysis report: Maximum retries exceeded",
#         "raw_notes": [raw_notes_content]
#     }


# # Data Analyst Subgraph Construction
# # Creates individual analyst workflow for conducting focused analysis on specific tasks
# analyst_builder = StateGraph(
#     AnalystState,
#     output=AnalystOutputState,
#     config_schema=Configuration
# )

# # Add analyst nodes for analysis execution and compression
# analyst_builder.add_node("data_analyst", data_analyst)           # ReAct agent with MCP tools
# analyst_builder.add_node("compress_findings", compress_findings) # Findings compression

# # Define analyst workflow edges (simple linear flow)
# analyst_builder.add_edge(START, "data_analyst")           # Entry point to analyst
# analyst_builder.add_edge("data_analyst", "compress_findings")  # Analyst to compression
# analyst_builder.add_edge("compress_findings", END)        # Exit point after compression
      
# # Compile analyst subgraph for parallel execution by supervisor
# analyst_subgraph = analyst_builder.compile()


# Data Analyst Subgraph Construction
# Creates individual analyst workflow for conducting focused analysis on specific tasks
analyst_builder = StateGraph(AnalystState, config_schema=Configuration)
# Add analyst node (merged model calls + tool execution into single node)
analyst_builder.add_node("data_analyst", data_analyst)
# Define analyst workflow edges
analyst_builder.add_edge(START, "data_analyst")  # Entry point
# Compile analyst subgraph for parallel execution by supervisor
analyst_subgraph = analyst_builder.compile()


# Main Data Agent Graph Construction
# Architecture (Fake Tool Pattern):
#   task_debrief <-> debrief_tools -> data_supervisor <-> supervisor_tools -> END
#   Both debrief_tools and supervisor_tools can invoke analyst_subgraph in parallel
data_agent_builder = StateGraph(
    AgentState,
    input=AgentInputState,
    config_schema=Configuration
)

# Add main workflow nodes (4 nodes with tool handler pattern)
data_agent_builder.add_node("task_debrief", task_debrief)          # Breaks down task, calls ConductAnalysis
data_agent_builder.add_node("debrief_tools", debrief_tools)        # Executes analysts in parallel
data_agent_builder.add_node("data_supervisor", data_supervisor)    # Reviews findings, calls ConductAnalysis if needed
data_agent_builder.add_node("supervisor_tools", supervisor_tools)  # Executes analysts in parallel

# Define workflow edges
data_agent_builder.add_edge(START, "task_debrief")
# All routing is handled by Command returns:
# - task_debrief -> debrief_tools
# - debrief_tools -> task_debrief (loop) OR data_supervisor (when AnalysisComplete)
# - data_supervisor -> supervisor_tools
# - supervisor_tools -> data_supervisor (loop) OR END (when AnalysisComplete or max iterations)

# Compile the complete data agent workflow
print("[MODULE_INIT] Compiling data agent graph...")
data_agent = data_agent_builder.compile()
print("[MODULE_INIT] Data agent graph compiled successfully")
