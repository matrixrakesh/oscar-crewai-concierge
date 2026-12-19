"""JSON chat endpoint connecting the floating storefront widget to CrewAI."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONCIERGE_DIR = PROJECT_ROOT / "concierge_crew"
if str(CONCIERGE_DIR) not in sys.path:
    sys.path.insert(0, str(CONCIERGE_DIR))


@transaction.non_atomic_requests
@require_http_methods(["GET", "POST"])
def concierge_chat(request):
    from crew import has_llm_credentials, run_concierge
    from tools import reset_active_context, set_active_context

    if request.method == "GET":
        return JsonResponse(
            {
                "status": "ok",
                "llm_configured": has_llm_credentials(),
                "basket_lines": getattr(request.basket, "num_items", 0)
                if hasattr(request, "basket")
                else 0,
            }
        )

    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    message = str(payload.get("message", "")).strip()
    if not message:
        return JsonResponse({"error": "Field 'message' is required."}, status=400)

    if not has_llm_credentials():
        return JsonResponse(
            {
                "error": (
                    "No LLM API key configured in oscar-crewai-concierge/.env. "
                    "Add GEMINI_API_KEY, OPENAI_API_KEY, or OLLAMA_API_BASE and restart the server."
                ),
                "needs_api_key": True,
            },
            status=400,
        )

    # Ensure shopper has a persistent Oscar basket ID before invoking tools
    basket = getattr(request, "basket", None)
    if basket is not None and not basket.pk:
        basket.save()
        request.session["basket_id"] = basket.pk

    user_id = request.user.pk if request.user.is_authenticated else None
    tokens = set_active_context(
        basket_id=basket.pk if basket is not None else None,
        user_id=user_id,
        message=message,
    )
    try:
        reply = run_concierge(message)
        num_items = 0
        if basket is not None:
            basket.refresh_from_db()
            num_items = basket.num_items
        return JsonResponse(
            {
                "reply": reply,
                "basket_id": basket.pk if basket is not None else None,
                "basket_lines": num_items,
            }
        )
    except Exception as exc:
        return JsonResponse({"error": str(exc)}, status=500)
    finally:
        reset_active_context(tokens)


@transaction.non_atomic_requests
@require_http_methods(["GET", "POST"])
def run_stock_audit_view(request):
    """On-demand warehouse low-stock audit & PO drafting endpoint for store managers."""
    from crew import run_stock_audit

    threshold = 10
    if request.method == "POST":
        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
            if "threshold" in body:
                threshold = int(body["threshold"])
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "Invalid JSON or threshold value."}, status=400)
    elif "threshold" in request.GET:
        try:
            threshold = int(request.GET["threshold"])
        except ValueError:
            return JsonResponse({"error": "Invalid threshold parameter."}, status=400)

    try:
        result = run_stock_audit(threshold=threshold)
        return JsonResponse(result)
    except Exception as exc:
        return JsonResponse({"error": str(exc)}, status=500)
