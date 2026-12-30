"""Cliché Editorial Studio API. Serves the dashboard build, the REST API and signed media."""
import hmac
import json
import logging
import threading
import time
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db
from .config import get_settings
from .routers import admin, agents, auth, brands, content, newsroom
from .security import media_sig
from .services import products, storage

log = logging.getLogger("studio")
s = get_settings()
# the API description is only for development; production does not publish it (review 2)
app = FastAPI(title="Cliché Editorial Studio", version="1.0.0",
              docs_url=None if s.is_production else "/api/docs", redoc_url=None,
              openapi_url=None if s.is_production else "/api/openapi.json")
if not s.is_production:
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])

for r in (auth.router, auth.users, agents.router, agents.runs_router, content.router, admin.router, admin.n8n, newsroom.router,
          brands.router):
    app.include_router(r)


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
       "frame-ancestors 'none'")


@app.middleware("http")
async def security_headers(request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    # review 2, finding 1: even if some HTML slipped through, the browser runs only the dashboard's own scripts
    if not request.url.path.startswith("/api/docs"):
        resp.headers["Content-Security-Policy"] = CSP
    return resp


# owner 2026-12-19, round 4: content answers never show a dangerous address (secret, credentials, private address) in
# full, to any role. The original stays untouched in the database (immutable version history); configuration answers
# (integrations, settings, users, sign-in, n8n) are not touched, because they are edited and saved back.
REDACT_PREFIXES = ("/api/articles", "/api/social", "/api/newsroom", "/api/runs", "/api/agents", "/api/activity",
                   "/api/overview", "/api/calendar", "/api/publishing", "/api/notifications", "/api/audit", "/api/topics",
                   "/api/visuals")


@app.middleware("http")
async def redact_secrets(request, call_next):
    resp = await call_next(request)
    if not request.url.path.startswith(REDACT_PREFIXES) or "json" not in (resp.headers.get("content-type") or ""):
        return resp
    body = b"".join([chunk async for chunk in resp.body_iterator])
    if b"://" in body:
        try:
            body = json.dumps(products.redact(json.loads(body)), ensure_ascii=False).encode()
        except ValueError:
            pass
    headers = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
    return Response(body, status_code=resp.status_code, headers=headers, media_type=resp.media_type)


@app.exception_handler(Exception)
async def unhandled(request, exc):
    # every unexpected error gets a short id that is shown to the user and written to the log, so
    # `studio.sh errors` / `studio.sh logs | grep <id>` finds exactly that error (review 3)
    err_id = uuid.uuid4().hex[:8]
    log.exception("unhandled error [%s] %s %s", err_id, request.method, request.url.path)
    msg = str(exc).split("\n")[0][:300]
    if type(exc).__name__ == "RaiseException":       # a database rule refused the action
        return JSONResponse({"detail": msg}, status_code=409)
    if type(exc).__name__ in ("InvalidTextRepresentation",):  # malformed id in the URL
        return JSONResponse({"detail": "not_found"}, status_code=404)
    if s.is_production:  # internal details stay in the server log (`studio.sh errors`), not in the browser
        return JSONResponse({"detail": "internal_error", "error_id": err_id}, status_code=500)
    return JSONResponse({"detail": f"{type(exc).__name__}: {msg}", "error_id": err_id}, status_code=500)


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


def _inline_revision_scheduler() -> None:
    from .services import pipeline
    while True:
        time.sleep(60)
        try:
            pipeline.advance_inline_revisions()
        except Exception:
            log.exception("inline photo revision scheduler")


@app.on_event("startup")
def startup() -> None:
    import os
    s = get_settings()
    if s.is_production:
        weak = [n for n, v in (("STUDIO_JWT_SECRET", s.jwt_secret), ("STUDIO_SERVICE_TOKEN", s.service_token))
                if len(v) < 32 or v.startswith("dev")]
        if weak:
            raise RuntimeError("refusing to start in production with weak/default secrets: " + ", ".join(weak))
        # Explicit photo requests must not depend on n8n or on running the whole package.
        threading.Thread(target=_inline_revision_scheduler, daemon=True).start()
    if os.environ.get("STUDIO_INTERNAL_SCHEDULER", "false").lower() == "true":
        threading.Thread(target=_internal_scheduler, daemon=True).start()
