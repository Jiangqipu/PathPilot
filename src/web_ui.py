import asyncio
import json
import uuid
from typing import Dict, List, Optional
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from src.unified_llm_manager import UnifiedLLMManager
from src.multi_mcp_manager import MultiMCPManager
from src.langgraph_app import LangGraphApp
from langchain_core.messages import BaseMessage

# --- Application Setup ---
app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")

# --- Global Managers & State ---
print("🔌 Initializing global managers...")
llm_manager = UnifiedLLMManager()
mcp_manager = MultiMCPManager()
session_apps: Dict[str, LangGraphApp] = {}
session_queues: Dict[str, asyncio.Queue] = {}

# --- API Endpoints ---
@app.get("/", response_class=HTMLResponse)
async def get_index():
    with open("static/index.html") as f:
        return HTMLResponse(content=f.read())

@app.get("/models")
async def get_models():
    return {"models": [model.dict() for model in llm_manager.available_models]}

@app.post("/new_session")
async def new_session():
    session_id = str(uuid.uuid4())
    session_apps[session_id] = LangGraphApp(llm_manager, mcp_manager)
    session_queues[session_id] = asyncio.Queue()
    print(f"✨ New session created: {session_id}")
    return {"session_id": session_id}

@app.get("/session_state/{session_id}")
async def get_session_state(session_id: str):
    if session_id not in session_apps: return {"error": "Invalid session"}
    app_instance = session_apps[session_id]
    history = app_instance.conversation_history
    last_message_summary = ""
    if history:
        last_message = history[-1]
        last_message_summary = f"{type(last_message).__name__}: {str(last_message.content)[:50]}..."
    return {"session_id": session_id, "history_length": len(history), "last_message_summary": last_message_summary}

@app.get("/stream/{session_id}")
async def stream_chat(session_id: str, query: str, model: str, request: Request):
    """此接口现在接收所有参数，并负责所有工作。"""
    if session_id not in session_apps or session_id not in session_queues:
        async def error_generator(): yield f"data: {json.dumps({'type': 'error', 'data': 'Invalid session ID'})}\n\n"
        return StreamingResponse(error_generator(), media_type="text/event-stream")

    app_instance = session_apps[session_id]
    queue = session_queues[session_id]
    
    llm_manager.set_model_by_name(model)
    print(f"🚀 Task started for session {session_id}: '{query}'")

    async def run_langgraph_in_background():
        try:
            await app_instance.run(query, queue)
        except Exception as e:
            await queue.put({"type": "error", "data": f"An error occurred: {str(e)}"})
        finally:
            await queue.put({"type": "end_of_stream"})

    async def event_generator():
        task = asyncio.create_task(run_langgraph_in_background())
        while True:
            try:
                update = await queue.get()
                if await request.is_disconnected():
                    print(f"Client for session {session_id} disconnected.")
                    task.cancel(); break
                if update.get("type") == "end_of_stream": break
                yield f"data: {json.dumps(update)}\n\n"
            except asyncio.CancelledError: break
            
    return StreamingResponse(event_generator(), media_type="text/event-stream")

async def startup_event():
    print("Connecting to MCP servers...")
    await mcp_manager.connect_all()
    print("✅ MCP servers connected.")

app.add_event_handler("startup", startup_event)

if __name__ == "__main__":
    print("Navigate to http://127.0.0.1:8090 in your browser.")
    uvicorn.run("src.web_ui:app", host="0.0.0.0", port=8090, reload=True)
