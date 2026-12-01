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
        "User-Agent": "PokemonRetailStockTracker/0.2"})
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
            info = client.call("/api/v1/target/product", {"tcin": listing.native_id})
            stock = client.call("/api/v1/target/availability", {"tcin": listing.native_id, "zip": cfg["postal_code"],
                                                                "radius": cfg["radius_miles"]})
        except OutOfCredits:
            raise
        except SourceError as exc:
            problems.append(f"{listing.native_id}: {exc}")
            continue
        name = _first(info, "title", "name", "product_title") or ""
        identity = "verified" if identity_ok(listing, name) else "unverified"
        seller = "first_party" if not _first(info, "seller_name", "seller_id") else "marketplace"
        price = money(_first(info, "price", "current_price"))
        stores = stock.get("stores")
        if not isinstance(stores, list):
            problems.append(f"{listing.native_id}: no stores list in the availability reply")
            continue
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


def dollar_general(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    observations, problems, notes = [], [], []
    center = cfg["center"]
    for listing in registry.for_retailer("dollargeneral"):
        product = registry.products[listing.product_id]
        try:
            found = client.call("/api/v1/dollargeneral/stores", {"zip": cfg["postal_code"], "radius": cfg["radius_miles"],
                                                                "upc": listing.native_id})
        except OutOfCredits:
            raise
        except SourceError as exc:
            problems.append(f"{listing.native_id}: {exc}")
            continue
        stores = found.get("stores")
        if not isinstance(stores, list):
            problems.append(f"{listing.native_id}: no stores list in the reply")
            continue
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
        if found.get("total_results") and isinstance(found.get("count"), int) and found["total_results"] > found["count"]:
            notes.append(f"only the nearest {found['count']} of {found['total_results']} stores returned")
    detail = f"{len(observations)} store readings" + "".join(f"; {x}" for x in problems + notes)
    return Result(observations, not problems, detail, client.credits_used)
