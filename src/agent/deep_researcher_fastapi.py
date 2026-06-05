"""
LangGraph Deep Researcher Agent for Bedrock AgentCore Runtime.

This module hosts the LangGraph deep_researcher agent using BedrockAgentCoreApp
for deployment to AWS Bedrock AgentCore.
"""

import logging

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from langchain_core.messages import HumanMessage
import os
import boto3
from deep_research_analytics.deep_researcher import data_agent

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Create the BedrockAgentCoreApp
app = BedrockAgentCoreApp()


@app.entrypoint
async def deep_researcher(payload):
    """
    Invoke the deep researcher agent with a payload using streaming.

    Yields SSE events as the agent progresses through nodes, keeping the
    connection alive past the 15-min synchronous request timeout.

    Args:
        payload: Dict containing 'prompt' key with the user's query

    Yields:
        dict: Progress events and the final report
    """
    user_input = payload.get("prompt")

    final_report = None
    async for event in data_agent.astream(
        {"messages": [HumanMessage(content=user_input)]},
        stream_mode="updates",
    ):
        for node_name, node_output in event.items():
            if node_name.startswith("__"):
                continue
            # Extract final_report if this node produced it
            if isinstance(node_output, dict) and "final_report" in node_output:
                final_report = node_output["final_report"]
            logger.info(f"Node completed: {node_name}")
            yield {"type": "progress", "node": node_name}

    logger.info("Agent invocation completed successfully")

    # Yield the final result as the last event
    if final_report:
        logger.info("Returning final_report from agent state")
        yield {"type": "final_report", "content": final_report}
    else:
        logger.warning("No final_report found")
        yield {"type": "final_report", "content": "Analysis complete. No detailed report available."}

if __name__ == "__main__":
    try:
        logger.info("Starting Deep Researcher Agent")
        logger.info(f"AWS_PROFILE: {os.environ.get('AWS_PROFILE', 'not set')}")
        logger.info(f"AWS_ACCESS_KEY_ID: {os.environ.get('AWS_ACCESS_KEY_ID') if os.environ.get('AWS_ACCESS_KEY_ID') else 'not set'}")
        logger.info(f"AWS_DEFAULT_REGION: {os.environ.get('AWS_DEFAULT_REGION', 'not set')}")
        sts = boto3.client('sts')
        identity = sts.get_caller_identity()
        logger.info(f"Caller identity: {identity.get('Arn')}")
        logger.info("HANDLER: Starting to import data_agent...")
        # Import the LangGraph agent
        from deep_research_analytics.deep_researcher import data_agent
        logger.info("HANDLER: Successfully imported data_agent")
        app.run()
    except Exception as e:
        logger.error(f"Failed to start agent: {e}")
        import traceback
        traceback.print_exc()
        raise
