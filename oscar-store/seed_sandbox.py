"""Idempotent seed script for the Django Oscar sandbox (catalog, users, range, orders)."""

from __future__ import annotations

import os
import sys
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oscar_store.settings")

import django

django.setup()

from django.contrib.auth import get_user_model
from oscar.apps.address.models import Country
from oscar.apps.catalogue.categories import create_from_breadcrumbs
from oscar.apps.catalogue.models import (
    Product,
    ProductAttribute,
    ProductAttributeValue,
    ProductCategory,
    ProductClass,
)
from oscar.apps.offer.models import Range
from oscar.apps.order.models import Line, Order, ShippingAddress
from oscar.apps.partner.models import Partner, StockRecord

User = get_user_model()


def ensure_users() -> tuple[User, User]:
    admin, created = User.objects.get_or_create(
        email="admin@example.com",
        defaults={"username": "admin", "is_staff": True, "is_superuser": True},
    )
    if created or not admin.is_superuser:
        admin.is_staff = True
        admin.is_superuser = True
        admin.set_password("admin")
        admin.save()

    shopper, s_created = User.objects.get_or_create(
        email="shopper@example.com",
        defaults={"username": "shopper", "first_name": "Alex", "last_name": "Mercer"},
    )
    if s_created:
        shopper.set_password("shopper123")
        shopper.save()
    return admin, shopper


def ensure_partner() -> Partner:
    partner, _ = Partner.objects.get_or_create(code="main-warehouse", defaults={"name": "Main Warehouse"})
    return partner


def ensure_catalog(partner: Partner) -> dict[str, Product]:
    products_by_sku: dict[str, Product] = {}

    apparel_cls, _ = ProductClass.objects.get_or_create(name="Apparel", defaults={"requires_shipping": True, "track_stock": True})
    footwear_cls, _ = ProductClass.objects.get_or_create(name="Footwear", defaults={"requires_shipping": True, "track_stock": True})
    accessories_cls, _ = ProductClass.objects.get_or_create(name="Accessories", defaults={"requires_shipping": True, "track_stock": True})
    books_cls, _ = ProductClass.objects.get_or_create(name="Books", defaults={"requires_shipping": True, "track_stock": True})

    size_attr_a, _ = ProductAttribute.objects.get_or_create(product_class=apparel_cls, code="size", defaults={"name": "Size"})
    color_attr_a, _ = ProductAttribute.objects.get_or_create(product_class=apparel_cls, code="color", defaults={"name": "Color"})
    size_attr_f, _ = ProductAttribute.objects.get_or_create(product_class=footwear_cls, code="size", defaults={"name": "Size"})
    author_attr, _ = ProductAttribute.objects.get_or_create(product_class=books_cls, code="author", defaults={"name": "Author"})

    cat_apparel = create_from_breadcrumbs("Apparel")
    cat_footwear = create_from_breadcrumbs("Footwear")
    cat_accessories = create_from_breadcrumbs("Accessories")
    cat_books = create_from_breadcrumbs("Books")

    def make_standalone(upc: str, title: str, pclass: ProductClass, category, desc: str, price: str, qty: int, attrs=None) -> Product:
        product, _ = Product.objects.get_or_create(
            upc=upc,
            defaults={
                "structure": Product.STANDALONE,
                "title": title,
                "description": desc,
                "product_class": pclass,
            },
        )
        ProductCategory.objects.get_or_create(product=product, category=category)
        StockRecord.objects.get_or_create(
            product=product,
            partner=partner,
            partner_sku=upc,
            defaults={
                "price_currency": "USD",
                "price": Decimal(price),
                "num_in_stock": qty,
            },
        )
        if attrs:
            for attr, val in attrs:
                ProductAttributeValue.objects.update_or_create(
                    product=product, attribute=attr, defaults={"value_text": val}
                )
        products_by_sku[upc] = product
        return product

    make_standalone(
        "OSC-HD-BLK-M",
        "Merino Wool Travel Hoodie (Medium, Charcoal)",
        apparel_cls,
        cat_apparel,
        "Breathable mid-weight merino wool hoodie ideal for daily wear and long flights. Odor-resistant and temperature regulating.",
        "129.00",
        18,
        [(size_attr_a, "M"), (color_attr_a, "Charcoal")],
    )
    make_standalone(
        "OSC-HD-BLK-L",
        "Merino Wool Travel Hoodie (Large, Charcoal)",
        apparel_cls,
        cat_apparel,
        "Breathable mid-weight merino wool hoodie ideal for daily wear and long flights. Odor-resistant and temperature regulating.",
        "129.00",
        12,
        [(size_attr_a, "L"), (color_attr_a, "Charcoal")],
    )
    make_standalone(
        "OSC-SH-RUN-10",
        "AeroStride Trail Running Shoes (US 10)",
        footwear_cls,
        cat_footwear,
        "Lightweight waterproof trail runners with Vibram grip outsoles and cushioned EVA midsole.",
        "145.00",
        9,
        [(size_attr_f, "US 10")],
    )
    make_standalone(
        "OSC-SH-RUN-11",
        "AeroStride Trail Running Shoes (US 11)",
        footwear_cls,
        cat_footwear,
        "Lightweight waterproof trail runners with Vibram grip outsoles and cushioned EVA midsole.",
        "145.00",
        0,
        [(size_attr_f, "US 11")],
    )
    make_standalone(
        "OSC-AC-BP-24",
        "Commuter Weatherproof Backpack 24L",
        accessories_cls,
        cat_accessories,
        "Matte recycled nylon backpack with padded 16-inch laptop sleeve, hidden passport pocket, and YKK AquaGuard zippers.",
        "98.50",
        25,
    )
    make_standalone(
        "OSC-AC-BTL-750",
        "Insulated Titanium Water Bottle 750ml",
        accessories_cls,
        cat_accessories,
        "Double-wall vacuum insulated bottle that keeps drinks cold 24 hours or hot 12 hours.",
        "39.00",
        42,
    )
    make_standalone(
        "OSC-BK-AI-01",
        "Designing Autonomous Commerce Systems",
        books_cls,
        cat_books,
        "Practical guide to building multi-agent AI assistants on top of modern e-commerce platforms.",
        "44.00",
        30,
        [(author_attr, "Dr. Elena Vance")],
    )
    make_standalone(
        "OSC-JK-RN-M",
        "Packable Alpine Rain Jacket (Medium, Pine)",
        apparel_cls,
        cat_apparel,
        "3-layer seam-sealed rain shell that folds into its own chest pocket. Windproof and breathable.",
        "179.00",
        7,
        [(size_attr_a, "M"), (color_attr_a, "Pine")],
    )

    # Ensure an "All products" Range exists for dynamic vouchers
    all_range, _ = Range.objects.get_or_create(
        name="All products",
        defaults={"includes_all_products": True, "description": "Applies to every product in the catalog."},
    )
    if not all_range.includes_all_products:
        all_range.includes_all_products = True
        all_range.save()

    return products_by_sku


def ensure_orders(shopper: User, partner: Partner, products: dict[str, Product]) -> None:
    country, _ = Country.objects.get_or_create(iso_3166_1_a2="US", defaults={"printable_name": "United States", "name": "United States"})

    sample_orders = [
        {
            "number": "100001",
            "status": "Pending",
            "items": [("OSC-HD-BLK-M", 1), ("OSC-AC-BTL-750", 1)],
            "shipping": Decimal("9.99"),
        },
        {
            "number": "100002",
            "status": "Shipped",
            "items": [("OSC-SH-RUN-10", 1)],
            "shipping": Decimal("0.00"),
        },
        {
            "number": "100003",
            "status": "Delivered",
            "items": [("OSC-AC-BP-24", 1), ("OSC-BK-AI-01", 1)],
            "shipping": Decimal("7.50"),
        },
    ]

    for spec in sample_orders:
        existing = Order.objects.filter(number=spec["number"]).first()
        if existing:
            if existing.lines.exists():
                continue
            existing.delete()
        addr = ShippingAddress.objects.create(
            first_name="Alex",
            last_name="Mercer",
            line1="742 Evergreen Terrace",
            line4="Austin",
            state="TX",
            postcode="78701",
            country=country,
        )
        items_total = Decimal("0.00")
        for sku, qty in spec["items"]:
            sr = products[sku].stockrecords.first()
            items_total += sr.price * qty
        shipping = spec["shipping"]
        total = items_total + shipping

        order = Order.objects.create(
            number=spec["number"],
            user=shopper,
            guest_email="",
            currency="USD",
            total_incl_tax=total,
            total_excl_tax=total,
            shipping_incl_tax=shipping,
            shipping_excl_tax=shipping,
            shipping_address=addr,
            shipping_method="Standard Courier",
            shipping_code="standard",
            status=spec["status"],
        )
        for sku, qty in spec["items"]:
            product = products[sku]
            sr = product.stockrecords.first()
            line_total = sr.price * qty
            Line.objects.create(
                order=order,
                partner=partner,
                partner_name=partner.name,
                partner_sku=sku,
                stockrecord=sr,
                product=product,
                title=product.title,
                upc=sku,
                quantity=qty,
                num_allocated=qty,
                line_price_incl_tax=line_total,
                line_price_excl_tax=line_total,
                line_price_before_discounts_incl_tax=line_total,
                line_price_before_discounts_excl_tax=line_total,
                unit_price_incl_tax=sr.price,
                unit_price_excl_tax=sr.price,
                status=spec["status"],
            )


def main() -> None:
    admin, shopper = ensure_users()
    partner = ensure_partner()
    products = ensure_catalog(partner)
    ensure_orders(shopper, partner, products)
    print(f"Seed complete! Products: {Product.objects.count()}, Orders: {Order.objects.count()}, Ranges: {Range.objects.count()}")
    print(f"Admin:   {admin.email} / admin")
    print(f"Shopper: {shopper.email} / shopper123")


if __name__ == "__main__":
    main()
