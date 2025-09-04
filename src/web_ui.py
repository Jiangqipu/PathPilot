import asyncio
import json
import uuid
from typing import Dict, List
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn

# Import your existing project components
from src.langgraph_app import LangGraphApp
from src.multi_mcp_manager import UnifiedLLMManager, MultiMCPManager
from langchain_core.messages import BaseMessage

# --- Application Setup ---
app = FastAPI()

# Mount a directory for static files (like index.html)
app.mount("/static", StaticFiles(directory="static"), name="static")

# --- Global Managers & State ---
# These are initialized once at startup and shared across all requests.
print("🔌 Initializing global managers...")
llm_manager = UnifiedLLMManager()
mcp_manager = MultiMCPManager()

# Session management: Each user/browser tab gets their own LangGraphApp instance.
# This keeps conversation histories separate.
session_apps: Dict[str, LangGraphApp] = {}

class ChatRequest(BaseModel):
    query: str
    model: str
    session_id: str

# --- API Endpoints ---
@app.get("/", response_class=HTMLResponse)
async def get_index():
    with open("static/index.html") as f:
        return HTMLResponse(content=f.read())

@app.get("/models")
async def get_models():
    """Endpoint to provide the list of available models to the frontend."""
    return {"models": [model.dict() for model in llm_manager.available_models]}

@app.post("/new_session")
async def new_session():
    """Endpoint for the client to request a new session ID."""
    session_id = str(uuid.uuid4())
    # Create a new app instance for this session
    session_apps[session_id] = LangGraphApp(llm_manager, mcp_manager)
    print(f"✨ New session created: {session_id}")
    return {"session_id": session_id}

@app.get("/stream/{session_id}")
async def stream_chat(session_id: str):
    """
    This is the Server-Sent Events (SSE) endpoint.
    The browser connects here to receive real-time updates.
    """
    if session_id not in session_apps:
        # This case should ideally not happen if the UI is correct
        async def error_generator():
            yield f"data: {json.dumps({'type': 'error', 'data': 'Invalid session ID'})}\n\n"
        return StreamingResponse(error_generator(), media_type="text/event-stream")

    # The queue that will connect the LangGraphApp's execution to this stream
    update_queue = asyncio.Queue()
    app_instance = session_apps[session_id]

    async def run_langgraph_in_background():
        """Runs the main app logic and puts updates into the queue."""
        try:
            # We pass the queue to the run method now
            await app_instance.run(app_instance.last_query, update_queue)
        except Exception as e:
            error_data = {"type": "error", "data": f"An error occurred: {str(e)}"}
            await update_queue.put(error_data)
        finally:
            # Signal the end of the stream
            await update_queue.put({"type": "end_of_stream"})

    # Start the LangGraph process in a background task
    asyncio.create_task(run_langgraph_in_background())

    async def event_generator():
        """Yields messages from the queue as they arrive."""
        while True:
            update = await update_queue.get()
            if update.get("type") == "end_of_stream":
                break
            # Format as a Server-Sent Event
            yield f"data: {json.dumps(update)}\n\n"
            
    return StreamingResponse(event_generator(), media_type="text/event-stream")

@app.post("/chat")
async def chat_endpoint(request: ChatRequest):
    """
    Receives the chat request, sets up the model and query, but doesn't block.
    The actual work and streaming happens in the /stream/{session_id} endpoint.
    """
    if request.session_id not in session_apps:
        return {"error": "Invalid session. Please start a new session."}
    
    app_instance = session_apps[request.session_id]
    
    # Set the selected model
    llm_manager.set_model_by_name(request.model)
    # Store the latest query to be used by the background task
    app_instance.last_query = request.query
    
    print(f"🚀 Kicking off query for session {request.session_id}: '{request.query}'")
    return {"status": "processing_started"}

async def startup_event():
    """Connects to MCP servers when the FastAPI app starts."""
    print("Connecting to MCP servers...")
    await mcp_manager.connect_all()
    print("✅ MCP servers connected.")

app.add_event_handler("startup", startup_event)

if __name__ == "__main__":
    print("Navigate to http://127.0.0.1:8000 in your browser.")
    # Use the server's public IP if you want to access it from another machine
    uvicorn.run(app, host="0.0.0.0", port=8000)
