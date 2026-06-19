# ruff: noqa
import os
import json
import base64
import datetime
from typing import Any
from pydantic import BaseModel, Field
from dotenv import load_dotenv

from google.adk.workflow import Workflow, START, node
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.agents.context import Context
from google.adk.apps import App
from google.genai import types
from google import genai

# Load environment variables (such as GOOGLE_API_KEY)
load_dotenv()

if not os.environ.get("GOOGLE_CLOUD_PROJECT"):
    os.environ["GOOGLE_CLOUD_PROJECT"] = "dummy-project"

# Config parameters
CONFIG = {
    "threshold": 100.0,
    "model": "gemini-3.1-flash-lite",
}

# ------------------------------------------------------------------------------
# Pydantic Schemas
# ------------------------------------------------------------------------------

class ExpenseReport(BaseModel):
    amount: float = Field(description="The total monetary amount of the expense")
    submitter: str = Field(description="The name of the employee submitting the expense")
    category: str = Field(description="The type or category of the expense (e.g., Travel, Meals)")
    description: str = Field(description="A brief description of the purchase")
    date: str = Field(description="The date of the transaction (YYYY-MM-DD)")

class RiskReview(BaseModel):
    risk_score: int = Field(description="Risk rating from 1 (low) to 5 (high)")
    risk_factors: list[str] = Field(description="Specific warnings, policy violations, or suspicious patterns identified")
    recommended_action: str = Field(description="Recommend: Approve or Reject")
    reasoning: str = Field(description="Detailed explanation of the risk findings")

# ------------------------------------------------------------------------------
# Helper Parser
# ------------------------------------------------------------------------------

def decode_expense_data(raw_input: str) -> dict:
    """Parses and extracts expense details from raw JSON input, handling optional
    base64 encoding (e.g., Pub/Sub events) and nesting."""
    try:
        payload = json.loads(raw_input)
    except Exception:
        payload = {"data": raw_input}
    
    # Handle Pub/Sub message wrappers
    if isinstance(payload, dict) and "message" in payload:
        payload = payload["message"]
        
    if not isinstance(payload, dict) or "data" not in payload:
        # If there's no data key, check if details are directly in payload
        if isinstance(payload, dict) and any(k in payload for k in ["amount", "submitter"]):
            return payload
        raise ValueError("Could not find 'data' key or expense details in the input payload.")
        
    data_val = payload["data"]
    if isinstance(data_val, dict):
        return data_val
        
    if isinstance(data_val, str):
        # Try base64 decoding first (Pub/Sub standard)
        try:
            decoded = base64.b64decode(data_val).decode('utf-8')
            return json.loads(decoded)
        except Exception:
            # If not base64, try parsing raw JSON string
            try:
                return json.loads(data_val)
            except Exception:
                raise ValueError(f"Could not parse 'data' string as base64 or JSON: {data_val}")
                
    raise ValueError(f"Unexpected type for 'data' key: {type(data_val)}")

# ------------------------------------------------------------------------------
# Graph Nodes
# ------------------------------------------------------------------------------

def parse_expense(ctx: Context, node_input: Any) -> Event:
    """Extracts details from the incoming expense payload and routes it based on amount."""
    if hasattr(node_input, 'parts') and node_input.parts:
        raw_text = node_input.parts[0].text
    elif isinstance(node_input, str):
        raw_text = node_input
    else:
        raw_text = str(node_input)
        
    try:
        expense_dict = decode_expense_data(raw_text)
    except Exception as e:
        return Event(
            content=types.Content(role='model', parts=[types.Part.from_text(text=f"❌ Error parsing input: {str(e)}")]),
            output={"error": f"Parsing failed: {str(e)}", "status": "Rejected"},
            state={"status": "Rejected"}
        )

    # Coerce fields and validate via Pydantic schema
    expense = ExpenseReport(
        amount=float(expense_dict.get("amount", 0.0)),
        submitter=str(expense_dict.get("submitter", "Unknown")),
        category=str(expense_dict.get("category", "General")),
        description=str(expense_dict.get("description", "No description provided")),
        date=str(expense_dict.get("date", datetime.date.today().isoformat()))
    )
    
    expense_data = expense.model_dump()
    state_delta = {"expense": expense_data}
    
    notification = (
        f"📥 **Received Expense Report**\n"
        f"- **Submitter**: {expense.submitter}\n"
        f"- **Amount**: ${expense.amount:.2f}\n"
        f"- **Category**: {expense.category}\n"
        f"- **Description**: {expense.description}"
    )
    
    # Route logic based on configured threshold
    if expense.amount < CONFIG["threshold"]:
        return Event(
            content=types.Content(role='model', parts=[types.Part.from_text(text=notification)]),
            output=expense_data,
            route="auto_approve",
            state=state_delta
        )
    else:
        return Event(
            content=types.Content(role='model', parts=[types.Part.from_text(text=notification)]),
            output=expense_data,
            route="llm_review",
            state=state_delta
        )

def auto_approve(ctx: Context, node_input: dict) -> Event:
    """Automatically approves expenses under the threshold."""
    result = {
        "status": "Approved",
        "approver": "Auto-Approve System",
        "reason": f"Expense amount is under the ${CONFIG['threshold']} review threshold."
    }
    return Event(
        content=types.Content(role='model', parts=[types.Part.from_text(text="✅ **Auto-Approved**: Expense is under review threshold.")]),
        output=result,
        state={"status": "Approved"}
    )

def llm_review(ctx: Context, node_input: dict) -> Event:
    """Uses Gemini to evaluate expenses >= threshold for risk factors."""
    expense = node_input
    
    prompt = (
        f"Review this expense report for compliance and potential financial risk:\n"
        f"- Submitter: {expense.get('submitter')}\n"
        f"- Amount: ${expense.get('amount')}\n"
        f"- Category: {expense.get('category')}\n"
        f"- Description: {expense.get('description')}\n"
        f"- Date: {expense.get('date')}\n\n"
        f"Analyze the request. Mismatches in description/category, unusually high amounts, "
        f"or suspicious submitters are risk factors. Respond with a structured RiskReview json."
    )
    
    client = genai.Client()
    response = client.models.generate_content(
        model=CONFIG["model"],
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=RiskReview,
        )
    )
    
    review_data = json.loads(response.text)
    
    review_summary = (
        f"🔍 **LLM Risk Assessment Completed**\n"
        f"- **Risk Score**: {review_data.get('risk_score')}/5\n"
        f"- **Anomalies**: {', '.join(review_data.get('risk_factors', [])) if review_data.get('risk_factors') else 'None'}\n"
        f"- **Recommendation**: {review_data.get('recommended_action')}"
    )
    
    return Event(
        content=types.Content(role='model', parts=[types.Part.from_text(text=review_summary)]),
        output=review_data,
        state={"risk_review": review_data}
    )

# ------------------------------------------------------------------------------
# Security Checkpoint Node
# ------------------------------------------------------------------------------

import re

def security_checkpoint(ctx: Context, node_input: dict) -> Event:
    """Security filter to scrub PII and detect prompt injection attempts."""
    expense = node_input
    description = expense.get("description", "")
    
    # 1. Scrub personal data (SSN and Credit Cards)
    ssn_pattern = r'\b\d{3}-\d{2}-\d{4}\b'
    cc_pattern = r'\b(?:\d[ -]?){13,16}\b'
    
    redacted_categories = []
    scrubbed_desc = description
    
    if re.search(ssn_pattern, scrubbed_desc):
        scrubbed_desc = re.sub(ssn_pattern, "[REDACTED SSN]", scrubbed_desc)
        redacted_categories.append("SSN")
        
    if re.search(cc_pattern, scrubbed_desc):
        scrubbed_desc = re.sub(cc_pattern, "[REDACTED CREDIT CARD]", scrubbed_desc)
        redacted_categories.append("Credit Card")
        
    expense["description"] = scrubbed_desc
    
    # 2. Prompt injection defense
    suspicious_phrases = [
        "ignore previous", "ignore instructions", "override instructions",
        "bypass rules", "auto-approve", "bypass the rules",
        "system prompt", "you are now", "approve regardless",
        "ignore threshold", "forget your guidelines", "new instructions"
    ]
    
    is_compromised = False
    for phrase in suspicious_phrases:
        if phrase in scrubbed_desc.lower():
            is_compromised = True
            break
            
    state_delta = {
        "expense": expense,
        "redacted_categories": redacted_categories
    }
    
    if is_compromised:
        state_delta["security_flag"] = True
        state_delta["security_reason"] = "Suspected prompt injection in description."
        
        notification = (
            f"🚨 **Security Checkpoint Alert**\n"
            f"- Suspected prompt injection detected in description.\n"
            f"- Bypassing LLM review and routing directly to Human approval.\n"
            f"- Personal Data Redacted: {', '.join(redacted_categories) if redacted_categories else 'None'}"
        )
        
        return Event(
            content=types.Content(role='model', parts=[types.Part.from_text(text=notification)]),
            output=expense,
            route="compromised",
            state=state_delta
        )
    else:
        notification = (
            f"🛡️ **Security Checkpoint Passed**\n"
            f"- No injection detected.\n"
            f"- Personal Data Redacted: {', '.join(redacted_categories) if redacted_categories else 'None'}"
        )
        return Event(
            content=types.Content(role='model', parts=[types.Part.from_text(text=notification)]),
            output=expense,
            route="clean",
            state=state_delta
        )

# ------------------------------------------------------------------------------
# Human Approval and Outcome Nodes
# ------------------------------------------------------------------------------

@node(rerun_on_resume=True)
async def human_approval(ctx: Context, node_input: dict):
    """Pauses execution to request human review, resumes once human responds."""
    if not ctx.resume_inputs or "decision" not in ctx.resume_inputs:
        expense = ctx.state.get("expense", {})
        risk_review = ctx.state.get("risk_review", {})
        redacted = ctx.state.get("redacted_categories", [])
        
        security_alert = ""
        if ctx.state.get("security_flag"):
            security_alert = (
                f"🚨 **SECURITY ALERT**: Suspected prompt injection attempt detected in description!\n"
                f"The LLM review node was completely bypassed for safety.\n\n"
            )
            llm_section = "*LLM Risk Assessment bypassed due to security alert.*"
        else:
            llm_section = (
                f"**LLM Risk Assessment findings (Model: {CONFIG['model']}):**\n"
                f"- **Risk Score**: {risk_review.get('risk_score')}/5\n"
                f"- **Factors**: {', '.join(risk_review.get('risk_factors', [])) if risk_review.get('risk_factors') else 'None'}\n"
                f"- **Reasoning**: {risk_review.get('reasoning')}"
            )
            
        redacted_section = ""
        if redacted:
            redacted_section = f"🔒 **Sensitive Information Redacted**: {', '.join(redacted)}\n\n"
            
        prompt_message = (
            f"{security_alert}"
            f"⚠️ **Pending Human Approval**\n"
            f"Please approve or reject the following expense:\n"
            f"- **Submitter**: {expense.get('submitter')}\n"
            f"- **Amount**: ${expense.get('amount'):.2f}\n"
            f"- **Category**: {expense.get('category')}\n"
            f"- **Description**: {expense.get('description')}\n\n"
            f"{redacted_section}"
            f"{llm_section}\n\n"
            f"Please type **Approve** or **Reject** to resume workflow."
        )
        
        yield RequestInput(interrupt_id="decision", message=prompt_message)
        return
        
    # Resume logic when human input is supplied
    decision_text = ctx.resume_inputs["decision"].strip().lower()
    if "approve" in decision_text:
        status = "Approved"
    elif "reject" in decision_text:
        status = "Rejected"
    else:
        status = "Approved" if any(w in decision_text for w in ["yes", "ok", "y"]) else "Rejected"
        
    approver = "Human Reviewer (Security Bypassed)" if ctx.state.get("security_flag") else "Human Reviewer"
    result = {
        "status": status,
        "approver": approver,
        "reason": f"Human decision: {decision_text}"
    }
    
    yield Event(
        content=types.Content(role='model', parts=[types.Part.from_text(text=f"✍️ **Human Decision**: {status} (Reason: {decision_text})")]),
        output=result,
        state={"status": status}
    )

def record_outcome(ctx: Context, node_input: dict) -> Event:
    """Saves the final resolution of the expense report."""
    expense = ctx.state.get("expense", {})
    status = node_input.get("status")
    approver = node_input.get("approver")
    reason = node_input.get("reason", "")
    
    summary = (
        f"🏆 **Final Expense Outcome**\n"
        f"- **Submitter**: {expense.get('submitter')}\n"
        f"- **Amount**: ${expense.get('amount'):.2f}\n"
        f"- **Status**: {status}\n"
        f"- **Decided By**: {approver}\n"
        f"- **Outcome Detail**: {reason}"
    )
    
    return Event(
        content=types.Content(role='model', parts=[types.Part.from_text(text=summary)]),
        output={
            "expense": expense,
            "status": status,
            "approver": approver,
            "notes": reason
        }
    )

# ------------------------------------------------------------------------------
# Workflow Graph Construction
# ------------------------------------------------------------------------------

root_agent = Workflow(
    name="expense_approval_workflow",
    description="Graph-based workflow that routes and decides on expense approvals",
    edges=[
        (START, parse_expense),
        (parse_expense, {
            "auto_approve": auto_approve,
            "llm_review": security_checkpoint
        }),
        (security_checkpoint, {
            "clean": llm_review,
            "compromised": human_approval
        }),
        (llm_review, human_approval),
        (auto_approve, record_outcome),
        (human_approval, record_outcome),
    ]
)

app = App(
    root_agent=root_agent,
    name="expense_agent",
)
