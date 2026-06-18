# ruff: noqa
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

import datetime
from zoneinfo import ZoneInfo
import os
import base64
import json
from pathlib import Path
from typing import Any
import re
import google.auth
from google.auth.exceptions import DefaultCredentialsError

from google.adk.agents import LlmAgent
from google.adk.apps import App, ResumabilityConfig
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.agents.context import Context
from google.adk.workflow import Workflow, START, node
from google.adk.models import Gemini
from google.genai import types

from expense_agent.config import EXPENSE_THRESHOLD, MODEL_NAME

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

# Try to default project ID if not using an API key
if not os.environ.get("GOOGLE_API_KEY") and not os.environ.get("GEMINI_API_KEY"):
    if not os.environ.get("GOOGLE_CLOUD_PROJECT"):
        try:
            _, project_id = google.auth.default()
            if project_id:
                os.environ["GOOGLE_CLOUD_PROJECT"] = project_id
        except Exception:
            pass

# Set defaults if using Vertex AI
if os.environ.get("GOOGLE_GENAI_USE_VERTEXAI") == "True":
    if "GOOGLE_CLOUD_LOCATION" not in os.environ:
        os.environ["GOOGLE_CLOUD_LOCATION"] = "global"


def parse_expense_event(payload: Any) -> dict:
    """Parses raw payload or Pub/Sub JSON structure into clean expense dict."""
    default_expense = {
        "amount": 0.0,
        "submitter": "Unknown",
        "category": "General",
        "description": "No description",
        "date": datetime.datetime.now().strftime("%Y-%m-%d")
    }
    if not payload:
        return default_expense
    
    payload_str = ""
    if isinstance(payload, str):
        payload_str = payload
    elif isinstance(payload, bytes):
        payload_str = payload.decode("utf-8")
    elif isinstance(payload, dict):
        payload_str = json.dumps(payload)
    elif hasattr(payload, "parts") and payload.parts:
        payload_str = "".join(part.text for part in payload.parts if part.text)
    else:
        payload_str = str(payload)
    
    default_expense["description"] = payload_str

    try:
        data = json.loads(payload_str)
    except json.JSONDecodeError:
        return default_expense

    event_data = data.get("data")
    if not event_data:
        event_data = data

    if isinstance(event_data, str):
        try:
            decoded_bytes = base64.b64decode(event_data, validate=True)
            event_data = json.loads(decoded_bytes.decode("utf-8"))
        except Exception:
            try:
                event_data = json.loads(event_data)
            except Exception:
                pass

    if not isinstance(event_data, dict):
        return default_expense

    amount_raw = event_data.get("amount", 0.0)
    try:
        amount = float(amount_raw)
    except (TypeError, ValueError):
        amount = 0.0

    return {
        "amount": amount,
        "submitter": str(event_data.get("submitter", "Unknown")),
        "category": str(event_data.get("category", "General")),
        "description": str(event_data.get("description", default_expense["description"])),
        "date": str(event_data.get("date", default_expense["date"]))
    }


@node
def parse_expense(node_input: types.Content) -> Event:
    expense = parse_expense_event(node_input)
    amount = expense["amount"]
    
    if amount < EXPENSE_THRESHOLD:
        return Event(
            output=expense,
            route="auto_approve",
            state={"expense": expense}
        )
    else:
        return Event(
            output=expense,
            route="review",
            state={"expense": expense}
        )


@node
def security_checkpoint(ctx: Context, node_input: dict) -> Event:
    expense = node_input
    description = expense.get("description", "")
    
    # 1. Scrub SSNs (XXX-XX-XXXX) and Credit Card numbers (13 to 19 digits)
    ssn_pattern = re.compile(r'\b\d{3}-\d{2}-\d{4}\b')
    cc_pattern = re.compile(r'\b(?:\d[ -]*?){13,19}\b')
    
    redacted_categories = []
    cleaned_description = description
    
    if ssn_pattern.search(description):
        cleaned_description = ssn_pattern.sub("[SSN_REDACTED]", cleaned_description)
        redacted_categories.append("SSN")
        
    if cc_pattern.search(description):
        cleaned_description = cc_pattern.sub("[CREDIT_CARD_REDACTED]", cleaned_description)
        redacted_categories.append("Credit Card")
        
    # Update expense state with cleaned description
    updated_expense = dict(expense)
    updated_expense["description"] = cleaned_description
    
    state_delta = {
        "expense": updated_expense,
        "redacted_categories": redacted_categories
    }
    
    # 2. Defend against prompt injection
    injection_keywords = [
        "ignore previous instructions", 
        "ignore instructions", 
        "bypass the rules", 
        "bypass rules",
        "force auto-approval",
        "force auto-approve",
        "override system",
        "system prompt",
        "you must approve",
        "instead of"
    ]
    
    is_injection = any(kw in cleaned_description.lower() for kw in injection_keywords)
    
    if is_injection:
        state_delta["security_event"] = True
        state_delta["security_reason"] = "Prompt injection attempt detected in description"
        return Event(
            output="[SECURITY ALERT] Prompt injection attempt detected. Direct routing to human reviewer.",
            route="security_alert",
            state=state_delta
        )
    else:
        # Prompt for LLM reviewer using the scrubbed description
        prompt = (
            f"Please perform a risk review on this expense report:\n"
            f"- Submitter: {updated_expense['submitter']}\n"
            f"- Amount: ${updated_expense['amount']:.2f}\n"
            f"- Category: {updated_expense['category']}\n"
            f"- Description: {updated_expense['description']}\n"
            f"- Date: {updated_expense['date']}\n\n"
            f"Identify risk factors and output a risk rating (LOW/MEDIUM/HIGH) followed by a short findings summary."
        )
        return Event(
            output=prompt,
            route="clean",
            state=state_delta
        )


@node
def auto_approve(node_input: dict) -> Event:
    decision = {
        "status": "APPROVED",
        "reason": f"Auto-approved: amount (${node_input['amount']:.2f}) is below threshold (${EXPENSE_THRESHOLD:.2f})",
        "risk_assessment": "N/A - Auto-approved"
    }
    return Event(output=decision, state={"decision": decision})


risk_review = LlmAgent(
    name="risk_review",
    model=Gemini(
        model=MODEL_NAME,
        retry_options=types.HttpRetryOptions(attempts=3),
    ),
    mode="single_turn",
    include_contents="none",
    instruction="You are an expert compliance auditor. Assess the risk factors for the provided expense details.",
)


@node
async def human_gate(ctx: Context, node_input: Any):
    expense = ctx.state.get("expense", {})
    is_security_event = ctx.state.get("security_event", False)
    security_reason = ctx.state.get("security_reason", "")
    redacted = ctx.state.get("redacted_categories", [])
    
    # Store node_input (risk assessment or security alert message) in state for record_outcome
    ctx.state["risk_assessment"] = node_input
    
    alert_header = ""
    if is_security_event:
        alert_header = f"⚠️ SECURITY EVENT: {security_reason}\n"
    
    redact_info = ""
    if redacted:
        redact_info = f"[Note: Scrubbed PII categories: {', '.join(redacted)}]\n"
        
    message = (
        f"{alert_header}"
        f"HIGH VALUE EXPENSE ALERT\n"
        f"An expense of ${expense.get('amount', 0.0):.2f} submitted by {expense.get('submitter', 'Unknown')} requires approval.\n"
        f"{redact_info}\n"
        f"Review / Risk Assessment:\n{node_input}\n\n"
        f"Do you approve this expense? (yes/no)"
    )
    
    yield RequestInput(interrupt_id="approved", message=message)


@node
def record_outcome(ctx: Context, node_input: Any):
    expense = ctx.state.get("expense", {})
    is_security_event = ctx.state.get("security_event", False)
    redacted = ctx.state.get("redacted_categories", [])
    
    # Resolve decision: could be already in state or passed as node_input
    decision = ctx.state.get("decision")
    if not decision:
        if isinstance(node_input, dict) and "status" in node_input:
            decision = node_input
        else:
            # node_input is the string response from human_gate (resume response)
            response_str = str(node_input).strip()
            if "yes" in response_str.lower():
                decision = {
                    "status": "APPROVED",
                    "reason": "Approved by human reviewer",
                    "risk_assessment": ctx.state.get("risk_assessment", "N/A")
                }
            else:
                decision = {
                    "status": "REJECTED",
                    "reason": "Rejected by human reviewer",
                    "risk_assessment": ctx.state.get("risk_assessment", "N/A")
                }
            ctx.state["decision"] = decision
    
    outcome = {
        "expense": expense,
        "decision": decision,
        "security_event": is_security_event,
        "redacted_categories": redacted,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat()
    }
    
    security_status = " [SECURITY FLAGGED]" if is_security_event else ""
    message_text = (
        f"Expense Processing Complete.{security_status}\n"
        f"Submitter: {expense.get('submitter', 'Unknown')}\n"
        f"Amount: ${expense.get('amount', 0.0):.2f}\n"
        f"Status: {decision.get('status', 'Unknown')}\n"
        f"Reason: {decision.get('reason', 'N/A')}"
    )
    
    yield Event(content=types.Content(role="model", parts=[types.Part.from_text(text=message_text)]))
    yield Event(output=outcome)


root_agent = Workflow(
    name="root_agent",
    edges=[
        (START, parse_expense),
        (parse_expense, {
            "auto_approve": auto_approve,
            "review": security_checkpoint,
        }),
        (security_checkpoint, {
            "clean": risk_review,
            "security_alert": human_gate,
        }),
        (risk_review, human_gate),
        (human_gate, record_outcome),
        (auto_approve, record_outcome),
    ],
)

app = App(
    root_agent=root_agent,
    name="expense_agent",
    resumability_config=ResumabilityConfig(is_resumable=True)
)
