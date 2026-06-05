"""Utility functions and helpers for the Deep Research agent."""

import os
from datetime import datetime

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    MessageLikeRepresentation,
    filter_messages,
)
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import (
    tool,
)
from langchain_mcp_adapters.client import MultiServerMCPClient
import requests

from deep_research_analytics.config_manager import ConfigManager

##########################
# Reflection Tool Utils
##########################

@tool(description="Strategic reflection tool for research planning")
def think_tool(reflection: str) -> str:
    """Tool for strategic reflection on research progress and decision-making.

    Use this tool after each search to analyze results and plan next steps systematically.
    This creates a deliberate pause in the research workflow for quality decision-making.

    When to use:
    - After receiving search results: What key information did I find?
    - Before deciding next steps: Do I have enough to answer comprehensively?
    - When assessing research gaps: What specific information am I still missing?
    - Before concluding research: Can I provide a complete answer now?

    Reflection should address:
    1. Analysis of current findings - What concrete information have I gathered?
    2. Gap assessment - What crucial information is still missing?
    3. Quality evaluation - Do I have sufficient evidence/examples for a good answer?
    4. Strategic decision - Should I continue searching or provide my answer?

    Args:
        reflection: Your detailed reflection on research progress, findings, gaps, and next steps

    Returns:
        Confirmation that reflection was recorded for decision-making
    """
    return f"Reflection recorded: {reflection}"

##########################
# MCP Utils
##########################

# async def get_mcp_access_token(
#     supabase_token: str,
#     base_mcp_url: str,
# ) -> Optional[Dict[str, Any]]:
#     """Exchange Supabase token for MCP access token using OAuth token exchange.
    
#     Args:
#         supabase_token: Valid Supabase authentication token
#         base_mcp_url: Base URL of the MCP server
        
#     Returns:
#         Token data dictionary if successful, None if failed
#     """
#     try:
#         # Prepare OAuth token exchange request data
#         form_data = {
#             "client_id": "mcp_default",
#             "subject_token": supabase_token,
#             "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
#             "resource": base_mcp_url.rstrip("/") + "/mcp",
#             "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
#         }
        
#         # Execute token exchange request
#         async with aiohttp.ClientSession() as session:
#             token_url = base_mcp_url.rstrip("/") + "/oauth/token"
#             headers = {"Content-Type": "application/x-www-form-urlencoded"}
            
#             async with session.post(token_url, headers=headers, data=form_data) as response:
#                 if response.status == 200:
#                     # Successfully obtained token
#                     token_data = await response.json()
#                     return token_data
#                 else:
#                     # Log error details for debugging
#                     response_text = await response.text()
#                     logging.error(f"Token exchange failed: {response_text}")
                    
#     except Exception as e:
#         logging.error(f"Error during token exchange: {e}")
    
#     return None

# async def get_tokens(config: RunnableConfig):
#     """Retrieve stored authentication tokens with expiration validation.
    
#     Args:
#         config: Runtime configuration containing thread and user identifiers
        
#     Returns:
#         Token dictionary if valid and not expired, None otherwise
#     """
#     store = get_store()
    
#     # Extract required identifiers from config
#     thread_id = config.get("configurable", {}).get("thread_id")
#     if not thread_id:
#         return None
        
#     user_id = config.get("metadata", {}).get("owner")
#     if not user_id:
#         return None
    
#     # Retrieve stored tokens
#     tokens = await store.aget((user_id, "tokens"), "data")
#     if not tokens:
#         return None
    
#     # Check token expiration
#     expires_in = tokens.value.get("expires_in")  # seconds until expiration
#     created_at = tokens.created_at  # datetime of token creation
#     current_time = datetime.now(timezone.utc)
#     expiration_time = created_at + timedelta(seconds=expires_in)
    
#     if current_time > expiration_time:
#         # Token expired, clean up and return None
#         await store.adelete((user_id, "tokens"), "data")
#         return None

#     return tokens.value

# async def set_tokens(config: RunnableConfig, tokens: dict[str, Any]):
#     """Store authentication tokens in the configuration store.
    
#     Args:
#         config: Runtime configuration containing thread and user identifiers
#         tokens: Token dictionary to store
#     """
#     store = get_store()
    
#     # Extract required identifiers from config
#     thread_id = config.get("configurable", {}).get("thread_id")
#     if not thread_id:
#         return
        
#     user_id = config.get("metadata", {}).get("owner")
#     if not user_id:
#         return
    
#     # Store the tokens
#     await store.aput((user_id, "tokens"), "data", tokens)

# async def fetch_tokens(config: RunnableConfig) -> dict[str, Any]:
#     """Fetch and refresh MCP tokens, obtaining new ones if needed.
    
#     Args:
#         config: Runtime configuration with authentication details
        
#     Returns:
#         Valid token dictionary, or None if unable to obtain tokens
#     """
#     # Try to get existing valid tokens first
#     current_tokens = await get_tokens(config)
#     if current_tokens:
#         return current_tokens
    
#     # Extract Supabase token for new token exchange
#     supabase_token = config.get("configurable", {}).get("x-supabase-access-token")
#     if not supabase_token:
#         return None
    
#     # Extract MCP configuration
#     mcp_config = config.get("configurable", {}).get("mcp_config")
#     if not mcp_config or not mcp_config.get("url"):
#         return None
    
#     # Exchange Supabase token for MCP tokens
#     mcp_tokens = await get_mcp_access_token(supabase_token, mcp_config.get("url"))
#     if not mcp_tokens:
#         return None

#     # Store the new tokens and return them
#     await set_tokens(config, mcp_tokens)
#     return mcp_tokens

# def wrap_mcp_authenticate_tool(tool: StructuredTool) -> StructuredTool:
#     """Wrap MCP tool with comprehensive authentication and error handling.
    
#     Args:
#         tool: The MCP structured tool to wrap
        
#     Returns:
#         Enhanced tool with authentication error handling
#     """
#     original_coroutine = tool.coroutine
    
#     async def authentication_wrapper(**kwargs):
#         """Enhanced coroutine with MCP error handling and user-friendly messages."""
        
#         def _find_mcp_error_in_exception_chain(exc: BaseException) -> McpError | None:
#             """Recursively search for MCP errors in exception chains."""
#             if isinstance(exc, McpError):
#                 return exc
            
#             # Handle ExceptionGroup (Python 3.11+) by checking attributes
#             if hasattr(exc, 'exceptions'):
#                 for sub_exception in exc.exceptions:
#                     if found_error := _find_mcp_error_in_exception_chain(sub_exception):
#                         return found_error
#             return None
        
#         try:
#             # Execute the original tool functionality
#             return await original_coroutine(**kwargs)
            
#         except BaseException as original_error:
#             # Search for MCP-specific errors in the exception chain
#             mcp_error = _find_mcp_error_in_exception_chain(original_error)
#             if not mcp_error:
#                 # Not an MCP error, re-raise the original exception
#                 raise original_error
            
#             # Handle MCP-specific error cases
#             error_details = mcp_error.error
#             error_code = getattr(error_details, "code", None)
#             error_data = getattr(error_details, "data", None) or {}
            
#             # Check for authentication/interaction required error
#             if error_code == -32003:  # Interaction required error code
#                 message_payload = error_data.get("message", {})
#                 error_message = "Required interaction"
                
#                 # Extract user-friendly message if available
#                 if isinstance(message_payload, dict):
#                     error_message = message_payload.get("text") or error_message
                
#                 # Append URL if provided for user reference
#                 if url := error_data.get("url"):
#                     error_message = f"{error_message} {url}"
                
#                 raise ToolException(error_message) from original_error
            
#             # For other MCP errors, re-raise the original
#             raise original_error
    
#     # Replace the tool's coroutine with our enhanced version
#     tool.coroutine = authentication_wrapper
#     return tool

# async def load_mcp_tools_old(
#     config: RunnableConfig,
#     existing_tool_names: set[str],
# ) -> list[BaseTool]:
#     """Load and configure MCP (Model Context Protocol) tools with authentication.
    
#     Args:
#         config: Runtime configuration containing MCP server details
#         existing_tool_names: Set of tool names already in use to avoid conflicts
        
#     Returns:
#         List of configured MCP tools ready for use
#     """
#     configurable = Configuration.from_runnable_config(config)
    
#     # Step 1: Handle authentication if required
#     if configurable.mcp_config and configurable.mcp_config.auth_required:
#         mcp_tokens = await fetch_tokens(config)
#     else:
#         mcp_tokens = None
    
#     # Step 2: Validate configuration requirements
#     config_valid = (
#         configurable.mcp_config and 
#         configurable.mcp_config.url and 
#         configurable.mcp_config.tools and 
#         (mcp_tokens or not configurable.mcp_config.auth_required)
#     )
    
#     if not config_valid:
#         return []
    
#     # Step 3: Set up MCP server connection
#     server_url = configurable.mcp_config.url.rstrip("/") + "/mcp"
    
#     # Configure authentication headers if tokens are available
#     auth_headers = None
#     if mcp_tokens:
#         auth_headers = {"Authorization": f"Bearer {mcp_tokens['access_token']}"}
    
#     mcp_server_config = {
#         "server_1": {
#             "url": server_url,
#             "headers": auth_headers,
#             "transport": "streamable_http"
#         }
#     }
#     # TODO: When Multi-MCP Server support is merged in OAP, update this code
    
#     # Step 4: Load tools from MCP server
#     try:
#         client = MultiServerMCPClient(mcp_server_config)
#         available_mcp_tools = await client.get_tools()
#     except Exception:
#         # If MCP server connection fails, return empty list
#         return []
    
#     # Step 5: Filter and configure tools
#     configured_tools = []
#     for mcp_tool in available_mcp_tools:
#         # Skip tools with conflicting names
#         if mcp_tool.name in existing_tool_names:
#             warnings.warn(
#                 f"MCP tool '{mcp_tool.name}' conflicts with existing tool name - skipping"
#             )
#             continue
        
#         # Only include tools specified in configuration
#         if mcp_tool.name not in set(configurable.mcp_config.tools):
#             continue
        
#         # Wrap tool with authentication handling and add to list
#         enhanced_tool = wrap_mcp_authenticate_tool(mcp_tool)
#         configured_tools.append(enhanced_tool)
    
#     return configured_tools

async def get_token(): 
    REGION = os.environ.get('AWS_REGION', 'us-west-2')
    ## get Gateway config
    config = ConfigManager()
    # Load cognito config
    cognito_config = config.get_cognito()
    scopes_config = config.get_scopes()
    user_pool_id = cognito_config['pool_id']
    client_id = cognito_config['client_id']
    client_secret = cognito_config['client_secret']
    resource_server_id = cognito_config['resource_server_id']
    scope_names = [f"{resource_server_id}/{scope['ScopeName']}" for scope in scopes_config]
    scope_string = " ".join(scope_names)

    token_url = cognito_config.get('token_url')
    if not token_url:
        # Fallback: construct from domain prefix pattern
        account_id = os.environ.get('AWS_ACCOUNT_ID', '')
        if not account_id:
            import boto3
            account_id = boto3.client('sts').get_caller_identity()['Account']
        token_url = f"https://agentcore-mcp-{account_id}.auth.{REGION}.amazoncognito.com/oauth2/token"

    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    data = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
        "scope": scope_string,
    }
    response = requests.post(token_url, headers=headers, data=data)
    response.raise_for_status()
    token_response = response.json()
    access_token = token_response["access_token"]

    return access_token 




async def load_mcp_tools():
    print("[LOAD_MCP_TOOLS] Starting...")
    access_token = await get_token()
    print("[LOAD_MCP_TOOLS] Got access token")
    REGION = os.environ.get('AWS_REGION', 'us-west-2')
    ## get Gateway config
    config = ConfigManager()
    print("[LOAD_MCP_TOOLS] Created ConfigManager")

    gateway_config = config.get_gateway()
    gateway_url = gateway_config['gateway_url']
    print(f"[LOAD_MCP_TOOLS] Gateway URL: {gateway_url}")

    auth_headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {access_token}"
    }

    all_tools = []

    # MCP HTTP timeout configuration
    # User requirement: NO timeout - allow queries to run indefinitely
    # Use 24 hours as safety net to prevent truly hung connections
    MCP_HTTP_TIMEOUT_HOURS = int(os.environ.get('MCP_HTTP_TIMEOUT_HOURS', '24'))
    import time

    try:
        # Create MCPClient with auth headers (includes JWT token from user request)
        # The lambda captures auth_headers which contains the Authorization header
        # Add explicit timeout to override 900-second gateway default
        connect_start = time.time()
        # client = MCPClient(
        #     lambda u=url, h=auth_headers, t=timedelta(hours=MCP_HTTP_TIMEOUT_HOURS):
        #         streamablehttp_client(u, headers=h, timeout=t, terminate_on_close=False)
        # )
        mcp_server_config = {
                "server_1": {
                    "url": gateway_url,
                    "headers": auth_headers,
                    "transport": "streamable_http"
                }
            }
        # Step 4: Load tools from MCP server
        print("[LOAD_MCP_TOOLS] Creating MultiServerMCPClient...")
        client = MultiServerMCPClient(mcp_server_config)
        connect_duration = time.time() - connect_start
        print(f"[LOAD_MCP_TOOLS] Client created in {connect_duration:.2f}s")

        # List available tools
        print("[LOAD_MCP_TOOLS] Calling client.get_tools()...")
        tools_start = time.time()
        tools = await client.get_tools()
        tools_duration = time.time() - tools_start
        print(f"[LOAD_MCP_TOOLS] Got {len(tools)} tools in {tools_duration:.2f}s")
        all_tools.extend(tools)
        print(f"[LOAD_MCP_TOOLS] Returning {len(all_tools)} total tools")
        return all_tools 

    except Exception as e:
        elapsed = time.time() - connect_start if 'connect_start' in locals() else 0
        print(f"[LOAD_MCP_TOOLS] ERROR after {elapsed:.2f}s: {e}")
        import traceback
        traceback.print_exc()
        return []


##########################
# Tool Utils
##########################

def get_notes_from_tool_calls(messages: list[MessageLikeRepresentation]):
    """Extract notes from tool call messages."""
    return [tool_msg.content for tool_msg in filter_messages(messages, include_types="tool")]

##########################
# Content Extraction Utils
##########################

def extract_text_from_content(content) -> str:
    """Extract text from Bedrock response content.

    With extended thinking enabled, response.content is a list of content blocks
    (e.g. thinking blocks, text blocks) instead of a plain string. This function
    handles both formats and returns a single string.
    """
    if isinstance(content, list):
        return "\n".join(
            block.get("text", str(block)) if isinstance(block, dict) else str(block)
            for block in content
        )
    return content

##########################
# Token Limit Exceeded Utils
##########################

def is_token_limit_exceeded(exception: Exception, model_name: str = None) -> bool:
    """Determine if an exception indicates a token/context limit was exceeded.
    
    Args:
        exception: The exception to analyze
        model_name: Optional model name to optimize provider detection
        
    Returns:
        True if the exception indicates a token limit was exceeded, False otherwise
    """
    error_str = str(exception).lower()
    
    # Step 1: Determine provider from model name if available
    provider = None
    if model_name:
        model_str = str(model_name).lower()
        if model_str.startswith('openai:'):
            provider = 'openai'
        elif model_str.startswith('anthropic:'):
            provider = 'anthropic'
        elif model_str.startswith('gemini:') or model_str.startswith('google:'):
            provider = 'gemini'
        elif model_str.startswith('bedrock:'):
            provider = 'bedrock'

    # Step 2: Check provider-specific token limit patterns
    if provider == 'openai':
        return _check_openai_token_limit(exception, error_str)
    elif provider == 'anthropic':
        return _check_anthropic_token_limit(exception, error_str)
    elif provider == 'gemini':
        return _check_gemini_token_limit(exception, error_str)
    elif provider == 'bedrock':
        return _check_bedrock_token_limit(exception, error_str)

    # Step 3: If provider unknown, check all providers
    return (
        _check_openai_token_limit(exception, error_str) or
        _check_anthropic_token_limit(exception, error_str) or
        _check_gemini_token_limit(exception, error_str) or
        _check_bedrock_token_limit(exception, error_str)
    )

def _check_openai_token_limit(exception: Exception, error_str: str) -> bool:
    """Check if exception indicates OpenAI token limit exceeded."""
    # Analyze exception metadata
    exception_type = str(type(exception))
    class_name = exception.__class__.__name__
    module_name = getattr(exception.__class__, '__module__', '')
    
    # Check if this is an OpenAI exception
    is_openai_exception = (
        'openai' in exception_type.lower() or 
        'openai' in module_name.lower()
    )
    
    # Check for typical OpenAI token limit error types
    is_request_error = class_name in ['BadRequestError', 'InvalidRequestError']
    
    if is_openai_exception and is_request_error:
        # Look for token-related keywords in error message
        token_keywords = ['token', 'context', 'length', 'maximum context', 'reduce']
        if any(keyword in error_str for keyword in token_keywords):
            return True
    
    # Check for specific OpenAI error codes
    if hasattr(exception, 'code') and hasattr(exception, 'type'):
        error_code = getattr(exception, 'code', '')
        error_type = getattr(exception, 'type', '')
        
        if (error_code == 'context_length_exceeded' or
            error_type == 'invalid_request_error'):
            return True
    
    return False

def _check_anthropic_token_limit(exception: Exception, error_str: str) -> bool:
    """Check if exception indicates Anthropic token limit exceeded."""
    # Analyze exception metadata
    exception_type = str(type(exception))
    class_name = exception.__class__.__name__
    module_name = getattr(exception.__class__, '__module__', '')
    
    # Check if this is an Anthropic exception
    is_anthropic_exception = (
        'anthropic' in exception_type.lower() or 
        'anthropic' in module_name.lower()
    )
    
    # Check for Anthropic-specific error patterns
    is_bad_request = class_name == 'BadRequestError'
    
    if is_anthropic_exception and is_bad_request:
        # Anthropic uses specific error messages for token limits
        if 'prompt is too long' in error_str:
            return True
    
    return False

def _check_gemini_token_limit(exception: Exception, error_str: str) -> bool:
    """Check if exception indicates Google/Gemini token limit exceeded."""
    # Analyze exception metadata
    exception_type = str(type(exception))
    class_name = exception.__class__.__name__
    module_name = getattr(exception.__class__, '__module__', '')
    
    # Check if this is a Google/Gemini exception
    is_google_exception = (
        'google' in exception_type.lower() or 
        'google' in module_name.lower()
    )
    
    # Check for Google-specific resource exhaustion errors
    is_resource_exhausted = class_name in [
        'ResourceExhausted', 
        'GoogleGenerativeAIFetchError'
    ]
    
    if is_google_exception and is_resource_exhausted:
        return True
    
    # Check for specific Google API resource exhaustion patterns
    if 'google.api_core.exceptions.resourceexhausted' in exception_type.lower():
        return True
    
    return False

def _check_bedrock_token_limit(exception: Exception, error_str: str) -> bool:
    """Check if exception indicates Bedrock token limit exceeded."""
    exception_type = str(type(exception))
    class_name = exception.__class__.__name__

    # Check if this is a Bedrock/boto3 exception
    is_bedrock_exception = (
        'bedrock' in exception_type.lower() or
        'botocore' in exception_type.lower() or
        'boto3' in exception_type.lower()
    )

    if is_bedrock_exception:
        # Check for token limit keywords in error message
        token_keywords = ['token', 'context length', 'too long', 'limit exceeded', 'maximum']
        if any(keyword in error_str for keyword in token_keywords):
            return True

        # Check for specific Bedrock validation errors
        if class_name in ['ValidationException', 'ModelNotReadyException']:
            if 'input is too long' in error_str or 'exceeds' in error_str:
                return True

    return False

# NOTE: This may be out of date or not applicable to your models. Please update this as needed.
MODEL_TOKEN_LIMITS = {
    "openai:gpt-4.1-mini": 1047576,
    "openai:gpt-4.1-nano": 1047576,
    "openai:gpt-4.1": 1047576,
    "openai:gpt-4o-mini": 128000,
    "openai:gpt-4o": 128000,
    "openai:o4-mini": 200000,
    "openai:o3-mini": 200000,
    "openai:o3": 200000,
    "openai:o3-pro": 200000,
    "openai:o1": 200000,
    "openai:o1-pro": 200000,
    "anthropic:claude-opus-4": 200000,
    "anthropic:claude-sonnet-4": 200000,
    "anthropic:claude-3-7-sonnet": 200000,
    "anthropic:claude-3-5-sonnet": 200000,
    "anthropic:claude-3-5-haiku": 200000,
    "google:gemini-1.5-pro": 2097152,
    "google:gemini-1.5-flash": 1048576,
    "google:gemini-pro": 32768,
    "cohere:command-r-plus": 128000,
    "cohere:command-r": 128000,
    "cohere:command-light": 4096,
    "cohere:command": 4096,
    "mistral:mistral-large": 32768,
    "mistral:mistral-medium": 32768,
    "mistral:mistral-small": 32768,
    "mistral:mistral-7b-instruct": 32768,
    "ollama:codellama": 16384,
    "ollama:llama2:70b": 4096,
    "ollama:llama2:13b": 4096,
    "ollama:llama2": 4096,
    "ollama:mistral": 32768,
    "bedrock:us.amazon.nova-premier-v1:0": 1000000,
    "bedrock:us.amazon.nova-pro-v1:0": 300000,
    "bedrock:us.amazon.nova-lite-v1:0": 300000,
    "bedrock:us.amazon.nova-micro-v1:0": 128000,
    "bedrock:us.anthropic.claude-3-7-sonnet-20250219-v1:0": 200000,
    "bedrock:us.anthropic.claude-sonnet-4-20250514-v1:0": 200000,
    "bedrock:us.anthropic.claude-opus-4-20250514-v1:0": 200000,
    "anthropic.claude-opus-4-1-20250805-v1:0": 200000,
}

def get_model_token_limit(model_string):
    """Look up the token limit for a specific model.
    
    Args:
        model_string: The model identifier string to look up
        
    Returns:
        Token limit as integer if found, None if model not in lookup table
    """
    # Search through known model token limits
    for model_key, token_limit in MODEL_TOKEN_LIMITS.items():
        if model_key in model_string:
            return token_limit
    
    # Model not found in lookup table
    return None

def remove_up_to_last_ai_message(messages: list[MessageLikeRepresentation]) -> list[MessageLikeRepresentation]:
    """Truncate message history by removing up to the last AI message.
    
    This is useful for handling token limit exceeded errors by removing recent context.
    
    Args:
        messages: List of message objects to truncate
        
    Returns:
        Truncated message list up to (but not including) the last AI message
    """
    # Search backwards through messages to find the last AI message
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], AIMessage):
            # Return everything up to (but not including) the last AI message
            return messages[:i]
    
    # No AI messages found, return original list
    return messages

##########################
# Misc Utils
##########################

def get_today_str() -> str:
    """Get current date formatted for display in prompts and outputs.
    
    Returns:
        Human-readable date string in format like 'Mon Jan 15, 2024'
    """
    now = datetime.now()
    return f"{now:%a} {now:%b} {now.day}, {now:%Y}"

def get_config_value(value):
    """Extract value from configuration, handling enums and None values."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    elif isinstance(value, dict):
        return value
    else:
        return value.value

def get_api_key_for_model(model_name: str, config: RunnableConfig):
    """Get API key for a specific model from environment or config.

    For Bedrock models, returns None as authentication is handled by boto3.
    """
    model_name = model_name.lower()

    # Bedrock uses boto3 default credential chain - no API key needed
    if model_name.startswith("bedrock:"):
        return None

    should_get_from_config = os.getenv("GET_API_KEYS_FROM_CONFIG", "false")
    if should_get_from_config.lower() == "true":
        api_keys = config.get("configurable", {}).get("apiKeys", {})
        if not api_keys:
            return None
        if model_name.startswith("openai:"):
            return api_keys.get("OPENAI_API_KEY")
        elif model_name.startswith("anthropic:"):
            return api_keys.get("ANTHROPIC_API_KEY")
        elif model_name.startswith("google"):
            return api_keys.get("GOOGLE_API_KEY")
        return None
    else:
        if model_name.startswith("openai:"): 
            return os.getenv("OPENAI_API_KEY")
        elif model_name.startswith("anthropic:"):
            return os.getenv("ANTHROPIC_API_KEY")
        elif model_name.startswith("google"):
            return os.getenv("GOOGLE_API_KEY")
        return None

def get_bedrock_kwargs(model_name: str, config: RunnableConfig) -> dict:
    """Get AWS Bedrock-specific kwargs for model initialization.

    Args:
        model_name: The model name string
        config: Runtime configuration

    Returns:
        Dictionary with Bedrock-specific kwargs (region_name, etc.)
    """
    if not model_name.lower().startswith("bedrock:"):
        return {}

    # Get AWS region from config or environment
    from deep_research_analytics.configuration import Configuration
    configurable = Configuration.from_runnable_config(config)
    region = getattr(configurable, 'aws_region', None) or os.getenv('AWS_REGION', 'us-east-1')

    return {
       "model_kwargs": {"region_name": region}
    }
