"""Lightweight logger that writes chat interactions to per-session JSON files."""

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


def generate_trace_id() -> str:
    return os.urandom(6).hex()


def append_trace(
    session_id: str,
    trace_id: str,
    user_prompt: str,
    actual_output: str,
    actual_trajectory: list[str],
    log_dir: Path,
) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    file_path = log_dir / f"{session_id}.json"

    if file_path.exists():
        with open(file_path, "r") as f:
            data = json.load(f)
    else:
        data = {"session_id": session_id, "traces": []}

    data["traces"].append(
        {
            "trace_id": trace_id,
            "user_prompt": user_prompt,
            "actual_output": actual_output,
            "actual_trajectory": actual_trajectory,
        }
    )

    with open(file_path, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    logger.info(f"Logged trace {trace_id} for session {session_id}")
