import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import PoolTimeout, TooManyRequests
from anyio import to_thread
from . import actions, agents, artifacts, auth, automation, connectors, domain, hub, runs, runtime
from .db import pool


@asynccontextmanager
async def lifespan(app):
    to_thread.current_default_thread_limiter().total_tokens = 12
    pool()
    async with agents.mcp_session_manager.run():
        yield
    pool().close()
    pool.cache_clear()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
for module in (auth, connectors, domain, automation, agents, actions, runtime, runs, artifacts, hub):
    app.include_router(module.router)
agents.mount_mcp(app)
assets = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=assets), name="static")


@app.middleware("http")
async def origin_check(request: Request, call_next):
    origin = os.environ["PUBLIC_ORIGIN"]
    if (
        request.url.path.startswith("/api/")
        and request.method not in ("GET", "HEAD", "OPTIONS")
        and request.headers.get("origin") != origin
    ):
        return JSONResponse({"detail": "Invalid request origin"}, status_code=403)
    path = request.url.path
    if os.getenv("ORBIT_HQ_MODE") == "1" and path.startswith(("/runtime/v1/", "/api/oauth/")):
        return JSONResponse({"detail":"Legacy device execution and provider callbacks are disabled"},status_code=403)
    if path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.cookies.get(hub.COOKIE) and not path.startswith("/api/v2/"):
            return JSONResponse({"detail": "Open the owner browser profile"}, status_code=403)
        if os.getenv("ORBIT_HQ_MODE") == "1" and not path.startswith("/api/v2/") and not re.fullmatch(
            r"/api/(login|logout|password|personas|personas/\d+(?:/wiki/[a-z0-9_-]+)?|profiles|tasks|tasks/\d+/(claim|complete)|schedules|schedules/\d+/(pause|resume)|drafts|drafts/\d+|agent-keys(?:/\d+/revoke)?)", path):
            return JSONResponse({"detail": "This operation is disabled in HQ mode"}, status_code=403)
    response = await call_next(request)
    if path.startswith(("/api/v2/", "/hq", "/p/", "/personas/")):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(RequestValidationError)
async def validation(request, exc):
    # Request validation must never echo credentials from the submitted body.
    return JSONResponse(
        {
            "detail": "נתוני הבקשה אינם תקינים",
            "fields": [".".join(map(str, e["loc"])) for e in exc.errors()][:12],
        },
        status_code=422,
    )


@app.exception_handler(TooManyRequests)
@app.exception_handler(PoolTimeout)
async def capacity(request, exc):
    return JSONResponse({"detail": "המערכת עמוסה, נסו שוב בעוד רגע"}, status_code=503)


@app.get("/")
def landing():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/hq", status_code=302)

@app.get("/studio")
def home():
    return FileResponse(assets / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/healthz")
def health():
    return {"status": "ok"}
