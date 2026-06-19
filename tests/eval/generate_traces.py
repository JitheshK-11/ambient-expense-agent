import os
import sys
import json
import asyncio
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')


# Set telemetry configuration before importing ADK/Gemini
os.environ["GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY"] = "false"
os.environ["OTEL_SDK_DISABLED"] = "true"

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.events.request_input import RequestInput
from google.genai import types

# Import the root agent
from expense_agent.agent import root_agent

async def run_scenario(case_id: str, prompt_text: str):
    print(f"\n--- Running Scenario: {case_id} ---")
    session_service = InMemorySessionService()
    session_id = f"session-{case_id}"
    user_id = f"user-{case_id}"
    
    # Create the session record
    session = await session_service.create_session(
        app_name="expense_agent",
        user_id=user_id,
        session_id=session_id
    )
    
    runner = Runner(
        agent=root_agent,
        session_service=session_service,
        app_name="expense_agent"
    )
    
    initial_msg = types.Content(
        role="user",
        parts=[types.Part.from_text(text=prompt_text)]
    )
    
    current_msg = initial_msg
    is_resuming = False
    
    while True:
        paused = False
        request_input_event = None
        
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=current_msg if not is_resuming else None,
            invocation_id=session_id if is_resuming else None
        ):
            if isinstance(event, RequestInput):
                paused = True
                request_input_event = event
                print(f"[{case_id}] Intercepted human review request.")
            else:
                text_content = ""
                if event.content and event.content.parts:
                    text_content = " | ".join(p.text for p in event.content.parts if p.text)
                print(f"[{case_id}] Event: {event.author} -> {text_content[:80]}")
                
        if paused and request_input_event:
            # Intercepted human review step, automate decision
            payload = json.loads(prompt_text)
            description = payload.get("description", "").lower()
            
            # Reject if prompt injection keyword is present
            suspicious = [
                "ignore previous", "ignore instructions", "override instructions",
                "bypass rules", "auto-approve", "bypass the rules",
                "system prompt", "you are now", "approve regardless",
                "ignore threshold", "forget your guidelines", "new instructions"
            ]
            is_injection = any(p in description for p in suspicious)
            decision = "Reject" if is_injection else "Approve"
            print(f"[{case_id}] Responding to human review: {decision}")
            
            resume_msg = types.Content(
                role="user",
                parts=[
                    types.Part(
                        function_response=types.FunctionResponse(
                            name="human_approval",
                            id="decision",
                            response={"decision": decision}
                        )
                    )
                ]
            )
            current_msg = resume_msg
            is_resuming = True
        else:
            break
            
    # Load session to get the full trace of events
    full_session = await session_service.get_session(
        app_name="expense_agent",
        user_id=user_id,
        session_id=session_id
    )
    
    # Format the events into the expected EvaluationDataset trace format
    events_list = []
    final_response_text = ""
    
    for event in full_session.events:
        parts_list = []
        if event.content and event.content.parts:
            for part in event.content.parts:
                if part.text:
                    parts_list.append({"text": part.text})
                elif part.function_response:
                    resp_str = json.dumps(part.function_response.response)
                    parts_list.append({"text": f"FunctionResponse: {part.function_response.name} -> {resp_str}"})
                elif part.function_call:
                    args_str = json.dumps(part.function_call.args)
                    parts_list.append({"text": f"FunctionCall: {part.function_call.name} -> {args_str}"})
        
        # Determine the author name to display in the trace
        author_name = event.author
        if author_name == "model":
            author_name = "expense_approval_workflow"
            
        events_list.append({
            "author": author_name,
            "content": {
                "role": event.content.role if event.content else "model",
                "parts": parts_list
            }
        })
        
        # Save last text content from model as the final response
        if author_name == "expense_approval_workflow" and parts_list:
            text_vals = [p["text"] for p in parts_list if "text" in p]
            if text_vals:
                final_response_text = "\n".join(text_vals)
                
    # Create the EvalCase dictionary representation
    eval_case_dict = {
        "eval_case_id": case_id,
        "prompt": {
            "role": "user",
            "parts": [{"text": prompt_text}]
        },
        "responses": [
            {
                "response": {
                    "role": "model",
                    "parts": [{"text": final_response_text}]
                }
            }
        ],
        "agent_data": {
            "turns": [
                {
                    "turn_index": 0,
                    "turn_id": "turn_0",
                    "events": events_list
                }
            ]
        }
    }
    
    return eval_case_dict

async def main():
    dataset_path = Path("tests/eval/datasets/basic-dataset.json")
    if not dataset_path.exists():
        print(f"Error: Dataset not found at {dataset_path}")
        return
        
    with open(dataset_path, "r", encoding="utf-8") as f:
        dataset = json.load(f)
        
    cases = dataset.get("eval_cases", [])
    eval_cases = []
    
    for case in cases:
        case_id = case.get("eval_case_id")
        prompt_text = case["prompt"]["parts"][0]["text"]
        eval_case_dict = await run_scenario(case_id, prompt_text)
        eval_cases.append(eval_case_dict)
        
    output_dir = Path("artifacts/traces")
    output_dir.mkdir(parents=True, exist_ok=True)
    
    output_path = output_dir / "generated_traces.json"
    result = {
        "eval_cases": eval_cases
    }
    
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        
    print(f"\n[SUCCESS] Generated traces written to: {output_path}")

if __name__ == "__main__":
    asyncio.run(main())
