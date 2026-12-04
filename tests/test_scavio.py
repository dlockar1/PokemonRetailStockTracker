"""Scavio adapters (Target, Dollar General) and the twice-daily paid check, on synthetic replies."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import urllib.error

import pytest

from conftest import NOW
from pokemon_tracker import cli
from pokemon_tracker.collectors.scavio import OutOfCredits, Scavio, dollar_general, target
from pokemon_tracker.rules import assess


def envelope(data, used=1, remaining=2000):
    return {"data": data, "response_time": 1.0, "fetched_at": "2026-12-01T16:00:00Z",
            "credits_used": used, "credits_remaining": remaining}


def target_store(sid, status, qty, pickup=True, in_store=True, ship=False, dist=5.0):
    return {"store_id": sid, "name": f"Test {sid}", "distance_miles": dist, "quantity": qty, "status": status,
            "in_store": in_store, "pickup": pickup, "pickup_date": None, "curbside": False, "ship_to_store": ship,
            "address": f"{sid} Test Rd, Wichita, KS", "phone": "", "hours": []}


class FakePost:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, payload, key):
        self.calls.append((url.split("scavio.dev")[1], payload))
        reply = self.routes(url.split("scavio.dev")[1], payload)
        if isinstance(reply, Exception):
            raise reply
        return reply


def target_routes(stores_by_tcin, prices=None, names=None):
    prices = prices or {"1010892076": 69.99, "1012850570": 249.99, "1012850572": 249.99}
    names = names or {}

    def route(path, payload):
        tcin = payload["tcin"]
        if path.endswith("/product"):
            return envelope({"tcin": tcin, "price": prices.get(tcin), "regular_price": prices.get(tcin),
                             **({"title": names[tcin]} if tcin in names else {})})
        return envelope({"tcin": tcin, "zip": payload["zip"], "radius": payload["radius"], "count": 1,
                         "stores": stores_by_tcin.get(tcin, [])})
    return route


def test_target_reads_stock_quantity_and_price(cfg, registry):
    post = FakePost(target_routes({"1010892076": [target_store("1945", "in_stock", 4),
                                                   target_store("2448", "out_of_stock", 0),
                                                   target_store("9999", "in_stock", 2, pickup=False, in_store=False, ship=True)]}))
    client = Scavio("k", post=post)
    r = target(client, registry, cfg, NOW)
    assert r.ok and client.credits_used == 4                # 3 availability calls + a product call only where stock shows
    etb = {o.store_id: o for o in r.observations if o.native_id == "1010892076"}
    assert etb["1945"].status == "in_stock" and etb["1945"].quantity == 4 and etb["1945"].confidence == "high"
    assert etb["1945"].distance_source == "provider" and assess(etb["1945"], cfg)[0]
    assert etb["2448"].status == "out_of_stock"
    assert etb["9999"].status == "unknown"                  # ship-to-store only is never local stock
    assert ("/api/v1/target/availability", {"tcin": "1010892076", "zip": "67205", "radius": 30}) in post.calls


def test_target_night_upc_needs_its_name_to_say_night(cfg, registry):
    stores = {"1012850572": [target_store("1945", "in_stock", 1)]}
    r = target(Scavio("k", post=FakePost(target_routes(stores))), registry, cfg, NOW)
    (o,) = [o for o in r.observations if o.native_id == "1012850572"]
    assert o.identity == "unverified" and not assess(o, cfg)[0]           # no name: provisional ID can't alert
    named = target_routes(stores, names={"1012850572": "Pokemon TCG 30th Celebration Ultra-Premium Collection Night"})
    r = target(Scavio("k", post=FakePost(named)), registry, cfg, NOW)
    (o,) = [o for o in r.observations if o.native_id == "1012850572"]
    assert o.identity == "verified" and assess(o, cfg)[0]


def test_target_marketplace_never_alerts(cfg, registry):
    def route(path, payload):
        if path.endswith("/product"):
            return envelope({"tcin": payload["tcin"], "price": 69.99, "seller_name": "Some Reseller"})
        return envelope({"stores": [target_store("1945", "in_stock", 3)]})
    r = target(Scavio("k", post=FakePost(route)), registry, cfg, NOW)
    o = next(o for o in r.observations if o.native_id == "1010892076")
    assert o.seller == "marketplace" and not assess(o, cfg)[0]


def dg_routes(stores, price=50):
    def route(path, payload):
        if path.endswith("/stores"):
            return envelope({"total_results": len(stores), "count": len(stores), "stores": stores})
        return envelope({"price": price, "available_quantity": 2, "in_stock": True, "is_sellable": True})
    return route


def dg_store(sid, qty, sellable=True, lat=37.70, lon=-97.30):
    return {"store_id": sid, "address": f"{sid} Test St", "city": "Wichita", "state": "KS", "zip": "67219",
            "latitude": lat, "longitude": lon, "distance_miles": 9.0, "quantity": qty, "in_stock": qty > 0,
            "inventory_status": "x", "is_sellable": sellable, "pickup_eligible": False, "delivery_eligible": False}


def test_dollar_general_sellable_stock_alerts_and_conflicting_stock_is_only_a_lead(cfg, registry):
    post = FakePost(dg_routes([dg_store("1001", 2), dg_store("3144", 2, sellable=False), dg_store("2531", 0)]))
    client = Scavio("k", post=post)
    r = dollar_general(client, registry, cfg, NOW)
    by = {o.store_id: o for o in r.observations}
    assert by["1001"].price == Decimal("50.00") and assess(by["1001"], cfg)[0]
    assert by["3144"].confidence == "reported" and "not sellable" in by["3144"].note and not assess(by["3144"], cfg)[0]
    assert by["2531"].status == "out_of_stock" and by["2531"].price is None
    assert client.credits_used == 7                         # 5 store searches (center + ring) + a price for each in-stock store
    assert by["1001"].distance_source == "computed"


def test_out_of_credits_and_the_cap_stop_paid_calls(cfg, registry):
    with pytest.raises(OutOfCredits):
        target(Scavio("k", post=FakePost(lambda p, b: urllib.error.HTTPError("u", 402, "x", {}, None))), registry, cfg, NOW)
    client = Scavio("k", post=FakePost(target_routes({})), budget=2)
    with pytest.raises(OutOfCredits):
        target(client, registry, cfg, NOW)
    assert client.credits_used == 2


def ct(h, m):
    return datetime(2026, 12, 1, h + 6, m, tzinfo=timezone.utc)      # Central Standard Time = UTC-6


@pytest.mark.parametrize("when,expected", [
    (ct(9, 55), None), (ct(10, 0), "2026-12-01 10:00"), (ct(10, 45), "2026-12-01 10:00"), (ct(10, 51), None),
    (ct(14, 37), "2026-12-01 14:30"), (ct(15, 30), None)])
def test_paid_check_windows(cfg, when, expected):
    two = {**cfg, "paid_checks": {**cfg["paid_checks"], "times": ["10:00", "14:30"]}}
    assert cli.paid_slot_due(two, {}, when) == expected
    if expected and expected.endswith("14:30"):
        assert cli.paid_slot_due(cfg, {}, when) is None            # settings now: mornings only


def test_paid_check_runs_once_per_slot(cfg):
    cfg = {**cfg, "paid_checks": {**cfg["paid_checks"], "times": ["10:00", "14:30"]}}
    state = {"paid": {"done": ["2026-12-01 10:00"]}}
    assert cli.paid_slot_due(cfg, state, ct(10, 15)) is None
    assert cli.paid_slot_due(cfg, state, ct(14, 31)) == "2026-12-01 14:30"


def test_summary_lists_qualifying_first_then_leads(cfg, registry):
    from pokemon_tracker.core import Observation
    base = dict(retailer="dollargeneral", native_id="196214158801", product_id="pkmn-30th-etb", kind="ETB",
                store_name="Dollar General", channel="shelf", observed_at=NOW, product_url="u", distance_miles=8.0)
    obs = [Observation(store_id="1", address="1 A St", status="in_stock", confidence="probable", price=Decimal("50.00"), quantity=2, **base),
           Observation(store_id="2", address="2 B St", status="in_stock", confidence="reported", price=Decimal("50.00"),
                       quantity=2, note="units on hand but not sellable", **base)]
    health = {"target": {"state": "ok", "detail": ""}, "dollargeneral": {"state": "ok", "detail": ""}}
    text = cli._summary(obs, health, cfg, {"pkmn-30th-etb": "30th Celebration ETB"}, {"used": 14})
    lines = text.splitlines()
    assert lines[0] == "Target: none in stock at 0 stores within 30 mi"
    assert lines[1].startswith("Dollar General QUALIFIES: 30th Celebration ETB x2 $50.00 - 1 A St")
    assert "lead" in lines[2] and "not sellable" in lines[2]
    assert lines[-1] == "Credits this month: 14 of 1300"


def test_paid_checks_pause_until_a_date(cfg):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/Chicago")
    c = {**cfg, "paid_checks": {**cfg["paid_checks"], "times": ["10:00"], "paused_until": "2027-02-01"}}
    assert cli.paid_slot_due(c, {}, datetime(2027, 1, 31, 10, 5, tzinfo=tz)) is None
    assert cli.paid_slot_due(c, {}, datetime(2027, 2, 1, 10, 5, tzinfo=tz)) == "2027-02-01 10:00"
