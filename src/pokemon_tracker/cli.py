"""Command line: run (one polling cycle), test-alert, replay, registry-validate.

`run` is what the scheduled workflow calls every 15 minutes:
  1. read each configured source (Best Buy now; others when their access is decided)
  2. decide what changed against the open alert issues (rules.decide)
  3. new qualifying stock: open an issue, push to the phone; price drop: comment + push;
     gone after repeated misses: close quietly
  4. keep the "Tracker status" issue current (per-source health, last run, open alerts) and push once when a
     source has failed several runs in a row, once when it recovers, and a short check-in each morning
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from .core import Observation, RegistryError, load_registry, money, settings, utcnow
from .notify import (LABELS, DeliveryError, Ntfy, body, marker, parse_ledger, push_text, title)
from .rules import Event, assess, decide

STATUS_MARKER = re.compile(r"<!-- pkmn-status (\{.*?\}) -->", re.S)
STATUS_TITLE = "\U0001F4CB Tracker status"


RETAILER_LABELS = {"target": "Target", "walmart": "Walmart", "dollargeneral": "Dollar General",
                   "costco": "Costco", "cvs": "CVS", "barnesandnoble": "Barnes & Noble", "ace": "Ace Hardware"}
# retailer -> (module, function). Search-based collectors (Walmart, Costco, CVS) also report the stores they searched.
PAID_SOURCES = {"target": ("scavio_search", "target_any"), "walmart": ("scavio_search", "walmart"),
                "dollargeneral": ("scavio_search", "dollar_general_any"), "costco": ("scavio_search", "costco"),
                "cvs": ("scavio_search", "cvs"), "barnesandnoble": ("scavio", "barnes_noble"), "ace": ("scavio", "ace")}


def _pname(o, names) -> str:
    return o.product_name or names.get(o.product_id, o.product_id)


def _paid_retailers(cfg) -> list[str]:
    """The paid stores turned on in settings (paid_checks.retailers); all of them if the list is missing."""
    chosen = (cfg.get("paid_checks") or {}).get("retailers")
    return [r for r in PAID_SOURCES if chosen is None or r in chosen]


def _sources(cfg, registry, now, paid=False, budget=0):
    """Yields (name, Result | None, detail). None = not configured or not due (never a failure)."""
    from .collectors.bestbuy import BestBuy, collect
    key = os.environ.get("BESTBUY_API_KEY", "").strip()
    if not key:
        yield "bestbuy", None, "not connected yet (no BESTBUY_API_KEY secret)"
    else:
        result = collect(BestBuy(key), registry, cfg, now)
        yield "bestbuy", result, result.detail.replace(key, "***")
    skey = os.environ.get("SCAVIO_API_KEY", "").strip()
    if not paid:
        return
    if not skey:
        for name in _paid_retailers(cfg):
            yield name, None, "not connected yet (no SCAVIO_API_KEY secret)"
        return
    from .collectors import scavio
    client = scavio.Scavio(skey, budget=budget)
    from .collectors import scavio_search
    modules = {"scavio": scavio, "scavio_search": scavio_search}
    for name in _paid_retailers(cfg):
        fn = getattr(modules[PAID_SOURCES[name][0]], PAID_SOURCES[name][1])
        try:
            result = fn(client, registry, cfg, now)
        except scavio.OutOfCredits as exc:
            yield name, scavio.Result([], False, str(exc), client.credits_used), str(exc)
            continue
        yield name, result, result.detail.replace(skey, "***")
    _sources.scavio_client = client      # credits used / remaining, read by run()


def _absent(ledger, observations, searched, now) -> list[Observation]:
    """A search lists only what it found. An open alert at a store that was searched completely this run and no
    longer shows the item counts as a miss ("not listed"), so search-based alerts still close."""
    seen = {o.key for o in observations}
    out = []
    for key, entry in ledger.items():
        if entry.state != "open" or key in seen:
            continue
        retailer, _, rest = key.partition("-")
        store, _, native = rest.partition("-")
        if store in searched.get(retailer, set()):
            out.append(Observation(retailer=retailer, native_id=native, product_id="", kind="ETB", store_id=store,
                                   store_name=f"{RETAILER_LABELS.get(retailer, retailer)} store {store}", address="",
                                   distance_miles=None, channel="shelf", status="not_listed", confidence="unknown",
                                   price=None, observed_at=now, product_url=""))
    return out


def paid_slot_due(cfg: dict, state: dict, now: datetime) -> str | None:
    """The scheduled paid check: the first run inside a slot's window does it, once per slot per day. Nothing while
    paused (paid_checks.paused_until, a local date: checks resume that day). Mode paid-now still works."""
    pc = cfg.get("paid_checks") or {}
    local = now.astimezone(ZoneInfo(cfg["timezone"]))
    if pc.get("paused_until") and local.date().isoformat() < str(pc["paused_until"]):
        return None
    done = set((state.get("paid") or {}).get("done", []))
    for hhmm in pc.get("times", []):
        h, m = map(int, hhmm.split(":"))
        start = local.replace(hour=h, minute=m, second=0, microsecond=0)
        slot = f"{local.date().isoformat()} {hhmm}"
        if start <= local < start + timedelta(minutes=pc.get("window_minutes", 50)) and slot not in done:
            return slot
    return None


def _load_status(issues):
    issue = next((i for i in issues if STATUS_MARKER.search(i.get("body") or "")), None)
    state = json.loads(STATUS_MARKER.search(issue["body"]).group(1)) if issue else {"sources": {}}
    return issue, state


def run(dry_run: bool = False, now: datetime | None = None, paid_now: bool = False) -> int:
    cfg = settings()
    registry = load_registry()
    now = now or utcnow()
    user = cfg.get("github_notify_user", "")
    live = not dry_run and bool(os.environ.get("GITHUB_TOKEN"))
    gh = issues = status_issue = None
    state: dict = {"sources": {}}
    if live:
        from .github_api import GitHub
        gh = GitHub()
        for label in LABELS.values():
            gh.ensure_label(*label)
        issues = gh.tracker_issues([LABELS["stock"][0], LABELS["health"][0]])
        status_issue, state = _load_status(issues)
    pc = cfg.get("paid_checks") or {}
    month = now.astimezone(ZoneInfo(cfg["timezone"])).strftime("%Y-%m")
    paid = state.setdefault("paid", {})
    if paid.get("month") != month:
        paid.update(month=month, used=0)
    slot = "manual " + now.astimezone(ZoneInfo(cfg["timezone"])).strftime("%Y-%m-%d %H:%M") if paid_now else paid_slot_due(cfg, state, now)
    budget = max(0, pc.get("monthly_credit_cap", 0) - paid.get("used", 0))
    if paid.get("remaining") is not None and paid["remaining"] < pc.get("stop_below_remaining", 25):
        budget = 0
    _sources.scavio_client = None
    observations: list[Observation] = []
    health: dict[str, dict] = {}
    searched: dict[str, set] = {}
    for name, result, detail in _sources(cfg, registry, now, paid=bool(slot), budget=budget):
        if result is None:
            health[name] = {"state": "not_configured", "detail": detail}
            continue
        health[name] = {"state": "ok" if result.ok else "failed", "detail": detail, "requests": result.requests}
        observations.extend(result.observations)
        if getattr(result, "searched", None):
            searched[name] = set(result.searched)
    client = getattr(_sources, "scavio_client", None)
    if client is not None:
        paid["used"] = paid.get("used", 0) + client.credits_used
        if client.credits_remaining is not None:
            paid["remaining"] = client.credits_remaining

    names = {p.product_id: p.name for p in registry.products.values()}
    # One line per store reading (public store data only) so each source's parsing can be checked in the log.
    for o in observations:
        ok, why = assess(o, cfg)
        print(f"{'ALERT' if ok else '     '} {o.key:40} {o.status:12} {o.confidence:8} ${o.price} "
              f"{o.distance_miles} mi {o.channel} {o.seller} {'' if ok else '; '.join(why)}"
              + (f" [{o.note}]" if o.note else ""))
    if not live:
        events = decide(observations, {}, cfg)
        print(json.dumps({"dry_run": True, "paid_slot": slot, "sources": health,
                          "would_alert": sum(e.kind == "new" for e in events),
                          "credits_used": None if client is None else client.credits_used}))
        return 0

    ntfy = Ntfy()
    ledger = parse_ledger([i for i in issues if any(l["name"] == LABELS["stock"][0] for l in i.get("labels", []))])
    observations += _absent(ledger, observations, searched, now)
    events = decide(observations, ledger, cfg)
    pushes_failed = 0

    def push(*args, **kwargs):
        nonlocal pushes_failed
        if not ntfy.configured:
            return
        for _ in range(3):
            try:
                ntfy.send(*args, **kwargs)
                return
            except DeliveryError:
                continue
        pushes_failed += 1
        print("::warning title=Phone push::ntfy delivery failed three times; the GitHub issue still has the alert")

    counts: dict[str, int] = {}
    for e in events:
        o = e.observation
        name = _pname(o, names)
        counts[e.kind] = counts.get(e.kind, 0) + 1
        if e.kind == "new":
            number = gh.create_issue(title(o, name), body(o, name, cfg, user), [LABELS["stock"][0]], [user] if user else None)
            push(title(o, name), push_text(o, name, cfg), priority=5, click=o.product_url, tags="rotating_light",
                 actions=f"view, Alert record, {gh.issue_url(number)}")
            print(f"NEW      #{number} {o.key} ${o.price}")
        elif e.kind == "price_drop":
            old = ledger[e.key].price
            gh.comment(e.issue_number, f"**Price drop:** ${old} → **${o.price}** ({o.store_name}). @{user}")
            gh.edit_body(e.issue_number, body(o, name, cfg, user))
            push(f"PRICE DROP: {name} ${o.price} - {o.store_name}", push_text(o, name, cfg), priority=4,
                 click=o.product_url, tags="chart_with_downwards_trend")
            print(f"DROP     #{e.issue_number} {o.key} ${old} -> ${o.price}")
        elif e.kind in ("seen", "miss"):
            misses = 0 if e.kind == "seen" else ledger[e.key].misses + 1
            current = next((i for i in issues if i["number"] == e.issue_number), {}).get("body") or ""
            gh.edit_body(e.issue_number, re.sub(r"<!-- pkmn-stock [^>]*-->", marker(o, misses, ledger[e.key].price), current))
            print(f"{e.kind.upper():8} #{e.issue_number} {o.key} misses={misses}")
        elif e.kind == "gone":
            why = "over your price limit now" if o.status in ("in_stock", "limited") else "no longer listed in stock"
            gh.comment(e.issue_number, f"Closed: {why} at {o.store_name} (checked {cfg.get('gone_after_misses', 2)} "
                                       f"runs in a row, {o.observed_at:%Y-%m-%d %H:%M} UTC). A restock opens a new alert.")
            gh.close(e.issue_number)
            print(f"GONE     #{e.issue_number} {o.key}")

    if slot:
        paid.setdefault("done", []).append(slot)
        paid["done"] = paid["done"][-8:]
        push(f"Stock check {slot[-5:]}: " + _headline(observations, cfg, names),
             _summary(observations, health, cfg, names, paid), priority=3, tags="mag")
    _status(gh, status_issue, state, health, ledger, events, cfg, now, push)
    print(json.dumps({"sources": {k: {x: v for x, v in h.items() if x != "detail"} for k, h in health.items()},
                      "observations": len(observations), "events": counts, "push_failures": pushes_failed}))
    return 0


def _headline(observations, cfg, names) -> str:
    hits = [o for o in observations if o.retailer != "bestbuy" and assess(o, cfg)[0]]
    return f"{len(hits)} qualifying" if hits else "nothing qualifying"


def _summary(observations, health, cfg, names, paid) -> str:
    """The twice-daily digest: per paid retailer, what's in stock (qualifying first), and leads to treat with care."""
    out = []
    for retailer in _paid_retailers(cfg):
        h = health.get(retailer)
        if h is None:
            continue
        label = RETAILER_LABELS[retailer]
        if h["state"] != "ok":
            out.append(f"{label}: {h['state'].replace('_', ' ')} ({h['detail'][:100]})")
            if h["state"] == "not_configured":
                continue
        rows = [o for o in observations if o.retailer == retailer and (
                (o.status in ("in_stock", "limited") and (o.distance_miles is None or o.distance_miles <= cfg["radius_miles"]))
                or "nearby" in o.note)]
        mine = [o for o in observations if o.retailer == retailer]
        checked = len({o.store_id for o in mine})
        unclear = len({o.store_id for o in mine if o.status == "unknown"})
        if not rows:
            out.append(f"{label}: none in stock at {checked} stores within {cfg['radius_miles']} mi"
                       + (f" ({unclear} unclear readings)" if unclear else ""))
            continue
        for o in sorted(rows, key=lambda o: (not assess(o, cfg)[0], o.distance_miles if o.distance_miles is not None else 999)):
            ok, why = assess(o, cfg)
            mark = "QUALIFIES" if ok else "lead"
            qty = "" if o.quantity is None else f" x{o.quantity}"
            extra = "" if ok else f" ({o.note or '; '.join(why)})"
            out.append(f"{label} {mark}: {_pname(o, names)}{qty} ${o.price} - "
                       f"{o.address or o.store_name} ({'distance unknown' if o.distance_miles is None else f'{o.distance_miles:.0f} mi'}){extra}")
    out.append(f"Credits this month: {paid.get('used', 0)} of {cfg['paid_checks']['monthly_credit_cap']}"
               + ("" if paid.get("remaining") is None else f"; {paid['remaining']} left on the account"))
    return "\n".join(out)


def _status(gh, status_issue, state, health, ledger, events, cfg, now, push) -> None:
    """One permanent issue holds per-source health, paid-check credits and the morning check-in date."""
    limit = cfg.get("source_down_after_failures", 3)
    tz = ZoneInfo(cfg["timezone"])
    for name, h in health.items():
        s = state["sources"].setdefault(name, {"failures": 0, "down": False})
        if h["state"] == "failed":
            s["failures"] += 1
            if s["failures"] >= limit and not s["down"]:
                s["down"] = True
                push(f"Tracker problem: {name} data failing", f"{name} has failed {s['failures']} runs in a row: "
                     f"{h['detail']}\nStock alerts from {name} may be missed until it recovers.", priority=3,
                     tags="warning")
        elif h["state"] == "ok":
            if s["down"]:
                push(f"Tracker recovered: {name}", f"{name} is answering again.", priority=2, tags="white_check_mark")
            s.update(failures=0, down=False, last_ok=now.isoformat(timespec="minutes"))
        s["state"], s["detail"] = h["state"], h["detail"][:200]
    local = now.astimezone(tz)
    open_now = sorted({e.key for e in events if e.kind == "new"} |
                      {k for k, v in ledger.items() if v.state == "open" and not any(
                          e.key == k and e.kind == "gone" for e in events)})
    if local.hour >= 8 and state.get("checkin") != local.date().isoformat():
        state["checkin"] = local.date().isoformat()
        lines = [f"{n}: {h['state'].replace('_', ' ')} ({h['detail'][:120]})" for n, h in health.items()]
        push("Pokemon stock tracker: morning check-in",
             "\n".join(lines) + f"\nOpen alerts: {len(open_now)}. No news is not a guarantee nothing is out there; "
             "keep your other alerts running.", priority=2, tags="sunrise")
    state["last_run"] = now.isoformat(timespec="minutes")
    paid = state.get("paid") or {}
    rows = "\n".join(f"| {n} | {h['state']} | {state['sources'][n].get('failures', 0)} | {h['detail'][:150]} |"
                     for n, h in health.items())
    text = (f"Updated {local:%a %b %-d, %-I:%M %p} CT by the scheduled run (every 15 minutes, best effort).\n\n"
            f"| Source | State | Failures in a row | Detail |\n|---|---|--:|---|\n{rows}\n\n"
            f"Open stock alerts: {len(open_now)}" + "".join(f"\n- `{k}`" for k in open_now) +
            f"\n\nPaid checks (Scavio) at {', '.join(cfg.get('paid_checks', {}).get('times', []))} CT: "
            f"{paid.get('used', 0)} of {cfg.get('paid_checks', {}).get('monthly_credit_cap', 0)} credits used in {paid.get('month', '')}"
            + ("" if paid.get("remaining") is None else f"; {paid['remaining']} left on the account") +
            "\n\nThis issue stays open; the tracker edits it each run (edits send no email).\n\n"
            f"<!-- pkmn-status {json.dumps(state, sort_keys=True)} -->\n")
    if status_issue:
        gh.edit_body(status_issue["number"], text)
    else:
        gh.create_issue(STATUS_TITLE, text, [LABELS["health"][0]])


def test_alert() -> int:
    ntfy = Ntfy()
    if not ntfy.configured:
        print("::error::NTFY_TOPIC is not set (Settings > Secrets and variables > Actions)")
        return 1
    ntfy.send("Test alert: Pokemon stock tracker", "If this reached your phone, stock alerts will too. "
              "Nothing is in stock; this is only a test.", priority=4, tags="test_tube")
    print("Test push sent.")
    return 0


def replay(path: str) -> int:
    """Evaluate saved observations (JSON lines) without any network or alert: for fixtures and field checks."""
    cfg = settings()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        o = Observation(**{**r, "price": money(r.get("price")),
                           "observed_at": datetime.fromisoformat(r["observed_at"].replace("Z", "+00:00"))})
        ok, why = assess(o, cfg)
        print(json.dumps({"key": o.key, "actionable": ok, "reasons": why}))
    return 0


def discover() -> int:
    """List the '30th Celebration' products each retailer's own search returns, to find new IDs (~7 credits)."""
    key = os.environ.get("SCAVIO_API_KEY", "").strip()
    if not key:
        print("::error::No SCAVIO_API_KEY secret")
        return 1
    from .collectors import scavio
    client = scavio.Scavio(key, budget=20)
    cfg = settings()
    wh = ((cfg.get("costco") or {}).get("warehouses") or [{}])[0].get("id", "")
    for line in scavio.discover(client, cfg["postal_code"], str(wh)):
        print(line.replace(key, "***"))
    print(json.dumps({"credits_used": client.credits_used, "credits_remaining": client.credits_remaining}))
    return 0


def main() -> None:
    p = argparse.ArgumentParser(prog="pokemon-tracker")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="one polling cycle")
    r.add_argument("--dry-run", action="store_true", help="read sources and print; no issues, no pushes")
    r.add_argument("--paid-now", action="store_true", help="also run the paid (Scavio) check now")
    sub.add_parser("test-alert", help="send a test push to the phone")
    rp = sub.add_parser("replay", help="evaluate saved observations (JSON lines)")
    rp.add_argument("path")
    sub.add_parser("registry-validate")
    sub.add_parser("discover", help="search each paid retailer for Pokemon products and print their IDs and reply fields (~9 credits)")
    a = p.parse_args()
    try:
        if a.command == "run":
            sys.exit(run(a.dry_run, paid_now=a.paid_now))
        elif a.command == "test-alert":
            sys.exit(test_alert())
        elif a.command == "discover":
            sys.exit(discover())
        elif a.command == "replay":
            sys.exit(replay(a.path))
        else:
            reg = load_registry()
            print(json.dumps({"products": len(reg.products), "listings": len(reg.listings),
                              "checked_live": [f"{x.retailer}:{x.native_id}" for x in reg.listings
                                               if x.identity_status != "unverified"]}))
    except RegistryError as exc:
        print(f"::error::Registry problem: {exc}")
        sys.exit(2)


if __name__ == "__main__":
    main()
