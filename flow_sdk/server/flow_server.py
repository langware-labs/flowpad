"""The one builder of the desktop backend's FastAPI application (``create_app``)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Awaitable, Callable, Iterable

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from flow_sdk.utils.loopback import LOOPBACK_ORIGIN


def _rejected_body(request: Request, exc: Exception) -> JSONResponse:
    """A `RequestValidationError` as the standard FAIL envelope.

    The issues become one sentence — `body.field: message`, the same wording the UI and
    the wizard use — because a caller shows a message, and an unreadable one is why a
    mistyped field could take a page down. 422 is preserved: WHAT went wrong is the
    status, and only the body's shape changes.
    """
    issues = exc.errors() if isinstance(exc, RequestValidationError) else []
    said = "; ".join(
        f"{'.'.join(str(part) for part in issue.get('loc', ()))}: {issue.get('msg', '')}".strip(": ")
        for issue in issues
    )
    return JSONResponse(
        status_code=422,
        content={"status": "FAIL", "message": said or "Request body was rejected", "data": None},
    )


_CORS = {
    "allow_origins": ["null"],  # "null" origin for srcdoc/sandboxed iframes
    "allow_origin_regex": LOOPBACK_ORIGIN,
    "allow_credentials": True,
    "allow_methods": ["*"],
    "allow_headers": ["*"],
    # The reason a page was refused (`state=missing|unknown`): the SDK reads it to say why.
    "expose_headers": ["X-Flowpad-Gate"],
}

Hook = Callable[[], Awaitable[None]]


def create_app(
    routers: Iterable["APIRouter | tuple[APIRouter, dict[str, Any]]"],
    *,
    on_startup: Hook,
    on_shutdown: Hook,
) -> FastAPI:
    """The FastAPI application: core middleware and routers, then ``routers`` in order (a pair carries
    ``include_router`` keywords), then the graph catch-all. ``on_startup`` runs after core startup,
    ``on_shutdown`` before core shutdown."""
    from flow_sdk.core.loaders import load_actions, load_entities

    load_entities()
    load_actions()

    app = FastAPI(lifespan=_lifespan(on_startup, on_shutdown))

    # Middleware (added in reverse execution order)
    from flow_sdk.instances.unused import ClientMiddleware

    from .middleware.acting_agent_middleware import ActingAgentMiddleware
    from .middleware.caller_middleware import CallerMiddleware
    from .middleware.catch_all_exception_middleware import CatchAllExceptionMiddleware
    from .middleware.cookie_gate_middleware import CookieGateMiddleware
    from .middleware.http_timing_middleware import HttpTimingMiddleware
    from .middleware.json_body_relabel_middleware import JsonBodyRelabelMiddleware
    from .middleware.request_transaction_middleware import RequestTransactionMiddleware
    from .middleware.shared_read_middleware import SharedReadMiddleware
    from .middleware.state_key_middleware import StateKeyMiddleware

    # Added first, so it runs innermost: it reads the database only for a request the gate already let in.
    app.add_middleware(ActingAgentMiddleware)
    app.add_middleware(CatchAllExceptionMiddleware)
    # Who made a request, for the "Made by" line of a hub error's details.
    app.add_middleware(CallerMiddleware)
    app.add_middleware(RequestTransactionMiddleware)
    # Every open page asks the same thing at the same moment: they get one answer.
    app.add_middleware(SharedReadMiddleware)
    # Inside CORS (so its refusal carries the CORS headers a cross-origin page needs to read the
    # reason) and outside the transaction: a page this machine did not open gets no API.
    app.add_middleware(StateKeyMiddleware)
    app.add_middleware(CORSMiddleware, **_CORS)
    # Outside RequestTransactionMiddleware, which parses the body into RequestInfo: the
    # relabel must happen before ANY reader, or it waits on a body that is already consumed.
    # `curl -d '{...}'` JSON then arrives labelled application/json everywhere.
    app.add_middleware(JsonBodyRelabelMiddleware)
    # Last = outermost = runs first: an ungated request is rejected before
    # RequestTransactionMiddleware opens a transaction or resolves a user.
    # On for every local install (the local token) and every hub-armed box; off only with FLOWPAD_COOKIE_GATE=off.
    app.add_middleware(CookieGateMiddleware)
    # Who is connected, for as long as they are: an unused side instance ends itself.
    app.add_middleware(ClientMiddleware)
    # Outermost of all: the `http` toplog tag times every request that reaches
    # the app, including the ones an inner layer rejects or answers itself.
    app.add_middleware(HttpTimingMiddleware)

    # A rejected BODY answers in the standard envelope, like every other failure.
    # FastAPI handles `RequestValidationError` itself, so it never reaches the
    # catch-all middleware above — routes bound straight to FastAPI were answering
    # 422 with a raw `{"detail": [ {...}, ... ]}`, a shape no client of ours reads.
    # `apiClient` unwraps `{status,data}`; the UI's error reader was handed a LIST
    # where it expected a sentence and put an object into React, which replaced the
    # whole page with the error screen.
    app.add_exception_handler(RequestValidationError, _rejected_body)

    # Core routers
    from .routes import bootstrap_router, health_router, wiki_router

    app.include_router(bootstrap_router)
    app.include_router(health_router, prefix="/api/v1/health")
    app.include_router(health_router, prefix="/health")
    app.include_router(wiki_router)
    from .routes.pages import router as pages_router

    app.include_router(pages_router)

    for entry in routers:
        router, kwargs = entry if isinstance(entry, tuple) else (entry, {})
        app.include_router(router, **kwargs)

    # Graph router last (catch-all)
    from .routes import graph_router

    app.include_router(graph_router, prefix="/api/v1/graph")

    return app


def _lifespan(on_startup: Hook, on_shutdown: Hook) -> Callable:
    """The FastAPI lifespan: core startup, then ``on_startup``; ``on_shutdown``, then the database closes."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        from flow_sdk import boot_progress
        from flow_sdk.db.database import close_db, init_db

        # ── Startup ──────────────────────────────────────────────
        # The steps here import nothing, so the boot reporter would see no
        # progress in them: each declares itself. No-ops outside a boot.
        from .loop_stall_watchdog import start as start_loop_stall_watchdog

        start_loop_stall_watchdog()  # a stall is a WARNING in the log; to toplog too while the `loop_stall` tag is on
        from . import heap_freeze

        heap_freeze.start()
        boot_progress.set_phase("db")
        await init_db()

        # Record "the Electron app owns this instance" while FLOWPAD_DESKTOP
        # is still visible — only this process ever sees it, and the CLI that
        # can arm the cookie-gate needs the fact on disk to refuse.
        from .startup import mark_desktop_managed

        mark_desktop_managed()

        from .startup import cleanup_legacy_sod_local, init_local_storage_driver

        # There is no desktop SOD driver to install: get_current_sod_store() falls through to the
        # single per-instance get_instance_settings().sod. Drop the legacy global machine-key store.
        cleanup_legacy_sod_local()

        init_local_storage_driver()

        boot_progress.set_phase("startup_hooks")
        await on_startup()

        boot_progress.stop()
        yield

        # ── Shutdown ─────────────────────────────────────────────
        await on_shutdown()
        heap_freeze.stop()
        await close_db()

    return lifespan
