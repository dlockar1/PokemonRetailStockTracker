"""Which observations may alert, and what changed since the last run.

Actionable = exact verified product, first party, local pickup/shelf within the radius, in stock (or limited),
a known price at or under the ceiling for its kind, and confidence high or probable. Anything unknown, an error,
a missing price, a marketplace seller, shipping-only, or outside the radius never alerts.

State lives in the alert issues (one per retailer + store + product). An unknown reading or a failed source never
changes state. "Not listed" (Best Buy's official API omits stores without stock) closes an alert only after it
is seen on `gone_after_misses` consecutive successful runs, so one odd response can't cause a false restock.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .core import Observation

POSITIVE = ("in_stock", "limited")


def assess(o: Observation, cfg: dict) -> tuple[bool, list[str]]:
    reasons = []
    if o.identity != "verified":
        reasons.append("identity not verified")
    if o.seller != "first_party":
        reasons.append("not sold by the retailer itself")
    if o.channel not in ("pickup", "shelf"):
        reasons.append("not a local pickup or shelf offer")
    if o.distance_miles is None:
        reasons.append("store distance unknown")
    elif o.distance_miles > cfg["radius_miles"]:
        reasons.append(f"{o.distance_miles:.1f} mi is outside {cfg['radius_miles']} mi")
    if o.status not in POSITIVE:
        reasons.append(f"status {o.status}")
    if o.confidence not in ("high", "probable"):
        reasons.append(f"confidence {o.confidence}")
    ceiling = Decimal(str(cfg["max_price"].get(o.kind, 0)))
    if o.price is None:
        reasons.append("price unknown")
    elif o.price > ceiling:
        reasons.append(f"${o.price} is over the ${ceiling} limit")
    return not reasons, reasons


@dataclass
class Ledger:
    """The open alert for one offer key, read from its issue's hidden marker."""
    number: int
    state: str                 # open | closed
    price: Decimal | None
    misses: int


@dataclass
class Event:
    kind: str                  # new | price_drop | gone | miss | seen
    key: str
    observation: Observation
    issue_number: int | None = None


def decide(observations: list[Observation], ledger: dict[str, Ledger], cfg: dict) -> list[Event]:
    """Collectors report every in-radius store for every product they checked successfully (in stock, or
    not listed); a source that failed reports nothing, so its open alerts are left exactly as they were."""
    events: list[Event] = []
    ceiling = lambda o: Decimal(str(cfg["max_price"].get(o.kind, 0)))   # noqa: E731
    for o in observations:
        ok, _ = assess(o, cfg)
        entry = ledger.get(o.key)
        open_alert = entry if entry is not None and entry.state == "open" else None
        if o.status == "unknown":
            continue                                   # never a state change
        if ok:
            if open_alert is None:
                events.append(Event("new", o.key, o))
            elif open_alert.price is not None and o.price is not None and o.price < open_alert.price:
                events.append(Event("price_drop", o.key, o, open_alert.number))
            elif open_alert.misses:
                events.append(Event("seen", o.key, o, open_alert.number))     # reset the miss counter quietly
        elif open_alert is not None and (o.status in ("out_of_stock", "not_listed") or
                                         (o.status in POSITIVE and o.price is not None and o.price > ceiling(o))):
            misses = open_alert.misses + 1
            kind = "gone" if misses >= cfg.get("gone_after_misses", 2) else "miss"
            events.append(Event(kind, o.key, o, open_alert.number))
    return events
