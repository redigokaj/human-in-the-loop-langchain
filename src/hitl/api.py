"""FastAPI app: chat for customers, a review queue for the team, and the audit record."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db
from .checkpoint import create_checkpointer
from .config import REVIEWERS, Provider, Settings, get_settings
from .knowledge import KnowledgeBase
from .llm import ProviderNotConfigured, get_chat_model
from .logging_setup import request_id_var, thread_id_var
from .service import ModelFactory, ServiceError, SupportAgentService

log = logging.getLogger(__name__)
access_log = logging.getLogger("hitl.access")

REQUEST_ID_HEADER = "X-Request-ID"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = None
    provider: Provider | None = None


class DecisionRequest(BaseModel):
    reviewer_id: str
    decision: Literal["approve", "edit", "reject"]
    amount_eur: float | None = None
    message: str | None = Field(default=None, max_length=2000)


class ExpireRequest(BaseModel):
    older_than_minutes: float | None = None


async def _expiry_loop(service: SupportAgentService, every: float) -> None:
    while True:
        await asyncio.sleep(every)
        try:
            n = await asyncio.to_thread(service.expire_stale)
            if n:
                log.info("expiry.run", extra={"event": {"event": "expiry.run", "expired": n}})
        except Exception:  # noqa: BLE001
            log.exception("Expiry job failed")


def create_app(
    settings: Settings | None = None,
    model_factory: ModelFactory | None = None,
    kb: KnowledgeBase | None = None,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = db.configure(settings.database_url)
        if settings.seed_on_startup:
            db.seed_orders()
        knowledge = kb or KnowledgeBase.from_settings(settings, engine)
        if settings.seed_on_startup:
            await asyncio.to_thread(knowledge.ingest_dir, settings.knowledge_dir)
        checkpointer, close = create_checkpointer(settings)
        factory = model_factory or (lambda p: get_chat_model(p, settings))
        app.state.service = SupportAgentService(settings, knowledge, checkpointer, factory)
        log.info("app.started", extra={"event": {
            "event": "app.started",
            "default_provider": settings.llm_provider,
            "providers_available": settings.available_providers(),
            "database": "postgres" if settings.is_postgres else "sqlite",
            "vector_store": getattr(knowledge, "name", type(knowledge).__name__),
            "embedding_model": settings.embedding_model,
            "review_above_eur": settings.review_above_eur,
            "approval_timeout_minutes": settings.approval_timeout_minutes,
            "log_llm_content": settings.log_llm_content}})
        task = None
        if settings.expiry_check_seconds > 0:
            task = asyncio.create_task(_expiry_loop(app.state.service,
                                                    settings.expiry_check_seconds))
        try:
            yield
        finally:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            close()
            log.info("app.stopped", extra={"event": {"event": "app.stopped"}})

    app = FastAPI(title="Human in the loop - LangChain", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        """Request ID + one access-log line per request, with timing."""
        rid = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        rid_token = request_id_var.set(rid[:64])
        tid_token = thread_id_var.set(None)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers[REQUEST_ID_HEADER] = rid
            return response
        finally:
            duration = round((time.perf_counter() - started) * 1000, 1)
            # The UI polls GET endpoints every few seconds: keep those at DEBUG.
            if status >= 500:
                level = logging.ERROR
            elif status >= 400:
                level = logging.WARNING
            elif request.method == "GET":
                level = logging.DEBUG
            else:
                level = logging.INFO
            access_log.log(level, f"{request.method} {request.url.path} {status}", extra={
                "event": {"event": "http.request", "method": request.method,
                          "path": request.url.path, "query": request.url.query or None,
                          "status": status, "duration_ms": duration,
                          "client_ip": request.client.host if request.client else None,
                          "user_agent": request.headers.get("user-agent")}})
            request_id_var.reset(rid_token)
            thread_id_var.reset(tid_token)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled_error", exc_info=exc, extra={"event": {
            "event": "unhandled_error", "path": request.url.path,
            "error_type": type(exc).__name__}})
        return JSONResponse({"detail": "Internal server error",
                             "request_id": request_id_var.get()}, status_code=500)

    @app.exception_handler(ServiceError)
    async def _service_error(_: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)

    @app.exception_handler(ProviderNotConfigured)
    async def _provider_error(_: Request, exc: ProviderNotConfigured) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    def svc(request: Request) -> SupportAgentService:
        return request.app.state.service

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/api/config")
    def config() -> dict:
        return {
            "company_name": settings.company_name,
            "assistant_name": settings.assistant_name,
            "default_provider": settings.llm_provider,
            "providers": [
                {"id": p, "model": settings.model_for(p),
                 "available": bool(settings.api_key_for(p))}
                for p in ("groq", "anthropic", "openai")
            ],
            "review_above_eur": settings.review_above_eur,
            "approval_timeout_minutes": settings.approval_timeout_minutes,
            "reviewers": [{"id": r.id, "name": r.name, "role": r.role,
                           "limit_eur": r.limit_eur} for r in REVIEWERS.values()],
        }

    @app.post("/api/chat")
    def chat(body: ChatRequest, request: Request) -> dict:
        return svc(request).chat(body.message, body.thread_id, body.provider)

    @app.get("/api/conversations")
    def conversations(request: Request) -> list[dict]:
        return svc(request).list_conversations()

    @app.get("/api/conversations/{thread_id}")
    def conversation(thread_id: str, request: Request) -> dict:
        return svc(request).thread_view(thread_id)

    @app.get("/api/approvals")
    def approvals(request: Request, status: str | None = None) -> list[dict]:
        return svc(request).list_approvals(status)

    @app.post("/api/approvals/{approval_id}/decision")
    def decide(approval_id: str, body: DecisionRequest, request: Request) -> dict:
        return svc(request).decide(approval_id, body.reviewer_id, body.decision,
                                   body.amount_eur, body.message)

    @app.post("/api/approvals/expire")
    def expire(body: ExpireRequest, request: Request) -> dict:
        from datetime import timedelta

        older = (timedelta(minutes=body.older_than_minutes)
                 if body.older_than_minutes is not None else None)
        return {"expired": svc(request).expire_stale(older)}

    @app.get("/api/orders")
    def orders(request: Request) -> list[dict]:
        return svc(request).list_orders()

    @app.get("/api/refunds")
    def refunds(request: Request) -> list[dict]:
        return svc(request).list_refunds()

    @app.get("/api/stats")
    def stats(request: Request) -> dict:
        return svc(request).stats()

    @app.get("/api/knowledge/search")
    def knowledge_search(q: str, request: Request) -> list[dict]:
        return svc(request).kb.search(q)

    # Serve the built frontend if it exists, so `uv run hitl` is enough after `npm run build`.
    dist = Path(settings.frontend_dist)
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            if path.startswith("api/"):
                raise HTTPException(404)
            file = dist / path
            return FileResponse(file if path and file.is_file() else dist / "index.html")

    return app
