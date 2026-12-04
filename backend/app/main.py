"""Application assembly. API handlers live in app.api.v1."""
from pathlib import Path

if __name__ == "__main__":
    import os
    import sys

    # Direct execution in an IDE must use the same paths as the CLI launcher.
    _backend_dir = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(_backend_dir))
    os.chdir(_backend_dir)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from app.config.settings import settings
from app.core.lifecycle import lifespan
from app.core.logging import setup_logging
from app.api.router import router
from app.api.v1.socketio_server import sio
import socketio

setup_logging()
app = FastAPI(title="电商智能客服系统", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings().cors_origins.split(",")],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(router)

_frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _frontend_dist.exists():
    app.mount("/", StaticFiles(directory=_frontend_dist, html=True), name="frontend")

# Keep the existing FastAPI HTTP and native WebSocket routes, and add the
# Socket.IO endpoint on the same Uvicorn port.
app = socketio.ASGIApp(sio, other_asgi_app=app)


if __name__ == "__main__":
    import uvicorn

    # Keep a single process so PyCharm breakpoints work without a reloader.
    uvicorn.run(app, host="0.0.0.0", port=8001, log_config=None)
