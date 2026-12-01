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
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from .core import Observation, RegistryError, load_registry, money, settings, utcnow
from .notify import (LABELS, DeliveryError, Ntfy, body, marker, parse_ledger, push_text, title)
from .rules import Event, assess, decide

STATUS_MARKER = re.compile(r"<!-- pkmn-status (\{.*?\}) -->", re.S)
STATUS_TITLE = "\U0001F4CB Tracker status"


def _sources(cfg, registry, now):
    """Yields (name, Result | None, detail) per source. None = not configured (not a failure)."""
    from .collectors.bestbuy import BestBuy, collect
    key = os.environ.get("BESTBUY_API_KEY", "").strip()
    if not key:
        yield "bestbuy", None, "not connected yet (no BESTBUY_API_KEY secret)"
    else:
        result = collect(BestBuy(key), registry, cfg, now)
        yield "bestbuy", result, result.detail.replace(key, "***")


def run(dry_run: bool = False, now: datetime | None = None) -> int:
    cfg = settings()
    registry = load_registry()
    now = now or utcnow()
    user = cfg.get("github_notify_user", "")
    observations: list[Observation] = []
    health: dict[str, dict] = {}
    for name, result, detail in _sources(cfg, registry, now):
        if result is None:
            health[name] = {"state": "not_configured", "detail": detail}
            continue
        health[name] = {"state": "ok" if result.ok else "failed", "detail": detail, "requests": result.requests}
        observations.extend(result.observations)

    names = {p.product_id: p.name for p in registry.products.values()}
    if dry_run or not os.environ.get("GITHUB_TOKEN"):
        events = decide(observations, {}, cfg)
        for o in observations:
            ok, why = assess(o, cfg)
            print(f"{'ALERT' if ok else '     '} {o.key:32} {o.status:11} ${o.price} {o.distance_miles} mi "
                  f"{'' if ok else '; '.join(why)}")
        print(json.dumps({"dry_run": True, "sources": health, "would_alert": sum(e.kind == "new" for e in events)}))
        return 0

    from .github_api import GitHub
    gh = GitHub()
    ntfy = Ntfy()
    for label in LABELS.values():
        gh.ensure_label(*label)
    issues = gh.tracker_issues([LABELS["stock"][0], LABELS["health"][0]])
    ledger = parse_ledger([i for i in issues if any(l["name"] == LABELS["stock"][0] for l in i.get("labels", []))])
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
        name = names.get(o.product_id, o.product_id)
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

    _status(gh, issues, health, observations, ledger, events, cfg, now, push, user)
    print(json.dumps({"sources": {k: {x: v for x, v in h.items() if x != "detail"} for k, h in health.items()},
                      "observations": len(observations), "events": counts, "push_failures": pushes_failed}))
    return 0


def _status(gh, issues, health, observations, ledger, events, cfg, now, push, user) -> None:
    """One permanent issue holds per-source health and the morning check-in date (edited, never re-created)."""
    status_issue = next((i for i in issues if STATUS_MARKER.search(i.get("body") or "")), None)
    state = json.loads(STATUS_MARKER.search(status_issue["body"]).group(1)) if status_issue else {"sources": {}}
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
    rows = "\n".join(f"| {n} | {h['state']} | {state['sources'][n].get('failures', 0)} | {h['detail'][:150]} |"
                     for n, h in health.items())
    text = (f"Updated {local:%a %b %-d, %-I:%M %p} CT by the scheduled run (every 15 minutes, best effort).\n\n"
            f"| Source | State | Failures in a row | Detail |\n|---|---|--:|---|\n{rows}\n\n"
            f"Open stock alerts: {len(open_now)}" + "".join(f"\n- `{k}`" for k in open_now) +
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


def main() -> None:
    p = argparse.ArgumentParser(prog="pokemon-tracker")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="one polling cycle")
    r.add_argument("--dry-run", action="store_true", help="read sources and print; no issues, no pushes")
    sub.add_parser("test-alert", help="send a test push to the phone")
    rp = sub.add_parser("replay", help="evaluate saved observations (JSON lines)")
    rp.add_argument("path")
    sub.add_parser("registry-validate")
    a = p.parse_args()
    try:
        if a.command == "run":
            sys.exit(run(a.dry_run))
        elif a.command == "test-alert":
            sys.exit(test_alert())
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
