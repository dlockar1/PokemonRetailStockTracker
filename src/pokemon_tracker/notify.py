"""Alert delivery: an ntfy push to the phone (fast) and a GitHub issue (the permanent record and the state).

Each open issue carries a hidden marker with the offer key, the alerted price and the miss counter:
    <!-- pkmn-stock key=bestbuy-1513-6685559 price=69.99 misses=0 -->
The marker is updated by editing the issue body (edits send no email). The health issue works the same way.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from decimal import Decimal
from zoneinfo import ZoneInfo

from .core import Observation
from .rules import Event, Ledger

MARKER = re.compile(r"<!-- pkmn-stock key=([a-z0-9_.-]+) price=([0-9.]+|none) misses=(\d+) -->")
HEALTH = re.compile(r"<!-- pkmn-health source=([a-z0-9_-]+) failures=(\d+) -->")
LABELS = {"stock": ("pokemon-in-stock", "1a7f37", "Qualifying sealed Pokemon product in stock nearby"),
          "health": ("tracker-health", "cf222e", "A data source is failing (alerts may be missed)")}
KIND_NAMES = {"ETB": "ETB", "ETB_BUNDLE": "ETB bundle", "UPC": "UPC", "BOOSTER_BUNDLE": "Booster Bundle"}


class DeliveryError(RuntimeError):
    pass


def parse_ledger(issues: list[dict]) -> dict[str, Ledger]:
    out: dict[str, Ledger] = {}
    for issue in sorted(issues, key=lambda i: i["number"]):
        m = MARKER.search(issue.get("body") or "")
        if not m:
            continue
        key, price, misses = m.groups()
        state = issue.get("state", "open")
        if key in out and out[key].state == "open" and state != "open":
            continue          # keep the open one
        out[key] = Ledger(issue["number"], state, None if price == "none" else Decimal(price), int(misses))
    return out


def marker(o: Observation, misses: int = 0, price: Decimal | None = None) -> str:
    p = price if price is not None else o.price
    return f"<!-- pkmn-stock key={o.key} price={'none' if p is None else p} misses={misses} -->"


def local_time(o: Observation, tz: str) -> str:
    return o.observed_at.astimezone(ZoneInfo(tz)).strftime("%a %b %-d, %-I:%M %p CT")


def title(o: Observation, product_name: str) -> str:
    stock = "LOW STOCK" if o.low_stock else "IN STOCK"
    return f"{stock}: {product_name} ${o.price} - {o.store_name} ({o.distance_miles:.0f} mi)"


def body(o: Observation, product_name: str, cfg: dict, user: str) -> str:
    lines = [
        f"**{product_name}** — **${o.price}** (your limit for a {KIND_NAMES[o.kind]}: ${cfg['max_price'][o.kind]})",
        "",
        f"- Store: **{o.store_name}**, {o.address} · {o.distance_miles:.1f} miles from the ZIP {cfg['postal_code']} centroid",
        f"- Stock: {'low stock' if o.low_stock else 'in stock'} ({'store pickup' if o.channel == 'pickup' else 'in store'}), "
        f"quantity {'unknown' if o.quantity is None else o.quantity} · confidence {o.confidence}",
        f"- Seen: {local_time(o, cfg['timezone'])} via {o.retailer} official data",
        f"- Buy: {o.product_url}",
        "",
        "Stock can sell out at any moment and purchase limits apply; this is not a guarantee. Nothing is bought for you.",
        "",
        f"@{user}" if user else "",
        marker(o),
    ]
    return "\n".join(lines).strip() + "\n"


class Ntfy:
    """POST https://ntfy.sh/<topic>. The topic is a secret (anyone who knows it can read the alerts)."""

    def __init__(self, topic: str | None = None, server: str = "https://ntfy.sh", opener=None):
        self.topic = (topic if topic is not None else os.environ.get("NTFY_TOPIC", "")).strip()
        self.server = server.rstrip("/")
        self.opener = opener or urllib.request.urlopen

    @property
    def configured(self) -> bool:
        return bool(self.topic)

    def send(self, title_text: str, message: str, priority: int = 4, click: str = "", tags: str = "",
             actions: str = "") -> None:
        if not self.configured:
            raise DeliveryError("NTFY_TOPIC is not set")
        headers = {"Title": title_text.encode("ascii", "replace").decode(), "Priority": str(priority)}
        if click:
            headers["Click"] = click
        if tags:
            headers["Tags"] = tags
        if actions:
            headers["Actions"] = actions
        request = urllib.request.Request(f"{self.server}/{self.topic}", data=message.encode("utf-8"),
                                         method="POST", headers=headers)
        try:
            with self.opener(request, timeout=20) as response:
                response.read()
        except (urllib.error.URLError, OSError) as exc:
            raise DeliveryError(f"ntfy: {type(exc).__name__}") from None     # never echo the topic


def push_text(o: Observation, product_name: str, cfg: dict) -> str:
    return (f"{o.store_name}, {o.address} ({o.distance_miles:.1f} mi)\n"
            f"{'Low stock' if o.low_stock else 'In stock'} · ${o.price} (limit ${cfg['max_price'][o.kind]}) · "
            f"seen {local_time(o, cfg['timezone'])}\nTap to open the product page.")


def event_summary(e: Event) -> str:
    return json.dumps({"event": e.kind, "key": e.key, "status": e.observation.status,
                       "price": None if e.observation.price is None else str(e.observation.price)})
