"""FastAPI backend (Phase 7, Arch §9).

    uvicorn app.main:app --host 0.0.0.0 --port 8000      # docs at /docs

Endpoints
    POST /api/chat     ask a question -> composed response (answer, citation, footer, ...)
    GET  /api/meta     welcome text, 3 example questions, disclaimer, scheme list, last_updated
    GET  /api/health   status, index info, stale sources, answer-path counts, cache hit rate, LLM budget

The thread store is optional and not enabled (Task 6.3): the API is stateless.
For follow-ups, the frontend may send back the previous answer's `scheme_id` as
`context_scheme_id`, so "and its exit load?" resolves without server state.
"""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Literal

import yaml
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.ip_limit import IPRateLimiter
from app.logging_setup import configure_logging
from app.pipeline import InvalidQuery, QueryPipeline
from config.settings import CONFIG_DIR, get_settings
from pipeline.chunk import display_name

log = logging.getLogger("app.main")

ResponseType = Literal["answer", "refusal", "performance_redirect", "not_found", "out_of_scope",
                       "pii_blocked", "clarify", "unavailable"]


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #
class ChatRequest(BaseModel):
    # Raw length is capped generously here; the 1-500 character rule is applied after clean-up.
    query: str = Field(..., max_length=2000, description="The question (1-500 characters after clean-up)")
    thread_id: str | None = Field(None, max_length=64, description="Echoed back; no server-side threads yet")
    context_scheme_id: str | None = Field(None, max_length=64,
                                          description="scheme_id of the previous answer, for follow-up questions")


class ChatResponse(BaseModel):
    type: ResponseType
    answer: str
    citation: str
    footer: str
    last_updated: str
    scheme_id: str | None = None
    thread_id: str | None = None


class SchemeInfo(BaseModel):
    id: str
    name: str


class MetaResponse(BaseModel):
    welcome: str
    subtitle: str
    examples: list[str]
    disclaimer: str
    pii_notice: str
    schemes: list[SchemeInfo]
    last_updated: str | None


class ErrorResponse(BaseModel):
    error: str
    message: str
    request_id: str | None = None


@lru_cache
def load_ui_text() -> dict:
    return yaml.safe_load((CONFIG_DIR / "ui.yaml").read_text(encoding="utf-8"))


def client_address(request: Request) -> str:
    if get_settings().trust_forwarded_for:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _error(status: int, error: str, message: str, request: Request, headers: dict | None = None) -> JSONResponse:
    body = ErrorResponse(error=error, message=message, request_id=getattr(request.state, "request_id", None))
    return JSONResponse(status_code=status, content=body.model_dump(), headers=headers)


# --------------------------------------------------------------------------- #
# App factory
# --------------------------------------------------------------------------- #
def create_app(pipeline: QueryPipeline | None = None, ip_limiter: IPRateLimiter | None = None) -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if getattr(app.state, "pipeline", None) is None:
            app.state.pipeline = QueryPipeline.from_settings()
            store = app.state.pipeline.store
            if store.available:
                store.embedder.embed_query("warm up")           # load the ONNX model before the first request
            log.info("backend ready: index %s, %d chunks, LLM %s",
                     store.manifest.get("run_date"), len(store.chunks),
                     "on" if app.state.pipeline.answerer.llm else "off")
        app.state.started = time.time()
        yield

    app = FastAPI(
        title="FundFacts API",
        summary="Facts-only FAQ assistant for HDFC Mutual Fund schemes. Facts-only. No investment advice.",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.pipeline = pipeline
    app.state.ip_limiter = ip_limiter or IPRateLimiter(limit=settings.chat_rate_limit_per_min)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_origin_regex=settings.cors_origin_regex,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")
        rid = rid if rid.isalnum() and 0 < len(rid) <= 64 else uuid.uuid4().hex[:16]
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response

    # ---- error handlers: JSON only, never a stack trace ------------------------
    @app.exception_handler(RequestValidationError)
    async def on_validation_error(request: Request, exc: RequestValidationError):
        fields = sorted({".".join(str(p) for p in e.get("loc", [])[1:]) or "body" for e in exc.errors()})
        return _error(422, "invalid_request", f"Invalid request: check {', '.join(fields)}.", request)

    @app.exception_handler(InvalidQuery)
    async def on_invalid_query(request: Request, exc: InvalidQuery):
        return _error(422, "invalid_query", str(exc).capitalize() + ".", request)

    @app.exception_handler(StarletteHTTPException)
    async def on_http_error(request: Request, exc: StarletteHTTPException):
        return _error(exc.status_code, "http_error", str(exc.detail), request)

    @app.exception_handler(Exception)
    async def on_unexpected(request: Request, exc: Exception):
        log.exception("unhandled error (request %s)", getattr(request.state, "request_id", "?"))
        return _error(500, "internal_error", "Something went wrong on our side. Please try again.", request)

    # ---- endpoints -------------------------------------------------------------
    def get_pipeline(request: Request) -> QueryPipeline:
        return request.app.state.pipeline

    @app.post("/api/chat", response_model=ChatResponse,
              responses={422: {"model": ErrorResponse}, 429: {"model": ErrorResponse},
                         503: {"model": ChatResponse}})
    def chat(body: ChatRequest, request: Request):
        allowed, retry_after = request.app.state.ip_limiter.check(client_address(request))
        if not allowed:
            secs = max(1, int(retry_after + 0.999))
            return _error(429, "rate_limited", "You're asking quickly! Please wait a few seconds and try again.",
                          request, headers={"Retry-After": str(secs)})

        pipeline = get_pipeline(request)
        context = None
        if body.context_scheme_id and body.context_scheme_id in pipeline.store.scheme_ids:
            context = [body.context_scheme_id]
        pipeline.maybe_reload()                                  # picks up a new daily index (Task 10.1)
        resp = pipeline.run(body.query, context_schemes=context,
                            request_id=getattr(request.state, "request_id", None)).response
        payload = ChatResponse(type=resp.type, answer=resp.answer, citation=resp.citation, footer=resp.footer,
                               last_updated=resp.last_updated, scheme_id=resp.scheme_id, thread_id=body.thread_id)
        status = 503 if resp.type == "unavailable" else 200
        return JSONResponse(status_code=status, content=payload.model_dump())

    @app.get("/api/meta", response_model=MetaResponse)
    def meta(request: Request):
        store = get_pipeline(request).store
        names = {c["scheme_id"]: display_name(c["scheme_name"]) for c in store.chunks if c.get("scheme_name")}
        ui = load_ui_text()
        return MetaResponse(
            welcome=ui["welcome"], subtitle=ui["subtitle"], examples=ui["examples"][:3],
            disclaimer=ui["disclaimer"], pii_notice=ui["pii_notice"],
            schemes=[SchemeInfo(id=k, name=v) for k, v in sorted(names.items(), key=lambda kv: kv[1])],
            last_updated=store.manifest.get("run_date"),
        )

    @app.get("/api/health")
    def health(request: Request):
        pipeline = get_pipeline(request)
        store = pipeline.store
        m = store.manifest
        return {
            "status": "ok" if store.available else "degraded",
            "reason": None if store.available else store.reason,
            "uptime_s": round(time.time() - getattr(request.app.state, "started", time.time())),
            "index": {
                "run_date": m.get("run_date"),
                "chunk_count": m.get("chunk_count", len(store.chunks)),
                "schemes": len(store.scheme_ids),
                "embedding_model": m.get("embedding_model"),
                "stale_sources": m.get("stale_sources", []),
            },
            "llm": {"configured": pipeline.answerer.llm is not None, "model": settings.groq_model},
            "answers": pipeline.stats(),
        }

    @app.get("/", include_in_schema=False)
    def root():
        return {"name": "FundFacts API", "docs": "/docs", "disclaimer": "Facts-only. No investment advice."}

    return app


app = create_app()
