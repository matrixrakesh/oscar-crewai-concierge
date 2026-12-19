"""Seed multi-warehouse Indian regional fulfillment hubs and StockRecords."""

from __future__ import annotations

from decimal import Decimal

from django.core.management.base import BaseCommand
from oscar.apps.address.models import Country
from oscar.apps.catalogue.models import Product
from oscar.apps.partner.models import Partner, PartnerAddress, StockRecord

HUBS = [
    {
        "code": "north-india-hub-ludhiana",
        "name": "North_India_Hub_Ludhiana",
        "line1": "Industrial Area A, GT Road",
        "line4": "Ludhiana",
        "state": "Punjab",
        "postcode": "141001",
    },
    {
        "code": "west-india-hub-mumbai",
        "name": "West_India_Hub_Mumbai",
        "line1": "Bhiwandi Logistics Park, NH-3",
        "line4": "Mumbai",
        "state": "Maharashtra",
        "postcode": "400001",
    },
    {
        "code": "south-india-hub-bengaluru",
        "name": "South_India_Hub_Bengaluru",
        "line1": "Peenya Industrial Estate, Phase 2",
        "line4": "Bengaluru",
        "state": "Karnataka",
        "postcode": "560001",
    },
]

# Intentional regional stock mix (UPC -> hub stock counts: Ludhiana, Mumbai, Bengaluru)
# Designed so every region has some local stock and some inter-warehouse transfer cases.
STOCK_MATRIX: dict[str, tuple[int, int, int]] = {
    "OSC-HD-BLK-M": (15, 0, 8),     # In Ludhiana & Bengaluru; OOS in Mumbai
    "OSC-HD-BLK-L": (0, 12, 6),     # OOS in Ludhiana; In Mumbai & Bengaluru
    "OSC-SH-RUN-10": (9, 14, 0),    # In Ludhiana & Mumbai; OOS in Bengaluru
    "OSC-SH-RUN-11": (0, 7, 5),     # OOS in Ludhiana; In Mumbai & Bengaluru
    "OSC-AC-BP-24": (20, 18, 12),   # In stock across all 3 hubs
    "OSC-AC-BTL-750": (0, 0, 25),   # Only in Bengaluru (tests cross-region routing)
    "OSC-BK-AI-01": (22, 10, 18),   # Books in stock across all 3 hubs
    "OSC-JK-RN-M": (6, 0, 0),       # Only in Ludhiana
}


class Command(BaseCommand):
    help = "Seed three regional Indian fulfillment warehouse hubs and distribute product stock."

    def handle(self, *args, **options) -> None:
        india, _ = Country.objects.get_or_create(
            iso_3166_1_a2="IN",
            defaults={"name": "INDIA", "printable_name": "India"},
        )

        partners: list[Partner] = []
        for spec in HUBS:
            partner, created = Partner.objects.update_or_create(
                code=spec["code"],
                defaults={"name": spec["name"]},
            )
            PartnerAddress.objects.update_or_create(
                partner=partner,
                defaults={
                    "title": "",
                    "first_name": "",
                    "last_name": "",
                    "line1": spec["line1"],
                    "line4": spec["line4"],
                    "state": spec["state"],
                    "postcode": spec["postcode"],
                    "country": india,
                },
            )
            action = "Created" if created else "Updated"
            self.stdout.write(f"  {action} partner: {partner.name} ({spec['line4']}, {spec['postcode']})")
            partners.append(partner)

        products = list(Product.objects.prefetch_related("stockrecords").order_by("id"))
        if not products:
            self.stdout.write(self.style.WARNING("No products found — run seed_sandbox.py first."))
            return

        total_records = 0
        for product in products:
            base_sr = product.stockrecords.first()
            unit_price = base_sr.price if base_sr else Decimal("49.00")
            currency = base_sr.price_currency if base_sr else "USD"
            counts = STOCK_MATRIX.get(product.upc or "", (5, 5, 5))

            for idx, partner in enumerate(partners):
                qty = counts[idx]
                hub_sku = f"{product.upc or product.id}-{partner.code.split('-')[-1].upper()}"
                StockRecord.objects.update_or_create(
                    product=product,
                    partner=partner,
                    defaults={
                        "partner_sku": hub_sku,
                        "price_currency": currency,
                        "price": unit_price,
                        "num_in_stock": qty,
                    },
                )
                total_records += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {len(partners)} regional Indian warehouse hubs and {total_records} StockRecords across {len(products)} products."
            )
        )
