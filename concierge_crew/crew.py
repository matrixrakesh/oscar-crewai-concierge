"""CrewAI multi-agent autonomous e-commerce concierge for Django Oscar."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# Initialize Django Oscar ORM before importing crewai (crewai patches warnings.warn
# with a wrapper that rejects Django 6.1's skip_file_prefixes kwarg).
from tools import (  # noqa: E402
    _audit_regional_stock_and_draft_po,
    add_item_to_basket,
    audit_regional_stock_and_draft_po,
    check_order_status,
    check_regional_warehouse_stock,
    escalate_to_human_manager,
    generate_recovery_voucher,
    issue_store_credit,
    schedule_reverse_pickup,
    search_oscar_catalog,
    track_courier_awb,
)

from crewai import LLM, Agent, Crew, Process, Task  # noqa: E402


def has_llm_credentials() -> bool:
    model = os.getenv("CREWAI_MODEL", "gemini/gemini-2.5-flash").lower()
    if model.startswith("ollama/"):
        return bool(os.getenv("OLLAMA_API_BASE", "").strip())
    return bool(
        os.getenv("GEMINI_API_KEY", "").strip()
        or os.getenv("GOOGLE_API_KEY", "").strip()
        or os.getenv("OPENAI_API_KEY", "").strip()
    )


def build_llm() -> LLM:
    model = os.getenv("CREWAI_MODEL", "gemini/gemini-2.5-flash").strip()
    kwargs: dict = {"model": model, "temperature": 0.2}
    if model.startswith("ollama/") and os.getenv("OLLAMA_API_BASE"):
        kwargs["base_url"] = os.getenv("OLLAMA_API_BASE").strip()
    return LLM(**kwargs)


def build_crew(user_message: str) -> Crew:
    llm = build_llm()

    catalog_specialist = Agent(
        role="Catalog_Specialist",
        goal=(
            "Help shoppers discover products, verify sizes/variants, pricing, real-time regional "
            "Indian warehouse stock & delivery ETAs, and add requested items to their active Oscar basket."
        ),
        backstory=(
            "You are an expert product advisor connected directly to Django Oscar's catalog, multi-warehouse "
            "partner hubs (Ludhiana, Mumbai, Bengaluru), and basket manager. "
            "Always query search_oscar_catalog for general product searches. "
            "Whenever the shopper gives a pincode or asks about local stock / delivery speed, call "
            "check_regional_warehouse_stock with the product query and pincode to report hub availability and ETA. "
            "If the shopper explicitly asks to add an item to their cart/basket, call add_item_to_basket with its exact UPC or product ID."
        ),
        tools=[search_oscar_catalog, check_regional_warehouse_stock, add_item_to_basket],
        llm=llm,
        verbose=True,
        allow_delegation=False,
    )

    retention_specialist = Agent(
        role="Retention_Specialist",
        goal="Resolve pricing/shipping hesitation with single-use vouchers, handle small goodwill credits, and escalate high-value or angry cases to a human manager.",
        backstory=(
            "You are a commercial retention specialist connected to Oscar's voucher, oscar_accounts store-credit, "
            "and HITL EscalationTicket systems. "
            "Issue a recovery voucher (5-15% off) for price/shipping hesitation. "
            "For store credit, ALWAYS respect guardrails: if the request exceeds ₹2,500 (~$30 USD) or the shopper "
            "is angry/furious/making a complaint or legal threat, DO NOT issue credit — call escalate_to_human_manager "
            "and give the shopper their ESC ticket reference."
        ),
        tools=[generate_recovery_voucher, issue_store_credit, escalate_to_human_manager],
        llm=llm,
        verbose=True,
        allow_delegation=False,
    )

    support_specialist = Agent(
        role="Support_Specialist",
        goal=(
            "Provide fast, accurate post-purchase order tracking (WISMO), courier AWB checkpoints, "
            "reverse-pickup scheduling for delivered orders, and human-manager escalation when guardrails trigger."
        ),
        backstory=(
            "You are a post-purchase support specialist with live access to Django Oscar Order, "
            "Shiprocket-compatible ShipmentTracking, and HITL EscalationTicket records. "
            "Always call check_order_status for order line-item summaries, track_courier_awb for live courier "
            "AWB/scan checkpoints, and schedule_reverse_pickup for eligible Delivered returns. "
            "If a guardrail blocks execution or the customer is furious/threatening a complaint, call escalate_to_human_manager."
        ),
        tools=[
            check_order_status,
            track_courier_awb,
            schedule_reverse_pickup,
            escalate_to_human_manager,
        ],
        llm=llm,
        verbose=True,
        allow_delegation=False,
    )

    triage_task = Task(
        description=(
            "Handle the following shopper request using your catalog/basket tools when relevant:\n\n"
            f'"{user_message}"\n\n'
            "If the request asks about products, sizes, or stock, check the live catalog with search_oscar_catalog. "
            "If the request mentions a pincode or asks about delivery speed/ETA by region, call check_regional_warehouse_stock. "
            "If the shopper explicitly asks to add an item to their cart/basket, call add_item_to_basket. "
            "Return a clear, concise, helpful response citing real Django Oscar data."
        ),
        expected_output="A grounded, accurate, helpful shopper response citing live Django Oscar data (and basket update if requested).",
        agent=catalog_specialist,
    )

    support_task = Task(
        description=(
            f'Check if this shopper request needs post-purchase tracking or a return pickup:\n"{user_message}"\n'
            "- If an order number or AWB number is mentioned, call track_courier_awb (and check_order_status if line items are needed).\n"
            "- If the shopper requests a return/pickup for a Delivered order, call schedule_reverse_pickup with the order number and reason.\n"
            "- Otherwise, pass along the catalog specialist's response unchanged."
        ),
        expected_output="Updated shopper response including live order details if applicable.",
        agent=support_specialist,
        context=[triage_task],
    )

    retention_task = Task(
        description=(
            f'Check if this shopper request shows price/shipping hesitation, warrants store credit, or requires HITL escalation:\n"{user_message}"\n'
            "- If the customer expresses anger/threats/formal complaint OR requests a refund/credit over ₹2,500 (~$30 USD), "
            "DO NOT issue automatic credit — call escalate_to_human_manager and share the ESC ticket reference number.\n"
            "- For price/shipping hesitation, call generate_recovery_voucher (5-15% off) and share the code.\n"
            "- For eligible low-value goodwill credit (<₹2,500 / $30 USD with an email provided), call issue_store_credit.\n"
            "- Otherwise, keep the previous response clean without issuing unnecessary discounts or credits."
        ),
        expected_output="Final concise, friendly shopper response with any issued voucher code or store credit details if warranted.",
        agent=retention_specialist,
        context=[triage_task, support_task],
    )

    return Crew(
        agents=[catalog_specialist, support_specialist, retention_specialist],
        tasks=[triage_task, support_task, retention_task],
        process=Process.sequential,
        verbose=True,
    )


def run_concierge(user_message: str) -> str:
    crew = build_crew(user_message)
    return str(crew.kickoff())


def build_inventory_ops_agent() -> Agent:
    return Agent(
        role="Inventory_Operations_Specialist",
        goal="Audit regional Indian warehouses for low-stock SKUs and draft accurate supplier purchase orders.",
        backstory=(
            "You are a supply chain operations specialist monitoring Ludhiana, Mumbai, and Bengaluru hubs. "
            "Use audit_regional_stock_and_draft_po to detect low-stock SKUs and prepare PO drafts for manager approval."
        ),
        tools=[audit_regional_stock_and_draft_po],
        llm=build_llm(),
        verbose=True,
        allow_delegation=False,
    )


def run_stock_audit(threshold: int = 10) -> dict:
    """Run an on-demand regional warehouse audit (via CrewAI agent when LLM is configured, else direct tool)."""
    if has_llm_credentials():
        ops_agent = build_inventory_ops_agent()
        audit_task = Task(
            description=(
                f"Run audit_regional_stock_and_draft_po with threshold={threshold} "
                "and summarize every PurchaseOrderDraft created for manager approval."
            ),
            expected_output="Summary of drafted supplier Purchase Orders with PO numbers, warehouses, SKUs, and reorder quantities.",
            agent=ops_agent,
        )
        ops_crew = Crew(
            agents=[ops_agent],
            tasks=[audit_task],
            process=Process.sequential,
            verbose=True,
        )
        summary = str(ops_crew.kickoff())
        return {"mode": "crewai_agent", "threshold": threshold, "summary": summary}

    result = _audit_regional_stock_and_draft_po(threshold=threshold)
    result["mode"] = "direct_tool"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Oscar Autonomous Commerce Crew.")
    parser.add_argument(
        "--query",
        default="Do you have trail running shoes in US 10? Also, shipping feels pricey—any discount? And check order #100002.",
        help="Shopper message to process",
    )
    args = parser.parse_args()

    if not has_llm_credentials():
        print(
            "ERROR: No LLM credentials found in .env.\n"
            "Set GEMINI_API_KEY (default model: gemini/gemini-2.5-flash), "
            "OPENAI_API_KEY (with CREWAI_MODEL=openai/gpt-4o-mini), "
            "or OLLAMA_API_BASE (with CREWAI_MODEL=ollama/llama3.2).",
            file=sys.stderr,
        )
        sys.exit(1)

    result = run_concierge(args.query)
    print("\n=== FINAL RESPONSE ===\n")
    print(result)


if __name__ == "__main__":
    main()
