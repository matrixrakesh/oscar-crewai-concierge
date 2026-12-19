# 🛍️ Oscar Autonomous Commerce Crew (`oscar-crewai-concierge`)

**Full-stack autonomous e-commerce concierge & OMS operations platform built on Django Oscar 4.2, CrewAI 1.15, and Google Gemini.**  
Equips specialized agents with deterministic ORM, multi-warehouse pincode routing, Shiprocket-compatible AWB tracking, automated supplier PO drafting, and tool-enforced HITL escalation guardrails—complete with a storefront chat widget, Sandbox Payment Gateway, Docker/PostgreSQL+Redis deployment path, `pytest` suite, and GitHub Actions CI.

> **Sandbox Notice:** Default seeded credentials (`admin@example.com` / `admin`, `shopper@example.com` / `shopper123`) and SQLite WAL mode are strictly for local demos. Use `docker-compose.yml` (PostgreSQL 15 + Redis 7 + Gunicorn), set `DJANGO_DEBUG=false`, and supply a strong `DJANGO_SECRET_KEY` and `OPS_AUDIT_TOKEN` outside local dev.

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    Shopper(["Shopper / Storefront Widget"]) -->|"POST /concierge/chat/"| Router["Fast Intent Router (classify_intent)"]
    Manager(["Staff / Cron"]) -->|"POST /concierge/run-stock-audit/ (Auth or X-Ops-Token)"| OpsAgent["Inventory_Operations_Specialist (isolated)"]

    Router -->|"Catalog / Pincode / Cart"| CatAgent["Catalog_Specialist"]
    Router -->|"Order / AWB / Returns"| SupAgent["Support_Specialist"]
    Router -->|"Pricing / Credit / Complaints"| RetAgent["Retention_Specialist"]

    CatAgent -->|"@tool"| T1["search_oscar_catalog / check_regional_warehouse_stock / add_item_to_basket"]
    SupAgent -->|"@tool"| T2["check_order_status / track_courier_awb / schedule_reverse_pickup"]
    RetAgent -->|"@tool"| T3["generate_recovery_voucher / issue_store_credit"]
    SupAgent & RetAgent -->|"Tool-layer Guardrail (> ₹2,500 / ~$30 / Angry)"| T4["escalate_to_human_manager"]
    OpsAgent -->|"@tool (or direct_tool fallback)"| T5["audit_regional_stock_and_draft_po"]

    T1 & T2 & T3 & T4 & T5 -->|"Django ORM & Signals"| DB[("SQLite WAL (local) / PostgreSQL 15 (Docker)")]
```

Notice the **explicit split**:
- `/concierge/chat/` runs a **1–3 agent intent-routed crew** (`classify_intent()` skips unrelated specialists—e.g. a pure product/pincode question runs only `Catalog_Specialist`, cutting latency and token cost by up to 3×).
- `/concierge/run-stock-audit/` isolates **`Inventory_Operations_Specialist`** and automatically falls back to **`direct_tool` mode** when no LLM key is configured.

---

## ✨ Key Modules & Capabilities

1. **Multi-Warehouse Pincode Routing (`Catalog_Specialist`):** Maps pincodes across **North India (`North_India_Hub_Ludhiana`, `1`/`2`)**, **West India (`West_India_Hub_Mumbai`, `3`/`4`)**, and **South India (`South_India_Hub_Bengaluru`, `5`/`6`)** via Oscar `Partner` + `StockRecord`, returning local (`1–2 days`) vs. inter-warehouse transfer (`4–6 days`) ETAs and adding in-stock items directly to the shopper's active basket.
2. **Storefront UI, Widget, Headless API & Sandbox Checkout (`Retention_Specialist`):**
   - Custom **wide (`1480px`) charcoal / warm-stone / berry-plum storefront theme** with a compact SVG logo header, inline mini-basket, and 3-column **department mega-menu** (`templates/oscar/layout.html`, `partials/brand.html`, `partials/mini_basket.html`, `partials/nav_primary.html`) linking directly to regional dispatch checks and **Track Order** in chat.
   - Floating bottom-right chat widget (`templates/oscar/partials/concierge_widget.html`) with CSRF token handling, `X-Request-ID` tracing, per-IP/session rate limiting, and **live AJAX `.basket-mini` / `/basket/` refresh**.
   - Integrates **`django-oscar-api`** (`/api/`) and **`django-oscar-accounts`** (`/dashboard/accounts/`).
   - Forked **`apps/checkout`** replaces Oscar's placeholder payment step with **Sandbox Test Card / UPI (Instant Approval)** and **Store Credit (`oscar_accounts`)**.
3. **Hybrid Shiprocket & Mock Courier OMS (`Support_Specialist`):** `logistics.ShipmentTracking` auto-assigns courier AWBs (`Delhivery Surface`, `BlueDart Air`, `XpressBees`) on order creation via `post_save`, calls live Shiprocket APIs if configured (mock fallback on missing creds or errors), and schedules reverse-pickup AWBs for `Delivered` orders.
4. **Automated Restock & PO Drafting (`Inventory_Operations_Specialist`):** `operations.PurchaseOrderDraft` audits low-stock SKUs across all 3 hubs with deduplication against open POs and drafts supplier restock emails with one-click Admin approval actions.
5. **Deterministic HITL Escalation Guardrails:** Enforced inside **`tools.py`** (not just prompts!) using raw request message `contextvars`, blocking `issue_store_credit` and `schedule_reverse_pickup` for amounts **> ₹2,500 INR (~$30 USD)** or angry/complaint/legal-threat messages, and logging `operations.EscalationTicket` (`ESC-101`+).

---

## 📡 API Contracts & Failure Modes

| Endpoint | Method & Auth | Request | Success Response | Failure Modes |
| :--- | :--- | :--- | :--- | :--- |
| `/concierge/chat/` | `POST` (CSRF, rate-limited `20/min`) | `{"message": "..."}` (≤1500 chars) | `200` `{"reply", "request_id", "intents", "basket_id", "basket_lines"}` + `X-Request-ID` | `400` missing/long msg or missing LLM key (`needs_api_key: true`); `429` rate limit; `504` LLM timeout |
| `/concierge/chat/` | `GET` (Public) | — | `200` `{"status": "ok", "llm_configured", "basket_lines"}` | — |
| `/concierge/run-stock-audit/` | `GET` (`is_staff` or `X-Ops-Token`) | `?threshold=10` | `200` read-only `{"mode": "read_only_preview", "low_stock_records_found", "pending_po_drafts"}` | `403` unauthenticated; `400` invalid `threshold` |
| `/concierge/run-stock-audit/` | `POST` (`is_staff` or `X-Ops-Token`) | `{"threshold": 10}` | `200` `{"mode": "crewai_agent" \| "direct_tool", "drafted_count", "skipped_existing_open_pos", ...}` | `403` unauthenticated; `400` invalid JSON/threshold |

**External / Policy Failure Behavior:**
- **Shiprocket 4xx/5xx or timeout:** `logistics/services.py` falls back cleanly to local DB tracking / mock reverse AWB (`integration_mode: "mock_fallback"`).
- **> ₹2,500 / ~$30 USD or angry/legal-threat text:** Tool returns `{"blocked_by_guardrail": true, "required_action": "escalate_to_human_manager"}` without mutating DB balances or shipment state.

---

## 🚀 Quick Start (Local Sandbox)

### 1. Environment & Dependencies

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

### 2. Initialize & Seed Database

```bash
python oscar-store/manage.py migrate
python oscar-store/manage.py oscar_populate_countries --initial-only
python oscar-store/seed_sandbox.py        # 2 users, 8 products, range, 3 orders (#100001–#100003)
python oscar-store/manage.py rebuild_index --noinput
python oscar-store/manage.py seed_warehouses  # 3 regional Indian hubs + 24 StockRecords
python oscar-store/manage.py seed_shipments   # Adds #100004–#100005 + 5 AWB records (#100001–#100005)
```

### 3. Configure `.env`

```bash
cp .env.example .env
```

- **Required (default Gemini provider):** set `GEMINI_API_KEY` (with `CREWAI_MODEL=gemini/gemini-2.5-flash`).
- **Optional alternative providers:** `has_llm_credentials()` checks `GEMINI_API_KEY` → `GOOGLE_API_KEY` → `OPENAI_API_KEY` (or `OLLAMA_API_BASE` when `CREWAI_MODEL=ollama/...`).
- **Optional integrations & controls:** `SHIPROCKET_EMAIL` / `SHIPROCKET_PASSWORD`, `OPS_AUDIT_TOKEN`, `CREWAI_VERBOSE=false`, `CREWAI_TIMEOUT=45`, `CONCIERGE_RATE_LIMIT_PER_MIN=20`.

### 4. Run Server & Verify

```bash
python oscar-store/manage.py runserver 0.0.0.0:8000
```

| Service | URL |
| :--- | :--- |
| **Storefront + AI Concierge Widget** | http://127.0.0.1:8000/catalogue/ |
| **Oscar Dashboard (`admin@example.com` / `admin`)** | http://127.0.0.1:8000/dashboard/ |
| **Regional Warehouse Partners** | http://127.0.0.1:8000/dashboard/partners/ |
| **Store Credits Dashboard (`oscar_accounts`)** | http://127.0.0.1:8000/dashboard/accounts/ |
| **Headless REST API (`django-oscar-api`)** | http://127.0.0.1:8000/api/ |
| **Django Admin — Shipments & AWBs** | http://127.0.0.1:8000/admin/logistics/shipmenttracking/ |
| **Django Admin — PO Drafts** | http://127.0.0.1:8000/admin/operations/purchaseorderdraft/ |
| **Django Admin — Escalation Tickets** | http://127.0.0.1:8000/admin/operations/escalationticket/ |

---

## 🐳 Production-Style Stack (PostgreSQL + Redis + Gunicorn)

```bash
cp .env.example .env  # Add GEMINI_API_KEY, DJANGO_SECRET_KEY, OPS_AUDIT_TOKEN
docker compose up --build
```

`settings.py` automatically switches from SQLite WAL / `LocMemCache` to PostgreSQL / Redis whenever `DATABASE_URL` and `REDIS_URL` are set.

---

## ✅ Verification Commands (Zero LLM Credits)

```bash
ruff check concierge_crew oscar-store tests
python oscar-store/manage.py check
pytest
```

All tests mock `crew.kickoff()` or run deterministic ORM/guardrail/view integration tests inside rolled-back Django test transactions. GitHub Actions CI runs these on every push and PR (`.github/workflows/ci.yml`).

---

## 🧠 Architecture Decisions & Known Trade-offs

- **Intent-routed Crew vs. fixed 3-agent pipeline:** `classify_intent()` selects only the specialist agent(s) relevant to each message, cutting unnecessary LLM calls and latency while preserving multi-intent collaboration when needed.
- **Tool-layer vs. prompt-layer guardrails:** Unstructured shopper input is wrapped in `<user_message>` tags *and* validated deterministically inside `tools.py` via `contextvars` so prompt injections cannot bypass the ₹2,500 cap or sentiment escalations.
- **Duplicate PO & order-number collision safety:** `audit_regional_stock_and_draft_po()` skips `(warehouse_partner, product)` pairs that already have a `Pending Approval` draft; `apps/checkout/views.py` overrides `generate_order_number()` to avoid collisions with seeded orders `#100001`–`#100005`.
- **Known Trade-offs:**
  1. CrewAI 1.15 monkey-patches `warnings.warn` without Django 6.1's `skip_file_prefixes` kwarg, so `crew.py` initializes `django.setup()` before importing `crewai`.
  2. `oscar_store/compat.py` guards `oscar_accounts.Account._balance()` before first insert on Django 6.1 (covered by `tests/test_guardrails_and_tools.py`).
  3. `/concierge/chat/` executes synchronously; for high concurrency in a multi-tenant SaaS deployment, move crew execution behind Celery/RQ with WebSocket or polling status endpoints and tenant-scoped credentials.

---

## 📂 Project Structure

```text
oscar-crewai-concierge/
├── .github/workflows/ci.yml      # Ruff lint + Django check/migrate + pytest
├── Dockerfile & docker-compose.yml  # Gunicorn + PostgreSQL 15 + Redis 7 stack
├── pyproject.toml                # Ruff & pytest configuration
├── requirements.txt / requirements-dev.txt
├── oscar-store/
│   ├── manage.py
│   ├── seed_sandbox.py           # Users, 8 products, range, 3 orders (#100001–#100003)
│   ├── apps/checkout/            # Forked checkout (Sandbox Card/UPI + Store Credit)
│   ├── oscar_store/              # settings, urls, compat shim, concierge_views, seed_warehouses
│   ├── logistics/                # ShipmentTracking, auto-AWB signal, Shiprocket + seed_shipments
│   ├── operations/               # PurchaseOrderDraft & EscalationTicket + admin actions
│   └── templates/oscar/          # base, wide themed layout, mega-menu/logo/mini-basket, checkout, widget
├── concierge_crew/
│   ├── tools.py                  # 9 CrewAI @tool wrappers + deterministic HITL guardrails
│   └── crew.py                   # Intent router, context-aware crew, isolated Ops audit runner
├── tests/                        # Zero-credit pytest suite (crew, guardrails, tools, views)
└── .env.example / LICENSE / README.md
```

## 📄 License

Open-source under the [MIT License](LICENSE).
