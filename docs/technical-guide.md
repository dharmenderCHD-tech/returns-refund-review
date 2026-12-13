# Returnwise: Technical Guide for Interviews

This guide describes the application as it exists in the repository. The Mermaid diagrams render on GitHub and in most Markdown viewers that support Mermaid.

## 1. Elevator pitch

Returnwise is a Flask review desk for return and refund requests. It combines order facts with the policy that applied when the order was purchased, evaluates eligibility through deterministic Python rules, retrieves supporting policy clauses, and prepares a response draft. A support representative reviews the recommendation, may edit the response or override the outcome with a reason, and saves an auditable decision.

An optional OpenAI integration helps draft or polish text; it does not decide eligibility. The application does not issue refunds, contact customers, or represent a simulation as a real seller decision.

## 2. System architecture

```mermaid
flowchart LR
    Browser["Browser<br/>Jinja templates + JavaScript"]

    subgraph Web["Flask web application"]
        Routes["Page and JSON routes<br/>validation + CSRF"]
        Review["Review orchestration"]
        Policy["Policy selection<br/>and clause retrieval"]
        Eligibility["Deterministic<br/>eligibility engine"]
        Draft["Draft and response<br/>assessment"]
        Queue["Review queue and<br/>audit services"]
        MCP["Standalone MCP<br/>stdio adapter"]
    end

    subgraph AppDB["Primary application SQLite database"]
        Tables["Orders, policies, clauses,<br/>review requests, events, audits"]
        FTS["SQLite FTS5<br/>policy clause index"]
    end

    OlistRepo["Olist read-only repository"]
    OlistDB[("Optional imported<br/>Olist SQLite database")]
    OpenAI["Optional OpenAI API"]
    Reviewer["Support representative"]

    Browser --> Routes
    Routes --> Review
    Review --> Policy
    Review --> Eligibility
    Review --> Draft
    Review --> Queue
    Policy --> Tables
    Policy --> FTS
    Queue --> Tables
    Review --> OlistRepo
    OlistRepo --> OlistDB
    Draft -. "drafting only, if configured" .-> OpenAI
    MCP --> Policy
    MCP --> Eligibility
    MCP --> Tables
    Reviewer --> Browser
    Reviewer --> Routes
```

### Component responsibilities

| Component | Responsibility |
|---|---|
| Browser UI | Server-rendered Jinja pages, static CSS, and JavaScript for searching, evaluation, review, comparison, and audit history. |
| Flask routes | HTTP boundary: parse and validate requests, enforce CSRF on state-changing methods, call services, and format HTML/JSON/CSV responses. |
| Review service | Builds a review context from an order, policy selection, deterministic decision, relevant clauses, and draft. It handles demo and Olist sources separately. |
| Policy service | Selects an active policy effective on the purchase date and matching region/channel; finds clauses scoped to the policy and product category. |
| Eligibility service | Pure decision logic returning one of `APPROVE`, `REJECT`, `REQUEST_EVIDENCE`, or `MANUAL_REVIEW`, with explanatory reasons. |
| Response service | Produces a deterministic template or optional OpenAI draft; checks generated text for length, contradictory claims, and unsupported numbers. |
| Review/audit services | Persist pending requests, their event history, completed outcomes, reviewer details, and override reasons. |
| SQLAlchemy + SQLite | Stores demo orders, policies, clauses, review requests/events, and review audit records. SQLite FTS5 indexes policy clause text. |
| Olist repository | Reads imported Olist source data through a separate SQLite connection opened in read-only mode. |
| MCP adapter | Exposes typed `get_order`, `search_policy`, and `evaluate_return` tools over shared application services; it is a separate stdio entry point, not an MCP client used by Flask. |

### Code map

- [App factory and schema setup](../app/__init__.py), [configuration](../app/config.py), and [local entry point](../run.py).
- [HTTP pages and evaluation APIs](../app/routes/main.py) and [review submission/history APIs](../app/routes/reviews.py).
- [Review orchestration](../app/services/review_service.py), [policy selection and search](../app/services/policy_service.py), and [deterministic eligibility](../app/services/eligibility_service.py).
- [Drafting and response checks](../app/services/response_service.py), [request lifecycle](../app/services/review_request_service.py), and [audit queries/writes](../app/services/audit_service.py).
- [SQLAlchemy entities](../app/models/entities.py), [read-only Olist repository](../app/repositories/olist_repository.py), and [scenario comparison rules](../app/services/scenario_comparison_service.py).
- [Standalone MCP adapter](../mcp_server.py), [Olist CSV importer](../scripts/import_olist.py), and [demo data seeding](../scripts/seed_demo.py).

The dashboard combines the pending-review queue with audit-derived metrics such as completed/overridden counts, outcome totals, review duration, and period-based volume. Audit History can filter both demo and Olist records and export the selected results as CSV.

## 3. Evaluation and review lifecycle

```mermaid
sequenceDiagram
    actor Rep as Support representative
    participant UI as Browser UI
    participant Route as Flask route
    participant Review as Review service
    participant Policy as Policy service
    participant Rules as Eligibility engine
    participant Draft as Response service
    participant LLM as Optional OpenAI API
    participant DB as Application SQLite

    Rep->>UI: Enter order and customer message
    UI->>Route: POST /api/review + CSRF token
    Route->>Route: Validate payload
    Route->>Review: Build review context
    Review->>DB: Load demo order (or read Olist source)
    Review->>Policy: Select applicable policy
    Policy->>DB: Match policy and retrieve clauses
    Review->>Rules: Evaluate policy against order facts
    Rules-->>Review: Recommendation + reasons
    Review->>Draft: Draft customer response
    opt OpenAI key configured and source is a demo order
        Draft->>LLM: Supplied facts, policy clauses, and safe draft
        LLM-->>Draft: Candidate wording
        Draft->>Draft: Check for contradictions and unsupported numbers
    end
    Review->>DB: Save review request + initial events
    Route-->>UI: Recommendation, reasons, clauses, draft, request ID
    Rep->>UI: Edit response / choose final outcome
    UI->>Route: POST /reviews + CSRF token
    Route->>Route: Validate; require reason for override
    Route->>DB: Save audit record, complete request, append events
    DB-->>Route: Commit transaction
    Route-->>UI: Saved decision + response assessment
```

1. The browser submits an order ID and customer message to `POST /api/review`. The route validates the payload and CSRF token.
2. `build_review` loads either a seeded demo order or an Olist order. For demo orders it selects a real seeded policy; Olist uses a clearly labeled fictional simulation policy.
3. Policy selection and deterministic eligibility run before response drafting. The draft is returned with its source and any warning.
4. The first evaluation is stored as an `awaiting_review` request. The stored request includes order and policy snapshots so a later policy edit does not silently rewrite what the reviewer saw.
5. On `POST /reviews`, the route validates the final outcome and text. If the representative changes the recommended outcome, an override reason is mandatory.
6. The audit record and request completion/events are committed together. The final response is assessed for contradictions, but this assessment is advisory; it is not an identity check or a guarantee that human-edited text is safe.

## 4. Policy selection and deterministic decision rules

Policy matching uses the order's **purchase date**, region, and channel:

1. Candidate policies must be active, effective on the purchase date, and match the region/channel exactly or use `ALL`.
2. The selector ranks exact matches above wildcard matches. If multiple best candidates have equal specificity, it reports a conflict rather than picking arbitrarily.
3. If there is no unique applicable policy, the recommendation is `MANUAL_REVIEW`.
4. When a policy is selected, clause search uses the customer message and product category to query the SQLite FTS5 index. Results are restricted to that policy and category (plus general clauses), ranked with BM25, and capped at six. If the full-text search has no match, the service falls back to the policy/category's clauses.

Eligibility is deterministic and checks in this order:

| Condition | Recommendation |
|---|---|
| No unique policy selected | `MANUAL_REVIEW` |
| Delivery date missing or in the future | `MANUAL_REVIEW` |
| Category is excluded by policy | `REJECT` |
| Category requires evidence and none is recorded | `REQUEST_EVIDENCE` |
| Non-damaged item condition is not `unopened` or `unused` | `REJECT` |
| Days since delivery exceed the return window | `REJECT` |
| Otherwise | `APPROVE` |

The configured return-window boundary is inclusive: a request exactly `return_window_days` after delivery remains in-window; the following day is outside it. A missing delivery date is never replaced with the purchase date. The result is a recommendation, not a financial transaction.

## 5. Data and persistence model

The primary application database contains:

- **Order**: seeded demo order facts used by the normal review desk.
- **Policy / PolicyClause**: versioned region/channel policies, effective dates, return windows, category rules, and human-readable evidence clauses.
- **ReviewRequest**: a pending or completed work item, with order/policy snapshots, recommendation, reasons, draft, scenario metadata, and final reviewer decision.
- **ReviewRequestEvent**: append-style events for request creation, reevaluation, response edits, and completion.
- **AuditRecord**: completed review history for seeded demo orders.
- **OlistAuditRecord**: separate audit history for Olist simulations; it is not joined to the demo `Order` table.
- **policy_clause_fts**: SQLite FTS5 virtual table kept in sync with policy clauses by triggers.

The app factory creates missing tables, applies a few targeted additive SQLite column upgrades, and initializes the FTS5 table and synchronization triggers. Olist source tables live in a different SQLite file. The importer expects the nine CSV files from the Olist archive, stores source values as text, adds lookup indexes, and refuses to overwrite an existing output database. A separate scenario-builder creates a compact test database (up to 100 delivered orders). The repository uses parameterized SQL and opens this file in SQLite read-only mode; the Olist data is optional for the seeded demo workflow.

### Olist simulation boundary

Olist records do not contain seller return policies, purchase channel, item condition, or evidence status. Scenario comparisons cover delivery-date differences, category differences, and return-window boundaries. They use the fictional `SIM-30D` policy derived from the app's sample policy, explicit assumptions, and historical/simulated dates. Missing delivery dates and ambiguous/multiple categories are routed to manual review. The UI marks these results as simulations; they must not be described as actual seller policy decisions.

## 6. HTTP surface

| Route | Purpose |
|---|---|
| `GET /` | Dashboard and pending-review queue. |
| `GET /review-request` | Individual review workspace. |
| `GET /api/orders` | Search seeded demo orders. |
| `GET /api/olist-orders`, `GET /api/olist-customers`, `GET /api/olist-customers/<id>/orders` | Search/select optional Olist source records. |
| `GET /scenario-comparison`, `GET /api/scenario-options` | Render scenarios and return bounded test options. |
| `GET /policies` | Browse policy library. |
| `GET /audit`, `GET /audit/export` | Filter review history or export matching rows as CSV. |
| `POST /api/review` | Evaluate an order and create/update a pending review request. |
| `POST /api/optimize-response` | Optionally polish existing text without changing its meaning. |
| `GET /api/review-requests/<id>` | Reload a saved request and its context. |
| `POST /reviews` | Save the representative's final outcome, response, and audit record. |
| `GET /reviews/<order_id>` | Retrieve per-order history; `source=olist` selects Olist history. |

All state-changing HTTP methods require the session-bound CSRF token in `X-CSRF-Token`. Routes also validate input types and length limits before calling services.

## 7. AI boundary and safety properties

- The Python rules engine owns the recommendation; the language model cannot approve or reject an order.
- OpenAI is optional. Without a configured key, demo reviews use local deterministic templates. API errors or rejected model text fall back to a safe template/original draft.
- Prompts provide order facts, decision reasons, matching policy clauses, and a safe reference draft. Customer text is treated as untrusted content in the system instructions.
- Generated text is checked for contradictory outcome language, claims that a return/refund was already processed, excessive length, and unsupported numeric facts.
- These are application guardrails, not a formal guarantee against prompt injection or all misleading prose. When configured, order/message context is sent to the external model provider; deployments need an appropriate privacy and data-processing review.
- Olist response text is generated locally as a simulation notice; it is not sent to OpenAI through the normal Olist review flow.

## 8. Configuration and running

### Local

```sh
cp .env.example .env
# Set SECRET_KEY. OPENAI_API_KEY is optional.
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
```

The local server listens on port `5010`; the run entry point seeds missing demo data before starting. If a project `.env` file exists, the app reads configuration from it rather than merging it with shell variables.

### Docker Compose

```sh
cp .env.example .env
# Set SECRET_KEY.
docker compose up --build
```

The image uses Python 3.12 slim and installs `requirements.txt`; Compose publishes port `5010`. Compose currently mounts the named `returns_data` volume at `/app/instance`, but its default `DATABASE_URL` is `/app/data/olist.sqlite3`. Those paths do not overlap, so the named volume does not persist the primary database unless the deployment aligns the database URL or volume mount. The Olist database path is configured independently.

### MCP

`python mcp_server.py` starts the standalone stdio server after dependencies are installed and demo data is seeded. Its three typed tools call the same order, policy, and eligibility services; they do not expose arbitrary SQL execution.

## 9. Security and current limitations

- Session cookies are HTTP-only and `SameSite=Lax`; secure cookies can be enabled with `SESSION_COOKIE_SECURE=true`.
- State-changing browser requests require CSRF protection. SQLite/SQLAlchemy access uses bound parameters for query values; the Olist store is read-only.
- There is **no authentication or authorization** in this MVP. Reviewer names are self-entered and are not identity assertions. Do not expose it as a real customer-support system without trusted authentication, authorization, rate limiting, secure production hosting, and operational monitoring.
- `run.py` disables Flask debug mode, but uses Flask's development server. Production should use a production WSGI server behind HTTPS.
- SQLite is suitable for the demo and local workflows; concurrent production workloads, backups, retention, migrations, and multi-instance deployment need a deliberate database strategy.
- The default application has no automated refund execution, customer messaging, or guarantee that the recommendation matches an external retailer's real policy.

## 10. Tests and quality checks

```sh
python -m pytest -q
python -m scripts.evaluate_dataset
python -m scripts.evaluate_olist_scenarios
```

The CI workflow installs requirements under Python 3.12, runs the test suite, and runs the synthetic evaluation dataset. The Olist evaluation is a separate script because its source database must be imported/generated locally.

## 11. Interview talk track and follow-up questions

### 30-second version

> I built Returnwise, a Flask application that helps a support representative review return requests. It selects a versioned policy from order facts, applies deterministic eligibility rules, retrieves relevant clauses with SQLite FTS5, and drafts a response. An optional LLM can improve wording but cannot change the decision. A human makes the final call, overrides require a reason, and the workflow records an audit trail. I also added an isolated, read-only Olist dataset path for clearly labeled scenario simulations.

### Likely follow-ups

**Why keep eligibility deterministic instead of asking the LLM?**  
Return eligibility is a policy decision that should be explainable, repeatable, testable, and stable when model outputs vary. The model's role is limited to wording after the decision is fixed.

**How do you handle policy changes over time?**  
Policies are versioned and effective-dated. Selection uses the order's purchase date, and the pending request stores a snapshot of the order and selected policy context so later edits do not rewrite the review basis.

**How do you prevent a broad or ambiguous policy match?**  
Exact region/channel matches outrank `ALL`; equally specific matches become an explicit conflict and route to manual review.

**How do you make a review auditable?**  
The app preserves the deterministic recommendation and reasons separately from the reviewer's final outcome, requires an override reason when those differ, stores the final text, and links request events to the audit record.

**What does the AI add, and what are its limits?**  
It can draft or polish language using supplied facts and clauses. Output checks catch several common contradictions and unsupported numbers, but they are heuristic. The reviewer remains responsible for the final response.

**What would you improve before production?**  
Add trusted authentication/authorization, align Docker persistence, move to a production WSGI deployment and a managed relational database, add robust migrations and observability, and define privacy/retention controls for any data sent to an LLM.
