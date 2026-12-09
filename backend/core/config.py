from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import model_validator
from typing import Optional


def normalize_database_url(url: Optional[str]) -> Optional[str]:
    """Pin PostgreSQL URLs to the installed psycopg2 driver.

    SQLAlchemy 2.1 resolves a driverless ``postgresql://`` URL to psycopg 3, which
    is not a dependency; only psycopg2-binary is pinned. Without this, every
    ``postgres://`` / ``postgresql://`` URL (e.g. Render's connection string)
    fails at connect time with ``No module named 'psycopg'``. URLs that already
    name a driver (``postgresql+...://``) and non-Postgres URLs are unchanged.
    """
    if not url:
        return url
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg2://" + url[len(prefix):]
    return url


class Settings(BaseSettings):
    APP_ENV: str = "development"  # development | test | staging | production
    # "live": call the configured LLM provider (requires an API key).
    # "test": deterministic test provider; only honoured when APP_ENV == "test".
    APEX_LLM_MODE: str = "test"
    # Confidential deal data (data-room content, financials, IC packs) is never sent to an external model provider
    # unless this is explicitly set by the deployment owner. Off by default.
    APEX_EXTERNAL_LLM_DEAL_DATA_AUTHORISED: bool = False

    # Mock intelligence connectors (fabricated news/LinkedIn/etc.). Development only, off by default.
    ENABLE_DEMO_CONNECTORS: bool = False
    
    # LLM gateway (llm_gateway/config.py). Claude is the default provider; each
    # purpose can be re-routed. Unset purpose values fall back to the default.
    LLM_DEFAULT_PROVIDER: str = "anthropic"          # anthropic | openai | gemini
    LLM_TIMEOUT_SECONDS: float = 60.0
    LLM_MAX_RETRIES: int = 2
    LLM_MAX_OUTPUT_TOKENS: int = 4096
    # JSON {"provider:model": {"input_per_mtok": x, "output_per_mtok": y}} in USD.
    # Unpriced models report cost as None (never guessed).
    LLM_PRICES_JSON: str = ""
    # Default monthly limits for workspaces without a workspace_budgets row
    # (None = unlimited; usage is always tracked).
    BUDGET_DEFAULT_MONTHLY_TOKENS: Optional[int] = None
    BUDGET_DEFAULT_MONTHLY_COST_USD: Optional[float] = None
    # Hard cap on model spend across ALL workspaces and all periods recorded in this database (USD), enforced by
    # the same pre-call reservation under one database-wide lock. Meant for a bounded evaluation or pilot run in its
    # own database. None = no global cap (per-workspace budgets still apply).
    LLM_GLOBAL_COST_CAP_USD: Optional[float] = None
    # Thinking depth for Anthropic models that take output_config.effort (low|medium|high|xhigh|max). None = the
    # model's own default.
    LLM_EFFORT: Optional[str] = None
    # Document intelligence (docintel/): input safety limits and embeddings.
    DOCINTEL_MAX_BYTES: int = 50 * 1024 * 1024
    DOCINTEL_MAX_UNITS: int = 2000                 # pages / slides / sheets / body blocks
    DOCINTEL_MAX_SEGMENTS: int = 20000
    DOCINTEL_MAX_XLSX_CELLS: int = 2_000_000
    DOCINTEL_ZIP_MAX_MEMBERS: int = 10000
    DOCINTEL_ZIP_MAX_UNCOMPRESSED: int = 512 * 1024 * 1024
    DOCINTEL_ZIP_MAX_RATIO: int = 200
    # "local-hash-v1": deterministic local feature-hashing embedding (no network).
    EMBEDDING_MODEL: str = "local-hash-v1"
    # Vector scoring: "auto" uses pgvector when the extension is installed, else an
    # exact SQL dot product over real[]; "pgvector" requires it; "array" never uses it.
    VECTOR_SEARCH: str = "auto"

    # Phase 3B durable document storage. "none" (default) keeps the synchronous
    # Phase 3A upload path and stores no originals; "local" (development/test only)
    # and "s3" (any S3-compatible service) store originals write-once and ingest
    # asynchronously through the agent worker.
    STORAGE_BACKEND: str = "none"
    STORAGE_LOCAL_DIR: str = "./data/blobstore"
    S3_ENDPOINT_URL: Optional[str] = None      # S3-compatible endpoint; None = AWS
    S3_KMS_KEY_ID: Optional[str] = None        # SSE-KMS key; None = SSE-S3 (AES256)
    S3_KEY_PREFIX: str = "apex"
    STORAGE_TIMEOUT_SECONDS: float = 30.0

    # Consumer intelligence collection. "disabled" (default): the collection fetcher may
    # reach loopback hosts only (synthetic mock servers); every external host is refused.
    # "enabled" additionally requires CI_LIVE_COLLECTION_APPROVED_AT (a recorded approval)
    # and still only reaches registered official API hosts and approved allowlisted sites.
    CI_LIVE_COLLECTION: str = "disabled"
    CI_LIVE_COLLECTION_APPROVED_AT: Optional[str] = None
    CI_USER_AGENT: str = "ApexConsumerIntelBot/0.1 (+contact: set CI_USER_AGENT)"
    CI_AUTHOR_HMAC_KEY: str = "dev-only-ci-author-key-change-me"
    CI_BROWSER_EXECUTABLE: Optional[str] = None
    CI_MAX_RESPONSE_BYTES: int = 5 * 1024 * 1024
    CI_REQUEST_TIMEOUT_SECONDS: float = 20.0
    CI_REQUEST_DEADLINE_SECONDS: float = 60.0   # total per request: connect, headers and body (M10)
    # Apify (Phase 4C). The token is NEVER a setting: it is read from the APIFY_TOKEN
    # environment variable of the collection worker at run time only. The hard TOTAL
    # (lifetime, all workspaces) spending cap defaults to 0, which blocks every run; it is
    # raised only with a recorded approval (approved amount: USD 15).
    APIFY_TOTAL_BUDGET_USD: float = 0.0
    APIFY_BUDGET_APPROVED_AT: Optional[str] = None
    INGEST_MAX_ATTEMPTS: int = 5
    # Governed research (M5). Per-run and per-deal spending caps for paid research connectors. No paid connector is
    # implemented today (the offline and web_page connectors cost nothing); the caps still bound every run.
    RESEARCH_MAX_ITEMS_PER_RUN: int = 50
    RESEARCH_MAX_RUN_USD: float = 2.0
    RESEARCH_MAX_DEAL_USD: float = 5.0
    # Agent worker process (python -m agent_runtime.worker)
    WORKER_POLL_SECONDS: float = 2.0
    WORKER_LEASE_SECONDS: int = 300

    APEX_EXTRACTION_PROVIDER: Optional[str] = None
    APEX_EXTRACTION_MODEL: Optional[str] = None
    APEX_REASONING_PROVIDER: Optional[str] = None
    APEX_REASONING_MODEL: Optional[str] = None
    APEX_SYNTHESIS_PROVIDER: Optional[str] = None
    APEX_SYNTHESIS_MODEL: Optional[str] = None
    APEX_GRADER_PROVIDER: Optional[str] = None
    APEX_GRADER_MODEL: Optional[str] = None
    APEX_AGENT_PROVIDER: Optional[str] = None
    APEX_AGENT_MODEL: Optional[str] = None

    # Safety Controls
    MAX_TOKENS_EXTRACTION: int = 8000
    MAX_TOKENS_AGENT: int = 16000
    MAX_TOKENS_CHALLENGE: int = 16000
    MAX_TOKENS_SYNTHESIS: int = 32000
    
    MAX_COST_PER_CASE: float = 5.0
    MAX_COST_PER_PILOT: float = 20.0

    DATABASE_URL: str = "sqlite:///./apex_capital.db"
    TEST_DATABASE_URL: str = "sqlite:///./test_apex_capital.db"

    CORS_ORIGINS: str = "*"

    JWT_SECRET_KEY: str = "change_me"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    ENABLE_AUTH: bool = False
    ENABLE_WORKSPACES: bool = False
    # Self-registration (M9). "open": anyone may register (development/test only). "domain": only emails at
    # REGISTRATION_ALLOWED_DOMAINS (comma-separated, e.g. "example.com"). "closed": no self-registration; accounts
    # are created by an operator. Staging/production refuse "open".
    REGISTRATION_MODE: str = "open"
    REGISTRATION_ALLOWED_DOMAINS: str = ""
    # Failed-login throttle (M9): after this many failures for one account or one client address inside the window,
    # further attempts are refused with 429 until the window passes. Per process.
    LOGIN_MAX_FAILURES: int = 5
    LOGIN_FAILURE_WINDOW_SECONDS: int = 900

    MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024

    FILE_STORAGE_PROVIDER: str = "local"
    LOCAL_UPLOAD_DIR: str = "./data/uploads"
    S3_BUCKET: Optional[str] = None
    S3_REGION: Optional[str] = None
    S3_ACCESS_KEY_ID: Optional[str] = None
    S3_SECRET_ACCESS_KEY: Optional[str] = None

    GEMINI_API_KEY: Optional[str] = None
    GEMINI_MODEL: str = "gemini-2.5-pro"
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_MODEL: str = "gpt-4o-mini"
    ANTHROPIC_API_KEY: Optional[str] = None
    ANTHROPIC_MODEL: str = "claude-sonnet-5-5"
    # None or https://api.anthropic.com = the real API. Anything else is accepted only outside staging/production and
    # only for a local mock of the Messages API (offline rehearsal); see validate_llm_routing.
    ANTHROPIC_BASE_URL: Optional[str] = None
    # Live evaluation: the Anthropic Console workspace the key belongs to, the one carrying the provider-side spend
    # limit. When set, every response must carry this id in its anthropic-workspace-id header, or the adapter stops.
    ANTHROPIC_EXPECTED_WORKSPACE_ID: Optional[str] = None

    LOG_LEVEL: str = "INFO"

    # Stage 1.0b: "enforce" makes the API refuse to start unless it connects as the
    # restricted runtime role (core/db_role_check.py). Off until the cutover
    # blueprint (deploy/render.cutover.yaml) turns it on.
    DB_ROLE_ENFORCEMENT: str = "off"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @model_validator(mode='after')
    def fix_postgres_url(self) -> 'Settings':
        self.DATABASE_URL = normalize_database_url(self.DATABASE_URL)
        return self
        
    @model_validator(mode='after')
    def validate_llm_routing(self) -> 'Settings':
        providers = ("anthropic", "openai", "gemini")
        for name in ("LLM_DEFAULT_PROVIDER", "APEX_EXTRACTION_PROVIDER", "APEX_REASONING_PROVIDER",
                     "APEX_SYNTHESIS_PROVIDER", "APEX_GRADER_PROVIDER", "APEX_AGENT_PROVIDER"):
            value = getattr(self, name)
            if value is not None and value not in providers:
                raise ValueError(f"{name} must be one of {providers}")
        if self.LLM_EFFORT is not None and self.LLM_EFFORT not in ("low", "medium", "high", "xhigh", "max"):
            raise ValueError("LLM_EFFORT must be low, medium, high, xhigh or max")
        if self.LLM_GLOBAL_COST_CAP_USD is not None and self.LLM_GLOBAL_COST_CAP_USD < 0:
            raise ValueError("LLM_GLOBAL_COST_CAP_USD cannot be negative")
        if self.ANTHROPIC_BASE_URL and self.ANTHROPIC_BASE_URL.rstrip("/") != "https://api.anthropic.com":
            from urllib.parse import urlparse

            u = urlparse(self.ANTHROPIC_BASE_URL)
            local = u.hostname in ("localhost", "127.0.0.1", "::1")
            if self.APP_ENV in ("staging", "production") or not local or u.scheme != "http":
                raise ValueError("ANTHROPIC_BASE_URL must be https://api.anthropic.com, or a local mock "
                                 "(http://127.0.0.1:<port>) outside staging/production")
        return self

    @model_validator(mode='after')
    def validate_db_role_enforcement(self) -> 'Settings':
        if self.DB_ROLE_ENFORCEMENT not in ("off", "enforce"):
            raise ValueError("DB_ROLE_ENFORCEMENT must be 'off' or 'enforce'")
        return self

    @model_validator(mode='after')
    def validate_llm_mode(self) -> 'Settings':
        # APEX_LLM_MODE is the single LLM mode switch. Reject anything else (e.g. the
        # legacy "mock" value of APP_MODE) instead of silently treating it as unconfigured.
        if self.APEX_LLM_MODE not in ("live", "test"):
            raise ValueError("APEX_LLM_MODE must be 'live' or 'test'")
        return self

    @model_validator(mode='after')
    def validate_storage(self) -> 'Settings':
        if self.STORAGE_BACKEND not in ("none", "local", "s3"):
            raise ValueError("STORAGE_BACKEND must be 'none', 'local' or 's3'")
        if self.VECTOR_SEARCH not in ("auto", "pgvector", "array"):
            raise ValueError("VECTOR_SEARCH must be 'auto', 'pgvector' or 'array'")
        if self.STORAGE_BACKEND == "local" and self.APP_ENV in ("staging", "production"):
            raise ValueError("STORAGE_BACKEND=local is only permitted in development/test")
        if self.STORAGE_BACKEND == "s3" and not self.S3_BUCKET:
            raise ValueError("STORAGE_BACKEND=s3 requires S3_BUCKET")
        if bool(self.S3_ACCESS_KEY_ID) != bool(self.S3_SECRET_ACCESS_KEY):
            raise ValueError("S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY must be set together")
        if self.S3_ENDPOINT_URL and not self.S3_ENDPOINT_URL.startswith("https://") \
                and self.APP_ENV in ("staging", "production"):
            raise ValueError("S3_ENDPOINT_URL must use https in staging/production")
        if not 1 <= self.INGEST_MAX_ATTEMPTS <= 20:
            raise ValueError("INGEST_MAX_ATTEMPTS must be 1-20")
        return self

    @model_validator(mode='after')
    def validate_consumer_intel(self) -> 'Settings':
        if self.CI_LIVE_COLLECTION not in ("disabled", "enabled"):
            raise ValueError("CI_LIVE_COLLECTION must be 'disabled' or 'enabled'")
        if self.CI_LIVE_COLLECTION == "enabled" and not self.CI_LIVE_COLLECTION_APPROVED_AT:
            raise ValueError("CI_LIVE_COLLECTION=enabled requires CI_LIVE_COLLECTION_APPROVED_AT")
        if self.APIFY_TOTAL_BUDGET_USD < 0:
            raise ValueError("APIFY_TOTAL_BUDGET_USD cannot be negative")
        if self.APIFY_TOTAL_BUDGET_USD > 0 and not self.APIFY_BUDGET_APPROVED_AT:
            raise ValueError("APIFY_TOTAL_BUDGET_USD > 0 requires APIFY_BUDGET_APPROVED_AT (recorded approval)")
        if self.CI_LIVE_COLLECTION == "enabled" and not self.ci_author_key_secure():
            raise ValueError("CI_AUTHOR_HMAC_KEY must be a unique secret of at least 32 characters")
        return self

    def ci_author_key_secure(self) -> bool:
        return not self.CI_AUTHOR_HMAC_KEY.startswith("dev-only") and len(self.CI_AUTHOR_HMAC_KEY) >= 32

    def registration_domains(self) -> set[str]:
        return {d.strip().lower().lstrip("@") for d in self.REGISTRATION_ALLOWED_DOMAINS.split(",") if d.strip()}

    @model_validator(mode='after')
    def validate_security(self) -> 'Settings':
        """M9: fail closed on settings that would weaken authentication or spending controls."""
        if self.APP_ENV not in ("development", "test", "staging", "production"):
            raise ValueError("APP_ENV must be development, test, staging or production")
        if not self.ENABLE_AUTH and self.APP_ENV not in ("development", "test"):
            raise ValueError("ENABLE_AUTH=False is only permitted when APP_ENV is development or test")
        if self.JWT_ALGORITHM not in ("HS256", "HS384", "HS512"):
            raise ValueError("JWT_ALGORITHM must be HS256, HS384 or HS512")
        if self.REGISTRATION_MODE not in ("open", "domain", "closed"):
            raise ValueError("REGISTRATION_MODE must be 'open', 'domain' or 'closed'")
        if self.REGISTRATION_MODE == "domain" and not self.registration_domains():
            raise ValueError("REGISTRATION_MODE=domain requires REGISTRATION_ALLOWED_DOMAINS")
        if self.LOGIN_MAX_FAILURES < 1 or self.LOGIN_FAILURE_WINDOW_SECONDS < 1:
            raise ValueError("LOGIN_MAX_FAILURES and LOGIN_FAILURE_WINDOW_SECONDS must be positive")
        if self.APP_ENV in ("staging", "production"):
            if self.REGISTRATION_MODE == "open":
                raise ValueError("REGISTRATION_MODE=open is not permitted in staging/production; use 'domain' or "
                                 "'closed'")
            if self.APEX_LLM_MODE == "live" and not (self.BUDGET_DEFAULT_MONTHLY_COST_USD or 0) > 0:
                raise ValueError("live LLM mode in staging/production requires BUDGET_DEFAULT_MONTHLY_COST_USD > 0 "
                                 "(a workspace without its own budget would otherwise be uncapped)")
        return self

    @model_validator(mode='after')
    def validate_staging_production(self) -> 'Settings':
        if self.APP_ENV in ["staging", "production"]:
            if not self.ENABLE_AUTH:
                raise ValueError("ENABLE_AUTH must be True in staging/production")
            if not self.ENABLE_WORKSPACES:
                raise ValueError("ENABLE_WORKSPACES must be True in staging/production")
            if self.CORS_ORIGINS == "*":
                raise ValueError("CORS_ORIGINS cannot be '*' in staging/production")
            if self.JWT_SECRET_KEY in ("change_me", "dev_secret_key_change_in_prod") or len(self.JWT_SECRET_KEY) < 32:
                raise ValueError("JWT_SECRET_KEY must be a unique secret of at least 32 characters in staging/production")
            if self.APEX_LLM_MODE != "live":
                raise ValueError("APEX_LLM_MODE must be 'live' in staging/production (test providers are forbidden)")
        if self.ENABLE_DEMO_CONNECTORS and self.APP_ENV != "development":
            raise ValueError("ENABLE_DEMO_CONNECTORS is only permitted when APP_ENV=development")
        return self

settings = Settings()
