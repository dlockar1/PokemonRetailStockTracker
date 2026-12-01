"""Search-based collectors (Walmart in-store search, Costco, CVS, Target and DG any-set ETBs) on synthetic replies."""
from decimal import Decimal
import urllib.error

from conftest import NOW
from pokemon_tracker import cli
from pokemon_tracker.core import classify
from pokemon_tracker.collectors import scavio_search as ss
from pokemon_tracker.collectors.scavio import Scavio
from pokemon_tracker.rules import Ledger, assess, decide
from test_scavio import FakePost, envelope

CENTER = (37.7622, -97.4280)
ETB_OTHER = "Pokemon TCG: Mega Evolution Perfect Order Elite Trainer Box"
ETB_30 = "Pokemon TCG: 30th Celebration Elite Trainer Box"


def with_cfg(cfg, **extra):
    return {**cfg, **extra}


def test_classify_any_etb_and_30th_items_and_rejects():
    assert classify(ETB_OTHER) == ("pkmn-any-etb", "ETB")
    assert classify(ETB_30) == ("pkmn-30th-etb", "ETB")
    assert classify("Pokemon 30th Celebration Booster Bundle") == ("pkmn-30th-booster-bundle", "BOOSTER_BUNDLE")
    assert classify("Pokemon 30th Celebration Ultra-Premium Collection - Day") == ("pkmn-30th-upc-day", "UPC")
    for bad in ("Pokemon Elite Trainer Box Case of 10", "Pokemon Japanese Elite Trainer Box",
                "Ultra Pro Elite Trainer Box Sleeves Pokemon", "Pokemon 30th Celebration Elite Trainer Boxes (2-Pack)",
                "Pokemon Ultra Premium Collection Charizard", "Prismatic Evolutions Pokemon Center Elite Trainer Box Pokemon"):
        assert classify(bad) is None, bad


def walmart_route(rows_by_store, calls, pickup=None):
    pickup = pickup or {}

    def route(path, payload):
        calls.append((path, payload))
        if path == "/api/v1/walmart/stores":
            return envelope({"stores": [
                {"store_id": "4321", "name": "N Meridian", "latitude": CENTER[0] + 0.03, "longitude": CENTER[1], "address": {"line1": "1 Test", "city": "Wichita", "state": "KS"}},
                {"store_id": "3283", "name": "Maize", "latitude": CENTER[0] + 0.05, "longitude": CENTER[1], "address": "2 Test"},
                {"store_id": "9999", "name": "Far", "latitude": CENTER[0] + 2, "longitude": CENTER[1]}]})
        if path == "/api/v1/walmart/product":
            p = pickup.get((payload["store_id"], payload["product_id"]))
            if p is None:
                return urllib.error.HTTPError("u", 404, "x", {}, None)
            return envelope({"name": "x", "seller_type": "INTERNAL", "fulfillment": {"pickup": p, "aisle": "T9"}}, used=2)
        assert path == "/api/v1/walmart/search" and payload["fulfillment_type"] == "in_store" and payload["delivery_zip"] == "67205"
        return envelope({"products": rows_by_store.get(payload["store_id"], {}).get(payload["query"], [])}, used=2)
    return route


def test_walmart_search_rows_are_candidates_and_only_store_pickup_confirms(cfg, registry):
    calls = []
    rows = {"4321": {"pokemon elite trainer box": [
                {"us_item_id": "1", "name": ETB_OTHER, "price": 49.97, "seller_name": "Walmart.com"},
                {"us_item_id": "2", "name": "Pokemon Elite Trainer Box Sleeves", "price": 9.97},
                {"us_item_id": "3", "name": ETB_30, "price": 119.0, "seller_name": "DealDudes"},
                {"us_item_id": "5", "name": "POKEMON WMUS D7 ELITE TRAINER BOX PLACEHOLDER", "price": 69.0},
                {"us_item_id": "6", "name": "Pokemon TCG: Vivid Voltage Elite Trainer Box", "price": 69.0,
                 "availability_status": "OUT_OF_STOCK"}]},
            "3283": {"pokemon 30th celebration": [{"us_item_id": "4", "name": "Pokemon TCG: 30th Celebration Ultra-Premium Collection", "price": 224.97}]}}
    client = Scavio("K", post=FakePost(walmart_route(rows, calls, pickup={("4321", "1"): True, ("3283", "4"): False})))
    c = with_cfg(cfg, walmart={"stores": ["4321", "3283", "9999"], "queries": ["pokemon elite trainer box", "pokemon 30th celebration"]})
    r = ss.walmart(client, registry, c, NOW)
    assert r.ok and r.searched == {"4321", "3283"}                       # 9999 is outside 30 mi
    assert client.credits_used == 1 + 2 * 2 * 2 + 2 * 2                  # stores + 4 searches + 2 confirmations
    by = {o.native_id: o for o in r.observations}
    assert set(by) == {"1", "3", "4", "6"}                               # sleeves and placeholder never match
    assert by["1"].status == "in_stock" and by["1"].confidence == "high" and assess(by["1"], c)[0]
    assert "aisle T9" in by["1"].note and by["1"].product_name == ETB_OTHER
    assert by["3"].seller == "marketplace" and by["3"].status == "unknown"   # never confirmed, never alerts
    assert by["4"].status == "out_of_stock" and by["6"].status == "out_of_stock"
    assert sum(1 for p, _ in calls if p == "/api/v1/walmart/product") == 2


def test_walmart_confirmations_are_capped_per_check(cfg, registry):
    calls = []
    rows = {"4321": {"q": [{"us_item_id": str(i), "name": ETB_OTHER, "price": 49.0} for i in range(10)]}}
    client = Scavio("K", post=FakePost(walmart_route(rows, calls)))
    r = ss.walmart(client, registry, with_cfg(cfg, walmart={"stores": ["4321"], "queries": ["q"]}), NOW)
    assert sum(1 for p, _ in calls if p == "/api/v1/walmart/product") == ss.MAX_CONFIRM
    assert not any(assess(o, cfg)[0] for o in r.observations)            # 404 = not carried; the rest unconfirmed


def test_unexpected_reply_shape_marks_the_source_failed(cfg, registry):
    def route(path, payload):
        if path == "/api/v1/walmart/stores":
            return envelope({"stores": [{"store_id": "4321", "latitude": CENTER[0], "longitude": CENTER[1]}]})
        return envelope({"something_else": []}, used=2)
    r = ss.walmart(Scavio("K", post=FakePost(route)), registry, with_cfg(cfg, walmart={"stores": ["4321"], "queries": ["q"]}), NOW)
    assert not r.ok and "unexpected reply" in r.detail and r.searched == {"4321"}


def costco_route(calls, upc_status="out_of_stock", upc_name="Pokemon TCG 30th Celebration Ultra-Premium Collection"):
    def route(path, payload):
        calls.append(path)
        if path == "/api/v1/costco/search":
            assert payload["warehouse_id"] == "1200" and payload["in_warehouse"] is True
            return envelope({"products": [
                {"item_number": "2007496", "name": "Pokemon TCG 30th Celebration Elite Trainer Box + Booster Bundle", "price": 59.99,
                 "warehouse": {"price": 57.49, "stock_status": "in_stock"}},
                {"item_number": "555", "name": "Pokemon Plush 3-Pack", "price": 29.99}]})
        if path == "/api/v1/costco/product":
            assert payload["item_ids"] == ["2007500"]                   # 2007496 already read by the search
            return envelope({"items": [{"item_number": "2007500", "name": upc_name,
                                        "online_stock": {"status": "out_of_stock"}, "storefront_status": "page_unavailable"}]})
        if path == "/api/v1/costco/prices":
            return envelope({"items": [{"item_number": "2007500", "warehouses": [{"warehouse_id": "1200", "price": 199.99}]}]})
        if path == "/api/v1/costco/availability":
            return envelope({"warehouses": [{"warehouse_id": "1200", "stock_status": upc_status}]})
        raise AssertionError(path)
    return route


COSTCO = {"warehouses": [{"id": "1200", "name": "Wichita", "distance_miles": 3.0}], "queries": ["pokemon"]}


def test_costco_search_and_registered_item_numbers(cfg, registry):
    calls = []
    c = with_cfg(cfg, costco=COSTCO)
    client = Scavio("K", post=FakePost(costco_route(calls)))
    r = ss.costco(client, registry, c, NOW)
    by = {o.native_id: o for o in r.observations}
    assert r.ok and client.credits_used == 4 and set(by) == {"2007496", "2007500"}
    assert by["2007496"].kind == "ETB_BUNDLE" and by["2007496"].price == Decimal("57.49") and assess(by["2007496"], c)[0]
    assert by["2007500"].status == "out_of_stock" and "page page_unavailable" in by["2007500"].note


def test_costco_upc_item_alerts_only_when_in_stock_and_named_right(cfg, registry):
    c = with_cfg(cfg, costco=COSTCO)
    r = ss.costco(Scavio("K", post=FakePost(costco_route([], upc_status="in_stock"))), registry, c, NOW)
    o = next(o for o in r.observations if o.native_id == "2007500")
    assert o.kind == "UPC" and o.price == Decimal("199.99") and assess(o, c)[0]
    r = ss.costco(Scavio("K", post=FakePost(costco_route([], upc_status="in_stock", upc_name="Kirkland Paper Towels"))), registry, c, NOW)
    assert not assess(next(o for o in r.observations if o.native_id == "2007500"), c)[0]
    r = ss.costco(Scavio("K", post=FakePost(costco_route([], upc_status="no_record"))), registry, c, NOW)
    assert next(o for o in r.observations if o.native_id == "2007500").status == "unknown"


def test_cvs_store_search_reads_shelf_units(cfg, registry):
    def route(path, payload):
        units = {"10077": 2, "10159": 0}[payload["store_id"]]
        return envelope({"products": [{"sku_id": "777", "name": ETB_OTHER, "price": 54.99, "in_store": units, "pickup": 0}]})
    c = with_cfg(cfg, cvs={"stores": [{"id": "10077", "distance_miles": 3}, {"id": "10159", "distance_miles": 6}],
                           "queries": ["pokemon elite trainer box"]})
    r = ss.cvs(Scavio("K", post=FakePost(route)), registry, c, NOW)
    by = {o.store_id: o for o in r.observations}
    assert r.ok and by["10077"].status == "in_stock" and by["10077"].quantity == 2 and assess(by["10077"], c)[0]
    assert by["10159"].status == "out_of_stock"


def test_target_any_adds_targets_own_etbs_from_search(cfg, registry):
    seen = []

    def route(path, payload):
        if path == "/api/v1/target/search":
            return envelope({"products": [{"tcin": "5001", "title": ETB_OTHER, "price": 49.99},
                                          {"tcin": "5002", "title": ETB_OTHER, "price": 99.0, "seller_name": "BlueProton"}]})
        if path == "/api/v1/target/availability":
            seen.append(payload["tcin"])
            qty = 3 if payload["tcin"] == "5001" else 0
            return envelope({"stores": [{"store_id": "1945", "name": "NW", "distance_miles": 1.4, "quantity": qty,
                                         "in_store": qty > 0, "status": "in_stock" if qty else "out_of_stock"}]})
        if path == "/api/v1/target/product":
            return envelope({"title": ETB_OTHER, "price": 49.99})
        raise AssertionError(path)
    c = with_cfg(cfg, any_etb={"enabled": True})
    r = ss.target_any(Scavio("K", post=FakePost(route)), registry, c, NOW)
    assert "5001" in seen and "5002" not in seen                     # marketplace listing skipped
    hit = [o for o in r.observations if o.native_id == "5001"][0]
    assert hit.product_name == ETB_OTHER and assess(hit, c)[0]


def test_dollar_general_any_checks_other_etb_upcs_at_the_center_only(cfg, registry):
    calls = []

    def route(path, payload):
        calls.append(path)
        if path == "/api/v1/dollargeneral/search":
            return envelope({"products": [{"upc": "196214999999", "name": ETB_OTHER, "price": 49.95},
                                          {"upc": "196214158801", "name": ETB_30, "price": 50}]})
        if path == "/api/v1/dollargeneral/stores":
            return envelope({"stores": [{"store_id": "1", "latitude": CENTER[0], "longitude": CENTER[1], "quantity": 0}],
                             "total_results": 1, "count": 1})
        raise AssertionError(path)
    c = with_cfg(cfg, any_etb={"enabled": True, "dollargeneral_search_store": "3144"})
    r = ss.dollar_general_any(Scavio("K", post=FakePost(route)), registry, c, NOW)
    assert r.ok and calls.count("/api/v1/dollargeneral/stores") == 5 + 1     # 30th ETB ring + one other ETB
    assert {o.native_id for o in r.observations} == {"196214158801", "196214999999"}


def test_open_alert_missing_from_a_searched_store_counts_as_a_miss(cfg):
    ledger = {"walmart-4321-1": Ledger(10, "open", Decimal("49.97"), 1), "walmart-1221-1": Ledger(11, "open", Decimal("49.97"), 0)}
    absent = cli._absent(ledger, [], {"walmart": {"4321"}}, NOW)
    assert [o.key for o in absent] == ["walmart-4321-1"]
    [event] = decide(absent, ledger, cfg)
    assert event.kind == "gone" and event.issue_number == 10
