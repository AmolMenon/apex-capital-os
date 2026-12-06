"""Regression tests for defects found by moving the suite to PostgreSQL (Stage 1.0a).

SQLite hid all three: it does not enforce foreign keys by default, and the
driverless ``postgresql://`` URL was never exercised.
"""
import json

import pytest
from sqlalchemy import text

import db.models as m
from core.config import Settings, normalize_database_url
from services.escalation_policy_service import EscalationPolicyService
from tests.conftest import TestingSessionLocal


# --------------------------------------------------------------------------- driver
@pytest.mark.unit
@pytest.mark.parametrize("raw, expected", [
    ("postgres://u:p@h:5432/d", "postgresql+psycopg2://u:p@h:5432/d"),
    ("postgresql://u:p@h/d?sslmode=require", "postgresql+psycopg2://u:p@h/d?sslmode=require"),
    ("postgresql+psycopg2://u@h/d", "postgresql+psycopg2://u@h/d"),
    ("postgresql+psycopg://u@h/d", "postgresql+psycopg://u@h/d"),
    ("sqlite:///./x.db", "sqlite:///./x.db"),
])
def test_database_url_is_pinned_to_installed_driver(raw, expected):
    assert normalize_database_url(raw) == expected
    assert Settings(_env_file=None, DATABASE_URL=raw).DATABASE_URL == expected


@pytest.mark.unit
def test_driverless_postgres_url_resolves_to_psycopg2():
    from sqlalchemy.engine import make_url

    url = make_url(Settings(_env_file=None, DATABASE_URL="postgres://u@h/d").DATABASE_URL)
    assert url.get_dialect().driver == "psycopg2"


# --------------------------------------------------------------------------- domain pack FK
def test_venture_capital_domain_pack_is_migrated_reference_data(pg_session):
    pack = pg_session.query(m.DomainPack).filter_by(id="venture_capital").one()
    assert pack.name == "Venture Capital"
    # No agents are seeded: reasoning stays "not configured" (409) until configured.
    assert pg_session.query(m.ReasoningAgent).filter_by(domain_pack_id="venture_capital").count() == 0


# --------------------------------------------------------------------------- model-supplied ids
def test_escalation_ignores_assumption_ids_not_owned_by_the_decision(pg_session):
    s = pg_session
    subj = m.DecisionSubject(name="Synthetic Esc Co")
    s.add(subj); s.flush()
    mine = m.Decision(subject_id=subj.id, title="Mine")
    other = m.Decision(subject_id=subj.id, title="Other deal")
    s.add_all([mine, other]); s.flush()
    own = m.Assumption(decision_id=mine.id, statement="Market grows", status="Unverified")
    foreign = m.Assumption(decision_id=other.id, statement="Another deal's assumption", status="Unverified")
    s.add_all([own, foreign]); s.commit()

    perspective = {"assumption_ids": [own.id, foreign.id, 987654]}
    EscalationPolicyService.evaluate_decision_state(s, mine.id, "run-esc-1", perspective, [])

    signals = s.query(m.EscalationSignal).filter_by(decision_id=mine.id, signal_type="CRITICAL_ASSUMPTION").all()
    assert [sig.assumption_id for sig in signals] == [own.id]
    assert json.loads(signals[0].source_assumption_ids_json) == [own.id]


# --------------------------------------------------------------------------- no bound values in DB errors
def test_database_errors_never_echo_bound_values(pg_session):
    """Found in Phase 3A: an INSERT failure echoed the full document text (bound
    parameters) in the exception message, i.e. into any error log."""
    from sqlalchemy.exc import IntegrityError

    secret = "CONFIDENTIAL-SYNTHETIC-DEAL-TEXT-7731"
    with pytest.raises(IntegrityError) as err:
        pg_session.add(m.Decision(subject_id=987654321, title=secret))   # FK violation
        pg_session.flush()
    pg_session.rollback()
    assert secret not in str(err.value) and "hidden due to hide_parameters" in str(err.value)
