"""Settings, registry, geography and the observation model. Standard library only."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
KINDS = ("ETB", "ETB_BUNDLE", "UPC", "BOOSTER_BUNDLE")
STATUSES = ("in_stock", "limited", "out_of_stock", "not_listed", "unknown")
CONFIDENCE = ("high", "probable", "reported", "unknown")
IDENTITY = ("verified", "provisional", "unverified")


class RegistryError(ValueError):
    pass


def settings(path: Path | None = None) -> dict:
    return json.loads((path or ROOT / "config" / "settings.json").read_text(encoding="utf-8"))


def miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Straight-line (haversine) distance in statute miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 3958.7613 * 2 * math.asin(min(1.0, math.sqrt(h)))


def money(value) -> Decimal | None:
    """Prices as Decimal; None for missing, zero placeholders, negatives or junk (never a qualifying price)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not out.is_finite() or out <= 0:
        return None
    return out.quantize(Decimal("0.01"))


@dataclass(frozen=True)
class Product:
    product_id: str
    name: str
    kind: str
    variant: str
    upc: str


@dataclass(frozen=True)
class RetailerProduct:
    retailer: str
    native_id: str
    product_id: str
    url: str
    identity_status: str
    name_must_include: tuple[str, ...]


@dataclass
class Registry:
    products: dict[str, Product]
    listings: list[RetailerProduct]

    def for_retailer(self, retailer: str) -> list[RetailerProduct]:
        return [x for x in self.listings if x.retailer == retailer and x.identity_status != "unverified"]


def _rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [{k: (v or "").strip() for k, v in r.items()} for r in csv.DictReader(handle)]


def load_registry(directory: Path | None = None) -> Registry:
    d = directory or ROOT / "registry"
    products: dict[str, Product] = {}
    for n, r in enumerate(_rows(d / "products.csv"), start=2):
        if r["kind"] not in KINDS:
            raise RegistryError(f"products.csv row {n}: kind must be one of {KINDS}")
        if r["upc"] and not re.fullmatch(r"\d{12,13}", r["upc"]):
            raise RegistryError(f"products.csv row {n}: upc must be 12-13 digits (kept as text)")
        if r["product_id"] in products:
            raise RegistryError(f"products.csv row {n}: duplicate product_id")
        if r["active"] == "yes":
            products[r["product_id"]] = Product(r["product_id"], r["name"], r["kind"], r["variant"], r["upc"])
    listings = []
    seen = set()
    for n, r in enumerate(_rows(d / "retailer_products.csv"), start=2):
        if r["product_id"] not in products:
            raise RegistryError(f"retailer_products.csv row {n}: unknown or inactive product_id {r['product_id']!r}")
        if r["identity_status"] not in IDENTITY:
            raise RegistryError(f"retailer_products.csv row {n}: identity_status must be one of {IDENTITY}")
        key = (r["retailer"], r["native_id"])
        if key in seen:
            raise RegistryError(f"retailer_products.csv row {n}: duplicate {key}")
        seen.add(key)
        if r["identity_status"] != "unverified" and not r["name_must_include"]:
            raise RegistryError(f"retailer_products.csv row {n}: an active listing needs name_must_include")
        listings.append(RetailerProduct(r["retailer"], r["native_id"], r["product_id"], r["url"], r["identity_status"],
                                        tuple(x.strip() for x in r["name_must_include"].split("|") if x.strip())))
    return Registry(products, listings)


def identity_ok(listing: RetailerProduct, catalog_name: str) -> bool:
    """Exact sealed product: every required phrase present in the retailer's own catalog name. A listing marked
    "verified" in the registry (its ID was confirmed against the product before) passes when the source gives
    no name; a name that is present must still match."""
    if not (catalog_name or "").strip():
        return listing.identity_status == "verified"
    name = re.sub(r"[^a-z0-9 ]+", " ", (catalog_name or "").lower())
    name = re.sub(r"\s+", " ", name)
    return all(re.sub(r"[^a-z0-9 ]+", " ", p.lower()).strip() in name for p in listing.name_must_include)


@dataclass(frozen=True)
class Observation:
    retailer: str
    native_id: str
    product_id: str
    kind: str
    store_id: str              # "online" for an online channel
    store_name: str
    address: str
    distance_miles: float | None   # computed here from coordinates; None when unknown
    channel: str               # pickup | shelf | online
    status: str                # see STATUSES
    confidence: str
    price: Decimal | None
    observed_at: datetime
    product_url: str
    low_stock: bool | None = None
    quantity: int | None = None
    seller: str = "first_party"
    identity: str = "verified"
    reasons: tuple[str, ...] = field(default_factory=tuple)
    distance_source: str = "computed"      # computed (our haversine from coordinates) | provider (retailer/API's own)
    note: str = ""                          # e.g. why a reading is questionable; shown in summaries

    @property
    def key(self) -> str:
        return f"{self.retailer}-{self.store_id}-{self.native_id}".lower()

    def with_reason(self, *reasons: str, **changes) -> "Observation":
        return replace(self, reasons=self.reasons + reasons, **changes)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
