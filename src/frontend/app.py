"""
Frontend server for the Enterprise Data Agent chatbot.

Run locally:
    cd src && uv run uvicorn frontend.app:app --reload --port 8501
"""

import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Optional
from uuid import uuid4

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent.parent / ".env")

import boto3
import httpx
import requests
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Add src/ to sys.path so existing imports resolve
_src_dir = str(Path(__file__).parent.parent.resolve())
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

from agent.config_manager import ConfigManager
from frontend.chat_logger import append_trace, generate_trace_id


def get_token(user_pool_id: str, client_id: str, client_secret: str, scope_string: str, region: str) -> dict:
    try:
        account_id = boto3.client('sts', region_name=region).get_caller_identity()['Account']
        url = f"https://agentcore-mcp-{account_id}.auth.{region}.amazoncognito.com/oauth2/token"
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        data = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": scope_string,
        }
        response = requests.post(url, headers=headers, data=data)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as err:
        return {"error": str(err)}

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Data Agent UI")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

CHAT_LOG_DIR = Path(__file__).parent / "chat_logs"

# ---------------------------------------------------------------------------
# Token cache
# ---------------------------------------------------------------------------
_token_cache = {"access_token": None, "expires_at": 0.0}


def get_auth_token() -> str:
    """Return a valid Cognito token, refreshing when expired."""
    if time.time() < _token_cache["expires_at"] - 60:
        return _token_cache["access_token"]

    config = ConfigManager()
    cognito_config = config.get_cognito()
    scopes_config = config.get_scopes()
    region = config.get_region()

    resource_server_id = cognito_config["resource_server_id"]
    scope_names = [
        f"{resource_server_id}/{scope['ScopeName']}" for scope in scopes_config
    ]
    scope_string = " ".join(scope_names)

    token_response = get_token(
        cognito_config["pool_id"],
        cognito_config["client_id"],
        cognito_config["client_secret"],
        scope_string,
        region,
    )

    if "error" in token_response:
        raise RuntimeError(f"Failed to get auth token: {token_response['error']}")

    _token_cache["access_token"] = token_response["access_token"]
    _token_cache["expires_at"] = time.time() + token_response.get("expires_in", 3600)
    logger.info("Cognito token refreshed")
    return _token_cache["access_token"]


# ---------------------------------------------------------------------------
# Agent URL
# ---------------------------------------------------------------------------
def get_agent_url() -> str:
    config = ConfigManager()
    region = config.get_region()
    agent_arn = os.environ.get("AGENT_ARN", "") or config.get("agent_runtime.agent_arn", "")
    escaped = agent_arn.replace(":", "%3A").replace("/", "%2F")
    return f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{escaped}/invocations?qualifier=DEFAULT"


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------
class ChatRequest(BaseModel):
    message: str = Field(max_length=10000)
    session_id: Optional[str] = None


class ChatResponse(BaseModel):
    response: str
    session_id: str


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.get("/")
async def serve_index():
    index_path = Path(__file__).parent / "index.html"
    return FileResponse(index_path, media_type="text/html")


@app.get("/agent_graph.png")
async def serve_agent_graph():
    return FileResponse(Path(__file__).parent / "agent_graph.png", media_type="image/png")


@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.post("/api/chat", response_model=ChatResponse)
async def chat(request: ChatRequest, background_tasks: BackgroundTasks):
    session_id = request.session_id or str(uuid4())
    logger.info(f"Chat request | session={session_id} | message={request.message[:80]}...")

    auth_token = get_auth_token()
    agent_url = get_agent_url()

    headers = {
        "Authorization": f"Bearer {auth_token}",
        "X-Amzn-Trace-Id": (
            f"Root=1-{int(time.time()):08x}-{os.urandom(8).hex()};"
            f"Parent={os.urandom(8).hex()};Sampled=1"
        ),
        "Content-Type": "application/json",
        "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session_id,
    }

    final_text = ""
    trajectory: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=30.0, read=900.0, write=30.0, pool=30.0)) as client:
            async with client.stream("POST", agent_url, headers=headers, json={"prompt": request.message}) as resp:
                if resp.status_code != 200:
                    await resp.aread()
                    logger.error(f"Agent returned {resp.status_code}: {resp.text[:500]}")
                    logger.error(f"Agent URL: {agent_url}")
                    raise HTTPException(status_code=502, detail=f"Agent error ({resp.status_code}): {resp.text[:300]}")

                async for line in resp.aiter_lines():
                    if line.startswith("data: "):
                        event = json.loads(line[6:])
                        if event.get("type") == "progress":
                            node = event.get("node")
                            logger.info(f"Agent progress | session={session_id} | node={node}")
                            if node:
                                trajectory.append(node)
                        elif event.get("type") == "final_report":
                            final_text = event.get("content", "")
    except httpx.ReadTimeout:
        logger.error(f"Agent timed out | session={session_id}")
        raise HTTPException(status_code=504, detail="The agent took too long to respond. Please try a simpler query.")

    if not final_text:
        raise HTTPException(status_code=502, detail="Agent completed but returned no report.")

    logger.info(f"Agent responded | session={session_id} | length={len(final_text)}")

    background_tasks.add_task(
        _log_chat_interaction, session_id, request.message, final_text, trajectory
    )

    return ChatResponse(response=final_text, session_id=session_id)


def _log_chat_interaction(
    session_id: str, user_prompt: str, actual_output: str, trajectory: list[str]
) -> None:
    try:
        trace_id = generate_trace_id()
        append_trace(session_id, trace_id, user_prompt, actual_output, trajectory, CHAT_LOG_DIR)
    except Exception as e:
        logger.error(f"Failed to log chat interaction: {e}")
