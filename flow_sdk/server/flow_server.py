"""FlowServer — builder for SDK-based FastAPI applications.

Usage::

    from flow_sdk.server import FlowServer, FlowDrivers

    server = FlowServer()
    server.load_driver(FlowDrivers.DB, MyDBDriver)
    server.add_router(my_router)
    server.on_startup(my_init)
    server.on_shutdown(my_cleanup)
    app = server.create()
"""

from __future__ import annotations

import inspect
from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from flow_sdk.utils.loopback import LOOPBACK_ORIGIN

from .driver_types import FlowDrivers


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


class FlowServer:
    """Builder that assembles a FastAPI app from SDK components."""

    def __init__(self) -> None:
        self._drivers: dict[FlowDrivers, Any] = {}
        self._routers: list[tuple[APIRouter, dict]] = []
        self._startup_hooks: list[Callable] = []
        self._shutdown_hooks: list[Callable] = []
        self._cors_config: dict = {
            "allow_origins": ["null"],  # "null" origin for srcdoc/sandboxed iframes
            "allow_origin_regex": LOOPBACK_ORIGIN,
            "allow_credentials": True,
            "allow_methods": ["*"],
            "allow_headers": ["*"],
            # The reason a page was refused (`state=missing|unknown`): the SDK reads it to say why.
            "expose_headers": ["X-Flowpad-Gate"],
        }

    # ── Phase 1: Setup ───────────────────────────────────────────────────

    def load_driver(self, driver_type: FlowDrivers, driver: Any) -> FlowServer:
        """Register a driver (class or instance)."""
        self._drivers[driver_type] = driver
        return self

    def add_router(self, router: APIRouter, **kwargs: Any) -> FlowServer:
        """Add an app-specific router. *kwargs* are forwarded to ``include_router``."""
        self._routers.append((router, kwargs))
        return self

    def on_startup(self, hook: Callable) -> FlowServer:
        """Register an async callable to run after core startup."""
        self._startup_hooks.append(hook)
        return self

    def on_shutdown(self, hook: Callable) -> FlowServer:
        """Register an async callable to run before core shutdown."""
        self._shutdown_hooks.append(hook)
        return self

    # ── Phase 2: Create ──────────────────────────────────────────────────

    def create(self) -> FastAPI:
        """Build and return the configured FastAPI application."""
        # 1. Register DB driver (must happen before entity imports)
        self._setup_db_driver()

        # 2. Load entities and actions
        from flow_sdk.core.loaders import load_actions, load_entities

        load_entities()
        load_actions()

        # 3. Create FastAPI with lifespan
        app = FastAPI(lifespan=self._build_lifespan())

        # 4. Middleware (added in reverse execution order)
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
        app.add_middleware(CORSMiddleware, **self._cors_config)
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

        # 5. Core routers
        from .routes import bootstrap_router, health_router, wiki_router

        app.include_router(bootstrap_router)
        app.include_router(health_router, prefix="/api/v1/health")
        app.include_router(health_router, prefix="/health")
        app.include_router(wiki_router)
        from .routes.page_access import router as page_access_router
        from .routes.page_state import router as page_state_router

        app.include_router(page_state_router)
        app.include_router(page_access_router)

        # 6. User routers (in order added)
        for router, kwargs in self._routers:
            app.include_router(router, **kwargs)

        # 7. Graph router last (catch-all)
        from .routes import graph_router

        app.include_router(graph_router, prefix="/api/v1/graph")

        return app

    # ── Internals ────────────────────────────────────────────────────────

    def _setup_db_driver(self) -> None:
        """Register the DB driver in the global driver registry."""
        db = self._drivers.get(FlowDrivers.DB)
        if db is None:
            return  # keep default (sqlite)

        from flow_sdk.db.drivers.db_driver import _driver_instances, set_default_driver

        # If a class was passed, instantiate it
        if inspect.isclass(db):
            db = db()

        # Infer driver name from class name (Neo4JDBDriver → "neo4j", etc.)
        name = getattr(db, "driver_name", None)
        if name is None:
            cls_name = type(db).__name__.lower()
            for known in ("neo4j", "sqlite", "networkx"):
                if known in cls_name:
                    name = known
                    break
            else:
                name = cls_name.removesuffix("dbdriver").removesuffix("driver") or "custom"

        _driver_instances[name] = db
        set_default_driver(name)

    def _build_lifespan(self) -> Callable:
        """Return an async context manager for FastAPI lifespan."""
        drivers = self._drivers
        startup_hooks = self._startup_hooks
        shutdown_hooks = self._shutdown_hooks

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

            # SOD driver. An explicitly-registered driver (tests / embedders /
            # cloud) wins. Otherwise there is NO desktop driver to install:
            # get_current_sod_store() falls through to the single per-instance
            # get_instance_settings().sod. Drop the legacy global machine-key
            # store on the way.
            sod = drivers.get(FlowDrivers.SOD)
            if sod is not None:
                from flow_sdk.request_context.methods import set_default_test_sod_driver

                set_default_test_sod_driver(sod)
            else:
                from .startup import cleanup_legacy_sod_local

                cleanup_legacy_sod_local()

            # Storage driver
            storage = drivers.get(FlowDrivers.STORAGE)
            if storage is not None:
                from flow_sdk.request_context.methods import set_default_test_storage_fallback

                set_default_test_storage_fallback(storage)
            else:
                from .startup import init_local_storage_driver

                init_local_storage_driver()

            # User startup hooks
            boot_progress.set_phase("startup_hooks")
            for hook in startup_hooks:
                await hook()

            boot_progress.stop()
            yield

            # ── Shutdown ─────────────────────────────────────────────
            for hook in shutdown_hooks:
                await hook()

            heap_freeze.stop()
            await close_db()

        return lifespan
