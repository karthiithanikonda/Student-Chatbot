"""The web application."""

import logging
import mimetypes
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import __version__
from .ai import AIError
from .config import MAX_UPLOAD_BYTES, ROOT
from .db import Base, SessionLocal, engine
from .routers import account, admin, chat, study

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# The address of every outgoing request is noise in the log.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpx2").setLevel(logging.WARNING)

# Windows can have wrong file types in its registry, and browsers refuse scripts that are not sent as JavaScript.
for suffix, kind in {
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
}.items():
    mimetypes.add_type(kind, suffix)

Base.metadata.create_all(engine)
app = FastAPI(
    title="StudBot API", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None
)

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        # Browsers send Origin with every change; refuse changes that start on another website.
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "This request came from another website."}, 403)
        length = request.headers.get("content-length", "0")
        if not length.isdigit() or int(length) > MAX_UPLOAD_BYTES + 100_000:
            return JSONResponse({"detail": f"The file is larger than {MAX_UPLOAD_BYTES // 1024 // 1024} MB."}, 413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    else:
        response.headers["Cache-Control"] = "no-cache"
    if request.url.path != "/api/docs":
        response.headers["Content-Security-Policy"] = CSP
    return response


@app.exception_handler(AIError)
async def ai_error(_request, error: AIError):
    return JSONResponse({"detail": str(error)}, 502)


@app.exception_handler(RequestValidationError)
async def invalid_input(_request, error: RequestValidationError):
    """One readable sentence instead of a list of technical details."""
    first = error.errors()[0]
    field = str(first["loc"][-1]).replace("_", " ") if len(first["loc"]) > 1 else ""
    message = first["msg"].removeprefix("Value error, ")
    return JSONResponse({"detail": f"{field.capitalize()}: {message}" if field else message}, 422)


@app.get("/api/health")
def health():
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
    return {"status": "ok", "version": __version__}


for module in (account, chat, study, admin):
    app.include_router(module.router)

STATIC = ROOT / "app" / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")
