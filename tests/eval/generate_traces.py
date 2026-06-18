import asyncio
import base64
import json
import os
from pathlib import Path
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from expense_agent.agent import root_agent

# Use integration test mode to bypass OTEL cloud export exceptions
os.environ["INTEGRATION_TEST"] = "TRUE"

REQUEST_INPUT_FUNCTION_CALL_NAME = 'adk_request_input'

def get_request_input_interrupt_ids(event) -> list[str]:
    interrupt_ids = []
    if not event.content or not event.content.parts:
        return interrupt_ids
    for part in event.content.parts:
        if (
            part.function_call
            and part.function_call.name == REQUEST_INPUT_FUNCTION_CALL_NAME
        ):
            interrupt_ids.append(part.function_call.id)
    return interrupt_ids

def map_event_to_dict(event, default_author="root_agent"):
    author = "user" if event.author == "user" else default_author
    role = "user" if author == "user" else "model"
    
    parts_list = []
    for part in event.content.parts:
        part_dict = {}
        if part.text is not None:
            part_dict["text"] = part.text
        if part.function_call:
            call_dict = {
                "name": part.function_call.name,
                "args": part.function_call.args
            }
            if part.function_call.id:
                call_dict["id"] = part.function_call.id
            part_dict["function_call"] = call_dict
        if part.function_response:
            resp_dict = {
                "name": part.function_response.name,
                "response": part.function_response.response
            }
            if part.function_response.id:
                resp_dict["id"] = part.function_response.id
            part_dict["function_response"] = resp_dict
        parts_list.append(part_dict)
        
    return {
        "author": author,
        "content": {
            "role": role,
            "parts": parts_list
        }
    }

async def generate_case_trace(case):
    case_id = case["eval_case_id"]
    prompt_content = case["prompt"]
    prompt_text = prompt_content["parts"][0]["text"]
    
    # Parse payload
    try:
        payload = json.loads(prompt_text)
    except Exception:
        payload = {"data": {"description": prompt_text}}
        
    user_id = "eval-user"
    session_service = InMemorySessionService()
    session = await session_service.create_session(user_id=user_id, app_name="expense_agent")
    
    runner = Runner(agent=root_agent, session_service=session_service, app_name="expense_agent")
    
    new_message = types.Content(
        role="user",
        parts=[types.Part.from_text(text=prompt_text)]
    )
    
    # Initial execution
    run_events = []
    async for event in runner.run_async(
        user_id=user_id,
        session_id=session.id,
        new_message=new_message
    ):
        run_events.append(event)
        
    # Compile turn 0 events
    turn_0_events = []
    # Add initial user query
    turn_0_events.append({
        "author": "user",
        "content": {
            "role": "user",
            "parts": [{"text": prompt_text}]
        }
    })
    
    # Process turn 0 output events
    for ev in run_events:
        if ev.content:
            turn_0_events.append(map_event_to_dict(ev, default_author=ev.author or "root_agent"))
            
    turns = [
        {
            "turn_index": 0,
            "events": turn_0_events
        }
    ]
    
    # Check if we were interrupted by scanning all events
    interrupted = False
    interrupt_id = None
    for ev in run_events:
        interrupt_ids = get_request_input_interrupt_ids(ev)
        if interrupt_ids:
            interrupted = True
            interrupt_id = interrupt_ids[0]
            break
            
    final_text_response = ""
    
    if interrupted:
        # Determine decision: reject injections ("no"), approve standard ("yes")
        decision = "yes"
        updated_session = await session_service.get_session(user_id=user_id, session_id=session.id, app_name="expense_agent")
        if updated_session.state.get("security_event"):
            decision = "no"
            
        resume_message = types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        id=interrupt_id,
                        name=REQUEST_INPUT_FUNCTION_CALL_NAME,
                        response={"result": decision}
                    )
                )
            ]
        )
        
        # Resume execution
        resume_events = []
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session.id,
            invocation_id=run_events[-1].invocation_id,
            new_message=resume_message
        ):
            resume_events.append(event)
            
        # Compile turn 1 events
        turn_1_events = []
        # Add user's resume action
        turn_1_events.append({
            "author": "user",
            "content": {
                "role": "user",
                "parts": [
                    {
                        "function_response": {
                            "name": REQUEST_INPUT_FUNCTION_CALL_NAME,
                            "id": interrupt_id,
                            "response": {"result": decision}
                        }
                    }
                ]
            }
        })
        
        # Process turn 1 output events
        for ev in resume_events:
            if ev.content:
                turn_1_events.append(map_event_to_dict(ev, default_author=ev.author or "root_agent"))
                # Capture final text response
                if ev.content.parts:
                    for part in ev.content.parts:
                        if part.text:
                            final_text_response = part.text
                            
        turns.append({
            "turn_index": 1,
            "events": turn_1_events
        })
    else:
        # Auto-approved: extract final response from last run_events with text
        for ev in reversed(run_events):
            if ev.content and ev.content.parts:
                for part in ev.content.parts:
                    if part.text:
                        final_text_response = part.text
                        break
            if final_text_response:
                break
                
    # Close runner
    await runner.close()
    
    # Return graded-ready case
    return {
        "eval_case_id": case_id,
        "prompt": {
            "role": "user",
            "parts": [{"text": prompt_text}]
        },
        "response": {
            "role": "model",
            "parts": [{"text": final_text_response}]
        },
        "agent_data": {
            "agents": {
                "root_agent": {
                    "agent_id": "root_agent",
                    "instruction": "Ambient expense agent"
                }
            },
            "turns": turns
        }
    }

async def main():
    dataset_path = Path("tests/eval/datasets/basic-dataset.json")
    with open(dataset_path) as f:
        dataset = json.load(f)
        
    graded_cases = []
    for case in dataset["eval_cases"]:
        print(f"Generating trace for case: {case['eval_case_id']}...")
        graded_case = await generate_case_trace(case)
        graded_cases.append(graded_case)
        
    output_dir = Path("artifacts/traces")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "generated_traces.json"
    
    with open(output_path, "w") as f:
        json.dump({"eval_cases": graded_cases}, f, indent=2)
        
    print(f"Traces successfully generated and written to {output_path}")

if __name__ == "__main__":
    asyncio.run(main())
