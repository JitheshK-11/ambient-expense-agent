# ruff: noqa
import os
import json
import base64
import logging
from typing import Optional, Any
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
import uvicorn
from dotenv import load_dotenv

# Set telemetry configuration before importing ADK/Gemini
os.environ["GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY"] = "false"
os.environ["OTEL_SDK_DISABLED"] = "true"  # Disable OTel SDK globally for local console logs

from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google.genai import types

# Import the ADK agent from our package
from expense_agent.agent import root_agent

# Configure standard Python logging for console logs
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("expense_agent.server")

# Load environment variables
load_dotenv()

# Ensure we have a project ID fallback
if not os.environ.get("GOOGLE_CLOUD_PROJECT"):
    os.environ["GOOGLE_CLOUD_PROJECT"] = "dummy-project"

app = FastAPI(
    title="Ambient Expense Approval Agent",
    description="Local web service accepting Pub/Sub triggers to execute ADK 2.0 graph workflow."
)

# Initialize Session Service (SQLite file for readable persistent sessions)
db_path = os.path.join("expense_agent", ".adk", "session.db")
os.makedirs(os.path.dirname(db_path), exist_ok=True)
session_service = DatabaseSessionService(db_url=f"sqlite+aiosqlite:///{db_path}")

# Models for Pub/Sub Request according to GCP guidelines
class PubSubMessage(BaseModel):
    data: Optional[str] = Field(None, description="Base64-encoded payload")
    attributes: Optional[dict[str, str]] = Field(None, description="Message attributes")
    messageId: Optional[str] = Field(None, description="Unique message ID")
    publishTime: Optional[str] = Field(None, description="Publish timestamp")

class PubSubTriggerRequest(BaseModel):
    message: PubSubMessage
    subscription: Optional[str] = Field(None, description="Fully qualified subscription name")

class TriggerResponse(BaseModel):
    status: str
    session_id: str

@app.post("/apps/expense_agent/trigger/pubsub", response_model=TriggerResponse)
async def trigger_pubsub(req: PubSubTriggerRequest):
    # Gotcha: normalize subscription path (e.g. projects/p/subscriptions/s) down to short name s
    raw_sub = req.subscription or "pubsub-caller"
    short_sub_name = raw_sub.split("/")[-1]
    
    # Session user_id is set to the normalized short subscription name
    user_id = short_sub_name
    
    # Decode Pub/Sub message data
    decoded_data = None
    data_payload = None
    if req.message.data:
        try:
            decoded_bytes = base64.b64decode(req.message.data)
            decoded_data = decoded_bytes.decode("utf-8")
            try:
                data_payload = json.loads(decoded_data)
            except json.JSONDecodeError:
                data_payload = decoded_data
        except Exception as e:
            logger.exception("Failed to decode base64 Pub/Sub data")
            raise HTTPException(status_code=400, detail=f"Failed to decode base64 data: {e}")
            
    # Wrap in payload structure parsed by parse_expense
    message_dict = {
        "data": data_payload,
        "attributes": req.message.attributes or {}
    }
    message_text = json.dumps(message_dict)
    
    logger.info(
        "Received Pub/Sub event: subscription=%s (normalized to %s), messageId=%s",
        raw_sub, user_id, req.message.messageId
    )
    
    # Generate a unique session ID for this trigger invocation
    import uuid
    session_id = str(uuid.uuid4())
    
    # Create the session database record
    await session_service.create_session(
        app_name="expense_agent",
        user_id=user_id,
        session_id=session_id
    )
    
    # Create the ADK runner
    runner = Runner(
        agent=root_agent,
        app_name="expense_agent",
        session_service=session_service
    )
    
    # Execute the agent workflow asynchronously
    try:
        new_msg = types.Content(role="user", parts=[types.Part.from_text(text=message_text)])
        
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=new_msg
        ):
            # Log agent events to standard console logging
            if event.content and event.content.parts:
                for part in event.content.parts:
                    if part.text:
                        logger.info("Agent Output Event: %s", part.text.strip())
            if event.output is not None:
                logger.info("Workflow Final Result: %s", event.output)
                
    except Exception as e:
        logger.exception("Workflow execution failed")
        raise HTTPException(status_code=500, detail=f"Workflow execution failed: {e}")
        
    return TriggerResponse(status="success", session_id=session_id)

if __name__ == "__main__":
    uvicorn.run("expense_agent.agent_server:app", host="127.0.0.1", port=8080)
