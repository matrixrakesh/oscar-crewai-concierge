"""Shiprocket API integration with realistic local mock courier fallback."""

from __future__ import annotations

import json
import os
import random
import urllib.error
import urllib.request
from datetime import timedelta
from typing import Any

from django.utils import timezone
from oscar.apps.partner.models import Partner

from logistics.models import ShipmentTracking

SHIPROCKET_BASE_URL = "https://apiv2.shiprocket.in"
COURIER_PARTNERS = ["Delhivery Surface", "BlueDart Air", "XpressBees"]
REGIONAL_HUB_CODES = [
    "north-india-hub-ludhiana",
    "west-india-hub-mumbai",
    "south-india-hub-bengaluru",
]


def is_shiprocket_configured() -> bool:
    return bool(
        os.getenv("SHIPROCKET_EMAIL", "").strip()
        and os.getenv("SHIPROCKET_PASSWORD", "").strip()
    )


def _shiprocket_token() -> str:
    payload = json.dumps(
        {
            "email": os.getenv("SHIPROCKET_EMAIL", "").strip(),
            "password": os.getenv("SHIPROCKET_PASSWORD", "").strip(),
        }
    ).encode()
    req = urllib.request.Request(
        f"{SHIPROCKET_BASE_URL}/v1/external/auth/login",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())["token"]


def fetch_shiprocket_tracking(awb_number: str) -> dict[str, Any] | None:
    if not is_shiprocket_configured():
        return None
    try:
        token = _shiprocket_token()
        req = urllib.request.Request(
            f"{SHIPROCKET_BASE_URL}/v1/external/courier/track/awb/{awb_number}",
            headers={"Authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, KeyError, json.JSONDecodeError, OSError):
        return None


def _generate_mock_awb(prefix: str = "SR") -> str:
    digits = "".join(str(random.randint(0, 9)) for _ in range(9))
    return f"{prefix}{digits}IN"


def _pick_origin_hub(order) -> Partner | None:
    hubs = list(Partner.objects.filter(code__in=REGIONAL_HUB_CODES))
    if not hubs:
        return Partner.objects.first()

    postcode = ""
    if getattr(order, "shipping_address", None):
        postcode = str(order.shipping_address.postcode or "").strip()
    first = postcode[0] if postcode and postcode[0].isdigit() else ""
    by_code = {h.code: h for h in hubs}
    if first in ("1", "2") and "north-india-hub-ludhiana" in by_code:
        return by_code["north-india-hub-ludhiana"]
    if first in ("3", "4") and "west-india-hub-mumbai" in by_code:
        return by_code["west-india-hub-mumbai"]
    if first in ("5", "6") and "south-india-hub-bengaluru" in by_code:
        return by_code["south-india-hub-bengaluru"]
    return hubs[0]


def assign_shipment_for_order(order) -> ShipmentTracking:
    """Create a ShipmentTracking record for a newly placed Order if missing."""
    existing = ShipmentTracking.objects.filter(order=order).first()
    if existing:
        return existing

    awb = _generate_mock_awb("SR")
    while ShipmentTracking.objects.filter(awb_number=awb).exists():
        awb = _generate_mock_awb("SR")

    hub = _pick_origin_hub(order)
    courier = random.choice(COURIER_PARTNERS)
    now = timezone.now()
    hub_label = hub.name if hub else "Central Warehouse"

    # Attempt optional Shiprocket live check placeholder when credentials are set
    source_note = "mock_generator"
    if is_shiprocket_configured():
        source_note = "shiprocket_ready"

    history = [
        {
            "timestamp": now.isoformat(),
            "status": ShipmentTracking.STATUS_MANIFESTED,
            "location": hub_label,
            "activity": f"Shipment manifested with {courier} ({source_note})",
        }
    ]
    return ShipmentTracking.objects.create(
        order=order,
        awb_number=awb,
        courier_partner=courier,
        origin_hub=hub,
        current_status=ShipmentTracking.STATUS_MANIFESTED,
        tracking_history=history,
    )


def schedule_reverse_awb(shipment: ShipmentTracking, reason: str) -> dict[str, Any]:
    """Schedule a reverse pickup AWB (Shiprocket return API if configured, else mock fallback)."""
    mode = "mock"
    reverse_awb = _generate_mock_awb("REV")
    while ShipmentTracking.objects.filter(reverse_awb_number=reverse_awb).exists():
        reverse_awb = _generate_mock_awb("REV")

    if is_shiprocket_configured():
        try:
            token = _shiprocket_token()
            payload = json.dumps(
                {
                    "order_id": shipment.order.number,
                    "order_date": shipment.order.date_placed.strftime("%Y-%m-%d"),
                    "pickup_reason": reason,
                }
            ).encode()
            req = urllib.request.Request(
                f"{SHIPROCKET_BASE_URL}/v1/external/orders/create/return",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {token}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = json.loads(resp.read().decode())
                api_awb = body.get("awb_code") or body.get("reverse_awb")
                if api_awb:
                    reverse_awb = str(api_awb)
                mode = "shiprocket_live"
        except (urllib.error.URLError, KeyError, json.JSONDecodeError, OSError):
            mode = "mock_fallback"

    now = timezone.now()
    history = list(shipment.tracking_history or [])
    history.append(
        {
            "timestamp": now.isoformat(),
            "status": ShipmentTracking.STATUS_RETURN_SCHEDULED,
            "location": shipment.origin_hub.name if shipment.origin_hub else "Origin Hub",
            "activity": f"Reverse pickup scheduled (AWB: {reverse_awb}). Reason: {reason}",
        }
    )

    shipment.reverse_awb_number = reverse_awb
    shipment.reverse_reason = reason[:255]
    shipment.current_status = ShipmentTracking.STATUS_RETURN_SCHEDULED
    shipment.tracking_history = history
    shipment.save(
        update_fields=[
            "reverse_awb_number",
            "reverse_reason",
            "current_status",
            "tracking_history",
            "updated_at",
        ]
    )

    pickup_window = (now + timedelta(days=1)).strftime("%Y-%m-%d 10:00–18:00")
    return {
        "order_number": shipment.order.number,
        "forward_awb": shipment.awb_number,
        "reverse_awb_number": reverse_awb,
        "courier_partner": shipment.courier_partner,
        "return_hub": shipment.origin_hub.name if shipment.origin_hub else None,
        "current_status": shipment.current_status,
        "reason": reason,
        "pickup_window": pickup_window,
        "integration_mode": mode,
    }
