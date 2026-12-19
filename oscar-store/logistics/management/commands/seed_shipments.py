"""Seed realistic Shiprocket-style shipments and scan histories for Oscar orders."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone
from oscar.apps.address.models import Country
from oscar.apps.catalogue.models import Product
from oscar.apps.order.models import Line, Order, ShippingAddress
from oscar.apps.partner.models import Partner

from logistics.models import ShipmentTracking

User = get_user_model()


def _ts(hours_ago: int) -> str:
    return (timezone.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Command(BaseCommand):
    help = "Seed realistic courier AWB ShipmentTracking records and sample multi-city orders."

    def handle(self, *args, **options) -> None:
        india, _ = Country.objects.get_or_create(
            iso_3166_1_a2="IN",
            defaults={"name": "INDIA", "printable_name": "India"},
        )
        shopper = User.objects.filter(email="shopper@example.com").first() or User.objects.first()
        hubs = {
            p.code: p
            for p in Partner.objects.filter(
                code__in=[
                    "north-india-hub-ludhiana",
                    "west-india-hub-mumbai",
                    "south-india-hub-bengaluru",
                ]
            )
        }
        ludhiana = hubs.get("north-india-hub-ludhiana")
        mumbai = hubs.get("west-india-hub-mumbai")
        bengaluru = hubs.get("south-india-hub-bengaluru")
        sample_product = Product.objects.prefetch_related("stockrecords").first()

        # Ensure sample orders #100004 (In Transit) & #100005 (Delivered) exist for return/tracking demos
        extra_orders = [
            ("100004", "Shipped", "141001", "Ludhiana", "Punjab"),
            ("100005", "Delivered", "400001", "Mumbai", "Maharashtra"),
        ]
        for number, status, postcode, city, state in extra_orders:
            if not Order.objects.filter(number=number).exists() and sample_product:
                sr = sample_product.stockrecords.first()
                price = sr.price if sr else Decimal("99.00")
                addr = ShippingAddress.objects.create(
                    first_name="Priya",
                    last_name="Sharma",
                    line1="12 Model Town",
                    line4=city,
                    state=state,
                    postcode=postcode,
                    country=india,
                )
                order = Order.objects.create(
                    number=number,
                    user=shopper,
                    currency="USD",
                    total_incl_tax=price,
                    total_excl_tax=price,
                    shipping_incl_tax=Decimal("0.00"),
                    shipping_excl_tax=Decimal("0.00"),
                    shipping_address=addr,
                    shipping_method="Express Air Courier",
                    shipping_code="express-air",
                    status=status,
                )
                Line.objects.create(
                    order=order,
                    partner=ludhiana or (sr.partner if sr else None),
                    partner_name=(ludhiana.name if ludhiana else "Main Warehouse"),
                    partner_sku=sample_product.upc or "SKU-SAMPLE",
                    stockrecord=sr,
                    product=sample_product,
                    title=sample_product.title,
                    upc=sample_product.upc or "",
                    quantity=1,
                    num_allocated=1,
                    line_price_incl_tax=price,
                    line_price_excl_tax=price,
                    line_price_before_discounts_incl_tax=price,
                    line_price_before_discounts_excl_tax=price,
                    unit_price_incl_tax=price,
                    unit_price_excl_tax=price,
                    status=status,
                )

        # Deterministic, rich tracking records across existing orders
        specs = {
            "100001": {
                "awb": "SR104829101IN",
                "courier": "XpressBees",
                "hub": ludhiana,
                "status": ShipmentTracking.STATUS_MANIFESTED,
                "history": [
                    {"timestamp": _ts(4), "status": "Manifested", "location": "Ludhiana, PB", "activity": "Pickup manifest generated at North_India_Hub_Ludhiana"},
                ],
            },
            "100002": {
                "awb": "SR104829102IN",
                "courier": "BlueDart Air",
                "hub": mumbai,
                "status": ShipmentTracking.STATUS_IN_TRANSIT,
                "history": [
                    {"timestamp": _ts(48), "status": "Manifested", "location": "Bhiwandi, Mumbai, MH", "activity": "Shipment picked up from West_India_Hub_Mumbai"},
                    {"timestamp": _ts(30), "status": "In Transit", "location": "Ahmedabad Air Hub, GJ", "activity": "Arrived at sorting facility and bagged for linehaul"},
                    {"timestamp": _ts(10), "status": "In Transit", "location": "Delhi Indira Gandhi Hub, DL", "activity": "In transit to destination hub"},
                ],
            },
            "100003": {
                "awb": "SR104829103IN",
                "courier": "Delhivery Surface",
                "hub": bengaluru,
                "status": ShipmentTracking.STATUS_DELIVERED,
                "history": [
                    {"timestamp": _ts(96), "status": "Manifested", "location": "Peenya, Bengaluru, KA", "activity": "Dispatched from South_India_Hub_Bengaluru"},
                    {"timestamp": _ts(60), "status": "In Transit", "location": "Hyderabad Hub, TS", "activity": "Reached regional transit hub"},
                    {"timestamp": _ts(28), "status": "Out for Delivery", "location": "Pune Delivery Centre, MH", "activity": "Out for delivery with executive"},
                    {"timestamp": _ts(22), "status": "Delivered", "location": "Pune, MH", "activity": "Delivered to recipient (OTP verified)"},
                ],
            },
            "100004": {
                "awb": "SR104829104IN",
                "courier": "Delhivery Surface",
                "hub": ludhiana,
                "status": ShipmentTracking.STATUS_IN_TRANSIT,
                "history": [
                    {"timestamp": _ts(36), "status": "Manifested", "location": "Ludhiana, PB", "activity": "Picked up from North_India_Hub_Ludhiana"},
                    {"timestamp": _ts(18), "status": "In Transit", "location": "Ambala Hub, HR", "activity": "Departed Ambala sorting center"},
                    {"timestamp": _ts(6), "status": "In Transit", "location": "Chandigarh Gateway, CH", "activity": "Scanned at destination regional gateway"},
                ],
            },
            "100005": {
                "awb": "SR104829105IN",
                "courier": "BlueDart Air",
                "hub": mumbai,
                "status": ShipmentTracking.STATUS_DELIVERED,
                "history": [
                    {"timestamp": _ts(84), "status": "Manifested", "location": "Bhiwandi, Mumbai, MH", "activity": "Picked up from West_India_Hub_Mumbai"},
                    {"timestamp": _ts(50), "status": "In Transit", "location": "Mumbai Central Hub, MH", "activity": "Sorted for local city dispatch"},
                    {"timestamp": _ts(20), "status": "Out for Delivery", "location": "Fort Delivery Office, Mumbai, MH", "activity": "Assigned to delivery executive"},
                    {"timestamp": _ts(15), "status": "Delivered", "location": "Mumbai, MH", "activity": "Delivered — signed by recipient"},
                ],
            },
        }

        seeded = 0
        for order_number, cfg in specs.items():
            order = Order.objects.filter(number=order_number).first()
            if not order:
                continue
            ShipmentTracking.objects.update_or_create(
                order=order,
                defaults={
                    "awb_number": cfg["awb"],
                    "courier_partner": cfg["courier"],
                    "origin_hub": cfg["hub"],
                    "current_status": cfg["status"],
                    "tracking_history": cfg["history"],
                    "reverse_awb_number": None,
                    "reverse_reason": "",
                },
            )
            seeded += 1
            self.stdout.write(
                f"  Order #{order.number} -> {cfg['awb']} ({cfg['courier']}, {cfg['status']})"
            )

        self.stdout.write(
            self.style.SUCCESS(f"Seeded {seeded} ShipmentTracking records.")
        )
