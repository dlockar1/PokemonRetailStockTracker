"""Scavio (https://scavio.dev): paid structured retail data, used twice a day within a hard credit cap.

Documented contracts used here (Scavio skill docs, checked Dec 1, 2026). Every call is a POST with a JSON body
and `Authorization: Bearer <SCAVIO_API_KEY>`, and every reply uses the envelope
{data, response_time, fetched_at, credits_used, credits_remaining}:

  Target   POST /api/v1/target/availability  {tcin, zip, radius}   1 credit, up to 20 stores with quantity,
                                                                    in_store, pickup, ship_to_store, distance
           POST /api/v1/target/product       {tcin}                1 credit, price / regular_price
  Dollar   POST /api/v1/dollargeneral/stores {zip, radius, upc}    1 credit, each store's quantity, in_stock,
  General                                                           is_sellable, coordinates
           POST /api/v1/dollargeneral/product {upc, store_id}      1 credit, that store's price

Rules from the Nov 30 trial (docs/PROJECT_HANDOFF.md):
- Target: distances are Target's own (labelled "provider"); `ship_to_store` is never local stock;
  `not_sold_in_store` / `discontinued` mean that store doesn't carry it; `unavailable` is unknown.
- Dollar General: units on hand with `is_sellable` false is CONFLICTING (the trial store showed 2 units the
  shelf didn't have): reported as a questionable lead, never a standard alert.
- Any error, a 402 (out of credits) or an unexpected reply makes that retailer unknown for the run.
"""
from __future__ import annotations

import math

from datetime import datetime
import json
import urllib.error
import urllib.request

from ..core import Observation, Registry, identity_ok, miles, money
from .bestbuy import Result, SourceError

API = "https://api.scavio.dev"
TARGET_STATUS = {"in_stock": "in_stock", "limited_stock": "limited", "out_of_stock": "out_of_stock",
                 "not_sold_in_store": "out_of_stock", "discontinued": "out_of_stock", "unavailable": "unknown"}


class OutOfCredits(SourceError):
    pass


def http_post(url: str, payload: dict, key: str, timeout: int = 120) -> dict:
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        "User-Agent": "PokemonRetailStockTracker/0.3"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


class Scavio:
    def __init__(self, key: str, post=http_post, budget: int = 10**9):
        self.key, self.post = key, post
        self.budget = budget              # credits this run may still spend (monthly cap minus used)
        self.credits_used = 0
        self.credits_remaining: int | None = None

    def call(self, path: str, payload: dict) -> dict:
        if self.credits_used >= self.budget:
            raise OutOfCredits("monthly credit cap reached; paid checks paused until next month")
        try:
            reply = self.post(f"{API}{path}", payload, self.key)
        except urllib.error.HTTPError as exc:
            if exc.code == 402:
                raise OutOfCredits("Scavio account is out of credits (HTTP 402)") from None
            raise SourceError(f"HTTP {exc.code} for {path}") from None
        except (OSError, ValueError) as exc:
            raise SourceError(f"{type(exc).__name__} for {path}") from None
        if not isinstance(reply, dict) or not isinstance(reply.get("data"), dict):
            raise SourceError(f"unexpected reply for {path}")
        self.credits_used += int(reply.get("credits_used") or 1)
        if reply.get("credits_remaining") is not None:
            self.credits_remaining = int(reply["credits_remaining"])
        return reply["data"]


def _first(d: dict, *names):
    for n in names:
        if d.get(n) not in (None, ""):
            return d[n]
    return None


def target(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    observations, problems = [], []
    for listing in registry.for_retailer("target"):
        product = registry.products[listing.product_id]
        try:
            stock = client.call("/api/v1/target/availability", {"tcin": listing.native_id, "zip": cfg["postal_code"],
                                                                "radius": cfg["radius_miles"]})
        except OutOfCredits:
            raise
        except SourceError as exc:
            problems.append(f"{listing.native_id}: {exc}")
            continue
        stores = stock.get("stores")
        if not isinstance(stores, list):
            problems.append(f"{listing.native_id}: no stores list in the availability reply")
            continue
        # Name, seller and price only when some store reports stock (saves a credit per item on empty checks).
        identity, seller, price = "unverified", "first_party", None
        if any(str(_first(s, "status", "availability", "stock_status", "availability_status") or "").lower()
               in ("in_stock", "limited_stock") or (isinstance(s.get("quantity"), int) and s["quantity"] > 0)
               for s in stores):
            try:
                info = client.call("/api/v1/target/product", {"tcin": listing.native_id})
            except OutOfCredits:
                raise
            except SourceError as exc:
                problems.append(f"{listing.native_id} name/price: {exc}")
                info = {}
            name = _first(info, "title", "name", "product_title") or ""
            identity = "verified" if info and identity_ok(listing, name) else "unverified"
            seller = "first_party" if not _first(info, "seller_name", "seller_id") else "marketplace"
            price = money(_first(info, "price", "current_price"))
        for s in stores:
            raw = str(_first(s, "status", "availability", "stock_status", "availability_status") or "").lower()
            status = TARGET_STATUS.get(raw, "unknown")
            qty = s.get("quantity") if isinstance(s.get("quantity"), int) else None
            pickup, in_store = bool(s.get("pickup")), bool(s.get("in_store"))
            if status in ("in_stock", "limited") and not (pickup or in_store):
                status = "unknown"                 # e.g. ship-to-store only: not local stock
            if raw == "" and qty is not None:      # status field absent: fall back to the promised quantity
                status = "in_stock" if qty > 0 and (pickup or in_store) else "out_of_stock" if qty == 0 else "unknown"
            dist = s.get("distance_miles")
            observations.append(Observation(
                retailer="target", native_id=listing.native_id, product_id=product.product_id, kind=product.kind,
                store_id=str(s.get("store_id")), store_name=f"Target {s.get('name', s.get('store_id'))}",
                address=str(s.get("address") or ""), distance_miles=float(dist) if isinstance(dist, (int, float)) else None,
                distance_source="provider", channel="pickup" if pickup else "shelf", status=status,
                confidence="high" if pickup and (qty or 0) > 0 else "probable" if status in ("in_stock", "limited") else "unknown",
                price=price, observed_at=now, product_url=listing.url, quantity=qty, low_stock=status == "limited",
                seller=seller, identity=identity))
    detail = f"{len(observations)} store readings" + ("" if not problems else "; " + "; ".join(problems))
    return Result(observations, not problems, detail, client.credits_used)


def _dg_points(cfg: dict) -> list[dict]:
    """The center search, then ring points around it (settings: dollargeneral_ring)."""
    c = cfg["center"]
    ring = cfg.get("dollargeneral_ring") or {}
    points = [{"zip": cfg["postal_code"], "radius": cfg["radius_miles"]}]
    n, dist, radius = int(ring.get("points", 0)), float(ring.get("miles_out", 18)), float(ring.get("radius", 15))
    for k in range(n):
        a = 2 * math.pi * k / n
        points.append({"latitude": round(c["lat"] + dist * math.cos(a) / 69.0, 4),
                       "longitude": round(c["lon"] + dist * math.sin(a) / (69.17 * math.cos(math.radians(c["lat"]))), 4),
                       "radius": radius})
    return points


def dollar_general(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    observations, problems, notes = [], [], []
    center = cfg["center"]
    for listing in registry.for_retailer("dollargeneral"):
        product = registry.products[listing.product_id]
        # DG returns at most the nearest 25 stores per search, and ~46 DGs sit within 30 mi of 67205 (Dec 1 run:
        # "25 of 46"). So search the center, then a ring of points around it, and merge by store number.
        merged: dict[str, dict] = {}
        total, failed = None, False
        for i, point in enumerate(_dg_points(cfg)):
            try:
                found = client.call("/api/v1/dollargeneral/stores", {**point, "upc": listing.native_id})
            except OutOfCredits:
                raise
            except SourceError as exc:
                problems.append(f"{listing.native_id} search {i + 1}: {exc}")
                failed = failed or i == 0
                continue
            if not isinstance(found.get("stores"), list):
                problems.append(f"{listing.native_id} search {i + 1}: no stores list in the reply")
                failed = failed or i == 0
                continue
            if i == 0 and isinstance(found.get("total_results"), int):
                total = found["total_results"]
            for st in found["stores"]:
                merged.setdefault(str(st.get("store_id")), st)
        if failed and not merged:
            continue
        stores = list(merged.values())
        priced: dict[str, object] = {}
        for s in stores:
            try:
                dist = round(miles(center["lat"], center["lon"], float(s["latitude"]), float(s["longitude"])), 1)
                source = "computed"
            except (KeyError, TypeError, ValueError):
                dist, source = (float(s["distance_miles"]) if isinstance(s.get("distance_miles"), (int, float)) else None), "provider"
            qty = s.get("quantity") if isinstance(s.get("quantity"), int) else None
            sellable = s.get("is_sellable")
            note = ""
            if qty is None:
                status, confidence = "unknown", "unknown"
            elif qty > 0 and sellable is False:
                status, confidence, note = "in_stock", "reported", "units on hand but not sellable (conflicting; field-check before trusting)"
            elif qty > 0 and s.get("in_stock") is not False:
                status, confidence = "in_stock", "probable"
            else:
                status, confidence = "out_of_stock", "unknown"
            sid = str(s.get("store_id"))
            price = None
            if status == "in_stock" and dist is not None and dist <= cfg["radius_miles"]:
                try:              # price only where it matters (1 credit per in-stock store)
                    price = money(client.call("/api/v1/dollargeneral/product", {"upc": listing.native_id,
                                                                                "store_id": sid}).get("price"))
                except OutOfCredits:
                    raise
                except SourceError as exc:
                    problems.append(f"price at {sid}: {exc}")
                priced[sid] = price
            address = ", ".join(str(x) for x in (s.get("address"), s.get("city"), s.get("state")) if x)
            observations.append(Observation(
                retailer="dollargeneral", native_id=listing.native_id, product_id=product.product_id, kind=product.kind,
                store_id=sid, store_name=f"Dollar General #{sid}", address=address, distance_miles=dist,
                distance_source=source, channel="shelf", status=status, confidence=confidence, price=price,
                observed_at=now, product_url=listing.url, quantity=qty, note=note))
        inside = sum(1 for o in observations if o.native_id == listing.native_id and o.distance_miles is not None
                     and o.distance_miles <= cfg["radius_miles"])
        if total:
            notes.append(f"{inside} of the {total} DGs DG lists within {cfg['radius_miles']} mi read")
    detail = f"{len(observations)} store readings" + "".join(f"; {x}" for x in problems + notes)
    return Result(observations, not problems, detail, client.credits_used)


# ---------------------------------------------------------------------------------------------------------------
# Walmart, Barnes & Noble and Ace (added Dec 1, 2026 at Devon's request). Contracts from the Scavio SDK spec
# (scavio 0.116.0, _spec.py): paths, inputs and the documented reply fields.
#   Walmart  POST /api/v1/walmart/stores {zipcode}                         1 credit, nearest first, coordinates
#            POST /api/v1/walmart/product {product_id, delivery_zip, store_id}  2 credits, one store's view:
#                 seller_type INTERNAL = sold by Walmart; fulfillment.pickup / available_nearby / aisle
#   B&N      POST /api/v1/barnesandnoble/store-availability {near, ean}   1 credit, stores with eligible and
#                 available pickup flags (not unit counts) and distance_miles
#            POST /api/v1/barnesandnoble/product {ean}                    1 credit, title and national price
#   Ace      POST /api/v1/acehardware/store-stock {product_code, store, nearby}  6 credits with nearby: the
#                 anchor store and the 25 Ace lists as nearest; units_in_stock per store. Ace answers 0 for an
#                 unknown product or store, so a zero is "not listed", never proof.
#            POST /api/v1/acehardware/store {store}                       1 credit, address and coordinates
#            POST /api/v1/acehardware/product {product_code, store}       2 credits, that store's price
# ---------------------------------------------------------------------------------------------------------------

MAX_PRICED_STORES = 3       # Ace: price and locate at most this many in-stock stores per check (bounds credits)


def _name(d: dict) -> str:
    return str(_first(d, "name", "title", "product_name") or "")


def _price_of(d: dict):
    p = _first(d, "price", "current_price", "sale_price")
    if isinstance(p, dict):
        p = _first(p, "price", "current", "amount")
    return money(p)


def walmart(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    observations, problems = [], []
    listings = registry.for_retailer("walmart")
    if not listings:
        return Result([], True, "no Walmart items configured", client.credits_used)
    center = cfg["center"]
    try:
        stores = client.call("/api/v1/walmart/stores", {"zipcode": cfg["postal_code"]}).get("stores") or []
    except OutOfCredits:
        raise
    except SourceError as exc:
        return Result([], False, f"store list: {exc}", client.credits_used)
    local = []
    for s in stores:
        try:
            d = miles(center["lat"], center["lon"], float(s["latitude"]), float(s["longitude"]))
        except (KeyError, TypeError, ValueError):
            if not isinstance(s.get("distance_miles"), (int, float)):
                continue
            d = float(s["distance_miles"])          # Walmart's own distance when coordinates are missing
        if d <= cfg["radius_miles"]:
            local.append((round(d, 1), s))
    local.sort(key=lambda x: x[0])
    chosen = local[: cfg.get("walmart_stores_per_check", 1)]
    if not chosen:
        return Result([], False, "no Walmart within the radius in the store list", client.credits_used)
    for dist, s in chosen:
        sid = str(s.get("store_id"))
        for listing in listings:
            product = registry.products[listing.product_id]
            try:
                info = client.call("/api/v1/walmart/product", {"product_id": listing.native_id,
                                                               "delivery_zip": cfg["postal_code"], "store_id": sid})
            except OutOfCredits:
                raise
            except SourceError as exc:
                if "HTTP 404" in str(exc):            # documented: this store doesn't carry the item
                    info = None
                else:
                    problems.append(f"{listing.native_id} at {sid}: {exc}")
                    continue
            base = dict(retailer="walmart", native_id=listing.native_id, product_id=product.product_id, kind=product.kind,
                        store_id=sid, store_name=f"Walmart {s.get('name') or sid}", address=str(s.get("address") or ""),
                        distance_miles=dist, channel="pickup", observed_at=now, product_url=listing.url)
            if info is None:
                observations.append(Observation(status="out_of_stock", confidence="unknown", price=None, **base))
                continue
            seller = "first_party" if str(info.get("seller_type") or "").upper() == "INTERNAL" and not info.get("is_marketplace_seller") else "marketplace"
            f = info.get("fulfillment") or {}
            identity = "verified" if identity_ok(listing, _name(info)) else "unverified"
            if f.get("pickup") is True:
                status, confidence, note = "in_stock", "high", ""
            elif f.get("available_nearby") is True:
                status, confidence, note = "unknown", "unknown", "Walmart says another nearby store has it; check the app"
            elif f.get("pickup") is False:
                status, confidence, note = "out_of_stock", "unknown", ""
            else:
                status, confidence, note = "unknown", "unknown", "no pickup answer"
            if f.get("aisle"):
                note = (note + "; " if note else "") + f"aisle {f['aisle']}"
            observations.append(Observation(status=status, confidence=confidence, price=_price_of(info), seller=seller,
                                            identity=identity, note=note, **base))
    detail = f"{len(observations)} readings at {len(chosen)} store(s)" + "".join(f"; {p}" for p in problems)
    return Result(observations, not problems, detail, client.credits_used)


def barnes_noble(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    observations, problems = [], []
    for listing in registry.for_retailer("barnesandnoble"):
        product = registry.products[listing.product_id]
        try:
            data = client.call("/api/v1/barnesandnoble/store-availability", {"near": cfg["postal_code"],
                                                                             "ean": listing.native_id})
        except OutOfCredits:
            raise
        except SourceError as exc:
            problems.append(f"{listing.native_id}: {exc}")
            continue
        stores = data.get("stores")
        if not isinstance(stores, list):
            problems.append(f"{listing.native_id}: no stores list in the reply")
            continue
        price, identity = None, "unverified"
        if any(s.get("available") is True for s in stores):
            try:                                          # title and price only when it matters (1 credit)
                info = client.call("/api/v1/barnesandnoble/product", {"ean": listing.native_id})
                price, identity = _price_of(info), ("verified" if identity_ok(listing, _name(info)) else "unverified")
            except OutOfCredits:
                raise
            except SourceError as exc:
                problems.append(f"{listing.native_id} title/price: {exc}")
        for s in stores:
            dist = s.get("distance_miles")
            addr = s.get("address") or {}
            address = ", ".join(str(x) for x in (addr.get("street"), addr.get("city"), addr.get("state")) if x) \
                if isinstance(addr, dict) else str(addr)
            if s.get("available") is True:
                status, confidence = "in_stock", "probable"
            elif s.get("eligible") is True:
                status, confidence = "out_of_stock", "unknown"
            else:
                status, confidence = "unknown", "unknown"     # "not eligible" is not proof of no stock
            observations.append(Observation(
                retailer="barnesandnoble", native_id=listing.native_id, product_id=product.product_id, kind=product.kind,
                store_id=str(s.get("store_id")), store_name=f"Barnes & Noble {s.get('name') or s.get('store_id')}",
                address=address, distance_miles=float(dist) if isinstance(dist, (int, float)) else None,
                distance_source="provider", channel="pickup", status=status, confidence=confidence, price=price,
                observed_at=now, product_url=listing.url, identity=identity,
                note=f"B&N flags: eligible={s.get('eligible')!r} available={s.get('available')!r}"))
    detail = f"{len(observations)} store readings" + "".join(f"; {p}" for p in problems)
    return Result(observations, not problems, detail, client.credits_used)


def ace(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    observations, problems = [], []
    anchor = str(cfg.get("ace_anchor_store") or "")
    if not anchor:
        return Result([], False, "no ace_anchor_store in settings", client.credits_used)
    center = cfg["center"]
    for listing in registry.for_retailer("ace"):
        product = registry.products[listing.product_id]
        try:
            data = client.call("/api/v1/acehardware/store-stock", {"product_code": listing.native_id, "store": anchor,
                                                                   "nearby": True})
        except OutOfCredits:
            raise
        except SourceError as exc:
            problems.append(f"{listing.native_id}: {exc}")
            continue
        stores = data.get("stores")
        if not isinstance(stores, list):
            problems.append(f"{listing.native_id}: no stores list in the reply")
            continue
        positive = sorted((s for s in stores if isinstance(s.get("units_in_stock"), int) and s["units_in_stock"] > 0),
                          key=lambda s: -s["units_in_stock"])
        located: dict[str, tuple] = {}
        for s in positive[:MAX_PRICED_STORES]:
            sid = str(s.get("store_id"))
            try:
                st = client.call("/api/v1/acehardware/store", {"store": sid})
                pr = client.call("/api/v1/acehardware/product", {"product_code": listing.native_id, "store": sid})
            except OutOfCredits:
                raise
            except SourceError as exc:
                problems.append(f"store {sid}: {exc}")
                continue
            try:
                dist = round(miles(center["lat"], center["lon"], float(st["latitude"]), float(st["longitude"])), 1)
            except (KeyError, TypeError, ValueError):
                dist = None
            a = st.get("address") or {}
            address = ", ".join(str(x) for x in (a.get("line1"), a.get("city"), a.get("state")) if x) if isinstance(a, dict) else ""
            located[sid] = (dist, address, st.get("name") or sid, _price_of(pr),
                            "verified" if identity_ok(listing, _name(pr)) else "unverified")
        for s in stores:
            sid = str(s.get("store_id"))
            units = s.get("units_in_stock") if isinstance(s.get("units_in_stock"), int) else None
            dist, address, name, price, identity = located.get(sid, (None, "", sid, None, "unverified"))
            if units is None:
                status, confidence = "unknown", "unknown"
            elif units > 0:
                status, confidence = "in_stock", "probable" if sid in located else "unknown"
            else:
                status, confidence = "not_listed", "unknown"   # Ace's zero is ambiguous: only a miss
            observations.append(Observation(
                retailer="ace", native_id=listing.native_id, product_id=product.product_id, kind=product.kind,
                store_id=sid, store_name=f"Ace Hardware {name}", address=address, distance_miles=dist,
                channel="shelf", status=status, confidence=confidence, price=price, observed_at=now,
                product_url=listing.url, quantity=units, identity=identity,
                note="" if sid in located or not units else "units on hand at a store not priced this check"))
    detail = f"{len(observations)} store readings" + "".join(f"; {p}" for p in problems)
    return Result(observations, not problems, detail, client.credits_used)


SEARCHES = (("target", "/api/v1/target/search", {"keyword": "pokemon 30th celebration"}),
            ("walmart", "/api/v1/walmart/search", {"query": "pokemon 30th celebration"}),
            ("barnesandnoble", "/api/v1/barnesandnoble/search", {"query": "pokemon 30th celebration"}),
            ("ace", "/api/v1/acehardware/search", {"query": "pokemon 30th celebration"}))


def discover(client: Scavio, zipcode: str) -> list[str]:
    """One-off: list every '30th Celebration' product each retailer's own search returns (ids, names, prices,
    sellers) so new IDs can be added to the registry by hand after checking. About 6 credits."""
    lines = []
    for retailer, path, body in SEARCHES:
        try:
            data = client.call(path, body)
        except SourceError as exc:
            lines.append(f"{retailer}: search failed ({exc})")
            continue
        rows = _first(data, "products", "items", "results") or []
        for r in rows if isinstance(rows, list) else []:
            name = _name(r)
            if "30th" not in name.lower():
                continue
            ident = _first(r, "tcin", "product_id", "us_item_id", "item_id", "ean", "product_code", "id")
            seller = _first(r, "seller_name", "seller_type", "seller")
            lines.append(f"{retailer}\t{ident}\t{_price_of(r)}\t{seller or ''}\t{name}")
    try:
        stores = client.call("/api/v1/walmart/stores", {"zipcode": zipcode}).get("stores") or []
        lines += [f"walmart-store\t{s.get('store_id')}\t{s.get('distance_miles')} mi\t{s.get('type')}\t{s.get('address')}"
                  for s in stores[:8]]
    except SourceError as exc:
        lines.append(f"walmart stores: {exc}")
    return lines
