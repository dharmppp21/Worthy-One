from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import config
from app.logging_config import configure_logging
from app.middleware.error_handler import register_exception_handlers
from app.middleware.request_logging import RequestLoggingMiddleware
from app.middleware.body_size import MaxBodySizeMiddleware
from app.metrics import MetricsMiddleware, router as metrics_router
from app.routers import (
    ai_triage,
    deployments,
    events,
    graph,
    health,
    incidents,
    ingest,
    otlp,
    root_cause,
    runbooks,
    search,
)
from app.routers import discovery as discovery_router
from app.routers import discovery_ws
from app.database import BackgroundSession
from app.services.kafka_consumer_worker import start_consumer_worker

from app.discovery.dependencies.graph_builder import DependencyGraphBuilder
from app.discovery.dependencies.mesh_analyzer import ServiceMeshAnalyzer
from app.discovery.dependencies.network_scanner import NetworkConnectionScanner
from app.discovery.dependencies.registry import DependencyRegistry
from app.discovery.dependencies.static_analyzer import StaticHeuristicAnalyzer
from app.discovery.dependencies.trace_analyzer import TraceAnalyzer
from app.discovery.dependencies.traffic_analyzer import TrafficAnalyzer
from app.discovery.environment import AutoConfigurator
from app.discovery.engine import DiscoveryEngine
from app.discovery.probing import ServiceProber
from app.discovery.registry import ServiceRegistry
from app.routers.discovery import (
    set_discovery_engine, set_graph_builder, set_prober,
)

from app.discovery.correlation import EventServiceCorrelator
from app.services.event_processor import event_processor

from alembic.config import Config
from alembic import command

# Configure structured logging before anything else runs
configure_logging()


# Module-level state for startup/shutdown coordination
_startup_state: dict = {}


def run_migrations() -> None:
    """Run Alembic migrations to ensure the database schema is current."""
    import os

    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    alembic_ini = os.path.join(backend_dir, "alembic.ini")
    alembic_cfg = Config(alembic_ini)
    # Keep Alembic's configured URL consistent with the app's database. env.py
    # ultimately sources the URL from app.config, but setting it here avoids a
    # misleading hardcoded value in the ini config.
    alembic_cfg.set_main_option("sqlalchemy.url", config.DATABASE_URL)
    alembic_cfg.attributes["configure_logger"] = False  # keep the app's logging
    command.upgrade(alembic_cfg, "head")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for startup/shutdown cleanup.

    Startup: background tasks need an event loop, so we start them here.
    Shutdown: cancel background tasks gracefully.
    """
    # --- Startup: start background tasks now that event loop is running ---
    # These are None when discovery is disabled (SIGNALFORGE_DISCOVERY_ENABLED=false).
    # We read them from _startup_state rather than the router getters, which raise
    # HTTPException(503) when unset (they are meant for use as HTTP dependencies).
    engine = _startup_state.get("engine")
    if engine is not None:
        providers = _startup_state.get("providers", [])
        if providers:
            engine.start_background_discovery(
                interval_seconds=_startup_state.get("discovery_interval", 30)
            )

    graph_builder = _startup_state.get("graph_builder")
    if graph_builder is not None:
        graph_builder.start_background_build(interval_seconds=60)

    prober = _startup_state.get("prober")
    if prober is not None:
        prober.start_background_probing(interval_seconds=15)

    yield

    # --- Shutdown: cancel background tasks gracefully ---
    if engine is not None:
        engine.stop_background_discovery()
    if graph_builder is not None:
        graph_builder.stop_background_build()
    if prober is not None:
        prober.stop_background_probing()
        await prober.close()


def create_app() -> FastAPI:
    app = FastAPI(
        title="SignalForge API",
        version="0.1.0",
        docs_url="/docs" if config.is_development() else None,
        redoc_url="/redoc" if config.is_development() else None,
        lifespan=lifespan,
    )

    # CORS — allow local frontend in dev, more restrictive in production
    # Dev only: the Vite dashboard (5173) and the Expo web build of the
    # mobile app (8081). Production serves the dashboard same-origin.
    origins = (
        [
            "http://127.0.0.1:5173", "http://localhost:5173",
            "http://127.0.0.1:8081", "http://localhost:8081",
        ]
        if config.is_development()
        else []
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Request logging — adds request_id and logs every request/response
    app.add_middleware(RequestLoggingMiddleware)

    # Body-size cap — reject oversized payloads (413) before they are read.
    # Added last so it runs outermost, ahead of the heavier middleware.
    app.add_middleware(MaxBodySizeMiddleware, max_bytes=config.MAX_REQUEST_BODY_BYTES)

    # Prometheus RED metrics for every request (self-observability at /metrics).
    app.add_middleware(MetricsMiddleware)

    # Safe error handling — no stack traces leaked to clients in production
    register_exception_handlers(app)

    run_migrations()

    app.include_router(health.router)
    app.include_router(metrics_router)
    app.include_router(ingest.router)
    app.include_router(otlp.router)
    app.include_router(events.router)
    app.include_router(deployments.router)
    app.include_router(runbooks.router)
    app.include_router(incidents.router)
    app.include_router(graph.router)
    app.include_router(search.router)
    app.include_router(root_cause.router)
    app.include_router(ai_triage.router)
    app.include_router(discovery_router.router)
    app.include_router(discovery_ws.router)

    # Start Kafka consumer worker in background thread
    start_consumer_worker()

    # ------------------------------------------------------------------
    # Service Discovery Setup (synchronous — no background tasks here)
    # ------------------------------------------------------------------
    configurator = AutoConfigurator()
    if configurator.enabled:
        db_session = BackgroundSession()
        try:
            registry = ServiceRegistry(db_session=db_session)
            engine = DiscoveryEngine(registry=registry)
            engine.set_publisher(discovery_ws.publisher)
            providers = configurator.instantiate_providers()
            for provider in providers:
                engine.register_provider(provider)
            set_discovery_engine(engine)

            # Store for lifespan startup (read back there to start background tasks)
            _startup_state["engine"] = engine
            _startup_state["providers"] = providers
            _startup_state["discovery_interval"] = configurator.interval
            if not providers:
                from app.logging_config import get_logger
                logger_local = get_logger("app.main")
                logger_local.info("No discovery providers configured; discovery engine idle.")

            # ------------------------------------------------------------------
            # Dependency Graph Builder Setup
            # ------------------------------------------------------------------
            dep_registry = DependencyRegistry(db_session=db_session)
            analyzers = [
                NetworkConnectionScanner(registry=registry),
                StaticHeuristicAnalyzer(registry=registry),
                TrafficAnalyzer(registry=registry),
                TraceAnalyzer(registry=registry),
                ServiceMeshAnalyzer(registry=registry),
            ]
            graph_builder = DependencyGraphBuilder(
                analyzers=analyzers,
                registry=registry,
                dep_registry=dep_registry,
            )
            graph_builder.set_publisher(discovery_ws.publisher)
            set_graph_builder(graph_builder)
            _startup_state["graph_builder"] = graph_builder

            # ------------------------------------------------------------------
            # Event Correlator Setup
            # ------------------------------------------------------------------
            # Its own session: correlate() runs on request threads, while the
            # registry above is used by background tasks on the event loop.
            correlator = EventServiceCorrelator(
                registry=ServiceRegistry(db_session=BackgroundSession())
            )
            event_processor.set_correlator(correlator)

            # ------------------------------------------------------------------
            # Health Prober Setup
            # ------------------------------------------------------------------
            prober = ServiceProber(registry=registry, publisher=discovery_ws.publisher)
            set_prober(prober)
            _startup_state["prober"] = prober

        except Exception as exc:
            from app.logging_config import get_logger
            logger_local = get_logger("app.main")
            logger_local.warning("Discovery engine setup failed: %s", exc)

    return app


app = create_app()
