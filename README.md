# Returnwise — Returns & Refund Review

A small Flask application for support representatives to test scenario comparisons against imported Olist orders, review synthetic demo orders, apply deterministic eligibility rules, and record a human review decision.

For an interview-ready architecture walkthrough, request lifecycle, and design discussion, see the [Technical Guide](docs/technical-guide.md).

## Architecture

```text
Browser (Jinja2, Bootstrap, vanilla JS)
        │ CSRF-protected JSON
Flask routes ── Review service ── Order / policy / eligibility / drafting / audit services
        │                                  │
        └────────────────────────── SQLAlchemy + SQLite / FTS5

Standalone MCP server ────────────────────┘ shared services (no arbitrary SQL tools)
```

- Flask routes handle validation and HTTP responses; business rules live in `app/services`.
- SQLAlchemy models and repositories persist orders, versioned policies, policy clauses, and review audit records.
- SQLite FTS5 retrieves clauses after policy/region/channel/category filters are applied.
- The eligibility engine is deterministic. The LLM only drafts and polishes text after the decision; missing credentials, API errors, or contradictory output preserve a safe draft.
- Flask calls the shared Python services directly. It does **not** act as an MCP client; `mcp_server.py` is a separately runnable adapter over those same services.
- The review desk supports seeded synthetic orders and historical records from the optional imported Olist dataset. Olist reviews use the clearly labeled fictional SIM-30D policy and assumptions; they are simulations, not actual seller policy decisions. Olist source records remain read-only.

## Start with Docker

Requirements: Docker Engine/Desktop with Compose.

```sh
cp .env.example .env
# Set SECRET_KEY to a long random value. OPENAI_API_KEY is optional.
docker compose up --build
```

Open [http://localhost:5010](http://localhost:5010). The compose file mounts the `returns_data` volume at `/app/instance`, while its default `DATABASE_URL` points to `/app/data/olist.sqlite3`; align these paths if the primary app database must persist across container recreation. The curated Olist scenario database is configured separately and remains read-only. The compose service seeds demo records on startup only when the order table is empty. For a local-only demo, configure `DATABASE_URL` to a local SQLite path and run:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python run.py
```

The local `run.py` entrypoint seeds any missing demo policies and orders before starting the server. You can also run `python -m scripts.seed_demo` separately; it fills missing seed records without duplicating existing ones.

When the project-root `.env` file exists, the app reads configuration exclusively from that file; it does not merge in local shell variables. Docker Compose reads the host `.env` and passes its configured values into the container, where no project `.env` file is included.

Example orders:

| Order | Expected outcome on 2026-12-03 |
|---|---|
| `DEMO-1001` | `APPROVE` |
| `DEMO-1002` | `REQUEST_EVIDENCE` |
| `DEMO-1003` | `REJECT` (excluded digital category) |
| `DEMO-1004` | `MANUAL_REVIEW` (no delivery date) |

With no `OPENAI_API_KEY`, the app uses deterministic response templates. The application never reports that a refund was processed.

## Deterministic policy rules

1. A policy must be active and effective on the order's purchase date, and match the order's region and channel. Exact region/channel matches outrank `ALL`; multiple equally specific matches are a conflict and lead to manual review.
2. No matching policy also leads to manual review.
3. Missing/future delivery dates lead to manual review. Purchase date is never substituted for delivery date.
4. Excluded categories are rejected. Categories requiring evidence return `REQUEST_EVIDENCE` until evidence is recorded.
5. Otherwise, requests on or before the final return-window day are within the window; the following day is outside it. Eligible item conditions are `unopened` and `unused` (damaged-category evidence is handled separately).

## Review workflow and history

Evaluating an order creates a persistent request in the Dashboard review queue. The request keeps the order and policy snapshot used for its deterministic recommendation, cited clauses, draft response, and evaluation date. Reviewers can edit the response and record a final decision; changing the recommendation requires an override reason. Saving records the audit entry and request events together, then removes the request from the pending queue.

Dashboard metrics and charts are derived from saved audit records and request timestamps. Review duration is shown only when completed requests provide enough real timing data. Audit History supports search, date-range, reviewer, and decision filters, and exports the matching records as CSV.

For an existing local database, apply the additive review-workflow schema update with:

```sh
python -m scripts.migrate_review_workflow
```

The app also creates missing tables at startup. The migration preserves existing Olist source tables and rows.

## Tests and deterministic evaluation

```sh
python -m pytest -q
python -m scripts.evaluate_dataset
python -m scripts.evaluate_olist_scenarios
```

The evaluation script reports decision accuracy against `data/evaluation.json`; it is a small synthetic smoke/evaluation set, not a statistical model-quality claim.
The Olist scenario evaluation uses a separate labeled set to grade simulated decisions, base/simulation policy-version selection, and draft consistency.

## Importing the Olist CSV dataset

The optional importer loads the nine Olist CSV files from the ZIP archive into a separate SQLite database at `instance/olist.sqlite3`. It preserves source columns and values as text, so identifiers such as ZIP prefixes are not converted to numbers. It does not change the app's demo orders or create return policies.

The Review Request page lists anonymized Olist customer IDs with available city/state details; selecting one shows only that customer's delivered orders and scopes scenario cases to that customer. Paired comparisons use the same test message on both orders and show the facts and outcomes side by side. Up to 10 test cases are offered at a time. Olist does not contain customer names, purchase channel, item condition, or return policies. Results use the fictional `SIM-30D` policy derived from the app's `2025.1` sample policy; the category test treats `cool_stuff` as excluded only for this simulation. No external seller policy is presented as an Olist rule. Results are hypothetical and stored in a separate audit table from demo-order reviews.

From the project root, run:

```sh
python -m scripts.import_olist /path/to/archive.zip
```

For scenario testing, create a compact database from that source:

```sh
python -m scripts.create_olist_scenario_db
```

This writes `instance/olist_customer_scenarios.sqlite3` with at most 100 delivered order rows. It retains the related customer, item, product, and category-translation rows used by the app. It includes a real repeat-customer group for same-customer delivery-date and category comparisons, plus records for the return-window boundary, missing delivery dates, and missing or multiple categories. The original imported database remains unchanged. The app automatically prefers this customer-focused database, then the earlier `olist_scenarios.sqlite3`, then `olist.sqlite3`. Set `OLIST_DATABASE_PATH` to override the defaults.

The importer refuses to overwrite an existing output database. To choose another location, pass `--database /path/to/olist.sqlite3`.

You can query the imported tables from Python using the standard-library `sqlite3` module:

```python
import sqlite3

with sqlite3.connect("instance/olist.sqlite3") as connection:
    statuses = connection.execute(
        "SELECT order_status, COUNT(*) "
        "FROM olist_orders_dataset GROUP BY order_status"
    ).fetchall()
    print(statuses)
```

To join the source orders to their items and product categories, use `olist_orders_dataset`, `olist_order_items_dataset`, and `olist_products_dataset`. The imported Olist tables and the app's `Order` and `Policy` tables remain distinct. With `DATABASE_URL=sqlite:///olist.sqlite3`, the app's own tables are stored alongside the imported tables in that SQLite file; the Review Request scenario selector reads Olist source facts through a dedicated read-only repository and does not copy or update those source rows.

## Scenario comparison

The top navigation provides Dashboard, Review Request, Scenario Comparison, Policy Library, and Audit History. The dedicated Scenario Comparison page presents Delivery Date Comparison, Product Category Comparison, and Return Window Boundary; the previous `/scenarios` URL redirects to `/scenario-comparison` and preserves a valid scenario selection. Review Request remains focused on evaluating an individual order and reviewing its recommendation.

Scenario options are computed from delivered Olist orders through the existing read-only repository, capped at 10 per scenario, and include the evaluated outcome and simulated request date. Delivery Date Comparison contains only orders with recorded delivery dates. With all customers selected, Return Window Boundary contains seven options with delivery dates (including the eligible-day/first-day-outside pair) and three delivered orders with missing delivery dates; a selected customer's list is limited to that customer's actual records and can contain fewer options. Selecting an option runs the review with that same date and records the scenario and date with its audit entry. Olist source rows are never updated. Saved drafts are graded against the deterministic policy recommendation and the assessment is visible in the review response and audit history.

Olist records purchase and delivery timestamps, but no purchase channel, item condition, or actual return policy. Scenario results use actual source dates and the separate fictional 30-day profile (`SIM-30D`), with item condition assumed unused. To make category comparison testable against real Olist rows, the category scenario alone treats the existing `cool_stuff` category as excluded under the fictional test policy. This is an explicit simulation assumption, not an Olist or seller policy. Delivered orders with missing delivery dates and missing or multiple categories remain available as manual-review edge cases.

## MCP server

After installing dependencies and seeding the database (`python -m scripts.seed_demo`), run:

```sh
python mcp_server.py
```

The stdio MCP server exposes typed `get_order`, `search_policy`, and `evaluate_return` tools. They call the same order, policy, and deterministic eligibility services used by the web app. MCP tools do not accept or execute arbitrary SQL.

## Configuration and security limits

- `SECRET_KEY`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `DATABASE_URL`, `OLIST_DATABASE_PATH`, and `SESSION_COOKIE_SECURE` are read from the project `.env` file for local runs. `.env` is ignored by Git.
- All state-changing web requests require a session-bound CSRF token. User inputs have length/type checks and persistence uses SQLAlchemy/parameterized SQL.
- Debug mode is disabled by `run.py`. The included Flask development server is for this MVP/demo; deploy behind a production WSGI server and HTTPS reverse proxy before real use.
- There is no authentication or role-based authorization in this MVP. The reviewer name is self-entered and is not an identity assertion. Add trusted authentication/authorization, rate limiting, secure secret management, and operational logging before deployment to real support workflows.
- The response is a draft only; the UI explicitly states that it is not sent to a customer. A human reviewer must record the decision and final text.
- SQLite FTS5 must be available in the SQLite library used by the Python runtime; the Docker Python image includes SQLite with FTS5 support.
