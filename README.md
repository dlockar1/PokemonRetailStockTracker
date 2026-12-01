# Pokémon Retail Stock Tracker

Phone alerts when a **sealed Pokémon TCG 30th Celebration** product is in stock at a store within **30 straight-line
miles of the ZIP 67205 (Wichita, KS) centroid**, at or under your price limits:

| Product | Limit (advertised unit price, before tax) |
|---|--:|
| Elite Trainer Box | $100 |
| ETB bundle | $150 |
| Ultra-Premium Collection (Day, Night or either) | $250 |

No purchasing, no checkout automation and no getting around purchase limits. Only official or permitted sources.

## Status (v0.2, Dec 1, 2026)

| Works now | Waiting on |
|---|---|
| Core engine: exact-product checks, price limits to the cent, 30-mile radius by our own distance math, duplicate suppression, restock detection | **Best Buy API key**, from developer.bestbuy.com, saved as the `BESTBUY_API_KEY` secret. Until it's there, the tracker runs and reports "not connected". |
| **Best Buy** collector (official developer API): ETB SKU 6685559 and Day/Night UPC SKU 6685563 at every Best Buy within 30 miles | **Scavio key** (`SCAVIO_API_KEY` secret, with credits bought) for the twice-daily Target and Dollar General check |
| **Target and Dollar General via Scavio (paid), twice a day**: once in the 10:00 to 10:50 AM CT window and once in the 2:30 to 3:20 PM window, ahead of your usual 10:30 and 3:00 trips. About 8 credits per check, ~500 a month, with a hard cap of 1,000 credits a month. A summary push after each check says what's in stock, qualifying first, then leads to treat with care. | Ace and Costco: stock answers are still ambiguous (handoff); Walmart: first-party local stock not established; Amazon: no free real-time source |
| Phone push via **ntfy** (secret `NTFY_TOPIC`), plus a GitHub issue per alert as the record | |
| "Tracker status" issue: source health, last run, open alerts; a push when a source fails 3 runs in a row and when it recovers; a short morning check-in | |
| Runs every 15 minutes on GitHub Actions (best effort; GitHub sometimes starts schedules late) | |

Keep your other alerts (the ChatGPT tasks) running alongside this through December.

## What an alert means

- **"IN STOCK" / "LOW STOCK" push (urgent):** Best Buy's official data lists that store as having the exact product, the
  price is at or under your limit, and the store is within 30 miles. Tap it to open the product page.
- It is **not a guarantee**. Stock can sell out within minutes, and purchase limits apply.
- A store stays alerted (no repeats) until it is missing from Best Buy's in-stock list **twice in a row**. Then the
  issue closes quietly, and a later restock alerts again.
- A failed or unclear reading **never** counts as out of stock and never closes an alert.
- **Dollar General** sometimes shows units on hand while marking the item not sellable. The trial store showed 2 that
  weren't on the shelf. Those appear in the summary as a *lead*, never as an alert.
- **Target** distances are Target's own, measured from ZIP 67205. Ship-to-store is never counted as local stock.

## Setup checklist

1. Install **ntfy** on your phone and subscribe to a long random topic name.
2. Repo → Settings → Secrets and variables → Actions → **New repository secret**:
   - `NTFY_TOPIC`: that topic name
   - `BESTBUY_API_KEY`: your Best Buy developer key, once you have it
   - `SCAVIO_API_KEY`: your Scavio key, after buying credits (the smallest pack is 2,500 credits for $25)
3. Actions → **Stock check** → *Run workflow* → mode **test-alert**: a test push should reach your phone.
4. After a key is saved, run mode **dry-run** once to see what it reads, then leave the schedule running. Mode **paid-now** runs an
   extra Target/Dollar General check whenever you want one (about 8 credits).

## Layout

```
config/settings.json          center (ZIP centroid), radius, price limits, timing
registry/products.csv         canonical products (UPCs kept as text)
registry/retailer_products.csv retailer IDs; only "provisional"/"verified" rows are checked live, and the
                              catalog name must contain the listed phrases every run
src/pokemon_tracker/          core, rules (what may alert / what changed), notify (ntfy + issues), cli
src/pokemon_tracker/collectors/bestbuy.py   Best Buy official API (free, every run)
src/pokemon_tracker/collectors/scavio.py    Target + Dollar General through Scavio (paid, twice a day)
scripts/bestbuy_probe.py      one-shot manual probe from the trial (ZIP updated to 67205)
docs/PROJECT_HANDOFF.md       the full plan; docs/DECISIONS.md records owner decisions
```

Local: `pip install -e '.[dev]' && pytest -q`, then `pokemon-tracker run --dry-run`.
