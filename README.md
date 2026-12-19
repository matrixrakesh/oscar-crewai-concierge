# 🛍️ Oscar Autonomous Commerce Crew (`oscar-crewai-concierge`)

An end-to-end, multi-agent e-commerce concierge and supply-chain operations system built on **Django Oscar 4.2**, **CrewAI**, and **LangChain**.

Rather than acting as a static FAQ chatbot, this platform equips specialized AI agents with custom ORM and logistics tools—enabling **multi-warehouse pincode routing**, **dynamic cart recovery**, **Shiprocket-compatible AWB tracking**, **automated supplier purchase orders**, and **human-in-the-loop (HITL) escalation guardrails**.

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    Shopper(["Shopper / Storefront Chat Widget"]) -->|"POST /concierge/chat/"| Crew["CrewAI Sequential Crew"]
    Manager(["Store Manager / Admin"]) -->|"GET or POST /concierge/run-stock-audit/"| OpsAgent["Inventory_Operations_Specialist"]

    Crew -->|"Catalog, Pincodes & Cart"| CatAgent["Catalog_Specialist"]
    Crew -->|"WISMO, Returns & Escalations"| SupAgent["Support_Specialist"]
    Crew -->|"Vouchers, Credit & Escalations"| RetAgent["Retention_Specialist"]

    CatAgent -->|"@tool"| T1["search_oscar_catalog / check_regional_warehouse_stock / add_item_to_basket"]
    SupAgent -->|"@tool"| T2["check_order_status / track_courier_awb / schedule_reverse_pickup"]
    RetAgent -->|"@tool"| T3["generate_recovery_voucher / issue_store_credit"]
    SupAgent & RetAgent -->|"Guardrail > ₹2,500 (~$30) or Angry"| T4["escalate_to_human_manager"]
    OpsAgent -->|"@tool"| T5["audit_regional_stock_and_draft_po"]

    T1 & T2 & T3 & T4 & T5 -->|"Django ORM & Signals"| DB[("Django Oscar + Logistics + Operations DB")]
```

---

## ✨ Key Modules & Capabilities

### 1. Multi-Warehouse Pincode Routing (`Catalog_Specialist`)
- Maps customer pincodes across **North India (`North_India_Hub_Ludhiana`, `1`/`2`)**, **West India (`West_India_Hub_Mumbai`, `3`/`4`)**, and **South India (`South_India_Hub_Bengaluru`, `5`/`6`)** using Oscar's native `Partner` and `StockRecord` models.
- Calculates local fulfillment (`1–2 days from <City> Hub`) vs. inter-warehouse transfer ETAs (`4–6 days inter-warehouse transfer from <Alt City> Hub`) in real time.
- Searches the live catalog (`search_oscar_catalog`) and adds in-stock items directly to the shopper's active Oscar basket (`add_item_to_basket`).

### 2. Storefront Chat Widget, Headless API & Store Credit (`Retention_Specialist`)
- Floating bottom-right chat widget injected across every storefront page via `templates/oscar/base.html` and `templates/oscar/partials/concierge_widget.html` (vanilla JS/CSS with CSRF protection and **live AJAX mini-basket / `/basket/` refresh** whenever items are added through chat).
- Integrates **`django-oscar-api`** (`/api/`) and **`django-oscar-accounts`** (`/dashboard/accounts/`) so agents can create single-use recovery vouchers (`generate_recovery_voucher`) or issue/top up store-credit accounts (`issue_store_credit`).
- **Sandbox Payment Gateway (`apps/checkout`):** Replaces Oscar's placeholder payment step with pre-filled **Sandbox Test Card / UPI (Instant Approval)** and **Store Credit (`oscar_accounts`)** checkout options, recording real `SourceType` / `Source` payment entries and triggering auto-AWB assignment.

### 3. Hybrid Shiprocket & Mock Courier OMS (`Support_Specialist`)
- Dedicated `logistics` app with `ShipmentTracking` (`OneToOneField` to `order.Order`).
- Automatically assigns courier AWB numbers (`Delhivery Surface`, `BlueDart Air`, `XpressBees`) upon new order placement via a Django `post_save` signal.
- Calls live Shiprocket APIs when `SHIPROCKET_EMAIL` and `SHIPROCKET_PASSWORD` are set in `.env`, or falls back seamlessly to a built-in multi-city courier simulator.
- Supports eligibility-checked reverse-pickup AWB generation (`schedule_reverse_pickup`) for `Delivered` orders.

### 4. Automated Restock & Supplier PO Drafting (`Inventory_Operations_Specialist`)
- Dedicated `operations` app with `PurchaseOrderDraft` and `EscalationTicket` models.
- Audits `StockRecord` thresholds across all three Indian fulfillment hubs via `/concierge/run-stock-audit/?threshold=10` (avoiding duplicate open POs).
- Drafts professional supplier restock emails for one-click **Approve & Send Purchase Order** / **Reject Purchase Order** actions in Django Admin.

### 5. Human-in-the-Loop (HITL) Escalation Guardrails
- Shared guardrails block `issue_store_credit` and `schedule_reverse_pickup` automatically when:
  - Requested amount exceeds **₹2,500 INR** (or **\$30 USD** equivalent), **or**
  - The shopper message expresses anger, formal complaints, or legal threats.
- Creates structured `EscalationTicket` records (`ESC-101`+) in Django Admin with a **Mark Escalation Resolved** action.

---

## 📂 Project Structure

```text
oscar-crewai-concierge/
├── oscar-store/
│   ├── manage.py
│   ├── seed_sandbox.py           # Idempotent seeder (users, 8 products, range, 3 orders)
│   ├── apps/
│   │   └── checkout/             # Forked Oscar checkout app (Sandbox Card/UPI + Store Credit gateway)
│   ├── oscar_store/
│   │   ├── settings.py           # Oscar 4.2, Whoosh, DRF, oscar-api, oscar-accounts, SQLite WAL timeout
│   │   ├── urls.py               # /api/, /dashboard/accounts/, /concierge/*
│   │   ├── compat.py             # Django 6.1 compatibility patch for oscar-accounts 3.0
│   │   ├── concierge_views.py    # /concierge/chat/ and /concierge/run-stock-audit/ (non_atomic_requests)
│   │   └── management/commands/
│   │       └── seed_warehouses.py
│   ├── logistics/                # ShipmentTracking model, auto-AWB signal, Shiprocket service
│   │   └── management/commands/
│   │       └── seed_shipments.py
│   ├── operations/               # PurchaseOrderDraft & EscalationTicket models + admin actions
│   └── templates/oscar/
│       ├── base.html             # Extended base template injecting the floating widget
│       ├── checkout/             # payment_details.html & preview.html for Sandbox Gateway
│       └── partials/
│           └── concierge_widget.html
├── concierge_crew/
│   ├── __init__.py
│   ├── tools.py                  # CrewAI @tool wrappers (ORM, Warehouses, AWB, PO, HITL)
│   └── crew.py                   # 4 CrewAI agent roles, guardrails, sequential crew & audit runner
├── .env.example                  # Environment template (LLM keys + optional Shiprocket keys)
├── requirements.txt              # Python dependencies
├── LICENSE
└── README.md
```

---

## 🚀 Quick Start

### 1. Set Up Virtual Environment & Install Dependencies

```bash
cd oscar-crewai-concierge
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Initialize Database & Seed Sandbox Data

```bash
python oscar-store/manage.py migrate
python oscar-store/manage.py oscar_populate_countries --initial-only
python oscar-store/seed_sandbox.py
python oscar-store/manage.py rebuild_index --noinput
python oscar-store/manage.py seed_warehouses
python oscar-store/manage.py seed_shipments
```

**Seeded accounts:**
- **Admin / Dashboard:** `admin@example.com` / `admin`
- **Sample Shopper:** `shopper@example.com` / `shopper123`

**Seeded sample orders & AWBs:**
- `#100001` → `SR104829101IN` (`XpressBees`, `Manifested`)
- `#100002` → `SR104829102IN` (`BlueDart Air`, `In Transit`)
- `#100003` → `SR104829103IN` (`Delhivery Surface`, `Delivered`)
- `#100004` → `SR104829104IN` (`Delhivery Surface`, `In Transit`)
- `#100005` → `SR104829105IN` (`BlueDart Air`, `Delivered` — ready for return testing)

### 3. Configure Environment Variables

```bash
cp .env.example .env
```

```env
CREWAI_MODEL=gemini/gemini-2.5-flash
GEMINI_API_KEY=your_gemini_api_key_here
# Or OpenAI: CREWAI_MODEL=openai/gpt-4o-mini + OPENAI_API_KEY=...
# Or Ollama: CREWAI_MODEL=ollama/llama3.2 + OLLAMA_API_BASE=http://localhost:11434

# Optional: live Shiprocket courier API (mock fallback used if blank)
SHIPROCKET_EMAIL=
SHIPROCKET_PASSWORD=
```

### 4. Run the Server & Endpoints

```bash
python oscar-store/manage.py runserver 0.0.0.0:8000
```

| Service | URL |
| :--- | :--- |
| **Storefront + Floating AI Concierge** | http://127.0.0.1:8000/catalogue/ |
| **Oscar Merchant Dashboard** | http://127.0.0.1:8000/dashboard/ |
| **Regional Warehouse Partners** | http://127.0.0.1:8000/dashboard/partners/ |
| **Store Credits Dashboard (`oscar_accounts`)** | http://127.0.0.1:8000/dashboard/accounts/ |
| **Headless REST API (`django-oscar-api`)** | http://127.0.0.1:8000/api/ |
| **Chat Endpoint (JSON `POST`)** | http://127.0.0.1:8000/concierge/chat/ |
| **On-Demand Stock Audit (`GET`/`POST`)** | http://127.0.0.1:8000/concierge/run-stock-audit/?threshold=10 |
| **Django Admin — Shipments & AWBs** | http://127.0.0.1:8000/admin/logistics/shipmenttracking/ |
| **Django Admin — Purchase Order Drafts** | http://127.0.0.1:8000/admin/operations/purchaseorderdraft/ |
| **Django Admin — Escalation Tickets** | http://127.0.0.1:8000/admin/operations/escalationticket/ |

Run the CrewAI CLI directly (requires LLM key in `.env`):

```bash
python concierge_crew/crew.py --query "Do you have trail running shoes in US 10 for pincode 141001? Also check order #100004."
```

---

## 🛠️ Tech Stack & Implementation Notes

- **E-Commerce:** Django `6.1`, Django Oscar `4.2`, `django-oscar-api` `3.3`, `django-oscar-accounts` `3.0`
- **Search & Media:** Django Haystack + Whoosh (`whoosh_index/`), `sorl-thumbnail`
- **AI Orchestration:** CrewAI `1.15` (`crewai[google-genai]`, `google-genai 1.65`), LangChain, LiteLLM (Gemini / OpenAI / Ollama)
- **Database:** SQLite with WAL mode & `timeout=30` (Local Sandbox) / PostgreSQL (Production Ready)
- **Compatibility & reliability notes:**
  - `concierge_crew/crew.py` imports `tools.py` (calling `django.setup()`) *before* `crewai` to avoid a `warnings.warn(skip_file_prefixes=...)` patch conflict between CrewAI 1.15 and Django 6.1.
  - `oscar_store/compat.py` guards `oscar_accounts.Account._balance()` before first insert on Django 6.1.
  - `concierge_chat` and `run_stock_audit_view` use `@transaction.non_atomic_requests` so CrewAI tool worker threads don't hit SQLite write locks against `ATOMIC_REQUESTS: True`.
  - `apps/checkout/views.py` overrides `generate_order_number()` to avoid order-number collisions with seeded orders (`100001`–`100005`).

---

## 🗺️ Roadmap

- [x] Django Oscar sandbox setup with sample product catalog & orders
- [x] Headless REST API (`django-oscar-api`) & Store Credit Wallet (`django-oscar-accounts`)
- [x] Embedded floating AI Concierge chat widget with live mini-basket refresh
- [x] Forked Sandbox Payment Gateway checkout (Test Card/UPI & Store Credit)
- [x] Multi-warehouse regional inventory routing (Ludhiana, Mumbai, Bengaluru hubs)
- [x] Shiprocket-compatible Courier AWB tracking & reverse pickup automation
- [x] Automated regional low-stock audit & supplier Purchase Order drafting
- [x] Human-in-the-loop (HITL) escalation guardrails & manager review queue

---

## 📄 License

This project is open-source and available under the [MIT License](LICENSE).
