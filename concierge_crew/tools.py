"""Django Oscar ORM tools exposed to CrewAI agents."""

from __future__ import annotations

import contextvars
import json
import os
import re
import secrets
import string
import sys
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OSCAR_STORE_DIR = PROJECT_ROOT / "oscar-store"
if str(OSCAR_STORE_DIR) not in sys.path:
    sys.path.insert(0, str(OSCAR_STORE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oscar_store.settings")

import django
from django.apps import apps

if not apps.ready:
    django.setup()

from oscar_store.compat import apply_oscar_accounts_patch

apply_oscar_accounts_patch()

from crewai.tools import tool
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone
from logistics.models import ShipmentTracking
from logistics.services import fetch_shiprocket_tracking, schedule_reverse_awb
from operations.models import EscalationTicket, PurchaseOrderDraft
from oscar.apps.basket.models import Basket
from oscar.apps.catalogue.models import Product
from oscar.apps.offer.models import Benefit, Condition, ConditionalOffer, Range
from oscar.apps.order.models import Order
from oscar.apps.partner.models import Partner, StockRecord
from oscar.apps.voucher.models import Voucher
from oscar_accounts import facade as accounts_facade
from oscar_accounts import names as account_names
from oscar_accounts.models import Account, AccountType
from oscar_accounts.setup import create_default_accounts

User = get_user_model()

_active_basket_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "active_basket_id", default=None
)
_active_user_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "active_user_id", default=None
)
_active_message: contextvars.ContextVar[str] = contextvars.ContextVar(
    "active_message", default=""
)


def set_active_context(
    basket_id: int | None = None,
    user_id: int | None = None,
    message: str = "",
) -> tuple[contextvars.Token, contextvars.Token, contextvars.Token]:
    return (
        _active_basket_id.set(basket_id),
        _active_user_id.set(user_id),
        _active_message.set(message),
    )


def reset_active_context(
    tokens: tuple[contextvars.Token, contextvars.Token, contextvars.Token]
) -> None:
    _active_basket_id.reset(tokens[0])
    _active_user_id.reset(tokens[1])
    _active_message.reset(tokens[2])


# HITL guardrail thresholds & triggers (₹2,500 INR ≈ $30 USD at ~₹84/USD)
HITL_MAX_AUTO_CREDIT_INR = Decimal("2500.00")
HITL_MAX_AUTO_CREDIT_USD = Decimal("30.00")
HITL_SENTIMENT_KEYWORDS = (
    "furious",
    "angry",
    "outraged",
    "unacceptable",
    "scam",
    "fraud",
    "lawyer",
    "lawsuit",
    "legal",
    "sue",
    "consumer court",
    "filing a complaint",
    "file a complaint",
    "formal complaint",
    "complaint",
    "chargeback",
    "police",
    "fir",
)


def _check_hitl_guardrail(
    text: str = "", amount_usd: Decimal | None = None
) -> dict | None:
    combined = f"{text} {_active_message.get()}".strip()
    lower = combined.lower()

    # 1. Check explicit INR / ₹ amounts mentioned in the message
    inr_matches = re.findall(r"(?:₹|rs\.?|inr)\s*([0-9][0-9,]*(?:\.[0-9]+)?)", lower)
    for raw_num in inr_matches:
        val = Decimal(raw_num.replace(",", ""))
        if val > HITL_MAX_AUTO_CREDIT_INR:
            return {
                "blocked_by_guardrail": True,
                "escalation_reason": EscalationTicket.REASON_HIGH_VALUE,
                "required_action": "escalate_to_human_manager",
                "message": (
                    f"Automatic execution blocked: requested amount (₹{val:,.2f}) exceeds the "
                    f"₹{HITL_MAX_AUTO_CREDIT_INR:,.0f} automated approval limit. "
                    "Call `escalate_to_human_manager` instead of issuing credit/refund automatically."
                ),
            }

    # 2. Check structured USD credit amount against equivalent threshold ($30 ≈ ₹2,500)
    if amount_usd is not None and amount_usd > HITL_MAX_AUTO_CREDIT_USD:
        return {
            "blocked_by_guardrail": True,
            "escalation_reason": EscalationTicket.REASON_HIGH_VALUE,
            "required_action": "escalate_to_human_manager",
            "message": (
                f"Automatic execution blocked: credit amount (${amount_usd}) exceeds the "
                f"automated limit (${HITL_MAX_AUTO_CREDIT_USD} ≈ ₹{HITL_MAX_AUTO_CREDIT_INR:,.0f}). "
                "Call `escalate_to_human_manager` instead."
            ),
        }

    # 3. Check anger / complaint / legal-threat sentiment
    matched = [kw for kw in HITL_SENTIMENT_KEYWORDS if kw in lower]
    if matched:
        return {
            "blocked_by_guardrail": True,
            "escalation_reason": EscalationTicket.REASON_SENTIMENT,
            "required_action": "escalate_to_human_manager",
            "matched_keywords": matched,
            "message": (
                "Automatic execution blocked due to escalated customer sentiment or complaint/legal risk "
                f"({', '.join(matched[:3])}). Call `escalate_to_human_manager` so a human manager reviews this case."
            ),
        }
    return None


def _dump(payload: dict) -> str:
    return json.dumps(payload, indent=2, default=str)


def _query_catalog(query: str = "", max_results: int = 10) -> dict:
    qs = Product.objects.select_related("product_class").prefetch_related(
        "categories", "stockrecords", "attribute_values__attribute"
    )
    if query.strip():
        q = query.strip()
        qs = qs.filter(
            Q(title__icontains=q)
            | Q(description__icontains=q)
            | Q(upc__icontains=q)
            | Q(categories__name__icontains=q)
        ).distinct()

    items = []
    for product in qs[: max(1, min(max_results, 25))]:
        stock = product.stockrecords.first()
        attrs = {
            av.attribute.name: str(av.value)
            for av in product.attribute_values.all()
            if av.value is not None
        }
        items.append(
            {
                "id": product.id,
                "upc": product.upc,
                "title": product.title,
                "categories": [c.name for c in product.categories.all()],
                "price": f"{stock.price} {stock.price_currency}" if stock else "N/A",
                "in_stock": (stock.num_in_stock or 0) > 0 if stock else False,
                "quantity_available": stock.num_in_stock if stock else 0,
                "attributes": attrs,
                "description": product.description[:200],
            }
        )
    return {"count": len(items), "query": query, "products": items}


def _create_recovery_voucher(
    discount_percent: int = 10, valid_days: int = 7, reason: str = "Cart recovery"
) -> dict:
    pct = max(5, min(int(discount_percent), 25))
    days = max(1, min(int(valid_days), 30))

    suffix = "".join(
        secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6)
    )
    code = f"SAVE{pct}-{suffix}"
    name = f"AI Recovery {pct}% ({code})"

    now = timezone.now()
    all_range, _ = Range.objects.get_or_create(
        name="All products",
        defaults={
            "includes_all_products": True,
            "description": "Applies to every product.",
        },
    )
    condition = Condition.objects.create(
        range=all_range,
        type=Condition.COUNT,
        value=Decimal("1"),
    )
    benefit = Benefit.objects.create(
        range=all_range,
        type=Benefit.PERCENTAGE,
        value=Decimal(str(pct)),
    )
    offer = ConditionalOffer.objects.create(
        name=f"Offer for {code}",
        description=reason,
        offer_type=ConditionalOffer.VOUCHER,
        condition=condition,
        benefit=benefit,
        start_datetime=now,
        end_datetime=now + timedelta(days=days),
    )
    voucher = Voucher.objects.create(
        name=name,
        code=code,
        usage=Voucher.SINGLE_USE,
        start_datetime=now,
        end_datetime=now + timedelta(days=days),
    )
    voucher.offers.add(offer)

    return {
        "voucher_code": voucher.code,
        "discount_percent": pct,
        "usage": voucher.usage,
        "expires_at": (now + timedelta(days=days)).isoformat(),
        "reason": reason,
    }


def _lookup_order(order_number: str) -> dict:
    clean = str(order_number).strip().lstrip("#")
    order = (
        Order.objects.select_related("user", "shipping_address")
        .prefetch_related("lines")
        .filter(number=clean)
        .first()
    )
    if not order:
        return {"error": f"Order '{clean}' was not found."}

    lines = [
        {
            "title": line.title,
            "sku": line.partner_sku,
            "quantity": line.quantity,
            "unit_price": f"{line.unit_price_incl_tax} {order.currency}",
            "line_total": f"{line.line_price_incl_tax} {order.currency}",
            "status": line.status,
        }
        for line in order.lines.all()
    ]
    return {
        "order_number": order.number,
        "status": order.status,
        "customer": order.user.email if order.user else order.guest_email,
        "total": f"{order.total_incl_tax} {order.currency}",
        "shipping": f"{order.shipping_incl_tax} {order.currency}",
        "shipping_method": order.shipping_method,
        "date_placed": order.date_placed.isoformat(),
        "items": lines,
    }


def _ensure_accounts_initialized() -> tuple[Account, AccountType]:
    assets = AccountType.objects.filter(name=account_names.ASSETS).first()
    if assets is None:
        assets = AccountType.add_root(name=account_names.ASSETS)

    sales = AccountType.objects.filter(name=account_names.SALES).first()
    if sales is None:
        sales = assets.add_child(name=account_names.SALES)
    sales.accounts.get_or_create(name=account_names.REDEMPTIONS)
    sales.accounts.get_or_create(name=account_names.LAPSED)

    cash = AccountType.objects.filter(name=account_names.CASH).first()
    if cash is None:
        cash = assets.add_child(name=account_names.CASH)
    source, _ = cash.accounts.get_or_create(
        name=account_names.BANK, defaults={"credit_limit": None}
    )

    unpaid = AccountType.objects.filter(name=account_names.UNPAID_ACCOUNT_TYPE).first()
    if unpaid is None:
        unpaid = assets.add_child(name=account_names.UNPAID_ACCOUNT_TYPE)
    for name in account_names.UNPAID_ACCOUNTS:
        unpaid.accounts.get_or_create(name=name, defaults={"credit_limit": None})

    liabilities = AccountType.objects.filter(name=account_names.LIABILITIES).first()
    if liabilities is None:
        liabilities = AccountType.add_root(name=account_names.LIABILITIES)
    income = AccountType.objects.filter(name=account_names.DEFERRED_INCOME).first()
    if income is None:
        income = liabilities.add_child(name=account_names.DEFERRED_INCOME)

    credit_type_name = account_names.DEFERRED_INCOME_ACCOUNT_TYPES[0]
    credit_type = AccountType.objects.filter(name=credit_type_name).first()
    if credit_type is None:
        credit_type = income.add_child(name=credit_type_name)
    return source, credit_type


def _issue_store_credit(
    email: str,
    amount: float | str,
    reason: str = "Customer retention credit",
    customer_message: str = "",
) -> dict:
    clean_email = email.strip().lower()
    if not clean_email or "@" not in clean_email:
        return {"error": f"Invalid customer email: '{email}'."}

    try:
        dec_amount = Decimal(str(amount)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return {"error": f"Invalid credit amount: '{amount}'."}

    if dec_amount <= Decimal("0.00"):
        return {"error": "Credit amount must be greater than zero."}

    guardrail = _check_hitl_guardrail(
        text=f"{reason} {customer_message}", amount_usd=dec_amount
    )
    if guardrail:
        return guardrail

    if dec_amount > Decimal("100.00"):
        dec_amount = Decimal("100.00")

    source_account, credit_type = _ensure_accounts_initialized()
    user = User.objects.filter(email__iexact=clean_email).first()

    account_name = f"Store Credit - {clean_email}"
    account = Account.objects.filter(name=account_name, status=Account.OPEN).first()
    created = False
    if account is None:
        code = "SC-" + "".join(
            secrets.choice(string.ascii_uppercase + string.digits) for _ in range(10)
        )
        account = Account.objects.create(
            name=account_name,
            code=code,
            account_type=credit_type,
            primary_user=user,
            status=Account.OPEN,
            credit_limit=Decimal("0.00"),
            can_be_used_for_non_products=True,
        )
        created = True

    authorizing_user = None
    active_uid = _active_user_id.get()
    if active_uid:
        authorizing_user = User.objects.filter(pk=active_uid).first()
    if authorizing_user is None:
        authorizing_user = User.objects.filter(is_superuser=True).first()

    transfer = accounts_facade.transfer(
        source=source_account,
        destination=account,
        amount=dec_amount,
        user=authorizing_user,
        description=reason[:255],
    )
    account.refresh_from_db()

    return {
        "status": "created_and_credited" if created else "topped_up",
        "account_name": account.name,
        "account_code": account.code,
        "email": clean_email,
        "amount_credited": f"{dec_amount} USD",
        "new_balance": f"{account.balance} USD",
        "transfer_reference": transfer.reference,
        "reason": reason,
    }


def _resolve_product(product_identifier: str) -> Product | None:
    raw = str(product_identifier).strip()
    if not raw:
        return None
    if raw.isdigit():
        p = Product.objects.filter(pk=int(raw)).first()
        if p:
            return p
    p = Product.objects.filter(upc__iexact=raw).first()
    if p:
        return p
    return Product.objects.filter(title__icontains=raw).first()


def _add_to_basket(product_identifier: str, quantity: int = 1) -> dict:
    product = _resolve_product(product_identifier)
    if product is None:
        return {"error": f"Product '{product_identifier}' was not found."}

    stock = product.stockrecords.first()
    if stock is None or (stock.num_in_stock or 0) <= 0:
        return {
            "error": f"'{product.title}' is currently out of stock and cannot be added to the basket."
        }

    qty = max(1, min(int(quantity), int(stock.num_in_stock)))

    basket_id = _active_basket_id.get()
    basket = None
    if basket_id:
        basket = Basket.objects.filter(pk=basket_id, status=Basket.OPEN).first()
    if basket is None:
        active_uid = _active_user_id.get()
        owner = User.objects.filter(pk=active_uid).first() if active_uid else None
        basket = Basket.objects.create(owner=owner, status=Basket.OPEN)

    from oscar.apps.partner.strategy import Selector

    basket.strategy = Selector().strategy(user=basket.owner)
    basket.add_product(product, quantity=qty)
    return {
        "status": "added",
        "basket_id": basket.id,
        "product_id": product.id,
        "upc": product.upc,
        "product_title": product.title,
        "quantity_added": qty,
        "unit_price": f"{stock.price} {stock.price_currency}",
        "total_items_in_basket": basket.num_items,
        "basket_url": "/basket/",
    }


REGIONAL_HUBS = [
    {
        "prefixes": ("1", "2"),
        "code": "north-india-hub-ludhiana",
        "name": "North_India_Hub_Ludhiana",
        "city": "Ludhiana",
        "region": "North India (Punjab, Delhi NCR, Chandigarh, UP, Haryana)",
    },
    {
        "prefixes": ("3", "4"),
        "code": "west-india-hub-mumbai",
        "name": "West_India_Hub_Mumbai",
        "city": "Mumbai",
        "region": "West India (Maharashtra, Gujarat, Rajasthan, Goa)",
    },
    {
        "prefixes": ("5", "6"),
        "code": "south-india-hub-bengaluru",
        "name": "South_India_Hub_Bengaluru",
        "city": "Bengaluru",
        "region": "South India (Karnataka, Tamil Nadu, Telangana, Kerala)",
    },
]


def _resolve_hub_for_pincode(pincode: str) -> tuple[dict, bool]:
    clean = "".join(ch for ch in str(pincode).strip() if ch.isdigit())
    first = clean[0] if clean else ""
    for hub in REGIONAL_HUBS:
        if first in hub["prefixes"]:
            return hub, True
    # Fallback hub for Eastern/other pincodes (7, 8, 9, etc.)
    return REGIONAL_HUBS[0], False


def _check_regional_warehouse_stock(product_query: str, pincode: str) -> dict:
    clean_pin = str(pincode).strip()
    target_hub, exact_region = _resolve_hub_for_pincode(clean_pin)
    hub_codes = [h["code"] for h in REGIONAL_HUBS]
    partners_by_code = {p.code: p for p in Partner.objects.filter(code__in=hub_codes)}
    hub_by_code = {h["code"]: h for h in REGIONAL_HUBS}

    if target_hub["code"] not in partners_by_code:
        return {
            "error": (
                f"Regional hub '{target_hub['name']}' is not seeded yet. "
                "Run 'python manage.py seed_warehouses'."
            )
        }

    qs = Product.objects.select_related("product_class").prefetch_related(
        "categories", "stockrecords__partner"
    )
    raw_query = (product_query or "").strip()
    if raw_query:
        phrase_qs = qs.filter(
            Q(title__icontains=raw_query)
            | Q(description__icontains=raw_query)
            | Q(upc__icontains=raw_query)
            | Q(categories__name__icontains=raw_query)
            | Q(product_class__name__icontains=raw_query)
        ).distinct()
        if phrase_qs.exists():
            qs = phrase_qs
        else:
            tokens = [
                tok.strip()
                for tok in raw_query.replace(",", " ").replace(" or ", " ").split()
                if len(tok.strip()) >= 2
            ]
            if tokens:
                q_filter = Q()
                for tok in tokens:
                    stem = tok[:-1] if len(tok) > 4 and tok.endswith("s") else tok
                    q_filter |= (
                        Q(title__icontains=stem)
                        | Q(description__icontains=stem)
                        | Q(upc__icontains=stem)
                        | Q(categories__name__icontains=stem)
                        | Q(product_class__name__icontains=stem)
                    )
                qs = qs.filter(q_filter).distinct()

    results = []
    for product in qs[:15]:
        sr_by_code = {
            sr.partner.code: sr
            for sr in product.stockrecords.all()
            if sr.partner.code in partners_by_code
        }
        stock_by_hub = {
            h["name"]: (sr_by_code[h["code"]].num_in_stock or 0)
            if h["code"] in sr_by_code
            else 0
            for h in REGIONAL_HUBS
        }
        local_sr = sr_by_code.get(target_hub["code"])
        local_qty = (local_sr.num_in_stock or 0) if local_sr else 0

        if local_qty > 0:
            fulfillment_hub = target_hub["name"]
            in_stock_locally = True
            estimated_delivery = f"1–2 days from {target_hub['city']} Hub"
            price_str = f"{local_sr.price} {local_sr.price_currency}"
        else:
            alt_candidates = [
                (sr.num_in_stock or 0, code, sr)
                for code, sr in sr_by_code.items()
                if code != target_hub["code"] and (sr.num_in_stock or 0) > 0
            ]
            if alt_candidates:
                alt_candidates.sort(key=lambda item: item[0], reverse=True)
                _, alt_code, alt_sr = alt_candidates[0]
                alt_hub = hub_by_code[alt_code]
                fulfillment_hub = alt_hub["name"]
                in_stock_locally = False
                estimated_delivery = (
                    f"4–6 days inter-warehouse transfer from {alt_hub['city']} Hub"
                )
                price_str = f"{alt_sr.price} {alt_sr.price_currency}"
            else:
                fulfillment_hub = None
                in_stock_locally = False
                estimated_delivery = "Currently out of stock across all regional hubs"
                price_str = (
                    f"{local_sr.price} {local_sr.price_currency}" if local_sr else "N/A"
                )

        results.append(
            {
                "product_id": product.id,
                "upc": product.upc,
                "title": product.title,
                "categories": [c.name for c in product.categories.all()],
                "price": price_str,
                "local_hub": target_hub["name"],
                "local_stock": local_qty,
                "in_stock_locally": in_stock_locally,
                "fulfillment_hub": fulfillment_hub,
                "estimated_delivery": estimated_delivery,
                "stock_by_hub": stock_by_hub,
            }
        )

    return {
        "pincode": clean_pin,
        "mapped_hub": target_hub["name"],
        "region": target_hub["region"],
        "exact_region_match": exact_region,
        "product_query": raw_query,
        "count": len(results),
        "results": results,
    }


@tool("search_oscar_catalog")
def search_oscar_catalog(query: str = "", max_results: int = 10) -> str:
    """Search Django Oscar products by keyword, SKU/UPC, or category. Leave query empty to list products."""
    return _dump(_query_catalog(query=query, max_results=max_results))


@tool("check_regional_warehouse_stock")
def check_regional_warehouse_stock(product_query: str, pincode: str) -> str:
    """Check regional Indian warehouse stock and delivery ETA for a product query and customer pincode (e.g. '141001', '400001', '560001')."""
    return _dump(
        _check_regional_warehouse_stock(product_query=product_query, pincode=pincode)
    )


@tool("add_item_to_basket")
def add_item_to_basket(product_identifier: str, quantity: int = 1) -> str:
    """Add a product (by product ID, UPC/SKU, or title keyword) directly into the shopper's active Oscar basket."""
    return _dump(_add_to_basket(product_identifier=product_identifier, quantity=quantity))


@tool("generate_recovery_voucher")
def generate_recovery_voucher(
    discount_percent: int = 10, valid_days: int = 7, reason: str = "Cart recovery"
) -> str:
    """Generate a single-use percentage discount voucher (5-25%) directly in Django Oscar."""
    return _dump(
        _create_recovery_voucher(
            discount_percent=discount_percent, valid_days=valid_days, reason=reason
        )
    )


@tool("issue_store_credit")
def issue_store_credit(
    email: str,
    amount: float = 10.0,
    reason: str = "Customer retention credit",
    customer_message: str = "",
) -> str:
    """Create or top up a customer's Django Oscar store-credit account via oscar_accounts.

    Blocked automatically if the amount exceeds ₹2,500 (~$30 USD) or if the message
    contains anger, formal complaints, or legal threats — in that case call `escalate_to_human_manager`.
    """
    return _dump(
        _issue_store_credit(
            email=email,
            amount=amount,
            reason=reason,
            customer_message=customer_message,
        )
    )


@tool("check_order_status")
def check_order_status(order_number: str) -> str:
    """Look up a live Django Oscar order by order number (e.g. '100001' or '#100002')."""
    return _dump(_lookup_order(order_number))


def _track_courier_awb(identifier: str) -> dict:
    clean = str(identifier).strip().lstrip("#")
    shipment = (
        ShipmentTracking.objects.select_related("order", "origin_hub")
        .filter(Q(order__number=clean) | Q(awb_number__iexact=clean) | Q(reverse_awb_number__iexact=clean))
        .first()
    )
    if not shipment:
        return {"error": f"No shipment or AWB tracking record found for '{identifier}'."}

    live_data = fetch_shiprocket_tracking(shipment.awb_number)
    return {
        "order_number": shipment.order.number,
        "awb_number": shipment.awb_number,
        "reverse_awb_number": shipment.reverse_awb_number,
        "courier_partner": shipment.courier_partner,
        "origin_hub": shipment.origin_hub.name if shipment.origin_hub else None,
        "current_status": shipment.current_status,
        "tracking_source": "shiprocket_live" if live_data else "local_db",
        "tracking_history": shipment.tracking_history or [],
        "live_shiprocket_payload": live_data,
    }


def _schedule_reverse_pickup(
    order_number: str, reason: str, customer_message: str = ""
) -> dict:
    clean = str(order_number).strip().lstrip("#")
    shipment = (
        ShipmentTracking.objects.select_related("order", "origin_hub")
        .filter(order__number=clean)
        .first()
    )
    if not shipment:
        return {"error": f"No shipment record found for order '{clean}'."}

    order_total = getattr(shipment.order, "total_incl_tax", None)
    guardrail = _check_hitl_guardrail(
        text=f"{reason} {customer_message}", amount_usd=order_total
    )
    if guardrail:
        return guardrail

    if shipment.current_status == ShipmentTracking.STATUS_RETURN_SCHEDULED:
        return {
            "error": (
                f"Return pickup is already scheduled for order #{clean} "
                f"(Reverse AWB: {shipment.reverse_awb_number})."
            )
        }

    if shipment.current_status != ShipmentTracking.STATUS_DELIVERED:
        return {
            "error": (
                f"Order #{clean} is currently '{shipment.current_status}' and is not eligible "
                "for return pickup. Only 'Delivered' orders can schedule a reverse pickup."
            )
        }

    clean_reason = (reason or "Customer requested return").strip()
    return schedule_reverse_awb(shipment, reason=clean_reason)


@tool("track_courier_awb")
def track_courier_awb(identifier: str) -> str:
    """Track a courier shipment by Oscar order number (e.g. '100004') or AWB number (e.g. 'SR104829104IN')."""
    return _dump(_track_courier_awb(identifier))


@tool("schedule_reverse_pickup")
def schedule_reverse_pickup(
    order_number: str, reason: str, customer_message: str = ""
) -> str:
    """Schedule a reverse pickup for a Delivered order, generating a reverse AWB and updating status to 'Return Pickup Scheduled'.

    Blocked automatically for high-value orders (>₹2,500 / ~$30 USD) or angry/legal-threat messages —
    in that case call `escalate_to_human_manager` instead.
    """
    return _dump(
        _schedule_reverse_pickup(
            order_number=order_number,
            reason=reason,
            customer_message=customer_message,
        )
    )


def _next_po_number() -> str:
    year = timezone.now().year
    prefix = f"PO-{year}-"
    existing = PurchaseOrderDraft.objects.filter(po_number__startswith=prefix).count()
    seq = existing + 1
    while PurchaseOrderDraft.objects.filter(po_number=f"{prefix}{seq:03d}").exists():
        seq += 1
    return f"{prefix}{seq:03d}"


def _audit_regional_stock_and_draft_po(threshold: int = 10) -> dict:
    cutoff = max(1, int(threshold))
    hub_codes = [h["code"] for h in REGIONAL_HUBS]
    low_records = (
        StockRecord.objects.select_related("partner", "product")
        .filter(partner__code__in=hub_codes, num_in_stock__lt=cutoff)
        .order_by("partner__name", "num_in_stock", "product__title")
    )

    drafted = []
    skipped_duplicates = 0
    for sr in low_records:
        exists_open = PurchaseOrderDraft.objects.filter(
            warehouse_partner=sr.partner,
            product=sr.product,
            status=PurchaseOrderDraft.STATUS_PENDING,
        ).exists()
        if exists_open:
            skipped_duplicates += 1
            continue

        current_qty = sr.num_in_stock or 0
        reorder_qty = max(25, (cutoff * 3) - current_qty)
        po_number = _next_po_number()
        email_body = (
            f"Subject: Restock Purchase Order {po_number} — {sr.partner.name}\n\n"
            f"Dear Supplier Operations Team,\n\n"
            f"Our automated warehouse audit flagged low inventory at {sr.partner.name}.\n"
            f"Please confirm dispatch of the following replenishment order:\n\n"
            f"  - PO Number: {po_number}\n"
            f"  - Product: {sr.product.title}\n"
            f"  - UPC / Hub SKU: {sr.product.upc or 'N/A'} / {sr.partner_sku}\n"
            f"  - Current Stock: {current_qty} unit(s) (threshold: < {cutoff})\n"
            f"  - Requested Reorder Qty: {reorder_qty} unit(s)\n"
            f"  - Delivery Hub: {sr.partner.name}\n\n"
            f"Kindly reply with dispatch ETA and invoice confirmation.\n\n"
            f"Regards,\n"
            f"Inventory Operations — Oscar Concierge Store"
        )
        po = PurchaseOrderDraft.objects.create(
            po_number=po_number,
            warehouse_partner=sr.partner,
            product=sr.product,
            current_stock=current_qty,
            recommended_reorder_qty=reorder_qty,
            drafted_supplier_email=email_body,
            status=PurchaseOrderDraft.STATUS_PENDING,
        )
        drafted.append(
            {
                "po_number": po.po_number,
                "warehouse": sr.partner.name,
                "product": sr.product.title,
                "upc": sr.product.upc,
                "current_stock": current_qty,
                "recommended_reorder_qty": reorder_qty,
                "status": po.status,
            }
        )

    return {
        "threshold": cutoff,
        "low_stock_records_found": low_records.count(),
        "drafted_count": len(drafted),
        "skipped_existing_open_pos": skipped_duplicates,
        "drafted_pos": drafted,
    }


def _next_ticket_id() -> str:
    seq = EscalationTicket.objects.count() + 101
    while EscalationTicket.objects.filter(ticket_id=f"ESC-{seq}").exists():
        seq += 1
    return f"ESC-{seq}"


def _escalate_to_human_manager(
    reason: str,
    customer_message: str,
    proposed_action: str,
    order_number: str = "",
) -> dict:
    raw_reason = (reason or "").strip().lower()
    if "value" in raw_reason or "refund" in raw_reason or "credit" in raw_reason:
        norm_reason = EscalationTicket.REASON_HIGH_VALUE
    elif "sentiment" in raw_reason or "angry" in raw_reason or "complaint" in raw_reason or "legal" in raw_reason:
        norm_reason = EscalationTicket.REASON_SENTIMENT
    else:
        norm_reason = EscalationTicket.REASON_POLICY

    clean_order = str(order_number or "").strip().lstrip("#") or None
    ticket = EscalationTicket.objects.create(
        ticket_id=_next_ticket_id(),
        order_number=clean_order,
        customer_message=(customer_message or _active_message.get()).strip(),
        escalation_reason=norm_reason,
        proposed_action=proposed_action.strip(),
        status=EscalationTicket.STATUS_OPEN,
    )
    return {
        "ticket_id": ticket.ticket_id,
        "order_number": ticket.order_number,
        "escalation_reason": ticket.escalation_reason,
        "status": ticket.status,
        "proposed_action": ticket.proposed_action,
        "message": (
            f"Escalation ticket {ticket.ticket_id} created for manager review. "
            "Reassure the customer that a senior support manager will follow up promptly."
        ),
    }


@tool("audit_regional_stock_and_draft_po")
def audit_regional_stock_and_draft_po(threshold: int = 10) -> str:
    """Scan regional Indian warehouses (Ludhiana, Mumbai, Bengaluru) for SKUs below `threshold` stock and draft non-duplicate supplier PurchaseOrderDraft records."""
    return _dump(_audit_regional_stock_and_draft_po(threshold=threshold))


@tool("escalate_to_human_manager")
def escalate_to_human_manager(
    reason: str,
    customer_message: str,
    proposed_action: str,
    order_number: str = "",
) -> str:
    """Create a Human-in-the-Loop EscalationTicket for manager review when guardrails block automatic refunds/credits or detect angry/legal-threat messages."""
    return _dump(
        _escalate_to_human_manager(
            reason=reason,
            customer_message=customer_message,
            proposed_action=proposed_action,
            order_number=order_number,
        )
    )
