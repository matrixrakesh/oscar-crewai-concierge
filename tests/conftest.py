"""Shared pytest fixtures for Oscar Autonomous Commerce Crew tests."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from oscar.apps.address.models import Country
from oscar.apps.catalogue.models import Product, ProductClass
from oscar.apps.order.models import Order, ShippingAddress
from oscar.apps.partner.models import Partner, StockRecord
from oscar_store.compat import apply_oscar_accounts_patch

User = get_user_model()


@pytest.fixture(autouse=True)
def clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def ensure_oscar_accounts_patch():
    apply_oscar_accounts_patch()


@pytest.fixture
def india(db):
    country, _ = Country.objects.get_or_create(
        iso_3166_1_a2="IN", defaults={"name": "INDIA", "printable_name": "India"}
    )
    return country


@pytest.fixture
def regional_hubs(db):
    ludhiana, _ = Partner.objects.get_or_create(
        code="north-india-hub-ludhiana", defaults={"name": "North_India_Hub_Ludhiana"}
    )
    mumbai, _ = Partner.objects.get_or_create(
        code="west-india-hub-mumbai", defaults={"name": "West_India_Hub_Mumbai"}
    )
    bengaluru, _ = Partner.objects.get_or_create(
        code="south-india-hub-bengaluru", defaults={"name": "South_India_Hub_Bengaluru"}
    )
    return {"ludhiana": ludhiana, "mumbai": mumbai, "bengaluru": bengaluru}


@pytest.fixture
def sample_products(db, regional_hubs):
    pclass, _ = ProductClass.objects.get_or_create(
        name="Footwear", defaults={"requires_shipping": True, "track_stock": True}
    )
    shoes_in, _ = Product.objects.get_or_create(
        upc="TEST-SH-10",
        defaults={
            "structure": Product.STANDALONE,
            "title": "Test Trail Shoes US 10",
            "product_class": pclass,
        },
    )
    shoes_oos, _ = Product.objects.get_or_create(
        upc="TEST-SH-11",
        defaults={
            "structure": Product.STANDALONE,
            "title": "Test Trail Shoes US 11",
            "product_class": pclass,
        },
    )
    # In stock in Ludhiana (12), out of stock in Mumbai (0), low stock in Bengaluru (4)
    StockRecord.objects.create(
        product=shoes_in,
        partner=regional_hubs["ludhiana"],
        partner_sku="TEST-SH-10-LDH",
        price_currency="USD",
        price=Decimal("100.00"),
        num_in_stock=12,
    )
    StockRecord.objects.create(
        product=shoes_in,
        partner=regional_hubs["mumbai"],
        partner_sku="TEST-SH-10-BOM",
        price_currency="USD",
        price=Decimal("100.00"),
        num_in_stock=0,
    )
    StockRecord.objects.create(
        product=shoes_in,
        partner=regional_hubs["bengaluru"],
        partner_sku="TEST-SH-10-BLR",
        price_currency="USD",
        price=Decimal("100.00"),
        num_in_stock=4,
    )
    # Out of stock in Ludhiana (0), in stock in Mumbai (15)
    StockRecord.objects.create(
        product=shoes_oos,
        partner=regional_hubs["ludhiana"],
        partner_sku="TEST-SH-11-LDH",
        price_currency="USD",
        price=Decimal("100.00"),
        num_in_stock=0,
    )
    StockRecord.objects.create(
        product=shoes_oos,
        partner=regional_hubs["mumbai"],
        partner_sku="TEST-SH-11-BOM",
        price_currency="USD",
        price=Decimal("100.00"),
        num_in_stock=15,
    )
    return {"shoes_in": shoes_in, "shoes_oos": shoes_oos}


@pytest.fixture
def sample_order(db, india, regional_hubs):
    addr = ShippingAddress.objects.create(
        first_name="Alex",
        last_name="Mercer",
        line1="12 Model Town",
        line4="Ludhiana",
        state="Punjab",
        postcode="141001",
        country=india,
    )
    order = Order.objects.create(
        number="555001",
        currency="USD",
        total_incl_tax=Decimal("20.00"),
        total_excl_tax=Decimal("20.00"),
        shipping_incl_tax=Decimal("0.00"),
        shipping_excl_tax=Decimal("0.00"),
        shipping_address=addr,
        status="Pending",
    )
    return order


@pytest.fixture
def staff_user(db):
    return User.objects.create_superuser(
        username="ops_admin", email="ops@example.com", password="strong-test-password"
    )
