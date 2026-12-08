from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import logging

# Import Routers
from auth.routes import router as auth_router
from routes.decisions import router as decisions_router
from routes.evidence import router as evidence_router
from routes.reasoning import router as reasoning_router
from routes.execution import router as execution_router
from routes.investor_review import router as investor_review_router
from routes.events import router as events_router
import asyncio

from routes.users import router as users_router

# Import Middleware
from core.logging_middleware import LoggingMiddleware

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

import db.models as models
from core.config import settings

# The schema is created and changed only by Alembic migrations (`alembic upgrade
# head`), in every environment. The application never issues DDL at start-up:
# it must be able to run as a role without CREATE privileges (Phase 1, Stage 1.0a).

_public_docs = settings.APP_ENV in ("development", "test")   # M9: no API schema or docs UI in staging/production
app = FastAPI(
    title="Apex Decision Intelligence OS API",
    version="5.0.0",
    description="Production-grade API for Apex Decision Intelligence OS, a universal platform for high-stakes decisions.",
    openapi_url="/openapi.json" if _public_docs else None,
    docs_url="/docs" if _public_docs else None,
    redoc_url="/redoc" if _public_docs else None,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """M9: conservative headers on every API response (the API serves JSON and file downloads, never HTML pages)."""
    response = await call_next(request)
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    if settings.APP_ENV in ("staging", "production"):
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response

# Parse CORS origins
cors_origins = [origin.strip() for origin in settings.CORS_ORIGINS.split(",")] if settings.CORS_ORIGINS else []

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# LLM errors: never leak provider details (URLs, keys, raw payloads) to clients.
from services.llm_provider import LLMNotConfiguredError, LLMProviderException


@app.exception_handler(LLMNotConfiguredError)
async def llm_not_configured_handler(request: Request, exc: LLMNotConfiguredError):
    return JSONResponse(status_code=503, content={"detail": {
        "code": "LLM_NOT_CONFIGURED",
        "message": "No language model is configured for this environment, so AI analysis is unavailable.",
    }})


@app.exception_handler(LLMProviderException)
async def llm_provider_error_handler(request: Request, exc: LLMProviderException):
    logger.error("LLM provider failure on %s: %s", request.url.path, exc)
    return JSONResponse(status_code=502, content={"detail": {
        "code": "LLM_PROVIDER_ERROR",
        "message": "The language model provider request failed. No analysis was produced.",
    }})


# Custom Logging Middleware
app.add_middleware(LoggingMiddleware)

# Global API Router Registration
api_prefix = "/api/v1"
app.include_router(auth_router, prefix=f"{api_prefix}/auth", tags=["Auth"])
app.include_router(users_router, prefix=f"{api_prefix}/users", tags=["Users"])
app.include_router(decisions_router, prefix=f"{api_prefix}/decisions", tags=["Decisions"])
app.include_router(evidence_router, prefix=f"{api_prefix}/decisions", tags=["Evidence"])
app.include_router(reasoning_router, prefix=f"{api_prefix}/decisions", tags=["Reasoning"])
app.include_router(execution_router, prefix=f"{api_prefix}/decisions", tags=["Execution"])
app.include_router(investor_review_router, prefix=f"{api_prefix}/decisions", tags=["Investor Review"])
app.include_router(events_router, prefix=f"{api_prefix}/events", tags=["Events"])

# v2 (Phase 2b): agent jobs. RFC 7807 errors for /api/v2 only; v1 bodies unchanged.
from core import problems as _problems  # noqa: E402
from routes.v2_jobs import router as v2_jobs_router  # noqa: E402

_problems.install(app)
app.include_router(v2_jobs_router, prefix="/api/v2", tags=["v2 Agent Jobs"])
from routes.v2_documents import router as v2_documents_router  # noqa: E402

app.include_router(v2_documents_router, prefix="/api/v2", tags=["v2 Documents"])
from routes.v2_diligence import router as v2_diligence_router  # noqa: E402

app.include_router(v2_diligence_router, prefix="/api/v2", tags=["v2 Diligence"])
from routes.v2_consumer_intel import router as v2_consumer_intel_router  # noqa: E402

app.include_router(v2_consumer_intel_router, prefix="/api/v2", tags=["v2 Consumer Intelligence"])
from routes.v2_evidence import router as v2_evidence_router  # noqa: E402
app.include_router(v2_evidence_router, prefix="/api/v2", tags=["v2 Evidence and Coverage"])
from routes.v2_finance import router as v2_finance_router  # noqa: E402
app.include_router(v2_finance_router, prefix="/api/v2", tags=["v2 Financial ingestion"])
from routes.v2_consumer_discovery import router as v2_consumer_discovery_router  # noqa: E402
app.include_router(v2_consumer_discovery_router, prefix="/api/v2", tags=["v2 Consumer discovery (Apify)"])
from routes.v2_ic_reports import router as v2_ic_reports_router  # noqa: E402
app.include_router(v2_ic_reports_router, prefix="/api/v2", tags=["v2 IC reports"])
from routes.v2_deals import router as v2_deals_router  # noqa: E402
app.include_router(v2_deals_router, prefix="/api/v2", tags=["v2 Deal workspace"])
from routes.v2_financial_analysis import router as v2_fin_router  # noqa: E402
app.include_router(v2_fin_router, prefix="/api/v2", tags=["v2 Financial analysis"])
from routes.v2_market import router as v2_market_router  # noqa: E402
app.include_router(v2_market_router, prefix="/api/v2", tags=["v2 Market intelligence"])
from routes.v2_risks import router as v2_risks_router  # noqa: E402
app.include_router(v2_risks_router, prefix="/api/v2", tags=["v2 Risk register"])
from routes.v2_research import router as v2_research_router  # noqa: E402
app.include_router(v2_research_router, prefix="/api/v2", tags=["v2 Governed research"])


@app.get(f"{api_prefix}/health/liveness", tags=["System"])
def liveness_check():
    return {"status": "ok", "service": "Apex Capital OS API"}

from sqlalchemy.sql import text
from db.database import get_db
from sqlalchemy.orm import Session

@app.get(f"{api_prefix}/health/readiness", tags=["System"])
def readiness_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "connected"}
    except Exception as e:
        logger.error(f"Readiness check failed: {str(e)}")
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Service Unavailable: Database not connected")

@app.get("/", include_in_schema=False)
def root_health_check():
    return {"status": "ok", "service": "Apex Capital OS API"}

@app.on_event("startup")
async def startup_event():
    if settings.DB_ROLE_ENFORCEMENT == "enforce":
        from core.db_role_check import enforce_restricted_role
        from db.database import engine

        enforce_restricted_role(engine)  # raises -> the server does not start
        logger.info("Database role check passed: connected as the restricted runtime role.")
    # Demo connectors publish fabricated intelligence (mock news, LinkedIn, etc.).
    # They and the intelligence handlers that write their output into deals are
    # opt-in and development-only (enforced in core.config).
    if settings.ENABLE_DEMO_CONNECTORS:
        from core.connectors.mock_github import MockGitHubConnector
        from core.connectors.mock_linkedin import MockLinkedInConnector
        from core.connectors.mock_news import MockNewsConnector
        from core.connectors.mock_regulatory import MockRegulatoryConnector
        from core.connectors.mock_rss import MockRSSConnector
        from core.connectors.runner import connector_loop
        from core.intelligence_engine import setup_intelligence_engine

        logger.warning("ENABLE_DEMO_CONNECTORS is on: mock intelligence will be generated (development only).")
        setup_intelligence_engine()
        app.state.connector_task = asyncio.create_task(connector_loop([
            MockNewsConnector(),
            MockGitHubConnector(),
            MockLinkedInConnector(),
            MockRegulatoryConnector(),
            MockRSSConnector(),
        ]))


@app.on_event("shutdown")
async def shutdown_event():
    task = getattr(app.state, "connector_task", None)
    if task:
        task.cancel()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
