# --- Test environment guard (Phase 0) -------------------------------------
# Must run before the application (and its settings / engine) is imported.
# Forces an isolated test database so the suite can never create/drop tables
# in a development, staging or production database.
import os

os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite:///./test_apex_capital.db")
os.environ.setdefault("APEX_LLM_MODE", "test")


def assert_safe_test_database_url(url: str) -> None:
    """Refuse to run the suite against anything that is not clearly a test database."""
    if url.startswith("sqlite") and ("test" in url or ":memory:" in url):
        return
    if "test" in url.rsplit("/", 1)[-1]:
        return
    raise RuntimeError(f"Refusing to run tests against non-test database: {url.split('@')[-1]}")


assert_safe_test_database_url(os.environ["DATABASE_URL"])
# ---------------------------------------------------------------------------

from sqlalchemy.pool import StaticPool
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from db.database import Base, get_db
from main import app
from db.models import User, RoleEnum

# In-memory database for testing
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

@pytest.fixture(scope="session")
def db():
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)

@pytest.fixture(scope="module")
def client(db):
    def override_get_db():
        try:
            yield db
        finally:
            pass
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c

@pytest.fixture(scope="module")
def admin_token(client):
    response = client.post("/api/v1/auth/register", json={
        "email": "admin@apex.com",
        "password": "password",
        "name": "Admin"
    })
    
    # Manually promote to ADMIN in DB since default is ANALYST
    db = TestingSessionLocal()
    user = db.query(User).filter(User.email == "admin@apex.com").first()
    if user:
        user.role = RoleEnum.ADMIN
        db.commit()
    db.close()

    response = client.post("/api/v1/auth/login", data={
        "username": "admin@apex.com",
        "password": "password"
    })
    return response.json()["access_token"]
