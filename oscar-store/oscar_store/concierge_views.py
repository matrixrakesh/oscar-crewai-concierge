"""JSON endpoints connecting the floating storefront widget and manager ops to CrewAI."""

from __future__ import annotations

import hmac
import json
import os
import sys
import uuid
from pathlib import Path

from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _client_key(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    ip = forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR", "unknown")
    session_key = getattr(getattr(request, "session", None), "session_key", "") or "anon"
    return f"concierge_rl:{ip}:{session_key}"


def _is_rate_limited(request) -> bool:
    limit = int(os.getenv("CONCIERGE_RATE_LIMIT_PER_MIN", "20"))
    if limit <= 0:
        return False
    key = _client_key(request)
    count = cache.get(key, 0)
    if count >= limit:
        return True
    cache.set(key, count + 1, timeout=60)
    return False


def _is_ops_authorized(request) -> bool:
    """Allow authenticated staff users or a valid X-Ops-Token matching OPS_AUDIT_TOKEN."""
    if getattr(request, "user", None) and request.user.is_authenticated and request.user.is_staff:
        return True
    expected = os.getenv("OPS_AUDIT_TOKEN", "").strip()
    provided = request.headers.get("X-Ops-Token", "").strip()
    if expected and provided:
        return hmac.compare_digest(expected, provided)
    return False


@transaction.non_atomic_requests
@require_http_methods(["GET", "POST"])
def concierge_chat(request):
    from concierge_crew.crew import classify_intent, has_llm_credentials, run_concierge
    from concierge_crew.tools import reset_active_context, set_active_context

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

    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]

    if _is_rate_limited(request):
        resp = JsonResponse(
            {"error": "Rate limit exceeded. Please wait a moment before sending another message.", "request_id": request_id},
            status=429,
        )
        resp["X-Request-ID"] = request_id
        return resp

    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON body.", "request_id": request_id}, status=400)

    message = str(payload.get("message", "")).strip()
    if not message:
        return JsonResponse({"error": "Field 'message' is required.", "request_id": request_id}, status=400)
    if len(message) > 1500:
        return JsonResponse({"error": "Message exceeds maximum length of 1500 characters.", "request_id": request_id}, status=400)

    if not has_llm_credentials():
        resp = JsonResponse(
            {
                "error": (
                    "No LLM API key configured in oscar-crewai-concierge/.env. "
                    "Add GEMINI_API_KEY, OPENAI_API_KEY, or OLLAMA_API_BASE and restart the server."
                ),
                "needs_api_key": True,
                "request_id": request_id,
            },
            status=400,
        )
        resp["X-Request-ID"] = request_id
        return resp

    # Ensure shopper has a persistent Oscar basket ID before invoking tools
    basket = getattr(request, "basket", None)
    if basket is not None and not basket.pk:
        basket.save()
        request.session["basket_id"] = basket.pk

    user_id = request.user.pk if request.user.is_authenticated else None
    routed_intents = classify_intent(message)
    context = {
        "request_id": request_id,
        "user_id": user_id,
        "basket_id": basket.pk if basket is not None else None,
        "channel": "storefront_widget",
    }

    tokens = set_active_context(
        basket_id=basket.pk if basket is not None else None,
        user_id=user_id,
        message=message,
    )
    try:
        reply = run_concierge(message, context=context)
        num_items = 0
        if basket is not None:
            basket.refresh_from_db()
            num_items = basket.num_items
        resp = JsonResponse(
            {
                "reply": reply,
                "request_id": request_id,
                "intents": routed_intents,
                "basket_id": basket.pk if basket is not None else None,
                "basket_lines": num_items,
            }
        )
        resp["X-Request-ID"] = request_id
        return resp
    except TimeoutError:
        resp = JsonResponse(
            {"error": "The AI service timed out. Please try again.", "request_id": request_id},
            status=504,
        )
        resp["X-Request-ID"] = request_id
        return resp
    except Exception as exc:
        resp = JsonResponse({"error": str(exc), "request_id": request_id}, status=500)
        resp["X-Request-ID"] = request_id
        return resp
    finally:
        reset_active_context(tokens)


@transaction.non_atomic_requests
@require_http_methods(["GET", "POST"])
def run_stock_audit_view(request):
    """On-demand warehouse low-stock audit & PO drafting endpoint for store managers.

    Requires an authenticated staff session or valid `X-Ops-Token` header matching `OPS_AUDIT_TOKEN`.
    - GET: returns a read-only preview count of low-stock records (no DB mutations).
    - POST: runs `run_stock_audit()` and drafts missing `PurchaseOrderDraft` records.
    """
    if not _is_ops_authorized(request):
        return JsonResponse(
            {"error": "Authentication required: log in as staff or provide X-Ops-Token."},
            status=403,
        )

    from operations.models import PurchaseOrderDraft
    from oscar.apps.partner.models import StockRecord

    from concierge_crew.crew import run_stock_audit
    from concierge_crew.tools import REGIONAL_HUBS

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

    if threshold < 1:
        return JsonResponse({"error": "threshold must be >= 1."}, status=400)

    if request.method == "GET":
        hub_codes = [h["code"] for h in REGIONAL_HUBS]
        low_count = StockRecord.objects.filter(
            partner__code__in=hub_codes, num_in_stock__lt=threshold
        ).count()
        pending_pos = PurchaseOrderDraft.objects.filter(
            status=PurchaseOrderDraft.STATUS_PENDING
        ).count()
        return JsonResponse(
            {
                "mode": "read_only_preview",
                "threshold": threshold,
                "low_stock_records_found": low_count,
                "pending_po_drafts": pending_pos,
            }
        )

    try:
        result = run_stock_audit(threshold=threshold)
        return JsonResponse(result)
    except Exception as exc:
        return JsonResponse({"error": str(exc)}, status=500)
