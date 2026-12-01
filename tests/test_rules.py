from dataclasses import replace
from decimal import Decimal

import pytest

from conftest import KEY, NOW, FakeBestBuy, routes
from pokemon_tracker.collectors.bestbuy import BestBuy, collect
from pokemon_tracker.core import Observation, identity_ok, load_registry, miles, money
from pokemon_tracker.notify import parse_ledger, marker
from pokemon_tracker.rules import Ledger, assess, decide


def obs(**kw):
    base = dict(retailer="bestbuy", native_id="6685559", product_id="pkmn-30th-etb", kind="ETB", store_id="101",
                store_name="Best Buy Test North", address="1 Main St, Wichita, KS", distance_miles=2.0,
                channel="pickup", status="in_stock", confidence="high", price=Decimal("69.99"), observed_at=NOW,
                product_url="https://www.bestbuy.com/site/6685559.p")
    base.update(kw)
    return Observation(**base)


@pytest.mark.parametrize("kind,price,ok", [
    ("ETB", "100.00", True), ("ETB", "100.01", False), ("ETB_BUNDLE", "150.00", True), ("ETB_BUNDLE", "150.01", False),
    ("UPC", "250.00", True), ("UPC", "250.01", False)])
def test_price_ceilings_are_inclusive_to_the_cent(cfg, kind, price, ok):
    assert assess(obs(kind=kind, price=Decimal(price)), cfg)[0] is ok


@pytest.mark.parametrize("change,reason", [
    (dict(price=None), "price unknown"), (dict(seller="marketplace"), "not sold by the retailer itself"),
    (dict(channel="online"), "not a local pickup"), (dict(distance_miles=30.1), "outside"),
    (dict(distance_miles=None), "distance unknown"), (dict(identity="unverified"), "identity not verified"),
    (dict(status="unknown"), "status unknown"), (dict(confidence="reported"), "confidence reported")])
def test_nothing_doubtful_can_alert(cfg, change, reason):
    ok, why = assess(obs(**change), cfg)
    assert not ok and any(reason in w for w in why)


def test_money_rejects_placeholders():
    assert money(0) is None and money("abc") is None and money(True) is None and money(-1) is None
    assert money("69.99") == Decimal("69.99") and money(70) == Decimal("70.00")


def test_identity_needs_every_phrase():
    reg = load_registry()
    etb = next(x for x in reg.listings if x.native_id == "6685559")
    assert identity_ok(etb, "Pokémon TCG: 30th Celebration Elite Trainer Box")
    assert not identity_ok(etb, "Pokemon TCG: Temporal Forces Elite Trainer Box")


def test_center_is_the_zip_centroid_not_a_home(cfg):
    assert cfg["postal_code"] == "67205" and "ZIP" in cfg["center"]["label"]
    assert miles(37.7622, -97.4280, 37.7622, -97.4280) == 0


def test_collect_uses_our_distance_and_reports_every_local_store(cfg, registry):
    fake = FakeBestBuy(routes(etb_stores=(101, 103), low=True))
    result = collect(BestBuy(KEY, get=fake, pause=0), registry, cfg, NOW)
    assert result.ok and result.requests == 10   # + ETB catalog search and one other-set ETB
    by = {(o.native_id, o.store_id): o for o in result.observations}
    assert set(s for _, s in by) == {"101", "102"}          # 103 is ~75 mi away; 104 has no coordinates
    assert by[("6685559", "101")].status == "limited" and by[("6685559", "101")].confidence == "high"
    assert by[("6685559", "102")].status == "not_listed" and by[("6685563", "101")].status == "not_listed"
    assert by[("6685559", "101")].identity == "verified" and by[("6685559", "101")].price == Decimal("69.99")
    assert all("apiKey=TESTKEY123" in u and u.startswith("https://api.bestbuy.com/v1") for u in fake.urls)


def test_a_failed_product_is_unknown_not_out_of_stock(cfg, registry):
    import urllib.error
    r = routes()
    r["/products/6685563/stores.json"] = urllib.error.HTTPError("u?apiKey=TESTKEY123", 503, "x", {}, None)
    result = collect(BestBuy(KEY, get=FakeBestBuy(r), pause=0), registry, cfg, NOW)
    assert not result.ok and "HTTP 503" in result.detail and KEY not in result.detail
    assert "6685563" not in {o.native_id for o in result.observations}   # nothing at all for the failed UPC


def test_wrong_catalog_name_never_alerts(cfg, registry):
    result = collect(BestBuy(KEY, get=FakeBestBuy(routes(etb_name="Pokemon TCG: Surging Sparks Elite Trainer Box")),
                             pause=0), registry, cfg, NOW)
    o = next(o for o in result.observations if o.store_id == "101" and o.native_id == "6685559")
    assert o.status == "in_stock" and not assess(o, cfg)[0]


def test_state_machine(cfg):
    o = obs()
    (new,) = decide([o], {}, cfg)
    assert new.kind == "new"
    open_ = {o.key: Ledger(7, "open", Decimal("69.99"), 0)}
    assert decide([o], open_, cfg) == []                                     # repeat: nothing
    assert decide([obs(status="unknown")], open_, cfg) == []                 # unknown: nothing
    (drop,) = decide([obs(price=Decimal("59.99"))], open_, cfg)
    assert drop.kind == "price_drop" and drop.issue_number == 7
    (miss,) = decide([obs(status="not_listed")], open_, cfg)
    assert miss.kind == "miss"
    (gone,) = decide([obs(status="not_listed")], {o.key: Ledger(7, "open", Decimal("69.99"), 1)}, cfg)
    assert gone.kind == "gone"
    (seen,) = decide([o], {o.key: Ledger(7, "open", Decimal("69.99"), 1)}, cfg)
    assert seen.kind == "seen"
    (over,) = decide([obs(price=Decimal("120"))], open_, cfg)
    assert over.kind == "miss"                                               # over the limit now
    (again,) = decide([o], {o.key: Ledger(7, "closed", Decimal("69.99"), 2)}, cfg)
    assert again.kind == "new"                                               # restock after a confirmed gone


def test_ledger_round_trip_prefers_the_open_issue():
    o = obs()
    issues = [{"number": 3, "state": "closed", "body": "x " + marker(o, 2)},
              {"number": 9, "state": "open", "body": "y " + marker(o, 1)}]
    led = parse_ledger(issues)[o.key]
    assert (led.number, led.state, led.misses, led.price) == (9, "open", 1, Decimal("69.99"))
