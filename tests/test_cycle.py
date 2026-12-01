"""Whole polling cycles against a fake GitHub and a fake phone push."""
from datetime import timedelta
import io
import urllib.error

import pytest

from conftest import KEY, NOW, FakeBestBuy, routes
from pokemon_tracker import cli
from pokemon_tracker.collectors.bestbuy import BestBuy, collect
from pokemon_tracker.notify import DeliveryError, Ntfy


class FakeGitHub:
    def __init__(self):
        self.issues, self.comments, self.labels = {}, [], set()

    def ensure_label(self, name, *_):
        self.labels.add(name)

    def tracker_issues(self, labels):
        return [dict(i) for i in self.issues.values()]

    def create_issue(self, title, body, labels, assignees=None):
        n = len(self.issues) + 1
        self.issues[n] = {"number": n, "title": title, "body": body, "state": "open",
                          "labels": [{"name": l} for l in labels], "assignees": assignees}
        return n

    def edit_body(self, n, body):
        self.issues[n]["body"] = body

    def comment(self, n, body):
        self.comments.append((n, body))

    def close(self, n):
        self.issues[n]["state"] = "closed"

    def issue_url(self, n):
        return f"https://github.com/o/r/issues/{n}"


class FakeNtfy:
    configured = True
    sent: list = []

    def send(self, title, message, **kw):
        FakeNtfy.sent.append((title, kw.get("priority")))


@pytest.fixture
def world(monkeypatch):
    gh = FakeGitHub()
    FakeNtfy.sent = []
    state = {"routes": routes()}
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setattr("pokemon_tracker.github_api.GitHub", lambda: gh)
    monkeypatch.setattr(cli, "Ntfy", FakeNtfy)

    def sources(cfg, registry, now, paid=False, budget=0):
        result = collect(BestBuy(KEY, get=FakeBestBuy(state["routes"]), pause=0), registry, cfg, now)
        yield "bestbuy", result, result.detail
    monkeypatch.setattr(cli, "_sources", sources)
    return gh, state


def stock_issues(gh):
    return [i for i in gh.issues.values() if i["labels"][0]["name"] == "pokemon-in-stock"]


def test_alert_once_then_close_after_two_misses_then_alert_on_restock(world):
    gh, state = world
    cli.run(now=NOW)
    (issue,) = stock_issues(gh)
    assert issue["title"].startswith("IN STOCK: 30th Celebration Elite Trainer Box $69.99 - Best Buy Test North")
    assert issue["assignees"] == ["dlockar1"] and "@dlockar1" in issue["body"]
    urgent = [t for t, p in FakeNtfy.sent if p == 5]
    assert len(urgent) == 1
    cli.run(now=NOW + timedelta(minutes=15))                                  # same stock: no repeat
    assert len(stock_issues(gh)) == 1 and len([1 for _, p in FakeNtfy.sent if p == 5]) == 1
    state["routes"] = routes(etb_stores=())
    cli.run(now=NOW + timedelta(minutes=30))                                  # first miss: still open
    assert issue["state"] == "open" and "misses=1" in gh.issues[issue["number"]]["body"]
    cli.run(now=NOW + timedelta(minutes=45))                                  # second miss: closed quietly
    assert gh.issues[issue["number"]]["state"] == "closed"
    assert len([1 for _, p in FakeNtfy.sent if p == 5]) == 1
    state["routes"] = routes()
    cli.run(now=NOW + timedelta(hours=2))                                     # restock: a new alert
    assert len(stock_issues(gh)) == 2 and len([1 for _, p in FakeNtfy.sent if p == 5]) == 2


def test_a_source_outage_changes_nothing_and_warns_once(world):
    gh, state = world
    cli.run(now=NOW)
    state["routes"] = {"/stores(": urllib.error.HTTPError("u", 500, "x", {}, None)}
    for k in range(4):
        cli.run(now=NOW + timedelta(minutes=15 * (k + 1)))
    (issue,) = stock_issues(gh)
    assert issue["state"] == "open"                                           # outage never closes an alert
    warnings = [t for t, p in FakeNtfy.sent if t.startswith("Tracker problem")]
    assert len(warnings) == 1
    state["routes"] = routes()
    cli.run(now=NOW + timedelta(hours=2))
    assert any(t.startswith("Tracker recovered") for t, _ in FakeNtfy.sent)
    status = next(i for i in gh.issues.values() if i["title"].endswith("Tracker status"))
    assert '"failures": 0' in status["body"]


def test_morning_check_in_once_a_day(world):
    gh, _ = world
    morning = NOW.replace(hour=14, minute=5)            # 8:05 AM CT
    cli.run(now=morning)
    cli.run(now=morning + timedelta(minutes=15))
    assert len([t for t, _ in FakeNtfy.sent if "check-in" in t]) == 1
    cli.run(now=morning + timedelta(days=1))
    assert len([t for t, _ in FakeNtfy.sent if "check-in" in t]) == 2


def test_ntfy_request_shape_and_errors_hide_the_topic():
    seen = []

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout=20):
        seen.append(req)
        return R(b"{}")
    Ntfy("secret-topic", opener=opener).send("IN STOCK: Pokémon ETB $69.99", "hello", priority=5, click="https://x")
    req = seen[0]
    assert req.full_url == "https://ntfy.sh/secret-topic" and req.get_method() == "POST"
    assert req.headers["Title"].isascii() and req.headers["Priority"] == "5" and req.headers["Click"] == "https://x"

    def boom(req, timeout=20):
        raise urllib.error.URLError("down")
    with pytest.raises(DeliveryError) as exc:
        Ntfy("secret-topic", opener=boom).send("t", "m")
    assert "secret-topic" not in str(exc.value)
    assert not Ntfy("").configured
