"""Search-based Scavio collectors: one store's search returns every matching product with that store's stock, so
new sets' ETBs are picked up without anyone adding IDs. Added Dec 1, 2026 at Devon's request ("any set ETB";
Costco, CVS and more than one Walmart). Contracts from the Scavio SDK spec (scavio 0.116.0):

  Walmart  POST /api/v1/walmart/search {query, delivery_zip, store_id, fulfillment_type: in_store}
           2 credits store-targeted; only items available for in-store pickup at that store come back.
  Costco   POST /api/v1/costco/search {query, warehouse_id, in_warehouse: true}
           1 credit; only items sold and in stock at that warehouse. Stock is a status, never a count.
  CVS      POST /api/v1/cvs/search {query, store_id}
           1 credit; units at that store in store (shelf) and for pickup.
  Target   POST /api/v1/target/search {keyword}    1 credit: finds Target's own ETB listings (TCINs) for the
           availability check in scavio.target(); seller_id/seller_name are null for stock sold by Target.
  DG       POST /api/v1/dollargeneral/search {query, store_id}   1 credit: finds the ETB UPCs DG carries for the
           stores-by-UPC check in scavio.dollar_general() (center search only for non-30th ETBs).

A search only lists what it found, so each collector reports which stores it searched completely
(Result.searched); the run treats an open alert at a searched store that no longer shows up as a miss.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal

from ..core import Observation, Registry, RetailerProduct, classify, identity_ok, miles
from .bestbuy import Result, SourceError
from .scavio import OutOfCredits, Scavio, _first, _name, _price_of, dollar_general, target

ROWS = ("products", "items", "results", "organic_results")


def _rows(data: dict, problems: list | None = None, where: str = "") -> list[dict]:
    if problems is not None and data and not any(k in data for k in ROWS):
        problems.append(f"{where}: unexpected reply (fields: {', '.join(sorted(data)[:12])})")
    rows = _first(data, *ROWS) or []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _int(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str) and v.strip().isdigit():
        return int(v)
    return None


# ------------------------------------------------------------------------------------------------- Walmart
MAX_CONFIRM = 4             # store-level product calls per check (2 credits each)


def _walmart_row_stock(r: dict) -> str:
    """What a search row itself says about stock, if anything: in_stock | out_of_stock | silent."""
    for k in ("availability_status", "availability", "stock_status", "inventory_status", "availabilityStatus"):
        v = r.get(k)
        if isinstance(v, str):
            u = v.upper().replace(" ", "_")
            if "OUT" in u or "UNAVAILABLE" in u or "NOT_AVAILABLE" in u:
                return "out_of_stock"
            if "IN_STOCK" in u or u in ("AVAILABLE", "LIMITED_STOCK"):
                return "in_stock"
    for k in ("in_stock", "is_in_stock", "available", "out_of_stock", "is_out_of_stock"):
        if isinstance(r.get(k), bool):
            return "in_stock" if r[k] != k.endswith("out_of_stock") else "out_of_stock"
    return "silent"


def walmart(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    wcfg = cfg.get("walmart") or {}
    wanted = [str(x) for x in wcfg.get("stores") or []]
    queries = wcfg.get("queries") or ["pokemon elite trainer box", "pokemon 30th celebration"]
    center = cfg["center"]
    try:
        listed = client.call("/api/v1/walmart/stores", {"zipcode": cfg["postal_code"]}).get("stores") or []
    except OutOfCredits:
        raise
    except SourceError as exc:
        return Result([], False, f"store list: {exc}", client.credits_used)
    info = {}
    for s in listed:
        try:
            d = round(miles(center["lat"], center["lon"], float(s["latitude"]), float(s["longitude"])), 1)
        except (KeyError, TypeError, ValueError):
            d = float(s["distance_miles"]) if isinstance(s.get("distance_miles"), (int, float)) else None
        a = s.get("address")
        address = ", ".join(str(x) for x in (a.get("line1"), a.get("city"), a.get("state")) if x) if isinstance(a, dict) else str(a or "")
        info[str(s.get("store_id"))] = (d, str(s.get("name") or s.get("store_id")), address)
    chosen = [sid for sid in wanted if sid in info and info[sid][0] is not None and info[sid][0] <= cfg["radius_miles"]] \
        or [sid for sid, v in sorted(info.items(), key=lambda kv: kv[1][0] or 999) if v[0] is not None][:1]
    observations, problems, searched, seen = [], [], set(), set()
    confirmations = 0
    for sid in chosen:
        dist, name, address = info[sid]
        complete = True
        for q in queries:
            try:
                data = client.call("/api/v1/walmart/search", {"query": q, "delivery_zip": cfg["postal_code"],
                                                               "store_id": sid, "fulfillment_type": "in_store"})
            except OutOfCredits:
                raise
            except SourceError as exc:
                problems.append(f"store {sid} '{q}': {exc}")
                complete = False
                continue
            for r in _rows(data, problems, f"store {sid} '{q}'"):
                pname = _name(r)
                hit = classify(pname)
                pid = _first(r, "us_item_id", "product_id", "item_id", "id")
                if hit is None or pid is None or (sid, str(pid)) in seen:
                    continue
                seen.add((sid, str(pid)))
                seller_name = str(_first(r, "seller_name", "seller") or "")
                seller_type = str(r.get("seller_type") or "").upper()
                first_party = seller_type == "INTERNAL" or seller_name.lower().startswith("walmart") or \
                    (not seller_type and not seller_name)
                # Dec 1 lesson: the in-store search also lists old catalog items (2020-21 ETBs at a flat $69 at every
                # store, "placeholder" names) and marketplace offers, so being listed is NOT stock. A row is only a
                # candidate; the store-level product call (fulfillment.pickup, 2 credits) decides, for a few per check.
                row_says = _walmart_row_stock(r)
                price = _price_of(r)
                status, confidence, note = "unknown", "unknown", f"search row: {row_says}"
                if row_says != "out_of_stock" and first_party and price is not None and \
                        price <= Decimal(str(cfg["max_price"].get(hit[1], 0))) and confirmations < MAX_CONFIRM:
                    confirmations += 1
                    try:
                        detail = client.call("/api/v1/walmart/product", {"product_id": str(pid),
                                                                         "delivery_zip": cfg["postal_code"], "store_id": sid})
                        f = detail.get("fulfillment") or {}
                        if str(detail.get("seller_type") or "").upper() not in ("", "INTERNAL") or detail.get("is_marketplace_seller"):
                            first_party = False
                        if f.get("pickup") is True:
                            status, confidence, note = "in_stock", "high", "Walmart confirms store pickup at this store"
                        elif f.get("pickup") is False:
                            status, note = "out_of_stock", "Walmart: no store pickup at this store"
                        if f.get("aisle"):
                            note += f"; aisle {f['aisle']}"
                    except OutOfCredits:
                        raise
                    except SourceError as exc:
                        status, note = ("out_of_stock", "not carried at this store (404)") if "HTTP 404" in str(exc) \
                            else ("unknown", f"confirm failed: {exc}")
                elif row_says == "out_of_stock":
                    status = "out_of_stock"
                observations.append(Observation(
                    retailer="walmart", native_id=str(pid), product_id=hit[0], kind=hit[1], store_id=sid,
                    store_name=f"Walmart {name}", address=address, distance_miles=dist, channel="pickup",
                    status=status, confidence=confidence, price=price, observed_at=now,
                    product_url=str(_first(r, "url", "product_url", "link") or f"https://www.walmart.com/ip/{pid}"),
                    seller="first_party" if first_party else "marketplace", identity="verified",
                    product_name=pname, note=note))
        if complete:
            searched.add(sid)
    detail = f"{len(observations)} matching items across {len(chosen)} store(s)" + "".join(f"; {p}" for p in problems)
    return Result(observations, not problems, detail, client.credits_used, searched=searched)


# ------------------------------------------------------------------------------------------------- Costco
def costco(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    ccfg = cfg.get("costco") or {}
    observations, problems, searched = [], [], set()
    warehouses = [dict(w) for w in ccfg.get("warehouses") or []]
    if any(w.get("distance_miles") is None for w in warehouses):
        try:                                          # fill distance/address from Costco's own list (1 credit)
            listed = _first(client.call("/api/v1/costco/warehouses", {"zip": cfg["postal_code"], "limit": 5}),
                            "warehouses", "results") or []
            for w in warehouses:
                m = next((x for x in listed if str(_first(x, "warehouse_id", "id")) == str(w["id"])), None)
                if m:
                    lat, lon = _first(m, "latitude", "lat"), _first(m, "longitude", "lng", "lon")
                    try:
                        w["distance_miles"] = round(miles(cfg["center"]["lat"], cfg["center"]["lon"], float(lat), float(lon)), 1)
                    except (TypeError, ValueError):
                        w["distance_miles"] = m.get("distance_miles")
                    a = m.get("address")
                    w["address"] = w.get("address") or (", ".join(str(x) for x in (a.get("line1") or a.get("street"), a.get("city"), a.get("state")) if x)
                                                        if isinstance(a, dict) else str(a or ""))
        except OutOfCredits:
            raise
        except SourceError as exc:
            problems.append(f"warehouse list: {exc}")
    for wh in warehouses:
        wid, complete, seen = str(wh["id"]), True, set()
        for q in ccfg.get("queries") or ["pokemon"]:
            try:
                data = client.call("/api/v1/costco/search", {"query": q, "warehouse_id": wid, "in_warehouse": True,
                                                              "page_size": 120})
            except OutOfCredits:
                raise
            except SourceError as exc:
                problems.append(f"warehouse {wid} '{q}': {exc}")
                complete = False
                continue
            for r in _rows(data, problems, f"warehouse {wid}"):
                pname = _name(r)
                hit = classify(pname)
                item = _first(r, "item_number", "item_id", "product_id", "id")
                if hit is None or item is None or str(item) in seen:
                    continue
                seen.add(str(item))
                w = _first(r, "warehouse", "warehouse_info", "in_warehouse") or {}
                w = w if isinstance(w, dict) else {}
                price = _price_of(w) or _price_of(r)
                status = str(_first(w, "stock_status", "status", "availability") or "").lower()
                out = status in ("out_of_stock", "unavailable", "not_available")
                observations.append(Observation(
                    retailer="costco", native_id=str(item), product_id=hit[0], kind=hit[1], store_id=wid,
                    store_name=f"Costco {wh.get('name') or wid}", address=str(wh.get("address") or ""),
                    distance_miles=wh.get("distance_miles"), distance_source="settings", channel="shelf",
                    status="out_of_stock" if out else "in_stock", confidence="unknown" if out else "probable",
                    price=price, observed_at=now,
                    product_url=str(_first(r, "url", "product_url") or f"https://www.costco.com/.product.{item}.html"),
                    product_name=pname, note="Costco reports a stock status, never a count" + (f" ({status})" if status else "")))
        observations += _costco_items(client, registry, cfg, now, wh, seen, problems)
        if complete:
            searched.add(wid)
    detail = f"{len(observations)} readings" + "".join(f"; {p}" for p in problems)
    return Result(observations, not problems, detail, client.credits_used, searched=searched)


def _items(data: dict) -> list[dict]:
    rows = _first(data, "items", "products", "results", "prices", "warehouses") or []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else ([data] if data else [])


def _costco_items(client, registry, cfg, now, wh, seen, problems) -> list[Observation]:
    """Registered Costco item numbers (e.g. 2007500, the item ChatGPT flagged for a December UPC shipment), checked
    by number even when the keyword search misses them: names + online status (1 credit), warehouse price
    (1 credit), warehouse stock status per item (1 credit each)."""
    listings = [x for x in registry.for_retailer("costco") if x.native_id not in seen]
    if not listings:
        return []
    wid, ids = str(wh["id"]), [x.native_id for x in listings]
    names, online, prices = {}, {}, {}
    shapes = []        # reply field names, logged while the Costco parsing is being confirmed (no values)
    try:
        pdata = client.call("/api/v1/costco/product", {"item_ids": ids, "include_online_stock": True,
                                                        "zip": cfg["postal_code"], "include_storefront_status": True})
        shapes.append("product: " + ",".join(sorted(pdata)) + " / item: " + ",".join(sorted((_items(pdata) or [{}])[0])))
        for r in _items(pdata):
            i = str(_first(r, "item_number", "item_id", "product_id", "id") or "")
            names[i] = _name(r)
            os_ = r.get("online_stock") if isinstance(r.get("online_stock"), dict) else {}
            online[i] = f"online {_first(os_, 'status', 'stock_status') or r.get('online_stock') or '?'}, page {r.get('storefront_status') or '?'}"
        for r in _items(client.call("/api/v1/costco/prices", {"item_ids": ids, "warehouse_ids": [wid]})):
            i = str(_first(r, "item_number", "item_id", "product_id", "id") or "")
            locs = _first(r, "warehouses", "locations", "warehouse_prices") or []
            loc = next((x for x in locs if isinstance(x, dict) and str(_first(x, "warehouse_id", "id")) == wid), None) \
                if isinstance(locs, list) else None
            prices[i] = _price_of(loc or {}) or None
    except OutOfCredits:
        raise
    except SourceError as exc:
        problems.append(f"items {','.join(ids)}: {exc}")
    out = []
    for x in listings:
        product = registry.products[x.product_id]
        try:
            data = client.call("/api/v1/costco/availability", {"item_number": x.native_id, "warehouse_ids": [wid]})
        except OutOfCredits:
            raise
        except SourceError as exc:
            problems.append(f"item {x.native_id}: {exc}")
            continue
        shapes.append("availability: " + ",".join(sorted(data)))
        locs = _first(data, "warehouses", "results", "locations") or []
        loc = next((w for w in locs if isinstance(w, dict) and str(_first(w, "warehouse_id", "id")) == wid), None) \
            if isinstance(locs, list) else None
        raw = str(_first(loc or {}, "stock_status", "status", "in_warehouse_status", "availability") or "no answer").lower()
        if raw in ("in_stock", "low_stock", "limited", "available"):
            status, confidence = ("limited" if raw in ("low_stock", "limited") else "in_stock"), "probable"
        elif raw in ("out_of_stock", "not_available", "unavailable", "sold_out"):
            status, confidence = "out_of_stock", "unknown"
        else:
            status, confidence = "unknown", "unknown"          # no_record and the like prove nothing
        name = names.get(x.native_id, "")
        out.append(Observation(
            retailer="costco", native_id=x.native_id, product_id=x.product_id, kind=product.kind, store_id=wid,
            store_name=f"Costco {wh.get('name') or wid}", address=str(wh.get("address") or ""),
            distance_miles=wh.get("distance_miles"), distance_source="settings", channel="shelf", status=status,
            confidence=confidence, price=prices.get(x.native_id), observed_at=now,
            product_url=x.url or f"https://www.costco.com/.product.{x.native_id}.html",
            identity="verified" if identity_ok(x, name) else "unverified", product_name=name,
            note=f"warehouse status {raw}; {online.get(x.native_id, 'online ?')}"
                 + ("" if name and raw != "no answer" else f"; reply fields: {' | '.join(shapes)[:600]}")))
    return out


# ------------------------------------------------------------------------------------------------- CVS
def cvs(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    vcfg = cfg.get("cvs") or {}
    observations, problems, searched = [], [], set()
    for st in vcfg.get("stores") or []:
        sid, complete, seen = str(st["id"]), True, set()
        for q in vcfg.get("queries") or ["pokemon elite trainer box"]:
            try:
                data = client.call("/api/v1/cvs/search", {"query": q, "store_id": sid, "limit": 48})
            except OutOfCredits:
                raise
            except SourceError as exc:
                problems.append(f"store {sid} '{q}': {exc}")
                complete = False
                continue
            for r in _rows(data, problems, f"store {sid}"):
                pname = _name(r)
                hit = classify(pname)
                sku = _first(r, "sku_id", "sku", "product_id", "id")
                if hit is None or sku is None or str(sku) in seen:
                    continue
                seen.add(str(sku))
                stock = r.get("stock") if isinstance(r.get("stock"), dict) else r
                shelf = _int(_first(stock, "in_store", "in_store_units", "store_units", "units_in_store"))
                pickup = _int(_first(stock, "pickup", "pickup_units"))
                if shelf is None and pickup is None:
                    status, confidence = "unknown", "unknown"
                elif (shelf or 0) > 0 or (pickup or 0) > 0:
                    status, confidence = "in_stock", "probable"
                else:
                    status, confidence = "out_of_stock", "unknown"
                observations.append(Observation(
                    retailer="cvs", native_id=str(sku), product_id=hit[0], kind=hit[1], store_id=sid,
                    store_name=f"CVS {st.get('name') or sid}", address=str(st.get("address") or ""),
                    distance_miles=st.get("distance_miles"), distance_source="settings",
                    channel="pickup" if (pickup or 0) > 0 else "shelf", status=status, confidence=confidence,
                    price=_price_of(r), observed_at=now, quantity=shelf,
                    product_url=str(_first(r, "url", "product_url") or "https://www.cvs.com"), product_name=pname,
                    note=f"CVS units: shelf {shelf}, pickup {pickup}"))
        if complete:
            searched.add(sid)
    detail = f"{len(observations)} matching items at {len(searched)} store(s)" + "".join(f"; {p}" for p in problems)
    return Result(observations, not problems, detail, client.credits_used, searched=searched)


# ------------------------------------------------------------------------------- Target and DG: any-set ETBs
def target_any(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    """Target's own ETB listings from its search, checked like the registered TCINs (1 credit per TCIN)."""
    extra, names, problems = [], {}, []
    if (cfg.get("any_etb") or {}).get("enabled"):
        try:
            data = client.call("/api/v1/target/search", {"keyword": "pokemon elite trainer box", "count": 28})
        except OutOfCredits:
            raise
        except SourceError as exc:
            problems.append(f"search: {exc}")
            data = {}
        for r in _rows(data, problems, "search"):
            pname = _name(r)
            hit = classify(pname)
            tcin = _first(r, "tcin", "product_id", "id")
            if hit is None or tcin is None or _first(r, "seller_name", "seller_id") or \
                    any(x.retailer == "target" and x.native_id == str(tcin) for x in registry.listings):
                continue                                   # Target's own stock only; registered TCINs keep their names
            names[str(tcin)] = pname
            extra.append(RetailerProduct("target", str(tcin), hit[0], f"https://www.target.com/p/-/A-{tcin}",
                                         "provisional", ("Elite Trainer Box",)))
    res = target(client, registry.with_extra(extra), cfg, now)
    obs = [replace(o, product_name=names[o.native_id]) if o.native_id in names else o for o in res.observations]
    detail = res.detail + (f"; {len(extra)} ETB listings from Target's search" if extra else "") + "".join(f"; {p}" for p in problems)
    return Result(obs, res.ok and not problems, detail, client.credits_used)


def dollar_general_any(client: Scavio, registry: Registry, cfg: dict, now: datetime) -> Result:
    """The 30th ETB across all ~46 DGs (ring), plus any other ETB DG carries at the nearest 25 (1 credit each)."""
    res = dollar_general(client, registry, cfg, now)
    acfg = cfg.get("any_etb") or {}
    if not acfg.get("enabled") or not acfg.get("dollargeneral_search_store"):
        return res
    extra, names, problems = [], {}, []
    try:
        data = client.call("/api/v1/dollargeneral/search", {"query": "pokemon elite trainer box",
                                                              "store_id": str(acfg["dollargeneral_search_store"])})
    except OutOfCredits:
        raise
    except SourceError as exc:
        return Result(res.observations, False, res.detail + f"; ETB search: {exc}", client.credits_used)
    known = {x.native_id for x in registry.for_retailer("dollargeneral")}
    for r in _rows(data, problems, "ETB search"):
        pname = _name(r)
        hit = classify(pname)
        upc = str(_first(r, "upc", "gtin") or "")
        if hit is None or not upc.isdigit() or upc in known or upc in names:
            continue
        names[upc] = pname
        extra.append(RetailerProduct("dollargeneral", upc, hit[0], f"https://www.dollargeneral.com/p/{upc}",
                                     "verified", ()))
    if not extra:
        return Result(res.observations, res.ok and not problems,
                      res.detail + "".join(f"; {p}" for p in problems) + "; no other ETBs in DG's search", client.credits_used)
    sub = dollar_general(client, Registry(registry.products, extra), {**cfg, "dollargeneral_ring": {"points": 0}}, now)
    obs = res.observations + [replace(o, product_name=names.get(o.native_id, "")) for o in sub.observations]
    return Result(obs, res.ok and sub.ok and not problems,
                  f"{res.detail}; other ETBs ({len(extra)}): {sub.detail}" + "".join(f"; {p}" for p in problems), client.credits_used)
