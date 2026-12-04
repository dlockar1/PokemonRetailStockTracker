"""A paid slot inside the full cycle: credits are counted, the digest goes out once, the cap holds."""
from datetime import datetime, timezone

from test_cycle import FakeGitHub, FakeNtfy
from pokemon_tracker import cli
from pokemon_tracker.collectors.bestbuy import Result


def test_paid_slot_digest_and_credit_tracking(monkeypatch):
    gh = FakeGitHub()
    FakeNtfy.sent = []
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setattr("pokemon_tracker.github_api.GitHub", lambda: gh)
    monkeypatch.setattr(cli, "Ntfy", FakeNtfy)
    real = cli.settings
    monkeypatch.setattr(cli, "settings", lambda: {**real(), "paid_checks": {k: v for k, v in real()["paid_checks"].items()
                                                                          if k != "paused_until"}})
    seen = []

    class Client:
        credits_used, credits_remaining = 7, 1993

    def sources(cfg, registry, now, paid=False, budget=0):
        seen.append((paid, budget))
        yield "bestbuy", None, "not connected yet"
        if paid:
            cli._sources.scavio_client = Client()
            yield "target", Result([], True, "0 store readings", 7), "0 store readings"
    monkeypatch.setattr(cli, "_sources", sources)
    at_1005 = datetime(2026, 12, 1, 16, 5, tzinfo=timezone.utc)          # 10:05 AM CT
    cli.run(now=at_1005)
    cli.run(now=at_1005.replace(minute=20))                              # same slot: no second paid pull
    assert seen == [(True, 1300), (False, 1293)]
    digests = [t for t, p in FakeNtfy.sent if t.startswith("Stock check 10:00")]
    assert digests == ["Stock check 10:00: nothing qualifying"]
    status = next(i for i in gh.issues.values() if i["title"].endswith("Tracker status"))
    assert "7 of 1300 credits used in 2026-12; 1993 left on the account" in status["body"]
