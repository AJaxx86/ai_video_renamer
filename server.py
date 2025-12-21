import os
import logging
from typing import Optional
from pathlib import Path
from fastapi import FastAPI, HTTPException, BackgroundTasks
from pydantic import BaseModel
from openai import OpenAI
import threading

# Import from our existing script
# We rely on smart_rename.py being in the same dir or PYTHONPATH
try:
    import smart_rename
    from smart_rename import AppConfig, process_single_file, move_file_to_library
except ImportError:
    # For testing/mocking if running standalone without the file
    smart_rename = None

app = FastAPI(title="AI Video Renamer Service")

# Setup Logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("server")

class RenameRequest(BaseModel):
    path: str
    destination: Optional[str] = None # If provided, moves file here
    api_key: Optional[str] = None # Optional override given by n8n
    delete_source_dir_if_empty: bool = True

class RenameResponse(BaseModel):
    status: str
    original_path: str
    new_path: Optional[str] = None
    moved_path: Optional[str] = None
    cost: float = 0.0
    logs: list[str] = []

# Global Config/Client
# We initialize on startup
config = None
client = None

@app.on_event("startup")
def startup_event():
    global config, client
    if smart_rename:
        config = smart_rename.AppConfig()
        # Ensure API Key is set (env var preferred in Docker)
        if not config.api_key:
             logger.warning("OPENROUTER_API_KEY not set in config/env. Requests may fail.")
        
        client = OpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=config.api_key,
        )
        logger.info("Service Started. AI Client Initialized.")

@app.get("/health")
def health_check():
    return {"status": "ok", "model": config.model if config else "unknown"}

@app.post("/process", response_model=RenameResponse)
def process_video(req: RenameRequest):
    """
    Processes a single video file.
    """
    if not smart_rename:
        raise HTTPException(status_code=500, detail="Renamer module not loaded")

    # Validate Path
    # In Docker, this path must be accessible via volume mount
    target_path = Path(req.path)
    
    if not target_path.exists():
        # Try prepending a default /data mount if relative
        if (Path("/data") / req.path).exists():
            target_path = Path("/data") / req.path
        else:
            raise HTTPException(status_code=404, detail=f"File not found: {req.path}")
            
    if not target_path.is_file():
         raise HTTPException(status_code=400, detail="Path must be a file, not a directory.")

    # Call the logic
    stop_event = threading.Event()
    
    # Determine Client (Global or Request-Specific)
    current_client = client
    if req.api_key:
        # Create a temporary client for this request
        current_client = OpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=req.api_key,
        )
    
    if not current_client:
         raise HTTPException(status_code=500, detail="API Key not set in Config or Request.")

    # Dummy callback
    def noop_cb(*args): pass
    
    try:
        orig, new_p, tokens, cost, logs = smart_rename.process_single_file(
            target_path, config, current_client, 0, noop_cb, stop_event
        )
        
        final_moved_path = None
        
        # If successfully renamed (or even if not, maybe we just move raw file?)
        # Logic: If renamed, new_p is set. If skipped, new_p is None.
        
        current_path = new_p if new_p else str(target_path)
        
        # Apply Rename (Smart Rename returns the Suggestion, but doesn't actually rename on disk in process_single_file?
        # WAIT. process_single_file returns 'renamed_path' as suggestion. 
        # But looks like it DOES NOT rename on disk inside process_single_file?
        # Checking smart_rename.py... 
        # It calculates suggestion but does NOT os.rename. run_apply_logic does that.
        # We need to apply it here.
        
        if new_p and new_p != orig:
            try:
                # smart_rename logic might have constructed new_p as relative or absolute.
                # It constructs new_full_path as absolute Path object usually.
                src = Path(orig)
                dst = Path(new_p)
                
                # Check collision again (race condition unlikely but good practice)
                if dst.exists():
                    # If we handled collision in suggestion, this shouldn't happen unless race
                    pass
                    
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.rename(src, dst)
                current_path = str(dst)
                logs.append(f"✅ Applied Rename: {dst.name}")
            except Exception as e:
                logs.append(f"❌ Implementation Rename Failed: {e}")
                raise HTTPException(status_code=500, detail=f"Rename failed: {e}")

        # Move Step
        if req.destination:
            # Determine is_feature based on duration logic existing in script
            # We can re-check or pass it out. 
            # Ideally process_single_file returned this info. It logs it.
            # We'll just assume based on file duration or smart_rename helper
            duration = smart_rename.get_video_duration(current_path)
            is_feature = duration > (config.min_movie_length * 60)
            
            final_moved_path = smart_rename.move_file_to_library(current_path, req.destination, is_feature)
            if final_moved_path:
                logs.append(f"🚚 Moved to: {final_moved_path}")
            else:
                logs.append("❌ Move failed")

        return {
            "status": "success",
            "original_path": str(target_path),
            "new_path": current_path,
            "moved_path": final_moved_path,
            "cost": cost,
            "logs": logs
        }

    except Exception as e:
        logger.error(f"Error: {e}")
        return {
            "status": "error",
            "original_path": str(target_path),
            "logs": [str(e)]
        }
