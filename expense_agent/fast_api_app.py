# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import os
import base64
import json
import logging as std_logging
from pathlib import Path

import google.auth
from fastapi import FastAPI
from google.adk.cli.fast_api import get_fast_api_app
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from expense_agent.app_utils.telemetry import setup_telemetry
from expense_agent.app_utils.typing import Feedback

# Load .env file if it exists at the project root
env_path = Path(__file__).resolve().parents[1] / ".env"
if env_path.exists():
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                parts = line.split("=", 1)
                if len(parts) == 2:
                    key, val = parts
                    os.environ[key.strip()] = val.strip()

setup_telemetry()

# Configure standard console logging per instructions
std_logging.basicConfig(level=std_logging.INFO)
logger = std_logging.getLogger("expense_agent")

allow_origins = (
    os.getenv("ALLOW_ORIGINS", "").split(",") if os.getenv("ALLOW_ORIGINS") else None
)

# Artifact bucket for ADK (created by Terraform, passed via env var)
logs_bucket_name = os.environ.get("LOGS_BUCKET_NAME")

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# In-memory session configuration - no persistent storage
session_service_uri = None

artifact_service_uri = f"gs://{logs_bucket_name}" if logs_bucket_name else None

# otel_to_cloud=False to configure local-only telemetry per instructions
app: FastAPI = get_fast_api_app(
    agents_dir=AGENT_DIR,
    web=True,
    artifact_service_uri=artifact_service_uri,
    allow_origins=allow_origins,
    session_service_uri=session_service_uri,
    otel_to_cloud=False,
)
app.title = "ambient-expense-agent"
app.description = "API for interacting with the Agent ambient-expense-agent"


@app.post("/feedback")
def collect_feedback(feedback: Feedback) -> dict[str, str]:
    """Collect and log feedback.

    Args:
        feedback: The feedback data to log

    Returns:
        Success message
    """
    logger.info(f"Feedback logged: {feedback.model_dump()}")
    return {"status": "success"}


@app.post("/")
async def handle_pubsub_message(payload: dict):
    """
    Accepts Pub/Sub push messages (or raw JSON for testing),
    normalizes the subscription path to a short name, and feeds the expense
    into the graph workflow.
    """
    subscription_path = payload.get("subscription")
    message_data = None
    
    if "message" in payload and isinstance(payload["message"], dict):
        msg = payload["message"]
        raw_data = msg.get("data")
        if raw_data:
            try:
                # Decoded raw data might be base64 encoded
                decoded_bytes = base64.b64decode(raw_data)
                message_data = decoded_bytes.decode("utf-8")
            except Exception:
                message_data = raw_data
        else:
            message_data = json.dumps(payload)
    else:
        # Raw payload or local testing JSON
        message_data = json.dumps(payload)
        
    # Normalize subscription path to a short name
    # e.g., "projects/my-project/subscriptions/software-expenses" -> "software-expenses"
    short_subscription = "default-subscription"
    if subscription_path:
        short_subscription = subscription_path.split("/")[-1]
        
    logger.info(f"Normalized subscription path: {subscription_path} -> {short_subscription}")
    
    # Import root agent dynamically to avoid circular import issues
    from expense_agent.agent import root_agent
    
    session_service = InMemorySessionService()
    session = await session_service.create_session(
        user_id=short_subscription,
        app_name="expense_agent"
    )
    
    runner = Runner(agent=root_agent, session_service=session_service, app_name="expense_agent")
    
    new_message = types.Content(
        role="user",
        parts=[types.Part.from_text(text=message_data)]
    )
    
    logger.info(f"Triggering workflow for session={session.id}, user={short_subscription}")
    
    events = []
    async for event in runner.run_async(
        new_message=new_message,
        user_id=short_subscription,
        session_id=session.id
    ):
        events.append(event)
        
    # Extract the final output event or the human gate prompt if interrupted
    output_data = None
    interrupted_message = None
    for event in events:
        if event.output is not None:
            output_data = event.output
        if event.content and event.content.parts:
            for part in event.content.parts:
                if part.function_call and part.function_call.name == "adk_request_input":
                    interrupted_message = part.function_call.args.get("message")
            
    updated_session = await session_service.get_session(
        app_name="expense_agent",
        user_id=short_subscription,
        session_id=session.id
    )
    
    return {
        "status": "success",
        "interrupted": interrupted_message is not None,
        "prompt": interrupted_message,
        "output": output_data if interrupted_message is None else None,
        "state": updated_session.state if updated_session else {}
    }


# Main execution serving on port 8080
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)
