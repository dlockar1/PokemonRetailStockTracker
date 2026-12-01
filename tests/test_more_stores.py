"""Walmart, Barnes & Noble and Ace through Scavio, and the Booster Bundle limit, on synthetic replies."""
from decimal import Decimal
import urllib.error

from conftest import NOW
from pokemon_tracker import cli
from pokemon_tracker.collectors.scavio import Scavio, ace, barnes_noble, discover, walmart
from pokemon_tracker.rules import assess
from test_scavio import FakePost, envelope

CENTER = (37.7622, -97.4280)


def walmart_routes(seller="INTERNAL", pickup=True, nearby=False, missing=False, name=None):
    def route(path, payload):
        if path == "/api/v1/walmart/stores":
            return envelope({"stores": [
                {"store_id": "9001", "name": "Test West", "address": "1 Test Rd", "latitude": CENTER[0] + 0.02,
                 "longitude": CENTER[1], "distance_miles": 1.4},
                {"store_id": "9002", "name": "Test Far", "address": "2 Test Rd", "latitude": CENTER[0] + 2.0,
                 "longitude": CENTER[1], "distance_miles": 140}]})
        if path == "/api/v1/walmart/product":
            assert payload["store_id"] == "9001" and payload["delivery_zip"] == "67205"
            if missing:
                return urllib.error.HTTPError("u", 404, "x", {}, None)
            return envelope({"name": name or "Pokemon TCG 30th Celebration Elite Trainer Box", "price": 59.97,
                             "seller_type": seller, "is_marketplace_seller": seller != "INTERNAL",
                             "fulfillment": {"pickup": pickup, "available_nearby": nearby, "aisle": "T12"}}, used=2)
        raise AssertionError(path)
    return route


def test_walmart_alerts_only_for_walmart_itself_with_store_pickup(cfg, registry):
    client = Scavio("K", post=FakePost(walmart_routes()))
    r = walmart(client, registry, cfg, NOW)
    assert r.ok and client.credits_used == 1 + 2 * 3             # store list + one store-targeted call per item
    o = next(o for o in r.observations if o.native_id == "20640569221")
    assert o.store_id == "9001" and o.price == Decimal("59.97") and o.distance_miles < 2 and "aisle T12" in o.note
    assert assess(o, cfg)[0]


def test_walmart_marketplace_or_nearby_only_is_never_an_alert(cfg, registry):
    etb = lambda r: next(o for o in r.observations if o.native_id == "20640569221")   # noqa: E731
    o = etb(walmart(Scavio("K", post=FakePost(walmart_routes(seller="EXTERNAL"))), registry, cfg, NOW))
    assert not assess(o, cfg)[0] and o.seller == "marketplace"
    o = etb(walmart(Scavio("K", post=FakePost(walmart_routes(pickup=False, nearby=True))), registry, cfg, NOW))
    assert o.status == "unknown" and "nearby" in o.note and not assess(o, cfg)[0]


def test_walmart_upc_sold_by_walmart_under_250_alerts(cfg, registry):
    r = walmart(Scavio("K", post=FakePost(walmart_routes(name="Pokemon TCG: 30th Celebration Ultra-Premium Collection-Day and Night"))),
                registry, cfg, NOW)
    o = next(o for o in r.observations if o.native_id == "20887353294")
    assert o.kind == "UPC" and assess(o, cfg)[0]


def test_walmart_404_means_this_store_does_not_carry_it(cfg, registry):
    r = walmart(Scavio("K", post=FakePost(walmart_routes(missing=True))), registry, cfg, NOW)
    assert r.ok and {o.status for o in r.observations} == {"out_of_stock"}


def bn_routes(available_at=(), price=59.99, name="Pokemon TCG: 30th Celebration Elite Trainer Box"):
    def route(path, payload):
        if path == "/api/v1/barnesandnoble/store-availability":
            return envelope({"ean": payload["ean"], "count": 2, "stores": [
                {"store_id": s, "name": f"Test {s}", "address": {"street": f"{s} Test St", "city": "Wichita", "state": "KS"},
                 "distance_miles": d, "eligible": True, "available": payload["ean"].endswith("801") and s in available_at}
                for s, d in (("2001", 4.2), ("2002", 60.0))]})
        if path == "/api/v1/barnesandnoble/product":
            return envelope({"title": name, "price": price})
        raise AssertionError(path)
    return route


def test_barnes_noble_pickup_flag_is_a_probable_alert_with_the_title_checked(cfg, registry):
    client = Scavio("K", post=FakePost(bn_routes(available_at=("2001",))))
    r = barnes_noble(client, registry, cfg, NOW)
    assert r.ok and client.credits_used == 4                     # 3 EANs + one title/price lookup
    hit = [o for o in r.observations if o.status == "in_stock"]
    assert [o.store_id for o in hit] == ["2001"] and hit[0].identity == "verified"
    assert assess(hit[0], cfg)[0]
    assert not any(assess(o, cfg)[0] for o in r.observations if o.store_id == "2002")


def test_barnes_noble_wrong_title_never_alerts(cfg, registry):
    r = barnes_noble(Scavio("K", post=FakePost(bn_routes(available_at=("2001",), name="Some Other Box"))), registry, cfg, NOW)
    assert not any(assess(o, cfg)[0] for o in r.observations)


def ace_routes(units=None, name="Pokemon 30th Celebration Elite Trainer Box", price=79.99):
    units = units if units is not None else {"11482": 2, "16615": 0, "77777": 1}
    coords = {"11482": (CENTER[0] + 0.01, CENTER[1] - 0.05), "77777": (CENTER[0] + 1.5, CENTER[1])}

    def route(path, payload):
        if path == "/api/v1/acehardware/store-stock":
            assert payload == {"product_code": "9129952", "store": "11482", "nearby": True}
            return envelope({"stores": [{"store_id": s, "units_in_stock": u, "in_stock": u > 0} for s, u in units.items()]},
                            used=6)
        if path == "/api/v1/acehardware/store":
            lat, lon = coords[payload["store"]]
            return envelope({"store_id": payload["store"], "name": f"Test {payload['store']}", "latitude": lat,
                             "longitude": lon, "address": {"line1": "1 Test Way", "city": "Wichita", "state": "KS"}})
        if path == "/api/v1/acehardware/product":
            return envelope({"name": name, "price": price}, used=2)
        raise AssertionError(path)
    return route


def test_ace_reads_units_locates_and_prices_in_stock_stores(cfg, registry):
    client = Scavio("K", post=FakePost(ace_routes()))
    r = ace(client, registry, cfg, NOW)
    assert r.ok and client.credits_used == 6 + 2 * 3            # nearby stock + (store + product) for 2 stores
    by = {o.store_id: o for o in r.observations}
    assert by["11482"].status == "in_stock" and by["11482"].quantity == 2 and assess(by["11482"], cfg)[0]
    assert by["16615"].status == "not_listed"                    # Ace's zero is only a miss
    assert by["77777"].distance_miles > 90 and not assess(by["77777"], cfg)[0]


def test_ace_needs_an_anchor_store(cfg, registry):
    r = ace(Scavio("K", post=FakePost(ace_routes())), registry, {**cfg, "ace_anchor_store": ""}, NOW)
    assert not r.ok and "ace_anchor_store" in r.detail


def test_booster_bundle_limit_is_35(cfg):
    from test_rules import obs
    ok = obs(product_id="pkmn-30th-booster-bundle", kind="BOOSTER_BUNDLE", price=Decimal("35.00"))
    assert assess(ok, cfg)[0]
    assert not assess(obs(product_id="pkmn-30th-booster-bundle", kind="BOOSTER_BUNDLE", price=Decimal("35.01")), cfg)[0]


def test_discover_lists_only_30th_celebration_rows():
    def route(path, payload):
        if path == "/api/v1/target/search":
            return envelope({"products": [{"tcin": "111", "title": "Pokemon 30th Celebration Booster Bundle", "price": 26.99},
                                          {"tcin": "222", "title": "Pokemon Something Else", "price": 9.99}]})
        if path == "/api/v1/walmart/stores":
            return envelope({"stores": [{"store_id": "9001", "distance_miles": 1.4, "address": "1 Test Rd"}]})
        return envelope({"items": []})
    lines = discover(Scavio("K", post=FakePost(route)), "67205")
    assert lines[0].startswith("target\t111\t26.99") and not any("222" in x for x in lines)
    assert any(x.startswith("walmart-store\t9001") for x in lines)


def test_digest_covers_the_paid_stores_turned_on(cfg):
    health = {name: {"state": "ok", "detail": "", "requests": 0} for name in cli.PAID_SOURCES}
    text = cli._summary([], health, cfg, {}, {"used": 25})
    for label in ("Target", "Walmart", "Dollar General"):
        assert f"{label}: none in stock" in text
    assert "Ace" not in text and "Barnes" not in text            # turned off in settings
    text = cli._summary([], health, {**cfg, "paid_checks": {**cfg["paid_checks"], "retailers": None}}, {}, {"used": 25})
    assert "Ace Hardware: none in stock" in text


def test_dollar_general_ring_searches_fill_in_stores_past_the_nearest_25(cfg, registry):
    from pokemon_tracker.collectors.scavio import dollar_general
    near = {"store_id": "1", "latitude": CENTER[0] + 0.01, "longitude": CENTER[1], "quantity": 0, "in_stock": False}
    far = {"store_id": "2", "latitude": CENTER[0] - 0.25, "longitude": CENTER[1], "quantity": 0, "in_stock": False}  # ~17 mi
    outside = {"store_id": "3", "latitude": CENTER[0] - 0.6, "longitude": CENTER[1], "quantity": 0, "in_stock": False}
    calls = []

    def route(path, payload):
        calls.append(payload)
        if "zip" in payload:
            return envelope({"stores": [near], "count": 1, "total_results": 46})
        return envelope({"stores": [near, far, outside], "count": 3, "total_results": 3})
    client = Scavio("K", post=FakePost(route))
    r = dollar_general(client, registry, cfg, NOW)
    assert len(calls) == 5 and client.credits_used == 5
    assert sorted(o.store_id for o in r.observations) == ["1", "2", "3"]          # merged, no duplicates
    assert "2 of the 46 DGs DG lists within 30 mi read" in r.detail
