from sqlalchemy import Column, Integer, BigInteger, String, Float, Text, ForeignKey, DateTime, Date, Boolean, Enum, Table, UniqueConstraint, Index, CheckConstraint, ForeignKeyConstraint
from sqlalchemy.orm import relationship
from datetime import datetime
import enum
from db.database import Base

class RoleEnum(str, enum.Enum):
    ADMIN = "Admin"
    PARTNER = "Partner"
    PRINCIPAL = "Principal"
    ASSOCIATE = "Associate"
    ANALYST = "Analyst"
    FOUNDER = "Founder"
    VIEWER = "Viewer"

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True)
    name = Column(String)
    hashed_password = Column(String)
    role = Column(String, default=RoleEnum.VIEWER.value)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    decisions_assigned = relationship("DecisionAssignment", back_populates="user", cascade="all, delete-orphan")

class DomainPack(Base):
    __tablename__ = "domain_packs"
    id = Column(String, primary_key=True, index=True) # e.g. "venture_capital", "mergers_acquisitions"
    name = Column(String, index=True)
    description = Column(Text, nullable=True)
    config_json = Column(Text) # Templates, prompts, evaluation criteria
    created_at = Column(DateTime, default=datetime.utcnow)
    
    reasoning_agents = relationship("ReasoningAgent", back_populates="domain_pack", cascade="all, delete-orphan")
    decision_frameworks = relationship("DecisionFramework", back_populates="domain_pack", cascade="all, delete-orphan")

class ReasoningAgent(Base):
    __tablename__ = "reasoning_agents"
    id = Column(String, primary_key=True, index=True)
    domain_pack_id = Column(String, ForeignKey("domain_packs.id", ondelete="CASCADE"), index=True)
    name = Column(String) # e.g. "Devil's Advocate", "Strategy Consultant"
    system_prompt = Column(Text)
    capabilities_json = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    domain_pack = relationship("DomainPack", back_populates="reasoning_agents")

class DecisionFramework(Base):
    __tablename__ = "decision_frameworks"
    id = Column(String, primary_key=True, index=True)
    domain_pack_id = Column(String, ForeignKey("domain_packs.id", ondelete="CASCADE"), index=True)
    name = Column(String)
    stages_json = Column(Text) # Array of stages like ["Framing", "Evidence", "Debate", "Execution"]
    created_at = Column(DateTime, default=datetime.utcnow)
    
    domain_pack = relationship("DomainPack", back_populates="decision_frameworks")

class DecisionSubject(Base):
    __tablename__ = "decision_subjects"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True)
    description = Column(Text, nullable=True)
    metadata_json = Column(Text) # Catch-all for domain-specific fields (e.g. website, sector)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    decisions = relationship("Decision", back_populates="subject", cascade="all, delete-orphan")

class Decision(Base):
    __tablename__ = "decisions"
    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=True)
    subject_id = Column(Integer, ForeignKey("decision_subjects.id", ondelete="CASCADE"), index=True)
    domain_pack_id = Column(String, ForeignKey("domain_packs.id", ondelete="SET NULL"), nullable=True)
    title = Column(String, index=True)
    description = Column(Text, nullable=True)
    status = Column(String, default="Framing", index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Economics Tracking
    base_analysis_calls = Column(Integer, default=0)
    challenge_calls = Column(Integer, default=0)
    synthesis_calls = Column(Integer, default=0)
    grader_calls = Column(Integer, default=0)
    input_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    latency_ms = Column(Integer, default=0)
    escalation_reason = Column(String, nullable=True)
    avoided_full_deliberation_estimate = Column(Integer, default=0) # Estimated tokens saved
    
    subject = relationship("DecisionSubject", back_populates="decisions")
    assignments = relationship("DecisionAssignment", back_populates="decision", cascade="all, delete-orphan")
    evidence = relationship("Evidence", back_populates="decision", cascade="all, delete-orphan")
    scenario_simulations = relationship("ScenarioSimulation", back_populates="decision", cascade="all, delete-orphan")
    action_plans = relationship("ActionPlan", back_populates="decision", cascade="all, delete-orphan")

class DecisionAssignment(Base):
    __tablename__ = "decision_assignments"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role = Column(String)
    
    decision = relationship("Decision", back_populates="assignments")
    user = relationship("User", back_populates="decisions_assigned")

class Evidence(Base):
    __tablename__ = "evidence"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    title = Column(String)
    content = Column(Text, nullable=True)
    source_url = Column(String, nullable=True)
    evidence_type = Column(String)
    metadata_json = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_modified_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    version = Column(Integer, default=1)
    deck_version = Column(Integer, nullable=True)
    uploaded_at = Column(DateTime, nullable=True)
    uploaded_by = Column(String, nullable=True)
    previous_version_id = Column(Integer, ForeignKey("evidence.id", ondelete="SET NULL"), nullable=True)
    is_stale = Column(Boolean, default=False)
    
    decision = relationship("Decision", back_populates="evidence")

class ScenarioSimulation(Base):
    __tablename__ = "scenario_simulations"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    scenario_type = Column(String) # Best Case, Worst Case, Base Case
    parameters_json = Column(Text)
    forecast_results_json = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    decision = relationship("Decision", back_populates="scenario_simulations")

class InstitutionalMemory(Base):
    __tablename__ = "institutional_memory"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    predicted_outcome = Column(Text)
    actual_outcome = Column(Text, nullable=True)
    lessons_learned_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class ActionPlan(Base):
    __tablename__ = "action_plans"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    title = Column(String)
    status = Column(String, default="Pending")
    milestones_json = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    decision = relationship("Decision", back_populates="action_plans")

# Keep the remaining models that are still useful globally
class Workspace(Base):
    __tablename__ = "workspaces"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

class WorkspaceMembership(Base):
    __tablename__ = "workspace_memberships"
    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role = Column(String, default="Member")
    created_at = Column(DateTime, default=datetime.utcnow)

class PlatformSourceModel(Base):
    __tablename__ = "platform_sources"
    id = Column(String, primary_key=True, index=True)
    name = Column(String, index=True)
    mode = Column(String)
    is_enabled = Column(Boolean, default=True)

class PlatformDiligenceRunModel(Base):
    __tablename__ = "platform_diligence_runs"
    id = Column(String, primary_key=True, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    status = Column(String)
    config_json = Column(Text)
    report_json = Column(Text)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class PlatformSignalModel(Base):
    __tablename__ = "platform_signals"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    signal_type = Column(String)
    content = Column(Text)
    metadata_json = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)

# ==========================================
# PHASE 4: KNOWLEDGE GRAPH & INSTITUTIONAL MEMORY
# ==========================================

class GraphNode(Base):
    __tablename__ = "graph_nodes"
    id = Column(String, primary_key=True, index=True) # e.g. "claim_123", "evidence_456"
    node_type = Column(String, index=True) # "Claim", "Evidence", "Assumption", etc.
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=True)
    content = Column(Text)
    metadata_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class GraphEdge(Base):
    __tablename__ = "graph_edges"
    id = Column(Integer, primary_key=True, autoincrement=True)
    source_node_id = Column(String, ForeignKey("graph_nodes.id", ondelete="CASCADE"), index=True)
    target_node_id = Column(String, ForeignKey("graph_nodes.id", ondelete="CASCADE"), index=True)
    relationship = Column(String, index=True) # "SUPPORTS", "CONTRADICTS", "DEPENDS_ON"
    weight = Column(Float, default=1.0)
    created_at = Column(DateTime, default=datetime.utcnow)

class Assumption(Base):
    __tablename__ = "assumptions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    category = Column(String, index=True) # "Market", "Financial", etc.
    statement = Column(Text)
    confidence = Column(Integer, default=50) # 0-100
    status = Column(String, default="Unverified") # "Verified", "Unverified", "Invalidated"
    accuracy_score = Column(Float, nullable=True) # populated after postmortem
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class AssumptionClaimLink(Base):
    __tablename__ = "assumption_claim_links"
    id = Column(Integer, primary_key=True, autoincrement=True)
    assumption_id = Column(Integer, ForeignKey("assumptions.id", ondelete="CASCADE"), index=True)
    claim_id = Column(Integer, ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    relationship = Column(String) # SUPPORTS, CONTRADICTS, CONTEXT
    provenance_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class Prediction(Base):
    __tablename__ = "predictions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    agent_id = Column(String, nullable=True) # If made by an AI agent
    target_metric = Column(String)
    expected_value = Column(String)
    confidence = Column(Integer) # 0-100
    expected_date = Column(DateTime, nullable=True)
    actual_result = Column(String, nullable=True)
    error_magnitude = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class Postmortem(Base):
    __tablename__ = "postmortems"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), unique=True)
    expected_outcome = Column(Text)
    actual_outcome = Column(Text)
    decision_quality_score = Column(Integer) # 0-100
    outcome_quality_score = Column(Integer) # 0-100
    went_right = Column(Text)
    went_wrong = Column(Text)
    lessons_json = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)

class Pattern(Base):
    __tablename__ = "patterns"
    id = Column(Integer, primary_key=True, autoincrement=True)
    domain_pack_id = Column(String, nullable=True)
    pattern_type = Column(String) # "Blind Spot", "Success Pattern", "Bias"
    statement = Column(Text)
    confidence = Column(Integer, default=80)
    supporting_decisions_json = Column(Text) # array of decision IDs
    created_at = Column(DateTime, default=datetime.utcnow)

# ==========================================
# PHASE 5: REALITY, PROVENANCE & OBSERVABILITY
# ==========================================

class ProvenanceType(str, enum.Enum):
    SOURCE_FACT = "Source Fact"
    EXTRACTED_CLAIM = "Extracted Claim"
    AI_INFERENCE = "AI Inference"
    ASSUMPTION = "Assumption"
    PREDICTION = "Prediction"
    RECOMMENDATION = "Recommendation"
    HUMAN_JUDGMENT = "Human Judgment"
    # Apex 5.0 Calibration Types
    HARD_EVIDENCE = "Hard Evidence"
    SOFT_EVIDENCE = "Soft Evidence"
    MARKETING_CLAIM = "Marketing Claim"
    FORWARD_LOOKING = "Forward Looking Statement"
    UNKNOWN = "Unknown"

class Document(Base):
    __tablename__ = "documents"
    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    filename = Column(String)
    file_type = Column(String) # pdf, txt, docx
    content_hash = Column(String, nullable=True)
    metadata_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    chunks = relationship("Chunk", back_populates="document", cascade="all, delete-orphan")

class Chunk(Base):
    __tablename__ = "chunks"
    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    chunk_index = Column(Integer)
    content = Column(Text)
    canonical_content = Column(Text, nullable=True) # Normalized text for deterministic provenance
    page_number = Column(Integer, nullable=True)
    metadata_json = Column(Text, nullable=True)
    
    document = relationship("Document", back_populates="chunks")
    
class Claim(Base):
    __tablename__ = "claims"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    statement = Column(Text)
    provenance_type = Column(String, default=ProvenanceType.EXTRACTED_CLAIM.value)
    source_chunk_id = Column(Integer, ForeignKey("chunks.id", ondelete="SET NULL"), nullable=True)
    quoted_evidence_span = Column(Text, nullable=True) # Exact substring required
    character_offsets_json = Column(Text, nullable=True) # [start, end]
    confidence = Column(Integer, default=100)
    extraction_rationale = Column(Text, nullable=True)
    verification_status = Column(String, default="Unverified")
    related_assertions_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class ReasoningRun(Base):
    __tablename__ = "reasoning_runs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    experiment_batch_id = Column(String, index=True, nullable=True)
    grading_status = Column(String, default="PENDING")
    grader_failure_reason = Column(String, nullable=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    evaluation_run_id = Column(String, nullable=True, index=True)
    run_key = Column(String, unique=True, index=True, nullable=True) # Deterministic logical evaluation execution identity
    case_id = Column(String, nullable=True)
    domain_pack_id = Column(String, nullable=True)
    execution_mode = Column(String) # test | live
    evaluation_path = Column(String) # full_pipeline | controlled_reasoning
    execution_topology = Column(String) # single | parallel | deliberative
    provider = Column(String)
    model = Column(String)
    prompt_version = Column(String, nullable=True)
    status = Column(String, default="Running")
    stage_status = Column(String, default="STARTED") # INGESTION_COMPLETE, EXTRACTION_COMPLETE, etc.
    accumulated_cost = Column(Float, default=0.0)
    
    # Detailed config
    temperature = Column(Float, nullable=True)
    reasoning_config_json = Column(Text, nullable=True)
    memory_enabled = Column(Boolean, default=True)
    agent_config_json = Column(Text, nullable=True)
    retrieval_config_json = Column(Text, nullable=True)
    git_commit_hash = Column(String, nullable=True)
    intermediate_state_json = Column(Text, nullable=True) # stores round 1 and 2 outputs for resumability
    
    # Economics and latency
    latency_ms_json = Column(Text, nullable=True) # { "extraction": 120, "r1": 450... }
    cost_json = Column(Text, nullable=True) # { "extraction": 0.001 ... }
    token_usage_json = Column(Text, nullable=True) # { "input": 1200, "output": 450 }
    
    memory_objects_used_json = Column(Text, nullable=True)
    claims_used_json = Column(Text, nullable=True)
    
    start_time = Column(DateTime, default=datetime.utcnow)
    end_time = Column(DateTime, nullable=True)
    errors_json = Column(Text, nullable=True)
    output_json = Column(Text, nullable=True)

class Assertion(Base):
    __tablename__ = "assertions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    assertion_id = Column(String, index=True)
    evaluation_run_id = Column(String, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    stage = Column(String)
    source_type = Column(String)
    source_agent = Column(String, nullable=True)
    assertion_text = Column(Text)
    assertion_type = Column(String)
    cited_claim_ids_json = Column(Text, nullable=True)
    cited_assumption_ids_json = Column(Text, nullable=True)
    classification = Column(String, nullable=True)
    validation_method = Column(String, nullable=True)
    validation_rationale = Column(Text, nullable=True)

class EvidenceConflict(Base):
    __tablename__ = "evidence_conflicts"
    id = Column(Integer, primary_key=True, autoincrement=True)
    relationship_id = Column(String, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    claim_a_id = Column(Integer, ForeignKey("claims.id", ondelete="CASCADE"))
    claim_b_id = Column(Integer, ForeignKey("claims.id", ondelete="CASCADE"))
    relationship_type = Column(String)
    confidence = Column(Integer, nullable=True)
    status = Column(String, default="OPEN") # OPEN, INVESTIGATING, RESOLVED, CONFIRMED_CONTRADICTION
    origin = Column(String, default="SYSTEM_DETECTED") # SYSTEM_DETECTED, ANALYST_LOGGED
    resolution_status = Column(String, nullable=True) # Deprecated loosely in favor of status, but keep for compat
    resolution_rationale = Column(Text, nullable=True)

class ModelTelemetry(Base):
    __tablename__ = "model_telemetry"
    id = Column(Integer, primary_key=True, autoincrement=True)
    evaluation_run_id = Column(String, index=True)
    decision_id = Column(Integer, index=True)
    stage = Column(String)
    provider = Column(String)
    model = Column(String)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    latency_ms = Column(Integer)
    estimated_cost = Column(Float)
    retry_count = Column(Integer)
    structured_output_validity = Column(Boolean)
    timestamp = Column(DateTime, default=datetime.utcnow)

class EscalationSignal(Base):
    __tablename__ = "escalation_signals"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    evaluation_run_id = Column(String, index=True)
    signal_type = Column(String, index=True) # EXPLICIT_EVIDENCE_CONFLICT, UNSUPPORTED_MATERIAL_CLAIM, etc.
    severity = Column(String)
    
    # Deterministic Source ID Relationships (Phase 2 Hardening)
    evidence_conflict_id = Column(Integer, ForeignKey("evidence_conflicts.id", ondelete="SET NULL"), nullable=True)
    assumption_id = Column(Integer, ForeignKey("assumptions.id", ondelete="SET NULL"), nullable=True)
    
    # Retained temporarily for backward compatibility
    source_claim_ids_json = Column(Text, nullable=True)
    source_assumption_ids_json = Column(Text, nullable=True)
    source_conflict_ids_json = Column(Text, nullable=True)
    reason = Column(Text)
    recommended_challenge_type = Column(String)
    priority = Column(String)
    status = Column(String, default="DETECTED") # DETECTED, ASSIGNED, RESOLVED, IGNORED
    created_at = Column(DateTime, default=datetime.utcnow)

class ChallengeTask(Base):
    __tablename__ = "challenge_tasks"
    __table_args__ = (UniqueConstraint('decision_id', 'trigger_fingerprint', name='uq_decision_fingerprint'),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    evaluation_run_id = Column(String, index=True)
    
    # Deterministic Relationship (Phase 2 Hardening)
    escalation_signal_id = Column(Integer, ForeignKey("escalation_signals.id", ondelete="SET NULL"), nullable=True)
    
    target_type = Column(String) # Claim, Assumption, EvidenceConflict, Risk
    target_id = Column(String)
    challenge_question = Column(Text)
    why_material = Column(Text)
    supporting_evidence_ids_json = Column(Text, nullable=True)
    contradicting_evidence_ids_json = Column(Text, nullable=True)
    missing_information = Column(Text, nullable=True)
    challenge_mode = Column(String) # FALSIFICATION, CONTRADICTION_RESOLUTION, etc.
    trigger_fingerprint = Column(String, nullable=True, index=True) # Deterministic deduplication key
    status = Column(String, default="PENDING")
    challenge_findings_json = Column(Text, nullable=True) # Stores the LLM challenge response
    created_at = Column(DateTime, default=datetime.utcnow)

class HumanDecisionRecord(Base):
    __tablename__ = "human_decision_records"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), unique=True)
    recommendation_id = Column(Integer, ForeignKey("recommendations.id", ondelete="CASCADE"), nullable=True)
    ai_recommendation = Column(String)
    ai_confidence = Column(Integer)
    escalation_signals_json = Column(Text, nullable=True)
    challenges_performed_json = Column(Text, nullable=True)
    material_position_changes_json = Column(Text, nullable=True)
    unresolved_conflicts_json = Column(Text, nullable=True)
    human_final_decision = Column(String)
    human_rationale = Column(Text)
    override_reason = Column(Text, nullable=True)
    approvers_json = Column(Text, nullable=True)
    conditions_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class ChallengeFinding(Base):
    __tablename__ = "challenge_findings"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    challenge_task_id = Column(Integer, ForeignKey("challenge_tasks.id", ondelete="CASCADE"), index=True, unique=True)
    position_changed = Column(Boolean, default=False)
    position_before = Column(String, nullable=True)
    position_after = Column(String, nullable=True)
    confidence_before = Column(Integer, nullable=True)
    confidence_after = Column(Integer, nullable=True)
    new_evidence_relationships_json = Column(Text, nullable=True)
    unresolved_questions = Column(Text, nullable=True)
    conditions_for_reversal = Column(Text, nullable=True)
    resolution_effect = Column(String, nullable=True) # SUPPORTS_CLAIM_A, SUPPORTS_CLAIM_B, RECONCILES_BOTH, INSUFFICIENT_EVIDENCE, CONFLICT_REMAINS
    assumption_effect = Column(String, nullable=True) # SUPPORTS, WEAKENS, INVALIDATES, NO_CHANGE
    strength = Column(String, nullable=True) # LIMITED, MATERIAL, DECISION_CRITICAL
    recommendation_impact = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class Recommendation(Base):
    __tablename__ = "recommendations"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    reasoning_run_id = Column(Integer, ForeignKey("reasoning_runs.id", ondelete="CASCADE"), index=True, nullable=True)
    recommendation_value = Column(String)
    recommendation_type = Column(String)
    model_confidence = Column(Integer)
    status = Column(String, default="FINALIZED") # DRAFT, BLOCKED_PENDING_REVIEW, CRITICAL_REVIEW_REQUIRED, FINALIZED
    key_risks_json = Column(Text, nullable=True)
    missing_information_json = Column(Text, nullable=True)
    
    # Autonomous Engine Additions
    version = Column(Integer, default=1)
    reasons_confidence_increased_json = Column(Text, nullable=True)
    reasons_confidence_decreased_json = Column(Text, nullable=True)
    triggering_event_id = Column(Integer, ForeignKey("domain_events.id", ondelete="SET NULL"), nullable=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)

# DecisionIntegrityEnvelope Association Tables
envelope_hard_conflicts = Table(
    'envelope_hard_conflicts', Base.metadata,
    Column('envelope_id', Integer, ForeignKey('decision_integrity_envelopes.id', ondelete="CASCADE"), primary_key=True),
    Column('conflict_id', Integer, ForeignKey('evidence_conflicts.id', ondelete="CASCADE"), primary_key=True)
)

envelope_critical_assumptions = Table(
    'envelope_critical_assumptions', Base.metadata,
    Column('envelope_id', Integer, ForeignKey('decision_integrity_envelopes.id', ondelete="CASCADE"), primary_key=True),
    Column('assumption_id', Integer, ForeignKey('assumptions.id', ondelete="CASCADE"), primary_key=True)
)

envelope_unresolved_signals = Table(
    'envelope_unresolved_signals', Base.metadata,
    Column('envelope_id', Integer, ForeignKey('decision_integrity_envelopes.id', ondelete="CASCADE"), primary_key=True),
    Column('signal_id', Integer, ForeignKey('escalation_signals.id', ondelete="CASCADE"), primary_key=True)
)

class DecisionIntegrityEnvelope(Base):
    __tablename__ = "decision_integrity_envelopes"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    recommendation_id = Column(Integer, ForeignKey("recommendations.id", ondelete="CASCADE"), index=True)
    reasoning_run_id = Column(Integer, ForeignKey("reasoning_runs.id", ondelete="CASCADE"), index=True)
    
    # Relationally Strong Deterministic Associations
    hard_conflicts = relationship("EvidenceConflict", secondary=envelope_hard_conflicts)
    critical_assumptions = relationship("Assumption", secondary=envelope_critical_assumptions)
    unresolved_signals = relationship("EscalationSignal", secondary=envelope_unresolved_signals)
    
    # COMPATIBILITY_PROJECTION_NOT_AUTHORITY
    hard_conflicts_json = Column(Text) 
    critical_assumptions_json = Column(Text)
    unresolved_high_severity_signals_json = Column(Text)
    
    mandatory_human_review = Column(Boolean, default=False)
    blocking_conditions_json = Column(Text)
    required_next_actions_json = Column(Text)
    integrity_status = Column(String) # CLEAR, CONDITIONAL, BLOCKED_PENDING_REVIEW, CRITICAL_REVIEW_REQUIRED
    generated_at = Column(DateTime, default=datetime.utcnow)
    formula_version = Column(String)

class ReviewRun(Base):
    __tablename__ = "review_runs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    deck_version = Column(Integer)
    status = Column(String, default="Running")
    started_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    token_usage_json = Column(Text, nullable=True)
    provider = Column(String, nullable=True)
    model = Column(String, nullable=True)

class ActionItem(Base):
    __tablename__ = "action_items"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    title = Column(String)
    priority = Column(String)
    status = Column(String, default="TODO")
    problem = Column(Text, nullable=True)
    why_investors_care = Column(Text, nullable=True)
    missing_evidence = Column(Text, nullable=True)
    definition_of_done = Column(Text, nullable=True)
    estimated_effort = Column(String, nullable=True)
    expected_impact = Column(String, nullable=True)
    verification_criteria = Column(Text, nullable=True)
    linked_assumption_id = Column(Integer, ForeignKey("assumptions.id", ondelete="SET NULL"), nullable=True)
    linked_conflict_id = Column(Integer, ForeignKey("evidence_conflicts.id", ondelete="SET NULL"), nullable=True)
    linked_claim_id = Column(Integer, ForeignKey("claims.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)

class DomainEvent(Base):
    __tablename__ = "domain_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    event_type = Column(String, index=True)
    entity_type = Column(String)
    entity_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    actor = Column(String, nullable=True)
    metadata_json = Column(Text, nullable=True)

class InvestorMeeting(Base):
    __tablename__ = "investor_meetings"
    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    investor_name = Column(String)
    fund_name = Column(String, nullable=True)
    stage = Column(String, nullable=True)
    meeting_date = Column(DateTime)
    founder_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    questions = relationship("InvestorQuestion", back_populates="meeting", cascade="all, delete-orphan")

class InvestorQuestion(Base):
    __tablename__ = "investor_questions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    meeting_id = Column(Integer, ForeignKey("investor_meetings.id", ondelete="CASCADE"), index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    question_text = Column(Text)
    category = Column(String) # Market, Team, Traction, etc.
    frequency = Column(Integer, default=1)
    related_assumption_ids_json = Column(Text, nullable=True)
    related_claim_ids_json = Column(Text, nullable=True)
    related_evidence_ids_json = Column(Text, nullable=True)
    related_risks_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    meeting = relationship("InvestorMeeting", back_populates="questions")


# --------------------------------------------------------------------------- Phase 2: agent runtime
# Durable agent jobs, an append-only job event log, and an append-only LLM call
# ledger. Tenant scope is the workspace (today's tenant unit; Phase 1 Stage 1.3
# adds org_id). Runtime role grants: agent_job_events and llm_calls are
# SELECT/INSERT only (migration a7b8c9d0e1f2).

class AgentJob(Base):
    __tablename__ = "agent_jobs"
    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key", name="uq_agent_jobs_workspace_idempotency"),
        Index("ix_agent_jobs_claim", "status", "run_after"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=True, index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    agent_name = Column(String(100), nullable=False)
    agent_version = Column(String(40), nullable=False)
    input_json = Column(Text, nullable=False)
    input_hash = Column(String(64), nullable=False)
    idempotency_key = Column(String(200), nullable=True)
    status = Column(String(20), nullable=False, index=True)  # queued|running|succeeded|failed|cancelled
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=3)
    run_after = Column(DateTime, nullable=False)
    lease_owner = Column(String(100), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    cancel_requested_at = Column(DateTime, nullable=True)
    result_json = Column(Text, nullable=True)
    error_code = Column(String(60), nullable=True)
    error_message = Column(Text, nullable=True)
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    cost_usd = Column(Float, nullable=True)
    created_at = Column(DateTime, nullable=False)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=False)


class AgentJobEvent(Base):
    __tablename__ = "agent_job_events"
    id = Column(Integer, primary_key=True)
    job_id = Column(Integer, ForeignKey("agent_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(60), nullable=False)
    actor = Column(String(120), nullable=True)   # "user:<id>" or "worker:<id>"
    detail_json = Column(Text, nullable=True)    # metadata only, never prompts or outputs
    created_at = Column(DateTime, nullable=False)


class LLMCall(Base):
    __tablename__ = "llm_calls"
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("agent_jobs.id", ondelete="CASCADE"), nullable=True, index=True)
    provider = Column(String(40), nullable=False)
    model = Column(String(120), nullable=False)
    purpose = Column(String(40), nullable=False)
    attempt = Column(Integer, nullable=False)
    status = Column(String(60), nullable=False)
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    cost_usd = Column(Float, nullable=True)
    latency_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False)


# --------------------------------------------------------------------------- Phase 2b: tenant budgets
class WorkspaceBudget(Base):
    """Per-workspace monthly limits. NULL = no limit (usage is still tracked).
    Runtime role: SELECT only (limits are set by operators, not by the app)."""
    __tablename__ = "workspace_budgets"
    __table_args__ = (
        CheckConstraint("monthly_token_limit IS NULL OR monthly_token_limit >= 0", name="ck_budget_tokens_nonneg"),
        CheckConstraint("monthly_cost_limit_usd IS NULL OR monthly_cost_limit_usd >= 0", name="ck_budget_cost_nonneg"),
    )
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    monthly_token_limit = Column(BigInteger, nullable=True)
    monthly_cost_limit_usd = Column(Float, nullable=True)
    updated_at = Column(DateTime, nullable=False)


class WorkspaceUsage(Base):
    """Per-workspace, per-month usage with in-flight reservations.
    Cost is tracked only for priced models; unpriced token use is kept separately."""
    __tablename__ = "workspace_usage"
    __table_args__ = (
        CheckConstraint("tokens_reserved >= 0 AND cost_reserved_usd >= 0", name="ck_usage_reserved_nonneg"),
    )
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    period_start = Column(Date, primary_key=True)
    tokens_reserved = Column(BigInteger, nullable=False, default=0)
    tokens_used = Column(BigInteger, nullable=False, default=0)
    cost_reserved_usd = Column(Float, nullable=False, default=0.0)
    cost_used_usd = Column(Float, nullable=False, default=0.0)
    unpriced_tokens_used = Column(BigInteger, nullable=False, default=0)
    updated_at = Column(DateTime, nullable=False)


# --------------------------------------------------------------------------- Phase 3A: document intelligence
# New, additive tables alongside the v1 documents/chunks (which v1 keeps using).
# Tenant scope: workspace (+ decision). Every segment carries a stable source
# anchor; retrieval and agent tools only ever read within one workspace/decision.
from sqlalchemy import FetchedValue, text as sql_text  # noqa: E402
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.dialects.postgresql import ARRAY  # noqa: E402
from sqlalchemy.types import JSON, REAL  # noqa: E402


# The SQLite unit tier builds tables with create_all: map PostgreSQL-only types.
@compiles(JSONB, "sqlite")
def _jsonb_sqlite(type_, compiler, **kw):
    return "JSON"


@compiles(TSVECTOR, "sqlite")
def _tsvector_sqlite(type_, compiler, **kw):
    return "TEXT"


class DocDocument(Base):
    __tablename__ = "doc_documents"
    __table_args__ = (
        UniqueConstraint("decision_id", "filename", name="uq_doc_documents_decision_filename"),
        CheckConstraint("provenance IS NULL OR provenance IN ('record', 'third_party', 'company_narrative', "
                        "'presentation', 'public_consumer')", name="ck_doc_documents_provenance"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = Column(String(255), nullable=False)
    # Provenance tagged at upload (record | third_party | company_narrative | presentation) or
    # public_consumer for Apex-generated consumer evidence packs. NULL: legacy filename heuristic.
    provenance = Column(String(30), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class DocVersion(Base):
    __tablename__ = "doc_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_no", name="uq_doc_versions_document_version"),
        # One upload per (document, bytes); reprocessed versions reuse the bytes (Phase 3B).
        Index("uq_doc_versions_document_content_upload", "document_id", "content_sha256", unique=True,
              postgresql_where=sql_text("reprocess_of_id IS NULL"), sqlite_where=sql_text("reprocess_of_id IS NULL")),
        CheckConstraint("status IN ('queued', 'processing', 'ready', 'failed', 'rejected')",
                        name="ck_doc_versions_status"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    document_id = Column(Integer, ForeignKey("doc_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    content_sha256 = Column(String(64), nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    format = Column(String(10), nullable=True)          # pdf | docx | pptx | xlsx | csv
    status = Column(String(20), nullable=False)          # queued | processing | ready | failed | rejected
    error_code = Column(String(60), nullable=True)
    parser = Column(String(60), nullable=True)
    unit_count = Column(Integer, nullable=True)          # pages / slides / sheets / body blocks
    segment_count = Column(Integer, nullable=True)
    details = Column(JSONB, nullable=True)               # counts and flags only, never content
    embedding_model = Column(String(80), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    processed_at = Column(DateTime, nullable=True)
    # Phase 3B: object-store key of the original bytes (None: not stored, Phase 3A
    # synchronous path) and the version this one reprocesses (same bytes).
    storage_key = Column(String(300), nullable=True)
    reprocess_of_id = Column(Integer, ForeignKey("doc_versions.id", ondelete="RESTRICT",
                                                 name="fk_doc_versions_reprocess_of"), nullable=True)


class DocSegment(Base):
    __tablename__ = "doc_segments"
    __table_args__ = (
        UniqueConstraint("version_id", "seq", name="uq_doc_segments_version_seq"),
        Index("ix_doc_segments_tsv", "tsv", postgresql_using="gin"),
        Index("ix_doc_segments_scope", "workspace_id", "decision_id"),
    )
    id = Column(Integer, primary_key=True)
    version_id = Column(Integer, ForeignKey("doc_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(Integer, ForeignKey("doc_documents.id", ondelete="CASCADE"), nullable=False)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False)
    seq = Column(Integer, nullable=False)
    kind = Column(String(20), nullable=False)            # text | table | title | notes
    anchor = Column(JSONB, nullable=False)               # format-specific stable location
    anchor_label = Column(String(200), nullable=False)   # human-readable, e.g. "p. 3", "Sheet1!A1:F20"
    text = Column(Text, nullable=False)
    table_data = Column(JSONB, nullable=True)            # rows of cell strings for tables / ranges
    text_sha256 = Column(String(64), nullable=False)
    # Generated in PostgreSQL by migration c9d0e1f2a3b4 (to_tsvector('english', text));
    # never written by the application.
    tsv = Column(TSVECTOR, nullable=True, server_default=FetchedValue(), server_onupdate=FetchedValue())
    # Unit-length float4 embedding of `text` (model: doc_versions.embedding_model).
    embedding = Column(ARRAY(REAL).with_variant(JSON(), "sqlite"), nullable=True)
    created_at = Column(DateTime, nullable=False)


# --------------------------------------------------------------------------- Phase 4: diligence workflow
class DiligenceRun(Base):
    """One end-to-end diligence workflow over a decision's documents."""
    __tablename__ = "diligence_runs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
                        name="ck_diligence_runs_status"),
        Index("ix_diligence_runs_scope", "workspace_id", "decision_id"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False)
    playbook_id = Column(String(40), nullable=False)
    playbook_version = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False)
    current_stage = Column(String(40), nullable=True)
    job_id = Column(Integer, ForeignKey("agent_jobs.id", ondelete="SET NULL"), nullable=True)
    company_name = Column(String(200), nullable=True)
    recommendation = Column(String(40), nullable=True)
    error_code = Column(String(60), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    completed_at = Column(DateTime, nullable=True)


class DiligenceStageResult(Base):
    """Validated output of one stage (insert-only: the audit record of the analysis)."""
    __tablename__ = "diligence_stage_results"
    __table_args__ = (UniqueConstraint("run_id", "stage", name="uq_diligence_stage_results_run_stage"),)
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("diligence_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    stage = Column(String(40), nullable=False)
    seq = Column(Integer, nullable=False)
    output = Column(JSONB, nullable=False)
    model = Column(String(120), nullable=True)
    created_at = Column(DateTime, nullable=False)


class DiligenceRunEvent(Base):
    """Append-only audit trail of a diligence run: who started, cancelled, resumed or
    read it, and every stage/status change by the worker (insert-only)."""
    __tablename__ = "diligence_run_events"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("diligence_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    actor = Column(String(80), nullable=False)          # user:<id> | job:<public id>
    action = Column(String(40), nullable=False)
    detail = Column(JSONB, nullable=True)               # ids, codes and counts only; never content
    created_at = Column(DateTime, nullable=False)


# --------------------------------------------------------------------------- Consumer intelligence: ingestion
# Every tenant table carries workspace_id with composite (workspace_id, id) keys so
# children cannot point at another tenant's parent (Phase 1 plan §B pattern; RLS-ready).
_CI_STATUS_SUB = "status IN ('inactive', 'pending_approval', 'approved', 'active', 'paused', 'blocked')"


class CICompany(Base):
    """A portfolio company tracked by consumer intelligence (one per workspace + slug)."""
    __tablename__ = "ci_companies"
    __table_args__ = (UniqueConstraint("workspace_id", "slug", name="uq_ci_companies_ws_slug"),
                      UniqueConstraint("workspace_id", "id", name="uq_ci_companies_ws_id"))
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    slug = Column(String(80), nullable=False)
    status = Column(String(20), nullable=False, default="active")
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="SET NULL", name="fk_ci_companies_decision"),
                         nullable=True, index=True)          # the deal this company's evidence feeds
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class CITerm(Base):
    """Brand names, aliases, products, competitors, keywords, misspellings, campaigns, hashtags."""
    __tablename__ = "ci_terms"
    __table_args__ = (
        UniqueConstraint("company_id", "kind", "normalized", name="uq_ci_terms_company_kind_norm"),
        CheckConstraint("kind IN ('brand', 'alias', 'product', 'competitor', 'keyword', 'misspelling', "
                        "'campaign', 'hashtag', 'exclude')", name="ck_ci_terms_kind"),
        ForeignKeyConstraint(["workspace_id", "company_id"], ["ci_companies.workspace_id", "ci_companies.id"],
                             ondelete="CASCADE", name="fk_ci_terms_company"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    company_id = Column(Integer, nullable=False, index=True)
    kind = Column(String(20), nullable=False)
    value = Column(String(200), nullable=False)
    normalized = Column(String(200), nullable=False)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False)


class CISubscription(Base):
    """A company's subscription to one catalog source. Non-secret config only; secrets are
    referenced by name (secret_ref) and resolved from the environment at run time."""
    __tablename__ = "ci_subscriptions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_ci_subscriptions_ws_id"),
        CheckConstraint(_CI_STATUS_SUB, name="ck_ci_subscriptions_status"),
        CheckConstraint("mode IN ('automated', 'manual')", name="ck_ci_subscriptions_mode"),
        ForeignKeyConstraint(["workspace_id", "company_id"], ["ci_companies.workspace_id", "ci_companies.id"],
                             ondelete="CASCADE", name="fk_ci_subscriptions_company"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    company_id = Column(Integer, nullable=False, index=True)
    source_id = Column(String(60), nullable=False)
    label = Column(String(200), nullable=False)
    mode = Column(String(20), nullable=False)
    config = Column(JSONB, nullable=False)
    secret_ref = Column(String(100), nullable=True)
    status = Column(String(20), nullable=False)
    legal_basis = Column(Text, nullable=True)
    approved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    interval_minutes = Column(Integer, nullable=True)
    next_run_at = Column(DateTime, nullable=True)
    last_run_at = Column(DateTime, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class CIAllowlistEntry(Base):
    """A website approved for crawling after terms and robots.txt review (per workspace)."""
    __tablename__ = "ci_allowlist"
    __table_args__ = (
        UniqueConstraint("workspace_id", "domain", name="uq_ci_allowlist_ws_domain"),
        CheckConstraint("status IN ('pending', 'approved', 'revoked')", name="ck_ci_allowlist_status"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    domain = Column(String(255), nullable=False)
    status = Column(String(20), nullable=False)
    terms_url = Column(String(500), nullable=True)
    terms_reviewed_at = Column(DateTime, nullable=True)
    terms_reviewer = Column(String(200), nullable=True)
    robots_reviewed_at = Column(DateTime, nullable=True)
    review_notes = Column(Text, nullable=True)
    extraction = Column(JSONB, nullable=False)      # start URLs, selectors, follow pattern, limits
    render_js = Column(Boolean, nullable=False, default=False)
    crawl_delay_s = Column(Float, nullable=False, default=5.0)
    max_pages = Column(Integer, nullable=False, default=20)
    approved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class CIBatch(Base):
    """One ingestion run: API/RSS/crawl collection, email upload or manual import."""
    __tablename__ = "ci_batches"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_ci_batches_ws_id"),
        CheckConstraint("status IN ('running', 'succeeded', 'partial', 'failed', 'blocked')",
                        name="ck_ci_batches_status"),
        ForeignKeyConstraint(["workspace_id", "company_id"], ["ci_companies.workspace_id", "ci_companies.id"],
                             ondelete="CASCADE", name="fk_ci_batches_company"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    company_id = Column(Integer, nullable=False, index=True)
    subscription_id = Column(Integer, ForeignKey("ci_subscriptions.id", ondelete="SET NULL"), nullable=True)
    source_id = Column(String(60), nullable=False)
    method = Column(String(20), nullable=False)     # api | rss | email | import | crawl | render
    status = Column(String(20), nullable=False)
    discovered = Column(Integer, nullable=False, default=0)
    collected = Column(Integer, nullable=False, default=0)
    duplicates = Column(Integer, nullable=False, default=0)
    unmatched = Column(Integer, nullable=False, default=0)
    rejected = Column(Integer, nullable=False, default=0)
    failed = Column(Integer, nullable=False, default=0)
    error_codes = Column(JSONB, nullable=True)
    source_sha256 = Column(String(64), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    started_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime, nullable=True)


class CIItem(Base):
    """One collected public item (post, comment, reply, review, mention or alert hit) with
    its source provenance. Never deleted by the application; duplicates are linked."""
    __tablename__ = "ci_items"
    __table_args__ = (
        UniqueConstraint("company_id", "source_id", "external_id", name="uq_ci_items_company_source_ext"),
        UniqueConstraint("workspace_id", "id", name="uq_ci_items_ws_id"),
        CheckConstraint("processing_status IN ('pending', 'processed', 'failed', 'skipped')",
                        name="ck_ci_items_processing"),
        ForeignKeyConstraint(["workspace_id", "company_id"], ["ci_companies.workspace_id", "ci_companies.id"],
                             ondelete="CASCADE", name="fk_ci_items_company"),
        ForeignKeyConstraint(["workspace_id", "batch_id"], ["ci_batches.workspace_id", "ci_batches.id"],
                             ondelete="CASCADE", name="fk_ci_items_batch"),
        Index("ix_ci_items_company_published", "company_id", "published_at"),
        Index("ix_ci_items_company_hash", "company_id", "content_sha256"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, nullable=False)
    company_id = Column(Integer, nullable=False)
    batch_id = Column(Integer, nullable=False, index=True)
    source_id = Column(String(60), nullable=False)
    platform = Column(String(40), nullable=False)
    discovered_via = Column(String(60), nullable=False)
    item_type = Column(String(20), nullable=False)   # post | comment | reply | review | mention | alert_hit
    external_id = Column(String(300), nullable=False)
    url = Column(String(2000), nullable=True)
    title = Column(String(500), nullable=True)
    text = Column(Text, nullable=True)
    author_key = Column(String(64), nullable=True)   # HMAC pseudonym; raw handles are never stored
    published_at = Column(DateTime, nullable=True)
    collected_at = Column(DateTime, nullable=False)
    parent_external_id = Column(String(300), nullable=True)
    thread_external_id = Column(String(300), nullable=True)
    content_sha256 = Column(String(64), nullable=False)
    matched_terms = Column(JSONB, nullable=False)
    relevance = Column(String(20), nullable=False)   # matched | subscription | thread_context
    engagement = Column(JSONB, nullable=True)        # reach only (likes, replies); never corroboration
    duplicate_of_id = Column(Integer, ForeignKey("ci_items.id", ondelete="SET NULL"), nullable=True)
    processing_status = Column(String(20), nullable=False, default="pending")
    deleted_at_source = Column(DateTime, nullable=True)


class CISourceHealth(Base):
    """Append-only health observations per subscription (runs, contract checks, canaries)."""
    __tablename__ = "ci_source_health"
    __table_args__ = (
        CheckConstraint("status IN ('healthy', 'degraded', 'broken', 'blocked_policy', 'blocked_access', "
                        "'inactive', 'unknown')", name="ck_ci_source_health_status"),
        ForeignKeyConstraint(["workspace_id", "subscription_id"],
                             ["ci_subscriptions.workspace_id", "ci_subscriptions.id"],
                             ondelete="CASCADE", name="fk_ci_source_health_subscription"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    subscription_id = Column(Integer, nullable=False, index=True)
    check_kind = Column(String(20), nullable=False)  # run | contract | canary
    status = Column(String(20), nullable=False)
    detail = Column(JSONB, nullable=True)
    checked_at = Column(DateTime, nullable=False)


class CIRateState(Base):
    """Per-host politeness state shared by all tenants: token bucket and circuit breaker."""
    __tablename__ = "ci_rate_state"
    host = Column(String(255), primary_key=True)
    tokens = Column(Float, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    consecutive_failures = Column(Integer, nullable=False, default=0)
    open_until = Column(DateTime, nullable=True)


class CIEvent(Base):
    """Append-only audit trail of consumer-intelligence configuration and approvals."""
    __tablename__ = "ci_events"
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id = Column(Integer, nullable=True)
    actor = Column(String(80), nullable=False)
    action = Column(String(60), nullable=False)
    detail = Column(JSONB, nullable=True)            # ids, codes, counts; never content or secrets
    created_at = Column(DateTime, nullable=False)


class CIApifyActor(Base):
    """An Apify Actor approved for one workspace after review (terms, implementation,
    pricing, no proxies/logins/fingerprinting). Free or per-run-billed Actors only (no
    rentals: their fees are charged outside runs and cannot be capped); pinned build."""
    __tablename__ = "ci_apify_actors"
    __table_args__ = (
        UniqueConstraint("workspace_id", "actor_id", "build", name="uq_ci_apify_actors_ws_actor_build"),
        UniqueConstraint("workspace_id", "id", name="uq_ci_apify_actors_ws_id"),
        CheckConstraint("status IN ('pending', 'approved', 'revoked')", name="ck_ci_apify_actors_status"),
        CheckConstraint("pricing_model IN ('free', 'pay_per_result', 'pay_per_event')", name="ck_ci_apify_actors_pricing"),
        CheckConstraint("collection_method IN ('official_api', 'public_html', 'rss')",
                        name="ck_ci_apify_actors_method"),
        CheckConstraint("max_charge_usd_per_run > 0", name="ck_ci_apify_actors_charge_cap"),
        CheckConstraint("status <> 'approved' OR (approved_at IS NOT NULL AND terms_reviewed_at IS NOT NULL AND implementation_reviewed_at IS NOT NULL AND reviewer IS NOT NULL)", name="ck_ci_apify_actors_approval_complete"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_id = Column(String(200), nullable=False)          # username~actor-name
    build = Column(String(60), nullable=False)               # pinned build/version, never "latest"
    title = Column(String(200), nullable=False)
    purpose = Column(Text, nullable=False)
    collection_method = Column(String(20), nullable=False)
    platforms = Column(JSONB, nullable=False)
    allowed_input_hosts = Column(JSONB, nullable=False)     # every URL in the Actor input must be on these
    input_template = Column(JSONB, nullable=False)
    overridable_input_keys = Column(JSONB, nullable=False)
    mapping = Column(JSONB, nullable=False)                  # dataset field -> RawItem field
    capabilities = Column(JSONB, nullable=False)             # declared per approved Actor, capped at 'partial'
    pricing_model = Column(String(20), nullable=False)
    max_charge_usd_per_run = Column(Float, nullable=False)
    timeout_s = Column(Integer, nullable=False)
    memory_mb = Column(Integer, nullable=False)
    max_items = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False)
    terms_url = Column(String(500), nullable=True)
    source_code_url = Column(String(500), nullable=True)
    terms_reviewed_at = Column(DateTime, nullable=True)
    implementation_reviewed_at = Column(DateTime, nullable=True)
    reviewer = Column(String(200), nullable=True)
    review_notes = Column(Text, nullable=True)
    approved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class CIApifyRun(Base):
    """Ledger of every Apify Actor run Apex starts or ingests: provenance, spend
    accounting against the hard monthly budget, and resume without a second start."""
    __tablename__ = "ci_apify_runs"
    __table_args__ = (
        UniqueConstraint("apify_run_id", name="uq_ci_apify_runs_run_id"),
        ForeignKeyConstraint(["workspace_id", "subscription_id"],
                             ["ci_subscriptions.workspace_id", "ci_subscriptions.id"],
                             ondelete="CASCADE", name="fk_ci_apify_runs_subscription"),
        ForeignKeyConstraint(["workspace_id", "actor_entry_id"],
                             ["ci_apify_actors.workspace_id", "ci_apify_actors.id"],
                             ondelete="CASCADE", name="fk_ci_apify_runs_actor"),
        Index("ix_ci_apify_runs_started", "started_at"),
        CheckConstraint("mode IN ('run', 'dataset', 'adjustment')", name="ck_ci_apify_runs_mode"),
        CheckConstraint("mode = 'adjustment' OR (subscription_id IS NOT NULL AND actor_entry_id IS NOT NULL)",
                        name="ck_ci_apify_runs_links"),
        CheckConstraint("charge_cap_usd >= 0 AND (usage_usd IS NULL OR usage_usd >= 0)",
                        name="ck_ci_apify_runs_amounts"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    subscription_id = Column(Integer, nullable=True, index=True)     # null only for reconciliation adjustments
    actor_entry_id = Column(Integer, nullable=True)
    apify_run_id = Column(String(100), nullable=True)        # null while the start request is in flight
    dataset_id = Column(String(100), nullable=True)
    actor_id = Column(String(200), nullable=False)
    build = Column(String(60), nullable=False)
    mode = Column(String(20), nullable=False)                # run | dataset | adjustment (reconciliation)
    status = Column(String(30), nullable=False)              # reserved | READY | RUNNING | SUCCEEDED | FAILED | ...
    charge_cap_usd = Column(Float, nullable=False)           # reserved against the budget until usage is known
    usage_usd = Column(Float, nullable=True)                 # as reported by Apify
    items_read = Column(Integer, nullable=False, default=0)  # dataset offset already ingested
    started_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime, nullable=True)
    ingested_at = Column(DateTime, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)            # operator acknowledged a billing overrun
    review_note = Column(Text, nullable=True)


class CIItemAnalysis(Base):
    """Rule-based analysis of one collected item (append-only; one row per analyzer version)."""
    __tablename__ = "ci_item_analysis"
    __table_args__ = (
        UniqueConstraint("item_id", "analyzer_version", name="uq_ci_item_analysis_item_version"),
        ForeignKeyConstraint(["workspace_id", "item_id"], ["ci_items.workspace_id", "ci_items.id"],
                             ondelete="CASCADE", name="fk_ci_item_analysis_item"),
        CheckConstraint("sentiment IN ('positive', 'negative', 'mixed', 'neutral')",
                        name="ck_ci_item_analysis_sentiment"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    company_id = Column(Integer, nullable=False, index=True)
    item_id = Column(Integer, nullable=False, index=True)
    analyzer_version = Column(String(30), nullable=False)
    sentiment = Column(String(10), nullable=False)
    score = Column(Float, nullable=False)
    cues = Column(JSONB, nullable=False)
    aspects = Column(JSONB, nullable=False)
    signals = Column(JSONB, nullable=False)
    products = Column(JSONB, nullable=False)
    analyzed_at = Column(DateTime, nullable=False)


class DiligenceConsumerSnapshot(Base):
    """Consumer-intelligence findings frozen when a diligence run starts (insert-only), so
    the run's analysis and memo are reproducible whatever is collected later."""
    __tablename__ = "diligence_consumer_snapshots"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("diligence_runs.id", ondelete="CASCADE"), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    ci_company_id = Column(Integer, ForeignKey("ci_companies.id", ondelete="SET NULL"), nullable=True)
    evidence_document_id = Column(String(36), nullable=True)   # the generated consumer evidence pack
    snapshot = Column(JSONB, nullable=False)
    created_at = Column(DateTime, nullable=False)


class DiligenceLedgerSnapshot(Base):
    """Normalised finance facts frozen when a diligence run starts (insert-only): the run's figures for revenue,
    costs and customers come from them, so diligence and the financial-analysis engine use the same numbers."""
    __tablename__ = "diligence_ledger_snapshots"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("diligence_runs.id", ondelete="CASCADE"), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    snapshot = Column(JSONB, nullable=False)
    created_at = Column(DateTime, nullable=False)


# --------------------------------------------------------------------------- Evidence store (Report platform Phase 1)
# The central, append-only record of every material statement Apex extracts, calculates or
# an analyst adds, with its classification, exact source location, verification state,
# relationships and full history. Nothing here is ever updated or deleted by the app
# (triggers + SELECT/INSERT grants): a correction is a new version or an audit event.
from sqlalchemy import Numeric  # noqa: E402

EV_CLASSES = ("verified_fact", "management_claim", "third_party_claim", "analyst_calculation",
              "analyst_interpretation", "hypothesis", "unavailable", "assumption")
EV_VERIFICATION = ("unverified", "source_verified", "analyst_verified", "disputed", "rejected")
EV_RELATIONS = ("supports", "contradicts", "derived_from", "corroborates", "risk_basis", "challenges",
                "mitigates", "supersedes", "related")
_in = lambda col, vals: f"{col} IN (" + ", ".join(f"'{v}'" for v in vals) + ")"   # noqa: E731


class EvSource(Base):
    """A source of evidence: a document version in the data room, the Apex consumer evidence
    pack, and (later) web snapshots, analyst uploads, structured imports, interviews and
    reference calls. Carries provenance, default reliability and the source date."""
    __tablename__ = "ev_sources"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_ev_sources_ws_id"),
        Index("uq_ev_sources_doc_version", "workspace_id", "decision_id", "document_version_id", unique=True,
              postgresql_where=sql_text("document_version_id IS NOT NULL")),
        CheckConstraint(_in("kind", ("document_version", "consumer_pack", "web_snapshot", "analyst_upload",
                                     "structured_import", "interview", "reference_call", "analyst_note")),
                        name="ck_ev_sources_kind"),
        CheckConstraint(_in("reliability", ("high", "medium", "low", "unknown")), name="ck_ev_sources_reliability"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(30), nullable=False)
    document_id = Column(Integer, ForeignKey("doc_documents.id", ondelete="CASCADE"), nullable=True)
    document_version_id = Column(Integer, ForeignKey("doc_versions.id", ondelete="CASCADE"), nullable=True)
    # the source record of the previous version of the same document (document revision chain)
    supersedes_source_id = Column(Integer, ForeignKey("ev_sources.id", ondelete="SET NULL"), nullable=True)
    title = Column(String(300), nullable=False)
    publisher = Column(String(200), nullable=True)
    url = Column(String(2000), nullable=True)
    provenance = Column(String(30), nullable=True)     # record | third_party | company_narrative | presentation | ...
    reliability = Column(String(10), nullable=False)
    reliability_basis = Column(String(300), nullable=False)
    source_date = Column(Date, nullable=True)          # when the source says it was published / as of
    retrieved_at = Column(DateTime, nullable=False)
    content_sha256 = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False)


class EvStatement(Base):
    """Stable identity of one statement about a deal (e.g. "revenue FY2025 per the financial
    workbook", "risk: single co-packer"). Its content lives in immutable versions."""
    __tablename__ = "ev_statements"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_ev_statements_ws_id"),
        UniqueConstraint("workspace_id", "decision_id", "stmt_key", name="uq_ev_statements_key"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    stmt_key = Column(String(300), nullable=False)
    kind = Column(String(40), nullable=False)          # figure, metric, finding, risk, thesis_pillar, ...
    module = Column(String(40), nullable=False)        # financial, market, competition, consumer, founders, ...
    subject = Column(String(200), nullable=False)      # company | competitor:<name> | person:<name> | ...
    metric = Column(String(80), nullable=True)
    period = Column(String(20), nullable=True)
    created_by_kind = Column(String(20), nullable=False)   # extraction | rule | calculation | analyst
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)


class EvStatementVersion(Base):
    """Immutable content of a statement at one point in time. The latest version is current;
    earlier versions remain for audit (supersedes_id, change_reason)."""
    __tablename__ = "ev_statement_versions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_ev_statement_versions_ws_id"),
        UniqueConstraint("statement_id", "version_no", name="uq_ev_statement_versions_no"),
        ForeignKeyConstraint(["workspace_id", "statement_id"], ["ev_statements.workspace_id", "ev_statements.id"],
                             ondelete="CASCADE", name="fk_ev_statement_versions_statement"),
        CheckConstraint(_in("classification", EV_CLASSES), name="ck_ev_statement_versions_class"),
        CheckConstraint(_in("verification", EV_VERIFICATION), name="ck_ev_statement_versions_verification"),
        CheckConstraint("confidence IS NULL OR " + _in("confidence", ("high", "medium", "low")),
                        name="ck_ev_statement_versions_confidence"),
        CheckConstraint(_in("lifecycle", ("active", "withdrawn")), name="ck_ev_statement_versions_lifecycle"),
        CheckConstraint(_in("origin", ("extraction", "rule", "calculation", "analyst", "consumer")),
                        name="ck_ev_statement_versions_origin"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    statement_id = Column(Integer, nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    value_num = Column(Numeric(28, 8), nullable=True)
    value_text = Column(String(300), nullable=True)
    unit = Column(String(30), nullable=True)
    currency = Column(String(10), nullable=True)
    period = Column(String(20), nullable=True)
    classification = Column(String(30), nullable=False)
    verification = Column(String(20), nullable=False)
    confidence = Column(String(10), nullable=True)
    lifecycle = Column(String(10), nullable=False)
    origin = Column(String(20), nullable=False)
    run_id = Column(Integer, ForeignKey("diligence_runs.id", ondelete="SET NULL"), nullable=True)
    stage = Column(String(40), nullable=True)
    item_id = Column(String(120), nullable=True)
    content_sha256 = Column(String(64), nullable=False)
    supersedes_id = Column(Integer, ForeignKey("ev_statement_versions.id", ondelete="SET NULL"), nullable=True)
    change_reason = Column(String(500), nullable=True)
    attributes = Column(JSONB, nullable=False)
    source_date = Column(Date, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)       # extraction / creation timestamp


class EvEvidence(Base):
    """Where a statement version comes from: exact source location and verbatim quote, and
    whether it supports or contradicts the statement."""
    __tablename__ = "ev_evidence"
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "version_id"],
                             ["ev_statement_versions.workspace_id", "ev_statement_versions.id"],
                             ondelete="CASCADE", name="fk_ev_evidence_version"),
        ForeignKeyConstraint(["workspace_id", "source_id"], ["ev_sources.workspace_id", "ev_sources.id"],
                             ondelete="CASCADE", name="fk_ev_evidence_source"),
        CheckConstraint(_in("role", ("supports", "contradicts", "context")), name="ck_ev_evidence_role"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    version_id = Column(Integer, nullable=False, index=True)
    source_id = Column(Integer, nullable=False, index=True)
    segment_id = Column(Integer, ForeignKey("doc_segments.id", ondelete="SET NULL"), nullable=True)
    anchor = Column(JSONB, nullable=True)               # page / paragraph / slide / sheet / cell range
    anchor_label = Column(String(200), nullable=True)
    quote = Column(Text, nullable=True)
    quote_sha256 = Column(String(64), nullable=True)
    quote_verified = Column(Boolean, nullable=False)   # verbatim in the stored, hash-checked source text
    role = Column(String(20), nullable=False)
    created_at = Column(DateTime, nullable=False)


class EvLink(Base):
    """Typed relationship between two statements: supports, contradicts, derived_from (a
    calculation's inputs), corroborates, risk_basis, challenges, mitigates, supersedes, related.
    Retracting a link is an audit event, never a delete."""
    __tablename__ = "ev_links"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_ev_links_ws_id"),
        UniqueConstraint("from_statement_id", "to_statement_id", "relation", name="uq_ev_links_edge"),
        ForeignKeyConstraint(["workspace_id", "from_statement_id"], ["ev_statements.workspace_id", "ev_statements.id"],
                             ondelete="CASCADE", name="fk_ev_links_from"),
        ForeignKeyConstraint(["workspace_id", "to_statement_id"], ["ev_statements.workspace_id", "ev_statements.id"],
                             ondelete="CASCADE", name="fk_ev_links_to"),
        CheckConstraint(_in("relation", EV_RELATIONS), name="ck_ev_links_relation"),
        CheckConstraint("from_statement_id <> to_statement_id", name="ck_ev_links_not_self"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    from_statement_id = Column(Integer, nullable=False, index=True)
    to_statement_id = Column(Integer, nullable=False, index=True)
    relation = Column(String(20), nullable=False)
    origin = Column(String(20), nullable=False)        # rule | extraction | calculation | analyst
    run_id = Column(Integer, ForeignKey("diligence_runs.id", ondelete="SET NULL"), nullable=True)
    note = Column(String(500), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)


class EvRunItem(Base):
    """Which statement version each item id of a diligence run (FIN-FG1, M-gross_margin-FY2025,
    RISK-R1, ...) corresponds to, so any run output can be traced into the store."""
    __tablename__ = "ev_run_items"
    __table_args__ = (
        UniqueConstraint("run_id", "item_id", name="uq_ev_run_items_item"),
        ForeignKeyConstraint(["workspace_id", "statement_id"], ["ev_statements.workspace_id", "ev_statements.id"],
                             ondelete="CASCADE", name="fk_ev_run_items_statement"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("diligence_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    item_id = Column(String(120), nullable=False)
    statement_id = Column(Integer, nullable=False, index=True)
    version_id = Column(Integer, ForeignKey("ev_statement_versions.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, nullable=False)


class EvEvent(Base):
    """Append-only audit trail of the evidence store: analyst classification changes,
    verifications, rejections, comments, added statements and links, link retractions,
    requirement overrides, and system events (e.g. an extraction changed after review)."""
    __tablename__ = "ev_events"
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    statement_id = Column(Integer, ForeignKey("ev_statements.id", ondelete="CASCADE"), nullable=True, index=True)
    version_id = Column(Integer, ForeignKey("ev_statement_versions.id", ondelete="CASCADE"), nullable=True)
    link_id = Column(Integer, ForeignKey("ev_links.id", ondelete="CASCADE"), nullable=True)
    requirement_key = Column(String(80), nullable=True)
    action = Column(String(40), nullable=False)
    actor = Column(String(80), nullable=False)          # user:<id> | job:<id> | system
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    comment = Column(Text, nullable=True)
    detail = Column(JSONB, nullable=True)
    created_at = Column(DateTime, nullable=False)


class EvAssessment(Base):
    """One run of the completeness engine over a deal (insert-only; the latest is current)."""
    __tablename__ = "ev_assessments"
    __table_args__ = (UniqueConstraint("workspace_id", "id", name="uq_ev_assessments_ws_id"),
                      CheckConstraint(_in("status", ("complete", "incomplete")), name="ck_ev_assessments_status"))
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("diligence_runs.id", ondelete="SET NULL"), nullable=True)
    playbook = Column(String(60), nullable=False)
    status = Column(String(20), nullable=False)
    summary = Column(JSONB, nullable=False)
    actor = Column(String(80), nullable=False)
    created_at = Column(DateTime, nullable=False)


EV_COVERAGE_STATUS = ("not_started", "evidence_found", "extraction_pending", "verification_pending", "analysed",
                      "incomplete", "not_applicable")


class EvCoverage(Base):
    """One row of the diligence coverage matrix in one assessment."""
    __tablename__ = "ev_coverage"
    __table_args__ = (
        UniqueConstraint("assessment_id", "requirement_key", name="uq_ev_coverage_requirement"),
        ForeignKeyConstraint(["workspace_id", "assessment_id"], ["ev_assessments.workspace_id", "ev_assessments.id"],
                             ondelete="CASCADE", name="fk_ev_coverage_assessment"),
        CheckConstraint(_in("status", EV_COVERAGE_STATUS), name="ck_ev_coverage_status"),
        CheckConstraint(_in("impact", ("blocking", "condition", "material", "informational")),
                        name="ck_ev_coverage_impact"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    assessment_id = Column(Integer, nullable=False, index=True)
    requirement_key = Column(String(80), nullable=False)
    workstream = Column(String(40), nullable=False)
    question = Column(String(400), nullable=False)
    required = Column(Boolean, nullable=False)
    materiality = Column(String(10), nullable=False)
    impact = Column(String(20), nullable=False)
    status = Column(String(30), nullable=False)
    evidence_found = Column(Boolean, nullable=False)
    extracted = Column(Boolean, nullable=False)
    verified = Column(Boolean, nullable=False)
    contradicted = Column(Boolean, nullable=False)
    analysed = Column(Boolean, nullable=False)
    analyst_action_required = Column(Boolean, nullable=False)
    reasons = Column(JSONB, nullable=False)
    answer_statements = Column(JSONB, nullable=False)    # statement public ids answering the question
    candidate_locations = Column(JSONB, nullable=False)
    request = Column(JSONB, nullable=True)               # the information request, if any
    created_at = Column(DateTime, nullable=False)


# --------------------------------------------------------------------------- Phase 2 Step 2.1: financial ingestion
# Append-only (SELECT/INSERT for the runtime role, plus a trigger). A change is a new row (a new fact
# version, a new mapping or policy version, a new ingestion run); nothing is updated in place.
from sqlalchemy import Numeric  # noqa: E402

FIN_FACT_STATUS = ("normalised", "incomplete", "unmapped")
FIN_SEVERITY = ("blocking", "material", "minor", "info")


class FinPolicy(Base):
    """Versioned configuration (Step 2.1: kind = normalisation). status = placeholder (built-in
    default, never approved policy) or deal_setting (set for this deal by an analyst, with a reason)."""
    __tablename__ = "fin_policies"
    __table_args__ = (
        UniqueConstraint("decision_id", "kind", "version_no", name="uq_fin_policies_version"),
        CheckConstraint(_in("status", ("placeholder", "deal_setting")), name="ck_fin_policies_status"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(30), nullable=False)
    version_no = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False)
    body = Column(JSONB, nullable=False)
    sha256 = Column(String(64), nullable=False)
    actor = Column(String(80), nullable=False)
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False)


class FinEntity(Base):
    """A reporting scope of the deal's company (standalone / consolidated / unspecified)."""
    __tablename__ = "fin_entities"
    __table_args__ = (
        UniqueConstraint("decision_id", "consolidation", "name", name="uq_fin_entities_scope"),
        CheckConstraint(_in("consolidation", ("standalone", "consolidated", "unspecified")),
                        name="ck_fin_entities_consolidation"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    consolidation = Column(String(20), nullable=False)
    created_at = Column(DateTime, nullable=False)


class FinLabelMapping(Base):
    """Analyst mapping of a normalised row label: map to a line item (and channel), ignore, or clear
    (return to the taxonomy). The latest version per label applies at the next ingestion."""
    __tablename__ = "fin_label_mappings"
    __table_args__ = (
        UniqueConstraint("decision_id", "label_norm", "version_no", name="uq_fin_label_mappings_version"),
        CheckConstraint(_in("action", ("map", "ignore", "clear")), name="ck_fin_label_mappings_action"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    label_norm = Column(String(300), nullable=False)
    version_no = Column(Integer, nullable=False)
    action = Column(String(10), nullable=False)
    line_item = Column(String(60), nullable=True)
    dimension_kind = Column(String(20), nullable=True)
    dimension_value = Column(String(200), nullable=True)
    channel_type = Column(String(30), nullable=True)
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False)


class FinIngestRun(Base):
    """One distinct ingestion result for a document version (a re-run with an identical result
    writes nothing). fact_ids lists the fact versions present in that document version."""
    __tablename__ = "fin_ingest_runs"
    __table_args__ = (
        UniqueConstraint("document_version_id", "result_sha256", name="uq_fin_ingest_runs_result"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(Integer, ForeignKey("doc_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    document_version_id = Column(Integer, ForeignKey("doc_versions.id", ondelete="CASCADE"), nullable=False,
                                 index=True)
    policy_id = Column(Integer, ForeignKey("fin_policies.id", ondelete="RESTRICT"), nullable=False)
    mapping_set_sha256 = Column(String(64), nullable=False)
    engine_version = Column(String(40), nullable=False)
    taxonomy_version = Column(String(40), nullable=False)
    result_sha256 = Column(String(64), nullable=False)
    summary = Column(JSONB, nullable=False)
    fact_ids = Column(JSONB, nullable=False)
    actor = Column(String(80), nullable=False)
    created_at = Column(DateTime, nullable=False)


class FinTable(Base):
    """A table found in a spreadsheet version, with every cell (value, number format, formula)."""
    __tablename__ = "fin_tables"
    __table_args__ = (
        UniqueConstraint("document_version_id", "sheet", "table_index", "content_sha256", name="uq_fin_tables_content"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    document_version_id = Column(Integer, ForeignKey("doc_versions.id", ondelete="CASCADE"), nullable=False,
                                 index=True)
    sheet = Column(String(200), nullable=False)
    table_index = Column(Integer, nullable=False)
    ref = Column(String(300), nullable=False)
    kind = Column(String(20), nullable=False)
    statement_type = Column(String(30), nullable=False)
    statement_type_basis = Column(JSONB, nullable=False)
    header = Column(JSONB, nullable=False)
    hints = Column(JSONB, nullable=False)
    cells = Column(JSONB, nullable=False)
    content_sha256 = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False)


class FinFact(Base):
    """A reported financial fact version: what the cell stated and how it was normalised.
    Values are exact (NUMERIC without scale limit). A new version is written only when the fact's
    normalised content changes (document revision, analyst mapping, policy change)."""
    __tablename__ = "fin_facts"
    __table_args__ = (
        UniqueConstraint("decision_id", "fact_key", "version_no", name="uq_fin_facts_version"),
        CheckConstraint(_in("status", FIN_FACT_STATUS), name="ck_fin_facts_status"),
        CheckConstraint("basis = 'reported'", name="ck_fin_facts_basis"),
        Index("ix_fin_facts_item_period", "decision_id", "line_item", "period_start", "period_end"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(Integer, ForeignKey("doc_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    document_version_id = Column(Integer, ForeignKey("doc_versions.id", ondelete="CASCADE"), nullable=False)
    table_id = Column(Integer, ForeignKey("fin_tables.id", ondelete="CASCADE"), nullable=False)
    entity_id = Column(Integer, ForeignKey("fin_entities.id", ondelete="RESTRICT"), nullable=True)
    policy_id = Column(Integer, ForeignKey("fin_policies.id", ondelete="RESTRICT"), nullable=False)
    mapping_id = Column(Integer, ForeignKey("fin_label_mappings.id", ondelete="RESTRICT"), nullable=True)
    fact_key = Column(String(64), nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    prior_fact_id = Column(Integer, ForeignKey("fin_facts.id", ondelete="SET NULL"), nullable=True)
    content_sha256 = Column(String(64), nullable=False)
    basis = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False)
    line_item = Column(String(60), nullable=True)
    dimension_kind = Column(String(20), nullable=True)
    dimension_value = Column(String(200), nullable=True)
    channel_type = Column(String(30), nullable=True)
    unit_kind = Column(String(20), nullable=True)
    nature = Column(String(10), nullable=True)
    value_stated = Column(Numeric(asdecimal=True), nullable=True)
    value_normalised = Column(Numeric(asdecimal=True), nullable=True)
    scale_factor = Column(BigInteger, nullable=True)
    scale_source = Column(String(20), nullable=True)
    precision = Column(Numeric(asdecimal=True), nullable=True)
    precision_source = Column(String(30), nullable=True)
    currency = Column(String(3), nullable=True)
    currency_source = Column(String(10), nullable=True)
    tax_treatment = Column(String(10), nullable=False)
    sign_convention = Column(String(30), nullable=False)
    period_type = Column(String(10), nullable=True)
    period_start = Column(Date, nullable=True)
    period_end = Column(Date, nullable=True)
    fiscal_year = Column(Integer, nullable=True)
    entity_scope = Column(String(20), nullable=False)
    accounting_basis = Column(String(20), nullable=False)
    audit_status = Column(String(30), nullable=False)
    source_tier = Column(String(20), nullable=False)
    labelled_restated = Column(Boolean, nullable=False)
    forward_looking = Column(Boolean, nullable=False)
    sheet = Column(String(200), nullable=False)
    cell_ref = Column(String(300), nullable=False)
    row_label = Column(String(500), nullable=False)
    label_norm = Column(String(300), nullable=False)
    column_label = Column(String(200), nullable=False)
    raw_text = Column(String(200), nullable=False)
    number_format = Column(String(100), nullable=True)
    formula = Column(String(500), nullable=True)
    detail = Column(JSONB, nullable=False)       # section, mapping method, missing, issue codes, flags, ...
    created_at = Column(DateTime, nullable=False)


class FinIngestIssue(Base):
    """An ingestion / normalisation issue found in a document version (deduplicated per version)."""
    __tablename__ = "fin_ingest_issues"
    __table_args__ = (
        UniqueConstraint("document_version_id", "issue_key", name="uq_fin_ingest_issues_key"),
        CheckConstraint(_in("severity", FIN_SEVERITY), name="ck_fin_ingest_issues_severity"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    document_version_id = Column(Integer, ForeignKey("doc_versions.id", ondelete="CASCADE"), nullable=False,
                                 index=True)
    run_id = Column(Integer, ForeignKey("fin_ingest_runs.id", ondelete="CASCADE"), nullable=False)
    issue_key = Column(String(64), nullable=False)
    code = Column(String(40), nullable=False)
    severity = Column(String(10), nullable=False)
    sheet = Column(String(200), nullable=True)
    location = Column(String(300), nullable=True)
    fact_key = Column(String(64), nullable=True)
    detail = Column(JSONB, nullable=False)
    created_at = Column(DateTime, nullable=False)


# --------------------------------------------------------------------------- Consumer discovery (sprint)
# Autonomous brand/source discovery and Apify collection runs, the per-source collection jobs, and the
# review-specific fields of collected items (the review text itself lives in ci_items, unmodified).
CI_RUN_MODES = ("live", "mock", "import")
CI_RUN_STATUS = ("queued", "discovering", "collecting", "analysing", "succeeded", "partial", "failed",
                 "blocked_config", "cancelled")
# Outcomes are distinguished (consumer_intel/discovery/coverage.py): blocked_policy, not_found, inaccessible and
# unsupported were added on 2026-12-07; 'unavailable' remains only for rows written before then.
CI_JOB_STATUS = ("planned", "running", "succeeded", "partial", "failed", "unavailable", "skipped",
                 "blocked_budget", "cancelled", "blocked_policy", "not_found", "inaccessible", "unsupported")
CI_COLLECTION_METHODS = ("apify_live", "apify_mock", "csv_import", "manual", "synthetic")


class CIDiscoveryRun(Base):
    __tablename__ = "ci_discovery_runs"
    __table_args__ = (
        CheckConstraint(_in("mode", CI_RUN_MODES), name="ck_ci_discovery_runs_mode"),
        CheckConstraint(_in("status", CI_RUN_STATUS), name="ck_ci_discovery_runs_status"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id = Column(Integer, ForeignKey("ci_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    brand = Column(String(200), nullable=False)
    inputs = Column(JSONB, nullable=False)          # website, products, category, competitors, geography, dates
    mode = Column(String(10), nullable=False)
    status = Column(String(20), nullable=False)
    stage = Column(String(40), nullable=True)
    limits = Column(JSONB, nullable=False)
    discovered = Column(JSONB, nullable=True)       # aliases, products, profiles, listings, competitors, sources
    spend_cap_usd = Column(Numeric(asdecimal=True), nullable=False)
    spend_usd = Column(Numeric(asdecimal=True), nullable=False)
    summary = Column(JSONB, nullable=True)
    error = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime, nullable=True)


class CICollectionJob(Base):
    __tablename__ = "ci_collection_jobs"
    __table_args__ = (
        CheckConstraint(_in("status", CI_JOB_STATUS), name="ck_ci_collection_jobs_status"),
        CheckConstraint(_in("phase", ("discovery", "collection")), name="ck_ci_collection_jobs_phase"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("ci_discovery_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False)
    phase = Column(String(12), nullable=False)
    source_kind = Column(String(40), nullable=False)
    platform = Column(String(40), nullable=False)
    target = Column(String(300), nullable=True)      # product / listing / profile / query subject
    competitor = Column(String(200), nullable=True)
    query = Column(String(500), nullable=True)
    actor_key = Column(String(60), nullable=True)
    actor_id = Column(String(200), nullable=True)
    actor_input = Column(JSONB, nullable=True)
    actor_run_id = Column(String(100), nullable=True)
    dataset_id = Column(String(100), nullable=True)
    collection_mode = Column(String(10), nullable=False)
    status = Column(String(20), nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    records_retrieved = Column(Integer, nullable=False, default=0)
    records_accepted = Column(Integer, nullable=False, default=0)
    records_rejected = Column(Integer, nullable=False, default=0)
    duplicates = Column(Integer, nullable=False, default=0)
    usage_usd = Column(Numeric(asdecimal=True), nullable=True)
    failure_reason = Column(Text, nullable=True)
    batch_id = Column(Integer, ForeignKey("ci_batches.id", ondelete="SET NULL"), nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False)


class CIApprovalReservation(Base):
    """A collection-specific approval, reserved by exactly one live collection run (append-only).

    The unique approval_ref is what makes an approval single-use: two simultaneous requests presenting the same
    approval cannot both insert a reservation, whatever the application code does.
    """
    __tablename__ = "ci_approval_reservations"
    id = Column(Integer, primary_key=True)
    approval_ref = Column(String(100), nullable=False, unique=True, index=True)
    run_id = Column(Integer, ForeignKey("ci_discovery_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    brand = Column(String(200), nullable=False)
    source_kind = Column(String(40), nullable=False)
    actor_id = Column(String(200), nullable=False)
    approval = Column(JSONB, nullable=False)          # the approval as validated by the collection policy
    reserved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reserved_at = Column(DateTime, nullable=False)


class CIReviewMeta(Base):
    """Review-specific fields of a collected item. Never invented: missing source fields are NULL."""
    __tablename__ = "ci_review_meta"
    __table_args__ = (
        CheckConstraint(_in("collection_method", CI_COLLECTION_METHODS), name="ck_ci_review_meta_method"),
    )
    item_id = Column(Integer, ForeignKey("ci_items.id", ondelete="CASCADE"), primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("ci_discovery_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    job_id = Column(Integer, ForeignKey("ci_collection_jobs.id", ondelete="SET NULL"), nullable=True)
    platform = Column(String(40), nullable=False)
    source_url = Column(String(2000), nullable=True)       # the listing / post / thread the review belongs to
    source_review_id = Column(String(300), nullable=True)
    brand = Column(String(200), nullable=True)
    product = Column(String(300), nullable=True)
    competitor = Column(String(200), nullable=True)
    rating = Column(Numeric(asdecimal=True), nullable=True)
    rating_scale = Column(Numeric(asdecimal=True), nullable=True)
    actor_id = Column(String(200), nullable=True)
    actor_run_id = Column(String(100), nullable=True)
    dataset_id = Column(String(100), nullable=True)
    collection_method = Column(String(20), nullable=False)
    verification_status = Column(String(20), nullable=False)   # unverified | synthetic
    raw = Column(JSONB, nullable=True)                       # Actor record; author handles pseudonymised
    created_at = Column(DateTime, nullable=False)


# --------------------------------------------------------------------------- IC report generator (sprint)
IC_SECTION_STATUS = ("generated", "failed", "edited")


class ICReport(Base):
    __tablename__ = "ic_reports"
    __table_args__ = (UniqueConstraint("decision_id", "version_no", name="uq_ic_reports_version"),)
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    generator = Column(String(20), nullable=False)           # llm | evidence_only
    status = Column(String(20), nullable=False)              # generating | complete | incomplete | failed
    recommendation = Column(String(40), nullable=True)
    recommendation_basis = Column(JSONB, nullable=True)
    pack = Column(JSONB, nullable=False)                     # the evidence pack the report was built from
    pack_sha256 = Column(String(64), nullable=False)
    validation = Column(JSONB, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class ICReportSection(Base):
    """Append-only: a regenerated or edited section is a new version; earlier versions stay."""
    __tablename__ = "ic_report_sections"
    __table_args__ = (
        UniqueConstraint("report_id", "section_key", "version_no", name="uq_ic_report_sections_version"),
        CheckConstraint(_in("status", IC_SECTION_STATUS), name="ck_ic_report_sections_status"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    report_id = Column(Integer, ForeignKey("ic_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    section_key = Column(String(40), nullable=False)
    version_no = Column(Integer, nullable=False)
    status = Column(String(10), nullable=False)
    generator = Column(String(20), nullable=False)
    content = Column(JSONB, nullable=False)                  # blocks: text, classification, citations
    markdown = Column(Text, nullable=False)
    validation = Column(JSONB, nullable=False)
    error = Column(Text, nullable=True)
    model = Column(String(80), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)


# ---------------------------------------------------------------------------------------------------------------
# Deal workspace (product completion, Stage 2). One profile per deal (decision); team, people, notes, tasks and an
# append-only activity log. Profile edits are recorded as field-level diffs in deal_activity, so no edit is lost.
# ---------------------------------------------------------------------------------------------------------------
DEAL_STAGES = ("sourced", "screening", "first_meeting", "diligence", "ic_review", "term_sheet", "closing",
               "invested", "passed", "on_hold")
DEAL_BUSINESS_MODELS = ("d2c_brand", "omnichannel_brand", "marketplace", "subscription", "b2b_saas", "b2b2c",
                        "retail", "hardware", "services", "other")
DEAL_TEAM_ROLES = ("lead", "analyst", "partner", "reviewer", "observer")
DEAL_PERSON_BASIS = ("analyst_input", "management_claim", "verified")
DEAL_NOTE_KINDS = ("note", "meeting", "call", "research", "reference_call")
DEAL_TASK_KINDS = ("task", "information_request")
DEAL_TASK_STATUS = ("open", "in_progress", "waiting_on_company", "done", "cancelled")
DEAL_TASK_PRIORITY = ("critical", "high", "medium", "low")


class DealProfile(Base):
    __tablename__ = "deal_profiles"
    __table_args__ = (
        CheckConstraint(_in("stage", DEAL_STAGES), name="ck_deal_profiles_stage"),
        CheckConstraint("business_model IS NULL OR " + _in("business_model", DEAL_BUSINESS_MODELS),
                        name="ck_deal_profiles_business_model"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, unique=True)
    company_name = Column(String(200), nullable=False)
    legal_name = Column(String(200), nullable=True)
    website = Column(String(300), nullable=True)
    country = Column(String(80), nullable=True)
    city = Column(String(80), nullable=True)
    founded_year = Column(Integer, nullable=True)
    sector = Column(String(80), nullable=True)
    sub_sector = Column(String(120), nullable=True)
    business_model = Column(String(30), nullable=True)
    description = Column(Text, nullable=True)
    stage = Column(String(20), nullable=False)
    round_name = Column(String(60), nullable=True)
    instrument = Column(String(60), nullable=True)
    currency = Column(String(3), nullable=True)
    round_size = Column(Numeric(20, 2), nullable=True)
    proposed_cheque = Column(Numeric(20, 2), nullable=True)
    pre_money_valuation = Column(Numeric(20, 2), nullable=True)
    target_ownership_pct = Column(Numeric(7, 4), nullable=True)
    lead_investor = Column(String(200), nullable=True)
    deal_source = Column(String(200), nullable=True)
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    archived_at = Column(DateTime, nullable=True)
    archived_reason = Column(Text, nullable=True)
    version_no = Column(Integer, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class DealTeamMember(Base):
    __tablename__ = "deal_team_members"
    __table_args__ = (CheckConstraint(_in("role", DEAL_TEAM_ROLES), name="ck_deal_team_members_role"),)
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(20), nullable=False)
    added_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    added_at = Column(DateTime, nullable=False)
    removed_at = Column(DateTime, nullable=True)


class DealPerson(Base):
    """Founders and management. `basis` says whether a fact about the person is the analyst's input, a
    management claim or independently verified."""
    __tablename__ = "deal_people"
    __table_args__ = (CheckConstraint(_in("basis", DEAL_PERSON_BASIS), name="ck_deal_people_basis"),)
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    title = Column(String(120), nullable=True)
    is_founder = Column(Boolean, nullable=False)
    background = Column(Text, nullable=True)
    profile_url = Column(String(300), nullable=True)
    equity_pct = Column(Numeric(7, 4), nullable=True)
    basis = Column(String(20), nullable=False)
    notes = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class DealNote(Base):
    """Append-only. An edit is a new note that supersedes the earlier one; both stay."""
    __tablename__ = "deal_notes"
    __table_args__ = (CheckConstraint(_in("kind", DEAL_NOTE_KINDS), name="ck_deal_notes_kind"),)
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)
    title = Column(String(200), nullable=True)
    body = Column(Text, nullable=False)
    supersedes_id = Column(Integer, ForeignKey("deal_notes.id", ondelete="SET NULL"), nullable=True)
    author_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)


class DealTask(Base):
    """Diligence tasks and information requests to the company. Never deleted: cancelled instead."""
    __tablename__ = "deal_tasks"
    __table_args__ = (
        CheckConstraint(_in("kind", DEAL_TASK_KINDS), name="ck_deal_tasks_kind"),
        CheckConstraint(_in("status", DEAL_TASK_STATUS), name="ck_deal_tasks_status"),
        CheckConstraint(_in("priority", DEAL_TASK_PRIORITY), name="ck_deal_tasks_priority"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(30), nullable=False)
    title = Column(String(300), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(30), nullable=False)
    priority = Column(String(10), nullable=False)
    workstream = Column(String(40), nullable=True)
    assignee_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    due_date = Column(Date, nullable=True)
    source_ref = Column(String(120), nullable=True)          # e.g. coverage requirement or finding it came from
    resolution = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    closed_at = Column(DateTime, nullable=True)


class DealActivity(Base):
    """Append-only audit trail of everything done to a deal workspace (also enforced by trigger)."""
    __tablename__ = "deal_activity"
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    kind = Column(String(60), nullable=False)
    summary = Column(Text, nullable=False)
    detail = Column(JSONB, nullable=True)
    created_at = Column(DateTime, nullable=False)


# ---------------------------------------------------------------------------------------------------------------
# Deterministic financial engine (product completion, Stage 2). Analyst model inputs are versioned (append-only);
# every engine run and every calculation it produced is stored append-only with full provenance.
# ---------------------------------------------------------------------------------------------------------------
FIN_MODEL_KINDS = ("cap_table_round", "exit_returns", "scenarios", "cohorts", "inventory_ageing", "fx",
                   "analysis_config", "market_sizing")
FIN_CALC_RUN_KINDS = ("fact_analysis", "model")


class FinModel(Base):
    __tablename__ = "fin_models"
    __table_args__ = (
        UniqueConstraint("decision_id", "kind", "name", "version_no", name="uq_fin_models_version"),
        CheckConstraint(_in("kind", FIN_MODEL_KINDS), name="ck_fin_models_kind"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(30), nullable=False)
    name = Column(String(120), nullable=False)
    version_no = Column(Integer, nullable=False)
    inputs = Column(JSONB, nullable=False)
    inputs_ordered = Column(JSON, nullable=True)        # same inputs, entry order kept (display only)
    inputs_sha256 = Column(String(64), nullable=False)
    notes = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)


class FinCalcRun(Base):
    __tablename__ = "fin_calc_runs"
    __table_args__ = (CheckConstraint(_in("kind", FIN_CALC_RUN_KINDS), name="ck_fin_calc_runs_kind"),)
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)
    model_id = Column(Integer, ForeignKey("fin_models.id", ondelete="CASCADE"), nullable=True, index=True)
    engine_version = Column(String(40), nullable=False)
    inputs_sha256 = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False)               # complete | failed
    error = Column(Text, nullable=True)
    summary = Column(JSONB, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)


class FinCalculation(Base):
    __tablename__ = "fin_calculations"
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("fin_calc_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    section = Column(String(40), nullable=False)
    metric = Column(String(80), nullable=False)
    period = Column(String(80), nullable=True)
    status = Column(String(20), nullable=False)
    result = Column(JSONB, nullable=False)
    created_at = Column(DateTime, nullable=False)


DOC_CLASS_TYPES = ("audited_financials", "management_accounts", "financial_model", "cap_table", "pitch_deck",
                   "legal_agreement", "customer_data", "bank_statement", "tax_compliance", "market_research",
                   "operations", "team_hr", "other")
DOC_CLASS_METHODS = ("rules", "analyst")


class DocClassification(Base):
    """Append-only document-type classifications: rule results per processed version, and analyst overrides per
    document (the latest analyst row wins over rules)."""
    __tablename__ = "doc_classifications"
    __table_args__ = (
        CheckConstraint(_in("doc_type", DOC_CLASS_TYPES), name="ck_doc_classifications_type"),
        CheckConstraint(_in("method", DOC_CLASS_METHODS), name="ck_doc_classifications_method"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(Integer, ForeignKey("doc_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    version_id = Column(Integer, ForeignKey("doc_versions.id", ondelete="CASCADE"), nullable=True, index=True)
    doc_type = Column(String(40), nullable=False)
    method = Column(String(10), nullable=False)
    confidence = Column(String(10), nullable=True)
    detail = Column(JSONB, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)


COMPETITOR_BASIS = ("analyst_input", "management_claim", "third_party", "public_record", "verified")
COMPETITOR_PRICE_TIERS = ("premium", "mid", "mass", "value")


class MarketCompetitor(Base):
    """A competitor in a deal's competitive landscape. Every entry carries its basis and sources; edits are
    optimistic-locked and recorded in deal_activity; entries are deactivated, never deleted."""
    __tablename__ = "market_competitors"
    __table_args__ = (
        UniqueConstraint("decision_id", "name_key", name="uq_market_competitors_name"),
        CheckConstraint(_in("basis", COMPETITOR_BASIS), name="ck_market_competitors_basis"),
        CheckConstraint("price_tier IS NULL OR " + _in("price_tier", COMPETITOR_PRICE_TIERS),
                        name="ck_market_competitors_price_tier"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    name_key = Column(String(200), nullable=False)
    website = Column(String(300), nullable=True)
    category = Column(String(120), nullable=True)
    business_model = Column(String(40), nullable=True)
    hq_country = Column(String(80), nullable=True)
    founded_year = Column(Integer, nullable=True)
    stage = Column(String(60), nullable=True)
    total_funding = Column(Numeric, nullable=True)
    revenue = Column(Numeric, nullable=True)
    revenue_period = Column(String(40), nullable=True)
    currency = Column(String(3), nullable=True)
    price_tier = Column(String(10), nullable=True)
    channels = Column(JSONB, nullable=False)
    positioning = Column(Text, nullable=True)
    strengths = Column(Text, nullable=True)
    weaknesses = Column(Text, nullable=True)
    is_direct = Column(Boolean, nullable=False)
    basis = Column(String(20), nullable=False)
    sources = Column(JSONB, nullable=False)
    diligence_ref = Column(String(120), nullable=True)
    active = Column(Boolean, nullable=False)
    version_no = Column(Integer, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


RISK_CATEGORIES = ("financial", "unit_economics", "market", "competition", "consumer", "product", "team",
                   "governance", "legal_regulatory", "operations", "valuation", "other")
RISK_LEVELS = ("low", "medium", "high")
RISK_IMPACTS = ("low", "medium", "high", "critical")
RISK_STATUS = ("open", "mitigating", "accepted", "closed")
RISK_ORIGINS = ("analyst", "diligence", "engine_rule", "consumer_rule")


class DealRisk(Base):
    """Risk register entry. Edited with optimistic locking and recorded in deal_activity; never deleted (closed
    with a reason instead)."""
    __tablename__ = "deal_risks"
    __table_args__ = (
        UniqueConstraint("decision_id", "risk_key", name="uq_deal_risks_key"),
        CheckConstraint(_in("category", RISK_CATEGORIES), name="ck_deal_risks_category"),
        CheckConstraint(_in("likelihood", RISK_LEVELS), name="ck_deal_risks_likelihood"),
        CheckConstraint(_in("impact", RISK_IMPACTS), name="ck_deal_risks_impact"),
        CheckConstraint(_in("status", RISK_STATUS), name="ck_deal_risks_status"),
        CheckConstraint(_in("origin", RISK_ORIGINS), name="ck_deal_risks_origin"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    risk_key = Column(String(120), nullable=False)       # stable id: analyst uuid, rule id or diligence statement
    title = Column(String(300), nullable=False)
    category = Column(String(30), nullable=False)
    description = Column(Text, nullable=True)
    likelihood = Column(String(10), nullable=False)
    impact = Column(String(10), nullable=False)
    status = Column(String(15), nullable=False)
    mitigation = Column(Text, nullable=True)
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    origin = Column(String(20), nullable=False)
    evidence = Column(JSONB, nullable=False)             # [{"type": "calculation"|"statement"|"document"|"note", ...}]
    status_reason = Column(Text, nullable=True)
    version_no = Column(Integer, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


IC_REVIEW_ACTIONS = ("submitted", "changes_requested", "approved", "rejected", "decision_recorded", "comment")
IC_DECISIONS = ("invest", "invest_with_conditions", "further_diligence", "pass")


class ICReportReview(Base):
    """Append-only review trail of an IC report version: submission, review outcomes and the recorded investment
    decision (with rationale, conditions and any override of the rules-based recommendation)."""
    __tablename__ = "ic_report_reviews"
    __table_args__ = (
        CheckConstraint(_in("action", IC_REVIEW_ACTIONS), name="ck_ic_report_reviews_action"),
        CheckConstraint("decision IS NULL OR " + _in("decision", IC_DECISIONS), name="ck_ic_report_reviews_decision"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    report_id = Column(Integer, ForeignKey("ic_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    action = Column(String(20), nullable=False)
    decision = Column(String(30), nullable=True)
    rationale = Column(Text, nullable=True)
    conditions = Column(JSONB, nullable=True)
    overrides_recommendation = Column(Boolean, nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_role = Column(String(30), nullable=True)
    created_at = Column(DateTime, nullable=False)


# --------------------------------------------------------------------------- Governed research (M5)
# External research enters the deal through governed connectors. A run records its scope, budget, cost and log; each
# collected source records where it came from and when, its content hash, quality and review state, and the data-room
# document it became. Reviews and document exclusions are insert-only: the latest row is the current state.
RESEARCH_SOURCE_TYPES = ("company_website", "product_catalogue", "customer_review", "reddit", "youtube", "social",
                         "news", "industry_report", "competitor_website", "regulatory", "founder_profile")
RESEARCH_RUN_STATUS = ("running", "succeeded", "partial", "failed", "refused")
RESEARCH_SOURCE_STATUS = ("stored", "duplicate", "failed")
RESEARCH_REVIEW = ("accepted", "rejected", "reopened")


class ResearchRun(Base):
    __tablename__ = "research_runs"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'succeeded', 'partial', 'failed', 'refused')",
                        name="ck_research_runs_status"),
        CheckConstraint("mode IN ('offline', 'live')", name="ck_research_runs_mode"),
        Index("ix_research_runs_scope", "workspace_id", "decision_id"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False)
    connector = Column(String(40), nullable=False)
    mode = Column(String(10), nullable=False)
    query = Column(JSONB, nullable=False)
    status = Column(String(20), nullable=False)
    max_items = Column(Integer, nullable=False)
    budget_usd = Column(Numeric(10, 4), nullable=False)
    cost_usd = Column(Numeric(10, 4), nullable=False, default=0)
    counts = Column(JSONB, nullable=False, default=dict)
    log = Column(JSONB, nullable=False, default=list)
    error = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    finished_at = Column(DateTime, nullable=True)


class ResearchSource(Base):
    __tablename__ = "research_sources"
    __table_args__ = (
        CheckConstraint("status IN ('stored', 'duplicate', 'failed')", name="ck_research_sources_status"),
        CheckConstraint("quality IN ('high', 'medium', 'low')", name="ck_research_sources_quality"),
        Index("ix_research_sources_scope", "workspace_id", "decision_id"),
        Index("ix_research_sources_dedupe", "decision_id", "content_sha256"),
    )
    id = Column(Integer, primary_key=True)
    public_id = Column(String(36), nullable=False, unique=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False)
    run_id = Column(Integer, ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(Integer, ForeignKey("doc_documents.id", ondelete="SET NULL"), nullable=True)
    duplicate_of_id = Column(Integer, ForeignKey("research_sources.id", ondelete="SET NULL"), nullable=True)
    connector = Column(String(40), nullable=False)
    source_type = Column(String(30), nullable=False)
    url = Column(Text, nullable=True)
    canonical_url = Column(Text, nullable=True)
    title = Column(Text, nullable=True)
    publisher = Column(String(200), nullable=True)
    author = Column(String(200), nullable=True)
    published_at = Column(DateTime, nullable=True)
    retrieved_at = Column(DateTime, nullable=False)
    content_sha256 = Column(String(64), nullable=False)
    provenance = Column(String(30), nullable=False)
    quality = Column(String(10), nullable=False)
    quality_basis = Column(Text, nullable=False)
    stale_after_days = Column(Integer, nullable=False)
    data_status = Column(String(20), nullable=False)          # synthetic | live
    licence = Column(Text, nullable=True)
    status = Column(String(20), nullable=False)
    attributes = Column(JSONB, nullable=False, default=dict)  # claims, conflicts, page, connector notes
    created_at = Column(DateTime, nullable=False)


class ResearchSourceReview(Base):
    """Analyst review of a research source (insert-only; the latest row is the current state)."""
    __tablename__ = "research_source_reviews"
    __table_args__ = (CheckConstraint("action IN ('accepted', 'rejected', 'reopened')",
                                      name="ck_research_source_reviews_action"),)
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    source_id = Column(Integer, ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False, index=True)
    action = Column(String(20), nullable=False)
    reason = Column(Text, nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)


class DocExclusion(Base):
    """A data-room document excluded from (or restored to) retrieval by an analyst (insert-only; latest row wins).
    An excluded document is not searched, scanned or cited by later diligence runs; its versions stay stored."""
    __tablename__ = "doc_exclusions"
    __table_args__ = (CheckConstraint("action IN ('exclude', 'include')", name="ck_doc_exclusions_action"),)
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(Integer, ForeignKey("doc_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    action = Column(String(10), nullable=False)
    reason = Column(Text, nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)


class SpecialistReviewAction(Base):
    """Analyst resolution of a specialist review point (M6). Insert-only; the latest row per (run, specialist,
    point) is the current state. Points are rebuilt deterministically from the run, so keys are stable."""
    __tablename__ = "specialist_review_actions"
    __table_args__ = (
        CheckConstraint("action IN ('resolved', 'accepted', 'reopened')", name="ck_specialist_review_actions_action"),
        Index("ix_specialist_review_actions_point", "run_id", "specialist", "point_key"),
    )
    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("decisions.id", ondelete="CASCADE"), nullable=False)
    run_id = Column(Integer, ForeignKey("diligence_runs.id", ondelete="CASCADE"), nullable=False)
    specialist = Column(String(20), nullable=False)
    point_key = Column(String(200), nullable=False)
    action = Column(String(20), nullable=False)
    reason = Column(Text, nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False)
