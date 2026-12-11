"""Cliché Editorial Studio API. Serves the dashboard build, the REST API and signed media."""
import hmac
import logging
import threading
import time

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .config import get_settings
from .routers import admin, agents, auth, content, newsroom
from .security import media_sig
from .services import storage

log = logging.getLogger("studio")
app = FastAPI(title="Cliché Editorial Studio", version="1.0.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
s = get_settings()
if not s.is_production:
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])

for r in (auth.router, auth.users, agents.router, agents.runs_router, content.router, admin.router, admin.n8n, newsroom.router):
    app.include_router(r)


@app.middleware("http")
async def security_headers(request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    return resp


@app.exception_handler(Exception)
async def unhandled(request, exc):
    log.exception("unhandled error")
    msg = str(exc).split("\n")[0][:300]
    if type(exc).__name__ == "RaiseException":       # a database rule refused the action
        return JSONResponse({"detail": msg}, status_code=409)
    return JSONResponse({"detail": f"{type(exc).__name__}: {msg}"}, status_code=500)


@app.get("/api/health")
def health():
    ok = db.val("select 1") == 1
    return {"ok": ok, "env": s.env}


@app.get("/media/{path:path}")
def media(path: str, exp: int, sig: str):
    if exp < time.time() or not hmac.compare_digest(media_sig(path, exp), sig):
        raise HTTPException(403, "link_expired")
    p = storage.resolve(path)
    if not p:
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "private, max-age=3600"})


# ------------------------------------------------------------------ dashboard (static SPA)
if s.web_dist.exists():
    app.mount("/assets", StaticFiles(directory=s.web_dist / "assets"), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404)
        f = s.web_dist / full_path
        if full_path and f.is_file() and s.web_dist in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(s.web_dist / "index.html")


# ------------------------------------------------------------------ optional built-in dispatcher (fallback when n8n is down)
def _internal_scheduler() -> None:
    from .services import actions
    while True:
        time.sleep(60)
        try:
            actions.dispatch()
            actions.ACTIONS["publish_due"]()
        except Exception:
            log.exception("internal scheduler")


@app.on_event("startup")
def startup() -> None:
    import os
    s = get_settings()
    if s.is_production:
        weak = [n for n, v in (("STUDIO_JWT_SECRET", s.jwt_secret), ("STUDIO_SERVICE_TOKEN", s.service_token))
                if len(v) < 32 or v.startswith("dev")]
        if weak:
            raise RuntimeError("refusing to start in production with weak/default secrets: " + ", ".join(weak))
    if os.environ.get("STUDIO_INTERNAL_SCHEDULER", "false").lower() == "true":
        threading.Thread(target=_internal_scheduler, daemon=True).start()
