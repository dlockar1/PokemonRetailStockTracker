"""Synthetic Best Buy replies (same shapes as the official API docs). No real store data or keys."""
from __future__ import annotations

from datetime import datetime, timezone
import urllib.error

import pytest

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
KEY = "TESTKEY123"

STORES = {"stores": [
    {"storeId": 101, "name": "Test North", "address": "1 Main St", "city": "Wichita", "region": "KS", "lat": 37.75, "lng": -97.42},
    {"storeId": 102, "name": "Test East", "address": "2 Oak St", "city": "Wichita", "region": "KS", "lat": 37.69, "lng": -97.21},
    {"storeId": 103, "name": "Test Far", "address": "3 Elm St", "city": "Salina", "region": "KS", "lat": 38.84, "lng": -97.61},
    {"storeId": 104, "name": "No Coordinates", "address": "4 Pine St", "city": "Wichita", "region": "KS"},
]}


def catalog(sku, name, price):
    return {"sku": sku, "name": name, "salePrice": price, "url": f"https://www.bestbuy.com/site/{sku}.p"}


class FakeBestBuy:
    """routes: substring of the URL path -> dict reply or an exception to raise."""

    def __init__(self, routes):
        self.routes, self.urls = routes, []

    def __call__(self, url):
        self.urls.append(url)
        path = url.split("/v1", 1)[1].split("?", 1)[0]
        for fragment, reply in self.routes.items():
            if fragment in path:
                if isinstance(reply, Exception):
                    raise reply
                return reply
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)


def routes(etb_price=69.99, etb_stores=(101,), upc_price=249.99, upc_stores=(), low=False, etb_name=None):
    return {
        "/stores(": STORES,
        "/products/6685559.json": catalog(6685559, etb_name or "Pokemon TCG: 30th Celebration Elite Trainer Box", etb_price),
        "/products/6685559/stores.json": {"ispuEligible": True, "stores": [
            {"storeID": str(s), "name": "x", "lowStock": low, "distance": 3.0} for s in etb_stores]},
        "/products/6685563.json": catalog(6685563, "Pokemon TCG: 30th Celebration Ultra Premium Collection - Day or Night", upc_price),
        "/products/6685563/stores.json": {"ispuEligible": True, "stores": [
            {"storeID": str(s), "name": "x", "lowStock": False} for s in upc_stores]},
        "/products(search=pokemon&search=elite&search=trainer&search=box)": {"products": [
            {"sku": 7000001, "name": "Pokemon Trading Card Game: Mega Evolution Perfect Order Elite Trainer Box"},
            {"sku": 7000002, "name": "Pokemon Elite Trainer Box Card Sleeves"},
            {"sku": 6685559, "name": "Pokemon Trading Card Game: 30th Celebration Elite Trainer Box"}]},
        "/products/7000001.json": catalog(7000001, "Pokemon Trading Card Game: Mega Evolution Perfect Order Elite Trainer Box", 54.99),
        "/products/7000001/stores.json": {"ispuEligible": True, "stores": []},
        "/products/6685573.json": catalog(6685573, "Pokemon TCG: 30th Celebration Booster Bundle", 26.99),
        "/products/6685573/stores.json": {"ispuEligible": True, "stores": []},
    }


@pytest.fixture
def cfg():
    """Real settings, minus any pause, so the paid-check tests (dated Dec 2026) exercise the schedule itself."""
    from pokemon_tracker.core import settings
    c = settings()
    c["paid_checks"] = {k: v for k, v in c["paid_checks"].items() if k != "paused_until"}
    return c


@pytest.fixture
def registry():
    from pokemon_tracker.core import load_registry
    return load_registry()
