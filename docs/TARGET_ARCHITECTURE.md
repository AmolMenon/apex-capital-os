# Apex Capital OS: Target Architecture

| | |
|---|---|
| **Status** | Proposed, approved in principle on 2026-12-01 (Approach B: incremental architectural replacement using the strangler pattern) |
| **Companion documents** | `SYSTEM_AUDIT.md` (current state, evidence) · `IMPLEMENTATION_ROADMAP.md` (phasing, acceptance criteria) |
| **Decisions taken with the product owner** | VC funds are the only audience · multi-tenant SaaS · provider-agnostic LLM gateway with Claude as the default · external data: web, CRM, company databases, public registries, social media |

---

## 1. Product definition

Apex is a **multi-tenant, agentic due-diligence operating system for venture capital funds**. It takes a company from **first pitch deck** to an **investment committee (IC) recommendation**:
- Every material statement is traceable to evidence.
- Every number that matters is computed deterministically.
- Every judgement is reviewable, and can be overridden, by a named human.

### 1.1 Design principles (non-negotiable)

| # | Principle | Consequence |
|---|---|---|
| P1 | **No evidence, no claim** | Agents may only assert facts that cite stored evidence. Unsupported text must be labelled *Analyst judgement* or *Model inference*, or be removed. The memo linter enforces this. |
| P2 | **Never fabricate, never silently degrade** | No mock data, canned outputs or demo seeding on any production code path. Missing capabilities return explicit errors or "insufficient evidence" states. (This directly reverses audit findings in §4.3.) |
| P3 | **LLMs judge, code calculates** | Financial maths, valuation, dilution, returns, cohort and unit-economics metrics are deterministic, unit-tested code. LLMs propose assumptions with citations; engines compute. |
| P4 | **Humans decide** | Agents recommend. Gates require named reviewers. IC outcomes are human records with rationale. Overrides are first-class data. |
| P5 | **Configuration over code** | Fund mandates, sector playbooks, scoring rubrics, memo templates and model policy are versioned configuration, not hard-coded logic. |
| P6 | **Tenant isolation by construction** | Isolation is enforced in the database (row-level security), storage, retrieval, caches, jobs and LLM context, not only in application `if` statements. |
| P7 | **Everything is auditable and reproducible** | Every agent run records its inputs, prompt version, model, tool calls, outputs, cost and reviewer. A memo can be regenerated, or explained, as of any version. |
| P8 | **Sector-agnostic core, sector-specific knowledge** | The core knows "workstreams, evidence, findings, metrics". Sector knowledge lives in playbooks. |

### 1.2 Non-functional requirements

| Area | Target |
|---|---|
| Tenancy | Hard isolation per organisation (GP firm). Optional dedicated database for enterprise tier. |
| Security | SOC 2 Type II readiness. Encryption in transit (TLS 1.2+) and at rest. SSO (OIDC/SAML) by Phase 9. Audit log retained ≥ 7 years (configurable). |
| Data protection | GDPR / UK GDPR / India DPDP-aware handling of founder personal data. LLM providers under zero-data-retention / no-training terms. Region pinning available. |
| Performance | API p95 < 300 ms for reads. Screening run (deck only) < 10 min. Full diligence run on a 200-document data room < 2 h, with progress streamed. |
| Scale (initial) | 100 tenant orgs, 5,000 active deals, 1M document pages, 50 concurrent diligence runs. |
| Availability | 99.5% (initial) → 99.9% (enterprise). RPO ≤ 1 h, RTO ≤ 4 h. |
| Cost control | Per-run and per-org LLM and data-vendor budgets with hard stops and alerts. |
| Explainability | 100% of memo factual sentences resolvable to evidence or explicitly labelled. |

---

## 2. Logical architecture

```mermaid
flowchart TB
  subgraph Clients
    WEB[Next.js web app]
    API_CLIENTS[Fund integrations / API keys]
  end

  subgraph Edge
    GW[API gateway: TLS, WAF, rate limits]
  end

  subgraph Core[Core services, FastAPI modular monolith]
    IAM[Identity & Access: orgs, users, roles, SSO, deal ACLs]
    DEAL[Deal & Company service]
    DOC[Document & Data Room service]
    WF[Workflow service: runs, steps, gates]
    EVD[Evidence & Claims service]
    ANA[Analytics engines: financial, valuation, returns]
    MEMO[Memo & IC service]
    CFG[Configuration: mandates, playbooks, rubrics, templates, model policy]
    CON[Connector service]
    AUD[Audit & Event log]
  end

  subgraph Workers[Async workers]
    ORCH[Workflow executor]
    AGENTS[Agent workers]
    INGEST[Ingestion workers: parse, OCR, tables, embed]
    SYNC[Connector sync workers]
  end

  subgraph AI
    LLMGW[LLM gateway: routing, schemas, tools, cost, prompt registry]
    RET[Retrieval: hybrid search over evidence]
  end

  subgraph Data
    PG[(Postgres + pgvector, RLS)]
    OBJ[(Object storage, per-org prefixes/keys)]
    Q[(Durable job queue, Postgres-backed)]
    SEC[(Secrets manager)]
  end

  subgraph External
    LLMP[LLM providers: Claude default, others pluggable]
    EXT[Web search · CRM · company DBs · registries · social]
  end

  WEB --> GW --> Core
  API_CLIENTS --> GW
  Core --> PG
  DOC --> OBJ
  WF --> Q --> ORCH --> AGENTS
  Q --> INGEST
  Q --> SYNC
  AGENTS --> LLMGW --> LLMP
  AGENTS --> RET --> PG
  AGENTS --> ANA
  SYNC --> CON --> EXT
  AGENTS -->|validated outputs| EVD
  Core --> AUD
  WF -->|run events| AUD
  WEB <-->|SSE run progress| WF
```

**Shape:** a **modular monolith** (one FastAPI codebase, strict module boundaries, one Postgres) plus **separately scaled workers**. This avoids premature microservices while allowing extraction later. Module boundaries are enforced by import rules (e.g. `import-linter`) and per-module service interfaces.

### 2.1 Code layout (target)

```
backend/
  app/
    api/v2/                 # versioned routers (v1 kept as compatibility shim during migration)
    modules/
      iam/  deals/  companies/  documents/  evidence/  workflows/
      agents/  analytics/  memos/  config/  connectors/  audit/
    platform/
      db/ (session, RLS context, migrations)  llm/ (gateway)  retrieval/
      storage/  queue/  observability/  security/
  workers/                  # entrypoints for workflow, ingestion and connector workers
  playbooks/                # versioned YAML: base + sector overlays
  prompts/                  # versioned prompt files (hashed, registered)
  evals/                    # datasets, graders, CI runners
  tests/
frontend/
  app/(auth)/  app/(app)/pipeline/  app/(app)/deals/[dealId]/...  app/(app)/settings/...
  lib/api/ (generated OpenAPI client)  lib/query/ (TanStack Query hooks)
```

---

## 3. VC domain model

### 3.1 Entity–relationship overview

```mermaid
erDiagram
  ORGANIZATION ||--o{ FUND : manages
  ORGANIZATION ||--o{ MEMBERSHIP : has
  USER ||--o{ MEMBERSHIP : holds
  ORGANIZATION ||--o{ DEAL : owns
  FUND ||--o{ MANDATE_VERSION : "governed by"
  COMPANY ||--o{ DEAL : "subject of"
  COMPANY ||--o{ COMPANY_PERSON : employs
  PERSON ||--o{ COMPANY_PERSON : "role at"
  DEAL ||--o{ ROUND : "considers"
  ROUND ||--o{ CAP_TABLE_ENTRY : "results in"
  DEAL ||--o{ DEAL_ACCESS : "restricted by"
  DEAL ||--o{ DATA_ROOM_FOLDER : contains
  DATA_ROOM_FOLDER ||--o{ DOCUMENT : holds
  DOCUMENT ||--o{ DOCUMENT_VERSION : versions
  DOCUMENT_VERSION ||--o{ SEGMENT : "parsed into"
  SEGMENT ||--o{ EVIDENCE : "is source of"
  EXTERNAL_RECORD ||--o{ EVIDENCE : "is source of"
  EVIDENCE ||--o{ CLAIM_EVIDENCE : supports
  CLAIM ||--o{ CLAIM_EVIDENCE : "cited by"
  DEAL ||--o{ WORKSTREAM : "diligenced via"
  WORKSTREAM ||--o{ FINDING : produces
  FINDING ||--o{ FINDING_CLAIM : "rests on"
  CLAIM ||--o{ FINDING_CLAIM : ""
  DEAL ||--o{ METRIC_OBSERVATION : tracks
  DEAL ||--o{ REQUEST_ITEM : "asks for"
  DEAL ||--o{ MODEL_RUN : "valued by"
  DEAL ||--o{ WORKFLOW_RUN : "analysed by"
  WORKFLOW_RUN ||--o{ STEP_RUN : contains
  STEP_RUN ||--o{ LLM_CALL : makes
  DEAL ||--o{ MEMO : documents
  MEMO ||--o{ MEMO_VERSION : versions
  DEAL ||--o{ IC_MEETING : "reviewed at"
  IC_MEETING ||--o{ VOTE : records
  IC_MEETING ||--|| IC_DECISION : concludes
```

### 3.2 Entities

Every tenant-scoped table carries `org_id` (non-null, indexed, RLS-enforced), `created_at`, `created_by`, `updated_at` and, where relevant, `version`/`superseded_by`.

| Entity | Purpose / key attributes |
|---|---|
| **Organization** | Tenant (the GP / management company). Region, plan, data-residency setting, KMS key ref, model policy. |
| **User**, **Membership** | Identity. Membership = (user, org, role, status). A user may belong to several orgs (e.g. a venture partner). |
| **Team** | Optional grouping (e.g. "Fintech team") used for default deal access. |
| **Fund** | Investment vehicle: name, vintage, size, currency, status, target count, reserve ratio. |
| **MandateVersion** | Versioned, effective-dated fund mandate (§5). Deals are scored against the mandate version in force at the time. |
| **Company** | Canonical company: legal name, aliases, domains, registry identifiers (CIK, CRN, CIN, LEI), HQ, sectors (multi), founded date. Deduplicated per org; external IDs held in `ExternalIdentity`. |
| **Person**, **CompanyPerson** | Founders, executives, board members, references; role, start/end, equity holder flag. Personal data minimised and retention-managed (§4.6). |
| **Deal** | An investment opportunity: company, target fund, stage (pre-seed…growth), pipeline status (sourced → screening → diligence → IC → closed won/lost/passed), deal team, source, sector classification, playbook set, `restricted` flag. **Replaces the generic `Decision` (migration in §15).** |
| **DealAccess** | Ethical wall / conflict control: explicit allow/deny per user or team for restricted deals. |
| **Round**, **Security**, **CapTableEntry** | Proposed and historical rounds: instrument (equity, SAFE, convertible note), pre-money, raise, lead, liquidation preference, participation, pro-rata, option pool; holdings by class. Feed the returns engine. |
| **DataRoomFolder**, **Document**, **DocumentVersion** | Data room tree; immutable versions with content hash, MIME type, classification (deck, financial model, contract, …), source (upload, connector), malware-scan status, object-storage key. Originals retained. |
| **Segment** | Parsed unit with a stable **anchor**: page/slide/sheet, bounding box, cell range, section path. Holds text, table JSON and embedding. (Evolves today's `Chunk`.) |
| **ExternalRecord** | Normalised record from a connector (registry filing, CRM note, news article, social post), with provider, licence class, retrieved_at, URL, raw payload pointer. |
| **Evidence** | Citable atom: points to exactly one Segment or ExternalRecord plus a verbatim span / cell reference, with source tier and quality signals (§6). |
| **Claim** | Atomic factual proposition (e.g. "FY25 ARR = $4.2M"), with typed value (number/currency/date/text/enum), period, unit, subject, verification status and computed confidence. (Evolves today's `Claim`.) |
| **ClaimEvidence** | Many-to-many with relation `supports` / `contradicts` / `contextualises`, plus entailment score. |
| **MetricObservation** | Time-series KPI (ARR, NRR, burn, CAC, …) with definition id (from playbook), period, value, derived-from claims. |
| **Workstream** | Instance of a playbook module on a deal (e.g. "Financial", "Regulatory – Fintech"), with owner, status, coverage score. |
| **RequestItem** | Diligence request list / founder question: status, linked workstream, satisfied-by documents. |
| **Finding** | Analytical conclusion (strength, risk, red flag, open question), with materiality, confidence, rationale, linked claims, author (agent or human), and review state. |
| **Assumption** | Forward-looking input (growth, margin, exit multiple) with justification and evidence; feeds the analytics engines. |
| **ModelRun** | Deterministic calculation run (valuation, returns, unit economics): engine version, input snapshot, outputs, scenario set. |
| **WorkflowRun**, **StepRun**, **LlmCall**, **ToolCall** | Durable orchestration and full LLM/tool ledger (§7, §9). Evolves today's `ReasoningRun` checkpoints. |
| **Memo**, **MemoVersion**, **MemoSection** | IC memo, structured by template; each sentence-level citation stored; versioned and diffable. |
| **ICMeeting**, **Vote**, **ICDecision** | Agenda, attendees, quorum rule, votes (approve / decline / approve with conditions), conditions, final decision, rationale. Supersedes today's `HumanDecisionRecord`. |
| **Comment**, **Review** | Threaded comments on findings, claims and memo sections; reviewer sign-offs at gates. |
| **ConnectorAccount** | Per-org credentials reference (in secrets manager), scopes, licence terms, budget, status. |
| **Playbook**, **PlaybookVersion**, **PromptVersion**, **EvalCase** | Configuration and quality artefacts. |
| **AuditEvent** | Append-only log: actor, action, resource, before/after hash, IP, user agent, request id. |

### 3.3 Retained concepts from today's schema

| Today (`backend/db/models.py`) | Target |
|---|---|
| `Decision` / `DecisionSubject` | `Deal` / `Company` (migration with compatibility view) |
| `Document`, `Chunk` | `Document` + `DocumentVersion`, `Segment` |
| `Claim` (`source_chunk_id`, `quoted_evidence_span`) | `Claim` + `Evidence` + `ClaimEvidence` |
| `GraphNode` / `GraphEdge` + `GraphService` contracts | Typed FK relations (`ClaimEvidence`, `FindingClaim`) plus a provenance-trace service that reuses the edge-contract validation logic |
| `ReasoningRun` (stage checkpoints) | `WorkflowRun` / `StepRun` |
| `EvidenceConflict`, `ChallengeTask`/`ChallengeFinding` | `ClaimEvidence(relation=contradicts)`, red-team `Finding`s |
| `Recommendation`, `DecisionIntegrityEnvelope`, `IntegrityPolicy` | `Memo` recommendation section + **Integrity Gate** (rules retained, §6.7) |
| `HumanDecisionRecord` | `ICDecision` + `Vote` |
| `Workspace`, `WorkspaceMembership` | `Organization`, `Membership`, `Team`, `DealAccess` |

---

## 4. Multi-tenant security architecture

### 4.1 Tenancy model
- **Tenant = Organization.** A shared Postgres schema with an `org_id` column on every tenant-scoped table (ADR-2).
- **Postgres row-level security (RLS)** is enabled on every tenant-scoped table: `USING (org_id = current_setting('app.org_id')::uuid)`, with a matching `WITH CHECK` on writes.
- The application connects as a role **without `BYPASSRLS`**, and never as table owner. Migrations run under a separate role.
- Per-request middleware opens a transaction and executes `SET LOCAL app.org_id = …` and `SET LOCAL app.user_id = …` from the authenticated session. Workers do the same from the job payload, which is signed and carries `org_id`.
- **Deal-level ACL** is layered on top for restricted deals (ethical walls) through a second RLS predicate joining `deal_access`.
- **Enterprise option:** a dedicated database per tenant, using the same schema and code (connection routing by org). This is available later without design change.
- **Global (non-tenant) data:** only platform reference data (playbook base library, sector taxonomies, public benchmark datasets marked as licence-safe). It is never written by tenants.

### 4.2 Isolation across every layer

| Layer | Control |
|---|---|
| Database | RLS (above) and automated cross-tenant tests in CI that attempt reads and writes across orgs for **every** table |
| Object storage | Key prefix `org/{org_id}/…`. Presigned URLs scoped to one object with a short TTL. Server-side encryption. Per-org KMS key for enterprise (envelope encryption). |
| Retrieval / embeddings | Embeddings live in Postgres (pgvector) under the same RLS. No cross-org similarity, ever (fixes audit S6). |
| Caches | Cache keys namespaced by `org_id`. No cross-tenant prompt or response caching. |
| Jobs | Job payload carries `org_id`, `actor_id` and an HMAC signature. The worker sets the RLS context before any query. |
| LLM context | Context is assembled only from the current deal's (and org's) evidence. Prompt assembly is unit-tested for leakage. |
| Event streaming | Authenticated SSE per run or deal, authorised against deal access. Backed by a Postgres event table, with `LISTEN/NOTIFY` or Redis fan-out for multi-instance. |
| Connectors | Credentials are per org and stored in the secrets manager. Licensed third-party data is tagged with licence class and never shared across orgs (ADR-8). |
| Logs / telemetry | No document content or personal data in logs. `org_id` and request id are included for tracing. |

### 4.3 Authentication
- Email/password (Argon2id or bcrypt), magic links, and **OIDC/SAML SSO** (Phase 9), with optional MFA (TOTP/WebAuthn).
- Sessions use **httpOnly, Secure, SameSite=Lax cookies** with short-lived access tokens and rotating refresh tokens stored server-side, so they can be revoked. CSRF tokens are used for state-changing requests. This replaces `localStorage` JWTs (audit S11).
- A maintained JWT library (PyJWT). The secret or key comes from config only, and the service will not start with default secrets in any non-dev environment (audit S4).
- **No self-service role selection.** The first user of an org becomes Org Admin through a provisioning flow. Everyone else joins by invitation with an assigned role (audit S2).
- API keys for fund integrations are scoped, hashed at rest, and rotatable.

### 4.4 Authorisation (RBAC + deal ACL)

| Role | Pipeline | Deal workspace | Run agents | Edit findings/memo | IC vote | Fund config | Users/connectors | Audit log |
|---|---|---|---|---|---|---|---|---|
| Org Admin | ✓ | ✓ (non-restricted) | ✓ | ✓ | – | ✓ | ✓ | ✓ |
| Partner / IC Member | ✓ | ✓ | ✓ | ✓ | ✓ | view | – | view |
| Principal / Associate | ✓ | assigned + team | ✓ | ✓ | – | view | – | – |
| Analyst | ✓ | assigned | ✓ (within budget) | draft only | – | – | – | – |
| Venture / Operating Partner | ✓ | assigned | – | comment | optional | – | – | – |
| External Advisor | – | assigned **workstream** only | – | comment on workstream | – | – | – | – |
| Compliance / Auditor | read | read | – | – | – | view | – | ✓ |

Permissions are evaluated in one policy module (`modules/iam/policy.py`) and tested as a matrix. Restricted deals require an explicit `DealAccess` grant, even for Admins (with a break-glass procedure that is audited).

### 4.5 Data protection and AI-specific controls
- **LLM providers** are used under commercial terms with zero data retention / no training on inputs, where offered. Model and region policy is set per org (e.g. "EU-only processing").
- **Secrets** are never placed in URLs or error messages. Provider errors are mapped to sanitised error codes (fixes audit S3).
- **Prompt-injection defence:** documents and web content are treated as untrusted data.
  - Retrieved content is wrapped in delimited data blocks.
  - Agents have no tools that can exfiltrate data (no arbitrary URL fetch with deal content in the query; outbound fetch only via the connector service, under an allowlist).
  - Tool calls are validated against per-agent allowlists.
  - High-risk instructions found in documents are flagged as findings, not followed.
- **Uploads:** size limits, MIME sniffing, malware scan (ClamAV or a cloud equivalent), archive bomb protection, no filesystem paths built from user input (fixes audit S1).
- **Audit log** is append-only, hash-chained, exportable, and covers authentication, access to restricted deals, exports, configuration changes, gate approvals, IC votes and data deletion.

### 4.6 Personal data
Founder and reference personal data is collected for diligence under legitimate interest, so it is subject to the following controls:
- **Purpose limitation:** personal data is used for diligence only.
- **Minimisation:** no special-category data. Social and public-profile collection is limited to professional history.
- **Retention:** retention schedules per org, with defaults for passed deals (e.g. 24 months).
- **Data-subject requests:** export and deletion tooling.
- **Processor terms:** a DPA template for funds as controllers.

---

## 5. Fund configuration (mandates)

Mandates are **versioned, effective-dated configuration** edited in the UI and stored as validated JSON (Pydantic schema), with YAML import/export.

```yaml
# Example MandateVersion (illustrative values)
fund: "Example Ventures Fund III"
currency: USD
fund_size: 150_000_000
vintage: 2026
stage_focus: [seed, series_a]
cheque_size: { initial_min: 1_000_000, initial_max: 5_000_000, reserve_ratio: 1.0 }
target_ownership: { min_pct: 8, target_pct: 12 }
geographies: { include: [US, UK, EU, IN], exclude: [] }
sectors:
  include: [b2b_saas, fintech, ai_infrastructure, climate, healthcare, consumer]
  exclude: [defence_weapons, gambling, tobacco]
esg_exclusions: [thermal_coal_expansion]
portfolio_construction:
  target_companies: 30
  max_single_position_pct_of_fund: 10
  max_sector_concentration_pct: 35
returns:
  target_gross_moic_fund: 3.0
  require_fund_returner_path: true        # deal must plausibly return the fund at target ownership
scoring_rubric:                            # soft criteria; weights sum to 1.0
  - { id: team, weight: 0.30, scale: rubric/team_v2 }
  - { id: market, weight: 0.25, scale: rubric/market_v1 }
  - { id: product, weight: 0.15, scale: rubric/product_v1 }
  - { id: traction, weight: 0.20, scale: rubric/traction_v1 }
  - { id: terms, weight: 0.10, scale: rubric/terms_v1 }
hard_constraints: [stage_in_focus, geography_allowed, sector_not_excluded, cheque_within_range]
ic_process: { quorum: 3, rule: majority_with_partner_veto, memo_template: ic_memo_standard_v3 }
required_workstreams_by_stage:
  screening: [company_founder, market, fund_fit]
  diligence: [company_founder, market, competition, commercial, financial, product_tech,
              legal_regulatory, data_room, valuation_returns, fund_fit, red_team]
model_policy: { default_tier: balanced, memo_tier: frontier, region: any, max_cost_per_run_usd: 40 }
```

**The Fund-Fit agent consumes the mandate in three steps:**
1. Hard constraints produce pass/fail with reasons.
2. The rubric is scored by agents and by humans, each criterion citing findings.
3. A **portfolio construction impact** check covers concentration, reserves, and the "fund returner" exit value (fund size ÷ ownership at exit), computed by the returns engine.

---

## 6. Evidence provenance and confidence framework

This framework is the product's core differentiator. It turns "AI said so" into "here is why, from where, and how sure we are". It is **deterministic and inspectable**: LLM self-reported confidence is recorded but **never used** as the confidence score.

### 6.1 Provenance chain

```mermaid
flowchart LR
  SRC[Source: DocumentVersion or ExternalRecord] --> SEG[Segment with anchor: page/slide/cell/bbox]
  SEG --> EV[Evidence: verbatim span or cell ref + tier + quality signals]
  EV -->|supports / contradicts| CL[Claim: typed value, period, unit]
  CL --> FI[Finding: conclusion + materiality]
  FI --> MS[Memo sentence with citation markers]
  CL --> MET[MetricObservation]
  MET --> ENG[Deterministic engine ModelRun]
  ENG --> FI
```

Every link is a stored row. Any memo sentence can be expanded to show the exact source page, with the span highlighted, the retrieval time and the licence.

### 6.2 Source tiers

| Tier | Class | Examples | Base reliability prior |
|---|---|---|---|
| **T1** | Verified primary | Audited financial statements, bank/payment-processor exports, signed contracts, statutory registry filings, cap table from the transfer agent / legal counsel | 0.95 |
| **T2** | Company-provided, unaudited | Management accounts, financial model, data-room KPI exports, board decks, pitch deck | 0.70 (deck: 0.60) |
| **T3** | Independent third party | Licensed company databases, customer reference calls (logged), expert calls, credible industry reports | 0.75 |
| **T4** | Public secondary | News, company website, social media, forums, app-store reviews | 0.45 |
| **T5** | Model inference | LLM estimate or extrapolation with no direct source | 0.20 (never sufficient alone for a material claim) |

Priors are platform defaults that each org can override, and they are recalibrated over time (§6.8).

### 6.3 Evidence quality signals (per Evidence row)
- `span_verified`: the verbatim span is found in the normalised segment text, or the cell value matches. This is retained from today's extraction design.
- `entailment`: a separate checker scores whether the evidence entails the claim (supports / contradicts / neutral, 0–1).
- `freshness`: age relative to the claim's period, with a decay half-life configured per metric type (e.g. ARR 6 months, market size 24 months).
- `independence_group`: evidence from the same origin (e.g. deck and model both authored by the company) is grouped so it is not double-counted.
- `extraction_method`: native text, OCR (with OCR confidence), table parser, connector field, human entry.

### 6.4 Claim verification states

`EXTRACTED → {CORROBORATED | SINGLE_SOURCE | CONTRADICTED | REFUTED | UNVERIFIABLE} → (SUPERSEDED)`

| State | Rule |
|---|---|
| CORROBORATED | ≥ 2 supporting evidence items from **independent groups**, at least one T1–T3, and no unresolved contradicting evidence of equal or higher tier |
| SINGLE_SOURCE | Exactly one supporting independent group |
| CONTRADICTED | Supporting and contradicting evidence both exist; unresolved |
| REFUTED | Contradicting evidence of higher tier, with a human or rule resolution |
| UNVERIFIABLE | Only T5, or no evidence. Cannot be used as a basis for a *critical* finding. |
| SUPERSEDED | A newer document version or period replaces it |

### 6.5 Confidence computation (deterministic)

For a claim *c*, with supporting evidence S and contradicting evidence C (each item *e* having reliability *r(e)* = tier prior × quality multipliers):

```
q(e)   = prior(tier) × span_factor × entailment(e) × freshness(e) × extraction_factor
s_g    = 1 − Π_{e ∈ group g ∩ S} (1 − q(e))              # combine within an independence group
support = 1 − Π_{g} (1 − s_g)                             # combine across independent groups
against = 1 − Π_{e ∈ C} (1 − q(e))
confidence(c) = clamp( support × (1 − against), 0, 1 )
```

- Confidence is shown as a **band**: High ≥ 0.80 · Medium 0.60–0.79 · Low 0.40–0.59 · Insufficient < 0.40. Numbers are visible on hover. Every factor is listed in an "Explain confidence" panel.
- **Finding confidence** depends on materiality:
  - For *critical* findings it is the **weakest link** (the minimum over essential claims).
  - Otherwise it is the evidence-weighted mean.
- **Workstream coverage** = satisfied required-evidence items ÷ total required by the playbook, with critical items weighted 3×.
- **Deal readiness for IC** combines two things: coverage of every required workstream ≥ the threshold set in the mandate, and zero unresolved *critical* contradictions.

### 6.6 Materiality
Playbooks classify findings and claims by materiality (critical / high / medium / low). Examples: revenue, burn and runway, ownership/cap table, regulatory licence status and key-customer concentration are *critical* by default. Materiality drives the following:
- confidence aggregation
- review gates
- red-team targeting
- memo prominence

### 6.7 Contradiction handling and the Integrity Gate
- The **Consistency agent** and deterministic cross-checks detect conflicts. Examples:
  - deck ARR vs model ARR vs bank-export revenue
  - TAM vs bottom-up maths
  - founder bio vs registry officer records
- Each conflict becomes a `ClaimEvidence(relation=contradicts)` plus a **Contradiction finding** with materiality.
- The **Integrity Gate** retains and generalises today's `IntegrityPolicy` (`reasoning_engine/integrity_policy.py`). It is a deterministic rule set evaluated before memo finalisation and IC scheduling:
  - unresolved critical contradiction → **BLOCKED**
  - critical claim UNVERIFIABLE → **REQUIRES_REVIEW**
  - coverage below threshold → **INCOMPLETE**
  - otherwise **CLEAR / CONDITIONAL**
- Overrides require a named partner, a rationale, and are audited.

### 6.8 Human overrides and calibration
- Humans can **accept, reject or edit** any claim or finding, and can **reassign the tier** of a source.
- Overrides are stored with the actor and rationale. The original is kept and never mutated.
- **Calibration loop** (Phase 9+): predicted claims (e.g. "ARR at next round") and decision outcomes are tracked post-investment. Tier priors and band thresholds are refit per org with a reliability diagram. Until enough data exists, the UI labels confidence as "uncalibrated".

### 6.9 Citation rendering and the memo linter
- Memo sentences carry citation markers `[E123]` that resolve to Evidence.
- The **memo linter**, which blocks finalisation, checks that:
  - every sentence containing a number, named entity or factual predicate has ≥ 1 citation, or is explicitly tagged *Judgement* or *Inference*
  - every citation resolves and belongs to the same deal
  - numbers in text match the cited claim values within tolerance
  - no citation points to a REFUTED or SUPERSEDED claim

---

## 7. Agent architecture

### 7.1 Agent contract
Every agent is a typed, versioned unit:

```python
class AgentSpec(BaseModel):
    id: str                       # "financial_analysis"
    version: str                  # semver; recorded on every StepRun
    purpose: str
    inputs: list[InputRef]        # deal context, workstream, retrieval queries, prior step outputs
    tools: list[ToolRef]          # allowlist: retrieval.search, calc.unit_economics, web.search (via connector svc), ...
    output_schema: type[BaseModel]  # Pydantic; every factual item requires evidence_ids
    validators: list[Validator]   # deterministic post-checks (citations resolve, numbers reconcile, schema)
    model_tier: Literal["fast", "balanced", "frontier"]
    budget: Budget                # max tokens, max USD, max wall-clock, max tool calls
    eval_suite: str               # evals/<agent_id>/
```

**Rules:**
- Agents **never write to the database directly**. They return structured output. The runtime validates it, then persists claims, findings and requests in a transaction.
- Invalid outputs get **one** repair attempt, with validator errors fed back. After that the step fails visibly.
- Agents read evidence through **retrieval tools**, not by stuffing whole documents into the prompt.
- Agents can create **RequestItems** (questions for founders or data-room gaps) instead of guessing.

### 7.2 Agent catalogue

| # | Agent | Primary outputs | Key tools / deterministic components | Typical tier |
|---|---|---|---|---|
| A0 | **Intake & Triage** | Company identity resolution, sector/stage/geo classification, playbook selection, mandate pre-screen | Registry and company-DB lookup, mandate hard-constraint checker | fast |
| A1 | **Evidence Extraction** | Claims (typed values) with verified spans or cell references from each segment | Span verifier (retained), table and XLSX extractors, unit/currency normaliser | fast |
| A2 | **Company & Founder Intelligence** | Founder histories, prior ventures, role verification, red flags (litigation, sanctions, conflicting bios), team gaps | Registries (officers/PSC), CRM history, web/social (compliant), sanctions lists | balanced |
| A3 | **Market Sizing & Industry** | Top-down and **bottom-up** TAM/SAM/SOM with explicit assumptions, growth drivers, industry structure | Market-sizing calculator (deterministic), web research, report citations | balanced |
| A4 | **Competitor Benchmarking** | Competitor set, positioning matrix, funding and traction benchmarks, moat assessment | Company DBs, web, social/app signals, benchmark tables | balanced |
| A5 | **Commercial Diligence** | Customer concentration, cohort/retention, pipeline quality, pricing power, reference-call synthesis, churn reasons | Cohort engine, CRM/data-room exports, call-transcript analysis | balanced |
| A6 | **Financial Analysis** | Revenue quality, unit economics, burn/runway, margin bridge, model-integrity issues (hard-codes, broken links), deck vs model vs actuals reconciliation | **Financial engine** (deterministic): unit economics, burn multiple, Rule of 40, runway, model linter for XLSX | balanced |
| A7 | **Product & Technology** | Architecture and scalability risks, IP and data rights, security posture, AI/model dependence, roadmap credibility | GitHub/public repo signals (where shared), security questionnaire parser, documentation review | balanced |
| A8 | **Legal & Regulatory** | Corporate structure, cap-table anomalies, IP assignment, material contracts (change of control, exclusivity), litigation, licences, sector-specific regulatory checklist | Registry filings, contract clause extractor, playbook regulatory checklists | frontier |
| A9 | **Data Room Analyst** | Completeness vs request list, missing or stale documents, version conflicts, document-level anomalies | Request-list matcher, document classifier, freshness rules | fast |
| A10 | **Valuation & Returns** | Valuation range (VC method, comps, scenario-based), dilution path, exit waterfall, MOIC/IRR by scenario, fund-returner analysis | **Valuation and returns engines** (deterministic); comps from licensed data | balanced (narrative only) |
| A11 | **Fund Fit** | Hard-constraint results, rubric scores with cited rationale, portfolio construction impact | Mandate engine, portfolio data | balanced |
| A12 | **Red Team** | Strongest bear case, falsification tests for each key thesis pillar, pre-mortem, "what would make us wrong" questions; challenges weak evidence | Retrieval over all findings, targeted re-query (evolves today's `TargetedChallengeEngine`) | frontier |
| A13 | **Consistency Checker** (cross-cutting) | Contradictions across documents, claims and external sources | Deterministic reconcilers + entailment model | fast/balanced |
| A14 | **IC Memo Writer** | Template-structured memo with citations, recommendation, conditions, open questions | Memo linter (blocking), template engine | frontier |
| A15 | **Question Generator** | Prioritised founder question list and DD request list mapped to gaps | Coverage model | fast |

### 7.3 Workflow (default full-diligence DAG)

```mermaid
flowchart LR
  I[A0 Intake & Triage] --> X[A1 Evidence Extraction]
  X --> P{{parallel workstreams}}
  P --> F2[A2 Company & Founder]
  P --> M3[A3 Market]
  P --> C4[A4 Competitors]
  P --> CO5[A5 Commercial]
  P --> FI6[A6 Financial]
  P --> PT7[A7 Product & Tech]
  P --> L8[A8 Legal & Regulatory]
  P --> D9[A9 Data Room]
  F2 & M3 & C4 & CO5 & FI6 & PT7 & L8 & D9 --> K13[A13 Consistency]
  K13 --> V10[A10 Valuation & Returns]
  V10 --> FF11[A11 Fund Fit]
  FF11 --> G1[/Gate 1: deal-team review of findings/]
  G1 --> R12[A12 Red Team]
  R12 --> Q15[A15 Questions]
  R12 --> W14[A14 IC Memo Writer]
  W14 --> IG[Integrity Gate + memo linter]
  IG --> G2[/Gate 2: partner approval/]
  G2 --> IC[IC meeting & vote]
```

- **Depth modes:**
  - *Screening*: deck only; A0, A1, A2, A3, A4, A11, plus a short memo. Target < 10 min.
  - *Full diligence*: the full DAG.
  - *Refresh*: re-run only the workstreams affected by new documents (incremental, via evidence dependency tracking).
- **Playbooks modify the DAG:** they add sector-specific steps (e.g. a "Clinical evidence review" for healthcare), adjust prompts with sector addenda, change materiality and required evidence.
- **Human-in-the-loop gates** are durable waits. The workflow pauses and notifies the assignee, then resumes on approval. Rejections route back to specific steps with reviewer notes.

### 7.4 Orchestration runtime
- **Durable workflows** backed by Postgres (ADR-3): `WorkflowRun` and `StepRun` state machines executed by workers that pull from a Postgres-backed queue.
  - Idempotent steps, keyed by (run, step, input hash).
  - At-least-once delivery with dedupe.
  - Exponential retry for transient failures.
  - Per-step timeouts and cancellation.
  - Resumption after crash (generalises today's `ReasoningRun` checkpointing).
- **Parallelism** happens within a run (fan-out workstreams) and across runs, with per-org concurrency quotas.
- **Budgets** are enforced *during* execution: the gateway checks remaining budget before each call. Exceeding it pauses the run with a "budget exhausted" state.
- **Progress events** are written to `run_events` and streamed via authenticated SSE: step started/completed, tool calls (summarised), findings created, gate waiting.
- **Determinism and replay:** inputs are snapshotted (evidence ids and versions, prompt version, model id, temperature). A run can be replayed for audit, or re-run against new versions for comparison.

---

## 8. Sector-specific diligence playbooks

### 8.1 Composition model
```
Platform base playbook  →  Sector overlay(s)  →  Fund mandate overrides  →  Deal-level additions
```
- A deal can carry **several overlays** (e.g. *AI* + *Healthcare*).
- Overlays are merged by deterministic rules: union of workstreams and requirements, maximum materiality, and later layers override thresholds.
- Playbooks are versioned YAML in `backend/playbooks/`, validated by schema, editable per org (copy-on-write).

### 8.2 Playbook schema (abridged)
```yaml
id: saas
version: 1.3.0
extends: base
applies_when: { sectors_any: [b2b_saas, vertical_saas, devtools] }
workstreams:
  financial:
    required_evidence:
      - { id: arr_bridge, desc: "Monthly ARR bridge (new, expansion, contraction, churn), 24 months", materiality: critical, accepted_tiers: [T1, T2] }
      - { id: bank_revenue_tieout, desc: "Bank/processor export reconciling to reported revenue", materiality: critical, accepted_tiers: [T1] }
    metrics:
      - { id: nrr, definition_ref: metrics/nrr_v1, benchmark_ref: benchmarks/saas_nrr_by_stage }
      - { id: cac_payback_months, definition_ref: metrics/cac_payback_v1 }
      - { id: burn_multiple, definition_ref: metrics/burn_multiple_v1 }
      - { id: rule_of_40, definition_ref: metrics/rule_of_40_v1 }
    red_flags:
      - { id: revenue_concentration, rule: "top_customer_share > 0.25", materiality: high }
      - { id: services_revenue_mix, rule: "services_share > 0.30", materiality: medium }
  commercial:
    required_evidence:
      - { id: cohort_retention, desc: "Logo and revenue retention by monthly cohort", materiality: high }
      - { id: reference_calls, desc: "≥ 3 customer references incl. 1 churned", materiality: high }
prompt_addenda:
  financial: prompts/addenda/saas_financial_v2.md
valuation:
  methods: [arr_multiple_comps, vc_method, scenario_dcf_lite]
memo_sections_add: [go_to_market_efficiency]
```

Benchmarks are **data** (source, date, licence, sample), never constants embedded in prompts.

### 8.3 Initial overlays (scope of the first library)

| Overlay | Distinctive workstreams, evidence and checks |
|---|---|
| **B2B SaaS** | ARR bridge and bank tie-out; NRR/GRR; logo and revenue cohorts; CAC payback; burn multiple; Rule of 40; magic number; pricing and discounting; services mix; security certifications |
| **Fintech** | Licences and registrations by jurisdiction (e.g. money transmission, EMI, NBFC/PA); KYC/AML programme; partner-bank / BaaS dependency; take rate; credit loss and default curves (lending); fraud rates; capital requirements; regulator correspondence |
| **Healthcare / Healthtech** | Regulatory pathway (FDA 510(k)/De Novo/PMA, CE/UKCA MDR, CDSCO); clinical evidence quality; reimbursement and coding; HIPAA/GDPR health-data controls; clinical and QMS (ISO 13485) readiness; liability |
| **AI / AI-native** | Model dependence (third-party vs proprietary); inference cost and gross-margin trajectory; data rights and provenance; evaluation evidence and benchmarks; defensibility beyond foundation models; AI regulation exposure (EU AI Act risk class); safety and red-teaming practices |
| **Climate** | Technology readiness level (TRL); unit economics at scale and learning curves; capex and project finance needs; policy and incentive dependence; offtake agreements; carbon-accounting methodology and MRV integrity; supply-chain risks |
| **Consumer / D2C** | CAC by channel and payback; contribution margin per order; repeat-purchase and cohort retention; channel and marketplace concentration; inventory and working capital; brand and search demand signals; quick-commerce / retail distribution economics |
| **Marketplaces** (extension) | Liquidity, take rate, GMV quality, supply/demand concentration, disintermediation risk |
| **Deep tech / hardware** (extension) | Prototype → production gates, BOM and margin, manufacturing partners, certification |

---

## 9. LLM gateway

**A single module (`platform/llm/`) replaces `services/llm_provider.py`, `ai_providers/*` and `services/ai/*`.** Its responsibilities:

| Concern | Design |
|---|---|
| Interface | `gateway.run(task: TaskSpec, messages, output_schema, tools, ctx: RunContext) -> ValidatedResult` |
| Providers | Anthropic (default), Google and OpenAI adapters behind one protocol. Selection comes from **per-org model policy** × **task tier** (fast / balanced / frontier). Concrete model IDs live in configuration and are updated without code changes. |
| Structured output | Native tool/JSON-schema output where the provider supports it, then Pydantic validation, then a single repair round, then a typed failure. No regex fence-stripping. |
| Tools | Tool calls are executed by the runtime against the agent's allowlist. Results are logged in `ToolCall`. Outbound web access only through the connector service. |
| Prompt registry | Prompts are files in `backend/prompts/`, content-hashed and registered at start-up. Each call records `prompt_id@version#hash`. Changing a prompt triggers the eval gate (§13). |
| Cost and budgets | Pre-call estimate and post-call actuals from provider usage; per-model price table in config with an effective date; budget enforcement per run, deal and org; alerts at 80%. |
| Caching | Provider prompt caching for stable system prompts and playbook context. No cross-org response caching. |
| Resilience | Retry with jitter, honouring provider retry hints, and circuit breakers (ported from today's `llm_provider.py:72-151`). Fallback to a secondary provider only if the org policy allows it. |
| Security | Keys from the secrets manager, sent in headers, never in URLs. Sanitised error mapping. Zero-retention terms. Optional PII redaction pre-processor. |
| Testing | `FakeGateway` is available only when `settings.env == "test"`. Any attempt to construct it otherwise raises an error at start-up (enforces P2). |
| Ledger | `LlmCall`: org, run, step, agent version, prompt hash, model, tokens in/out/cached, cost, latency, status, input and output digests (full payloads stored encrypted, retention-limited). |

---

## 10. Document intelligence and retrieval

### 10.1 Ingestion pipeline
```mermaid
flowchart LR
  U[Upload via presigned URL / connector import] --> S[Store original, immutable, hashed]
  S --> AV[Malware scan + MIME sniff + limits]
  AV --> T{Type}
  T -->|PDF| P1[Text layer: PyMuPDF; layout + tables; OCR for image-only pages]
  T -->|PPTX| P2[Slide-wise text, notes, tables, charts metadata]
  T -->|DOCX| P3[Section/heading tree, tables, tracked clauses]
  T -->|XLSX/CSV| P4[Sheet/cell graph: values + formulas, named ranges, model linter]
  T -->|Images| P5[OCR + caption]
  T -->|Email/EML later| P6[Thread parse + attachments]
  P1 & P2 & P3 & P4 & P5 & P6 --> SEG[Segments with stable anchors]
  SEG --> CLS[Classify document type; map to request list]
  SEG --> EMB[Embeddings + full-text index]
  SEG --> A1[A1 Evidence Extraction]
```

- **Retain** today's PyMuPDF text path and NFKC normalisation (`services/ingestion_service.py`).
- **Add** table extraction, OCR (local engine by default; cloud OCR behind the same interface where an org permits it), PPTX, DOCX and XLSX parsers, using the libraries already in `requirements.txt` where suitable.
- **Financial model parser:** reads both formulas and cached values; detects hard-coded overrides, broken references, circularity, and inconsistent periods. Its output feeds A6.
- **Re-processing** is possible because originals are retained (today they are deleted after parsing).

### 10.2 Retrieval
- **Hybrid search:** Postgres full-text (BM25-style ranking) + pgvector similarity, fused by rank. A cross-encoder or LLM reranker can be added for the frontier tier.
- **Filters:** deal, document type, data-room folder, period, source tier, recency.
- **Retrieval results are Evidence candidates** with anchors, so citations are produced by construction.
- **Embedding model** is configured per org within the model policy. Re-embedding is a background job.

---

## 11. External data and connector framework

### 11.1 Connector contract
```python
class Connector(Protocol):
    provider: str                     # "companies_house"
    licence_class: Literal["public_open", "public_restricted", "licensed_org", "user_consented"]
    def capabilities(self) -> set[Capability]: ...      # company_lookup, officers, filings, news, posts, crm_sync, ...
    async def fetch(self, query: ConnectorQuery, ctx: OrgContext) -> list[ExternalRecord]: ...
```
- **Runs only in connector workers.** Rate limiting per provider and per org, plus quotas and budgets.
- **Responses are normalised** into `ExternalRecord` with provider, licence class, URL, retrieval time and raw payload pointer, then become Evidence (tier T3/T4 by default, T1 for statutory filings).
- **Respect provider terms:** no scraping where terms prohibit it, honour `robots.txt` for web fetch, keep attribution where required, and enforce retention limits per licence.
- **Bring-your-own licence (ADR-8):** licensed data is accessed with the **fund's own credentials** and stays within that org. Apex does not resell or pool licensed data.
- **CRM connectors are bidirectional:** they pull pipeline, notes and relationships, and push deal status and memo links back. Every write needs explicit per-org configuration.

### 11.2 Provider dependencies: cost, licensing and access

> **Pricing caveat.** Figures are *indicative*. They come from vendors' published pricing at the time of writing (2026), or are marked "custom" where vendors do not publish. They change frequently and **must be confirmed during procurement**. Commercial data licences often restrict storage, derived works and display to third parties; legal review is required per provider.

| Category | Provider | Access model | Indicative cost | Key licensing / compliance constraints | Phase |
|---|---|---|---|---|---|
| **LLM** | Anthropic Claude (default) | API key; commercial terms | Usage-based per token; varies by model tier | Zero-retention terms needed for confidential data; region options vary | 2 |
| | Google Gemini, OpenAI | API key | Usage-based per token | As above; must be enabled per org policy | 2 |
| **Web search & fetch** | LLM-provider web search tools (e.g. Anthropic web search) | Server-side tool via LLM API | Per-search fee plus tokens (Anthropic has published ~$10 per 1,000 searches) | Results are citations, not licences to republish full text | 8 |
| | Brave Search API, Tavily, Exa | API key | Usage-based; free developer tiers; paid plans per 1k queries | Per-provider ToS on storage of results. Note: Microsoft retired the Bing Search APIs in 2025. | 8 |
| | Direct page fetch | HTTP via connector service | Infrastructure only | Respect `robots.txt` and site ToS; no paywall circumvention; store snippets plus URL rather than full copies where required | 8 |
| **CRM** | Affinity | REST API (key per user / service) | API access depends on plan tier; check the fund's contract | Fund's own data; OAuth/API key per org; rate limits per plan | 8 |
| | HubSpot | Private app token / OAuth | API included across tiers; rate limits by tier | Fund's own data; scopes least-privilege | 8 |
| | Salesforce (incl. VC-configured orgs) | OAuth (Connected App) | API requires editions with API access; daily call limits | Fund's own data | 8 |
| | Attio, DealCloud (Intapp) | API / OAuth | Plan-dependent; DealCloud is enterprise | Fund's own data | 8+ |
| **Company databases** | Crunchbase | API on Enterprise / API plans | Custom (typically annual enterprise licence) | Attribution; restrictions on bulk storage and redistribution; BYO licence | 8 |
| | PitchBook | API / data feed (enterprise) | Custom; generally high five- to six-figure USD per year | Strict redistribution limits; per-seat/per-entity terms; BYO licence | 8 |
| | Dealroom, Tracxn, CB Insights | Enterprise API | Custom | Similar redistribution limits; BYO licence | 8 |
| | Harmonic, Specter (startup signals) | API subscription | Custom / tiered | Signal data; personal-data obligations for people records | 8+ |
| | Similarweb, Sensor Tower / data.ai (traffic, app data) | Enterprise API | Custom | Display and derived-data restrictions | 8+ |
| **Public registries** | SEC EDGAR (US) | Free public API | Free | Fair-access limit (10 requests/s) and a declared User-Agent required; Form D useful for private raises | 8 |
| | UK Companies House | Free API key | Free | Rate limit (600 requests per 5 minutes); officers/PSC data contains personal data | 8 |
| | India MCA (MCA21) | No general public bulk API; per-document paid views; commercial aggregators (e.g. Tofler, Probe42) offer APIs | Per-document fees (government) / custom (aggregators) | Aggregator licence terms; personal data under DPDP | 8 |
| | OpenCorporates | API | Free for open-data / non-commercial; paid for commercial use | Share-alike terms on free tier; commercial licence needed | 8+ |
| | GLEIF (LEI) | Free API | Free | Open licence (CC0) | 8 |
| | Sanctions / watchlists: OFAC SDN, UK HMT, UN, EU | Free downloads | Free | Must refresh regularly; consolidated commercial lists (e.g. OpenSanctions) need a commercial licence for business use | 8 |
| | Patents / trademarks: USPTO, EPO OPS, WIPO | Free APIs with quotas | Free (registration required for some) | Fair-use quotas | 8+ |
| **Social & developer signals** | LinkedIn | **No general API for profile or company data for this use.** Sign-in-with-LinkedIn gives only minimal consented profile data. Scraping is prohibited by the LinkedIn User Agreement. | n/a | **Do not scrape.** Use founder-provided CVs/profiles, consented OAuth, or licensed people-data vendors under a DPA | 8 (compliant path only) |
| | X (Twitter) API | Paid tiers (Basic / Pro / Enterprise) | Paid monthly tiers, historically from ~$200/month (Basic) to ~$5,000/month (Pro); enterprise custom | Developer agreement limits storage, display and redistribution | 8+ |
| | Reddit Data API | OAuth; commercial use needs an agreement | Free for limited non-commercial; commercial terms custom | Commercial/AI use needs explicit agreement | 8+ |
| | YouTube Data API | API key | Free within a daily quota | Quota-limited | 8+ |
| | GitHub API | Token | Free (5,000 requests/hour authenticated) | Public repository data only unless the company grants access | 8 |
| | Product Hunt, app stores | API / public pages | Free or limited | ToS per platform | 8+ |
| **Document / OCR (optional cloud)** | AWS Textract, Azure Document Intelligence, Google Document AI | API | Per-page pricing | Data-processing terms; region pinning | 3 (optional) |
| **E-signature / data rooms (later)** | DocSend, Datasite, Intralinks, Box, Google Drive, SharePoint | OAuth / API | Varies; some enterprise-only | Fund and company consent; read-only scopes | 8+ |

**Commercial implications:**
- Licensed databases are **the fund's cost**: they configure their own credentials.
- Apex's platform cost drivers are LLM tokens, web search, OCR, storage and compute. These are metered per org so they can be passed through or included in plans.
- Every connector has a feature flag and a "not connected" UI state. **No connector is ever simulated in production** (P2).

---

## 12. Deterministic analytics engines

| Engine | Scope | Notes |
|---|---|---|
| **Metric engine** | Computes KPI definitions from playbooks (ARR, NRR, GRR, CAC payback, burn multiple, Rule of 40, contribution margin, cohort curves) from typed claims and data-room exports | Each output links to the input claims; unit and currency normalisation; FX table with dated rates |
| **Financial model linter** | XLSX structural analysis (hard-codes, broken links, period mismatches, circularity), plus deck vs model vs actuals reconciliation | Produces Findings with cell anchors |
| **Market sizing calculator** | Bottom-up (units × price × penetration) and top-down reconciliation, with sensitivity | Assumptions require citations or a Judgement tag |
| **Valuation engine** | VC method, comparable-multiple ranges, scenario-weighted valuation | Comps input from licensed sources or analyst entry; no fabricated comps |
| **Cap table and dilution engine** | Pre/post-money, option-pool shuffle, SAFE/note conversion, future-round dilution path | Unit tests against worked examples |
| **Returns engine** | Exit waterfall with liquidation preferences (non-participating / participating / caps), proceeds by class, MOIC and IRR by scenario, probability-weighted, **fund-returner threshold** | Property-based tests (e.g. proceeds sum to exit value) |
| **Portfolio impact** | Concentration, reserves usage, mandate limits | Reads fund portfolio data (manual entry or CRM) |

All engines are pure functions with versioned inputs and outputs (`ModelRun`), exhaustive unit tests, and no LLM calls.

---

## 13. Evaluation, quality and observability

### 13.1 Evaluation
- **Datasets:**
  1. **Real, anonymised historical deals** contributed by design-partner funds under agreement, with known IC outcomes and analyst-labelled claims.
  2. **Adversarial synthetic data rooms** with planted contradictions, missing documents, manipulated model cells and prompt-injection text.
  3. **Per-agent unit fixtures.**
- **Metrics:**

  | Metric | Target |
  |---|---|
  | Extraction precision / recall vs labels | Per-field targets |
  | Citation validity (resolvable, correct span) | **100%** |
  | Groundedness (entailment of memo sentences) | Tracked |
  | Contradiction recall on planted conflicts | Tracked |
  | Engine correctness | Exact |
  | Red-team novelty and usefulness | Human-rated |
  | Memo factual-error rate | Human review sample |
  | Cost and latency per run | Tracked |

- **CI gates:**
  - Deterministic unit and integration tests on every PR.
  - A small eval set on every PR that changes prompts, agents or the gateway.
  - The full eval suite nightly and pre-release.
  - Regressions beyond a threshold block merge.
- **Replaces** today's synthetic `evaluation/datasets.py`. Today's traceability metric (`evaluation/metrics.py`) is retained.

### 13.2 Observability
- **Tracing:** OpenTelemetry from request through job, step, LLM call and tool call, with correlation ids on all events.
- **Logging and errors:** structured JSON logs with no document content or personal data; Sentry (or equivalent) for errors.
- **Dashboards:** run success rate, step latency, LLM cost per org/deal, queue depth, connector error rates, budget exhaustion.
- **Product analytics:** reviewer acceptance rate of agent findings. This is a key quality signal.

---

## 14. API and frontend

### 14.1 API
- **`/api/v2`**, OpenAPI-first and resource-oriented. Key resources:
  - `/orgs/me`, `/funds`, `/funds/{id}/mandates`, `/companies`, `/deals`
  - `/deals/{id}/documents`, `/deals/{id}/workstreams`, `/deals/{id}/findings`, `/claims/{id}`, `/evidence/{id}`
  - `/deals/{id}/runs`, `/runs/{id}/events` (SSE), `/runs/{id}/gates/{gate}/approve`
  - `/deals/{id}/models`, `/deals/{id}/memos`, `/memos/{id}/versions`, `/deals/{id}/ic-meetings`
  - `/playbooks`, `/connectors`, `/audit-events`
- **Conventions:** cursor pagination; ETags / optimistic concurrency on editable resources; idempotency keys on run creation; RFC 7807 problem responses.
- **`/api/v1` remains as a compatibility shim** during the strangler migration, mapped onto v2 services. It is removed once the frontend has migrated.

### 14.2 Frontend information architecture (VC-only)
```
Pipeline (table + kanban, saved views, filters by fund/stage/sector/status)
└── Deal workspace
    ├── Overview: recommendation draft, readiness (coverage, integrity gate), key metrics, open critical issues, run status
    ├── Data room: folder tree, versions, request-list status, upload
    ├── Workstreams: one tab per workstream; findings list ⟷ evidence panel (source viewer with highlighted span/cell)
    ├── Model: metrics, valuation scenarios, cap table, returns (editable assumptions with citations)
    ├── Red team: bear case, falsification tests, responses
    ├── Questions: founder questions & DD requests
    ├── Memo: structured editor, citation hovers, linter panel, version diff, export (DOCX/PDF)
    └── IC: meeting, votes, conditions, decision record
Settings: fund & mandates · playbooks · team & roles · deal access · connectors · model policy & budgets · audit log
```
- **Data layer:** an OpenAPI-generated typed client plus TanStack Query hooks, replacing `lib/api.ts`, the three deal providers and polling. There are no mock fallbacks: API failure renders an explicit error state.
- **Session:** cookie-based, with route protection via Next.js middleware.
- **UX standards:**
  - dense, keyboard-navigable data grids
  - WCAG 2.2 AA (enforced via `eslint-plugin-jsx-a11y` + axe in Playwright)
  - light and dark themes
  - every AI-generated element visibly labelled with author (agent/version) and review state
- **Retained:** `components/ui/*`; the `investment-case/*` interaction patterns (assumptions, claim links, conflicts); the override-with-rationale pattern from `workspace/DecisionWorkspace.tsx`.

---

## 15. Migration strategy (strangler pattern)

| Step | Mechanism |
|---|---|
| 1. Stabilise | Fix verified defects and remove fabricated/simulated paths in place (Roadmap Phase 0) |
| 2. Introduce seams | New `app/modules/*` and `platform/*` alongside existing code; existing routes call new services where they overlap |
| 3. Domain migration | Alembic migration creates `organizations`, `deals`, `companies`, etc. Back-fill from `workspaces`/`decisions`/`decision_subjects`. Compatibility views (`decisions` → `deals`) keep v1 endpoints working. RLS enabled table by table, with tests. |
| 4. Replace components | LLM gateway → job runtime → document pipeline → agents → frontend workspace; each behind feature flags, with v1 behaviour preserved until the replacement passes acceptance |
| 5. Retire | Remove v1 endpoints, compatibility views and dead modules once usage reaches zero (tracked by request logs) |

**Reuse mapping:**

| Existing asset | Destination |
|---|---|
| `services/llm_provider.py` retry/backoff | `platform/llm/resilience.py` |
| `services/extraction_service.py` prompt and span verification | Agent A1 prompt v1 + `evidence/span_verifier.py` |
| `services/ingestion_service.py` PDF/text parsing, normalisation | `documents/parsers/pdf.py`, `documents/normalise.py` |
| `services/graph_service.py` edge contracts and trace | `evidence/provenance.py` |
| `reasoning_engine/integrity_policy.py`, `services/integrity_service.py` | `evidence/integrity_gate.py` |
| `reasoning_engine/challenge_engine.py` concept | Agent A12 Red Team |
| `ReasoningRun` checkpoint fields | `WorkflowRun` / `StepRun` |
| `evaluation/metrics.py` traceability | `evals/metrics/traceability.py` |
| `auth/dependencies.py` membership checks + tests | `iam/policy.py` (superseded by RLS + policy matrix) |
| `frontend/components/ui/*`, `investment-case/*` | Retained / re-mounted |

---

## 16. Deployment topology

- **Containers:** `api`, `worker-workflow`, `worker-ingest` (OCR-capable image), `worker-connectors`, `frontend`. Images are non-root and pinned.
- **Managed services:** Postgres 16+ with pgvector (point-in-time recovery, encrypted), S3-compatible object storage, secrets manager, optional Redis (SSE fan-out and caching).
- **Environments:** `dev` (local docker-compose), `staging`, `production`. Configuration via environment variables validated at start-up, with fail-closed defaults (auth on, no demo features) in every non-dev environment.
- **CI/CD:** GitHub Actions with lint, type-check, unit/integration tests, cross-tenant RLS tests, eval gate, container scan, dependency audit, and SBOM. Deployment by tag, with migrations as a gated job.
- **Regions:** single region initially. The architecture permits regional stacks (US/EU/IN) for data residency, with org pinning.

---

## 17. Architecture decision records (summary)

| ADR | Decision | Alternatives rejected | Rationale |
|---|---|---|---|
| ADR-1 | Strangler-pattern replacement of six components | Full rewrite; pure in-place refactor | Keeps working assets and delivery continuity; removes structural blockers (see `SYSTEM_AUDIT.md` §13) |
| ADR-2 | Shared schema + Postgres RLS; dedicated DB as enterprise option | Schema-per-tenant; DB-per-tenant only | Strong isolation with low operational cost; RLS enforces isolation even if app code is wrong |
| ADR-3 | Postgres-backed durable workflow state + job queue first; Temporal as upgrade path | Celery/Redis; Temporal from day one | Fewer moving parts for a small team; transactional with domain data; migrate if workflow complexity demands it |
| ADR-4 | pgvector + Postgres FTS for retrieval | Separate vector DB | Same RLS boundary and transactions; adequate at target scale |
| ADR-5 | One LLM gateway; Claude default; provider-agnostic; IDs in config | Keep Gemini-only; direct SDK calls in agents | Product-owner decision; uniform validation, cost and security controls |
| ADR-6 | Deterministic engines for all numbers; LLMs for judgement | LLM-generated financial analysis | Correctness, auditability, regulator and LP defensibility |
| ADR-7 | Playbooks and mandates as versioned declarative configuration | Sector logic in code/prompts | Sector-agnostic core; fund customisation without deployments |
| ADR-8 | Bring-your-own licence for paid data providers; no cross-tenant pooling | Platform-wide licensed dataset | Licence compliance; cost transparency |
| ADR-9 | httpOnly cookie sessions + CSRF | Bearer tokens in `localStorage` | XSS exposure; revocation |
| ADR-10 | Migrate `Decision` → `Deal` with compatibility views | Parallel new tables without migration | Preserves existing data and endpoints during transition |
| ADR-11 | Modular monolith + scaled workers | Microservices | Team size; operational simplicity; clean extraction path later |
