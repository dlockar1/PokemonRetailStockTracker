"""Best Buy, through its official developer API (https://developer.bestbuy.com), with the owner's key.

Per run, about five requests:
  GET /v1/stores(area(<ZIP>,<radius+10>))          store list with coordinates (our own distances)
  GET /v1/products/<sku>.json                       catalog: name (identity check), sale price, links
  GET /v1/products/<sku>/stores.json?postalCode=Z   stores that currently have the SKU in stock

Best Buy documents the last call as returning only stores with the product in stock: a nearby store that is
not in the list is "not_listed" (in effect out of stock), which closes an alert only after repeated misses.
A failed request makes the whole product "unknown" for this run, never out of stock. The key travels only
in the query string of requests to api.bestbuy.com and is scrubbed from every error message.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from dataclasses import replace

from ..core import Observation, Registry, RetailerProduct, classify, identity_ok, miles, money

API = "https://api.bestbuy.com/v1"


class SourceError(RuntimeError):
    pass


@dataclass
class Result:
    observations: list[Observation]
    ok: bool
    detail: str
    requests: int
    searched: set | None = None     # stores a search-based collector searched completely (absence = not listed)


def http_get(url: str, timeout: int = 25) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/json",
                                                  "User-Agent": "PokemonRetailStockTracker/0.1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


class BestBuy:
    def __init__(self, key: str, get=http_get, pause: float = 0.25):
        self.key = key
        self.get = get
        self.pause = pause
        self.requests = 0

    def _call(self, path: str, **params) -> dict:
        query = urllib.parse.urlencode({**params, "apiKey": self.key, "format": "json"})
        self.requests += 1
        time.sleep(self.pause)       # Best Buy's per-second limit
        try:
            data = self.get(f"{API}{path}?{query}")
        except urllib.error.HTTPError as exc:
            raise SourceError(f"HTTP {exc.code} for {path.split('?')[0]}") from None
        except (OSError, ValueError) as exc:
            raise SourceError(f"{type(exc).__name__} for {path.split('?')[0]}".replace(self.key, "***")) from None
        if not isinstance(data, dict):
            raise SourceError(f"unexpected response for {path}")
        return data

    def stores(self, zip_code: str, radius: int) -> dict[str, dict]:
        data = self._call(f"/stores(area({zip_code},{radius}))", pageSize=100,
                          show="storeId,name,address,city,region,postalCode,lat,lng,storeType")
        return {str(s["storeId"]): s for s in data.get("stores") or [] if s.get("storeId") is not None}


def collect(client: BestBuy, registry: Registry, cfg: dict, now: datetime) -> Result:
    center = cfg["center"]
    try:
        stores = client.stores(cfg["postal_code"], cfg["radius_miles"] + 10)
    except SourceError as exc:
        return Result([], False, f"store list: {exc}", client.requests)
    local = {}
    for sid, s in stores.items():
        try:
            d = miles(center["lat"], center["lon"], float(s["lat"]), float(s["lng"]))
        except (KeyError, TypeError, ValueError):
            continue
        if d <= cfg["radius_miles"]:
            local[sid] = (s, round(d, 1))
    observations: list[Observation] = []
    problems = []
    names: dict[str, str] = {}
    if (cfg.get("any_etb") or {}).get("enabled"):
        # Any set's ETB: Best Buy's own catalog search (free), classified by name, checked like registered SKUs.
        try:
            found = client._call("/products(search=pokemon&search=elite&search=trainer&search=box)",
                                 show="sku,name", pageSize=50)
            extra = []
            known = {x.native_id for x in registry.listings if x.retailer == "bestbuy"}
            for p in found.get("products") or []:
                hit = classify(str(p.get("name") or ""))
                if hit and p.get("sku") is not None and str(p["sku"]) not in known:
                    names[str(p["sku"])] = str(p["name"])
                    extra.append(RetailerProduct("bestbuy", str(p["sku"]), hit[0], "", "provisional", ("Elite Trainer Box",)
                                                 if hit[1] == "ETB" else ()))
            registry = registry.with_extra(extra)
        except SourceError as exc:
            problems.append(f"ETB search: {exc}")
    for listing in registry.for_retailer("bestbuy"):
        product = registry.products[listing.product_id]
        try:
            catalog = client._call(f"/products/{listing.native_id}.json",
                                   show="sku,name,salePrice,regularPrice,url,onlineAvailability,orderable")
            stock = client._call(f"/products/{listing.native_id}/stores.json", postalCode=cfg["postal_code"])
        except SourceError as exc:
            problems.append(f"{listing.native_id}: {exc}")
            continue
        if not isinstance(stock.get("stores"), list):
            problems.append(f"{listing.native_id}: no stores list in the availability reply")
            continue
        identity = "verified" if identity_ok(listing, catalog.get("name", "")) else "unverified"
        price = money(catalog.get("salePrice"))
        url = catalog.get("url") or listing.url
        pickup = bool(stock.get("ispuEligible"))
        in_stock = {str(s.get("storeID")): s for s in stock["stores"]}
        for sid, (s, dist) in sorted(local.items(), key=lambda kv: kv[1][1]):
            hit = in_stock.get(sid)
            address = ", ".join(x for x in (s.get("address"), s.get("city"), s.get("region")) if x)
            base = dict(retailer="bestbuy", native_id=listing.native_id, product_id=product.product_id,
                        kind=product.kind, store_id=sid, store_name=f"Best Buy {s.get('name', sid)}",
                        address=address, distance_miles=dist, price=price, observed_at=now, product_url=url,
                        identity=identity)
            if hit is None:
                observations.append(Observation(channel="pickup" if pickup else "shelf", status="not_listed",
                                                confidence="probable", **base))
            else:
                low = bool(hit.get("lowStock"))
                observations.append(Observation(
                    channel="pickup" if pickup else "shelf", status="limited" if low else "in_stock",
                    confidence="high" if pickup else "probable", low_stock=low, **base))
    observations = [replace(o, product_name=names[o.native_id]) if o.native_id in names else o for o in observations]
    ok = not problems
    detail = f"{len(local)} stores within {cfg['radius_miles']} mi; " + ("all products read" if ok else "; ".join(problems))
    return Result(observations, ok, detail, client.requests)
