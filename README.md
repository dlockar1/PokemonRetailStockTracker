# Pokémon Retail Stock Tracker

Phone alerts when a **sealed Pokémon TCG 30th Celebration** product is in stock at a store within **30 straight-line
miles of the ZIP 67205 (Wichita, KS) centroid**, at or under your price limits:

| Product | Limit (advertised unit price, before tax) |
|---|--:|
| Elite Trainer Box | $100 |
| ETB bundle | $150 |
| Elite Trainer Box, any other set | $100 |
| Ultra-Premium Collection (Day, Night or either) | $250 |
| Booster Bundle | $49 |

No purchasing, no checkout automation and no getting around purchase limits. Only official or permitted sources.

## Status (v0.3, Dec 1, 2026)

| Store | How it's checked | Products | State |
|---|---|---|---|
| **Best Buy** | Official developer API, free, every 15 minutes | Any set's ETB, 30th UPC, Booster Bundle | Waiting on the **Best Buy API key** (`BESTBUY_API_KEY` secret) |
| **Target** | Scavio, once a day (morning), all Targets within 30 mi | Any set's ETB sold by Target itself, 30th UPC Day and Night | Live |
| **Walmart** | Scavio, once a day (morning): in-store pickup search at 4 Supercenters (N Meridian, W 21st & Maize, W Kellogg, E Pawnee) | Any set's ETB, 30th UPC, Booster Bundle | Live. Search finds candidates; Walmart's store-level pickup answer must confirm before an alert (old catalog listings showed up at $69 everywhere on Dec 1) |
| **Dollar General** | Scavio, once a day (morning): the 30th ETB at all ~46 DGs within 30 mi; other ETBs DG carries at the nearest 25 | Any set's ETB | Live. Units on hand but "not sellable" is a lead, never an alert |
| **Costco** (Wichita) | Scavio, once a day (morning): search "pokemon", items in stock at the warehouse | Any set's ETB, 30th ETB + Booster Bundle ($150 limit), item 2007500 (30th UPC, expected December) | Live. Registered items are also checked by item number. Costco gives a stock status, never a count |
| **CVS** | Scavio, once a day (morning): the four standalone Wichita CVS stores | Any set's ETB | Live. CVS inside Target is pharmacy-only |
| **Barnes & Noble** | Off (Dec 1): its pickup lookup says "not eligible" for every 30th Celebration EAN and its catalog finds no match, so it can't answer yet | ETB, UPC Day, UPC Night | Code kept; add `"barnesandnoble"` to `paid_checks.retailers` to turn it back on |
| **Ace Hardware** | Off (Dec 1): 6 credits a check for one product, and Ace's zeros are ambiguous | ETB | Code kept; add `"ace"` to `paid_checks.retailers` in settings to turn it back on |
| Dick's, Academy, GameStop, Amazon | none | | No permitted structured source: check these by hand |

The paid check runs once a day, in the 10:00 to 10:50 AM CT window. **Paused until Feb 1, 2027** (`paid_checks.paused_until`); Best Buy keeps running and paid-now still works by hand. Cost per check (credits, measured Dec 1): Target 6, Dollar General 7, Walmart 17 (+ up to 8 to confirm a store's
pickup), Costco 3, CVS 4: **about 37-45 per check, ~1,100-1,350 a month**. Hard cap: **1,300 credits a month**, and paid calls stop
when the account has fewer than 25 left. A 2,500-credit pack ($25) lasts about two and a half months. After each
check a summary push lists what's in stock, qualifying first, then leads to treat with care. Every store reading is
also printed in the run's log.

Phone push via **ntfy** (secret `NTFY_TOPIC`), plus a GitHub issue per alert as the record. The "Tracker status" issue
shows source health, credits, last run and open alerts. Runs every 15 minutes on GitHub Actions (best effort).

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
   extra paid check whenever you want one (about 16 credits).
5. Mode **discover** searches Target, Walmart, Barnes & Noble and Ace for "30th Celebration" products and prints their
   IDs, prices and sellers in the run log (about 7 credits). New IDs are added to `registry/retailer_products.csv`
   only after checking them.

## Layout

```
config/settings.json          center (ZIP centroid), radius, price limits, timing
registry/products.csv         canonical products (UPCs kept as text)
registry/retailer_products.csv retailer IDs; only "provisional"/"verified" rows are checked live, and the
                              catalog name must contain the listed phrases every run
src/pokemon_tracker/          core, rules (what may alert / what changed), notify (ntfy + issues), cli
src/pokemon_tracker/collectors/bestbuy.py   Best Buy official API (free, every run)
src/pokemon_tracker/collectors/scavio.py    Target, Walmart, Dollar General, Barnes & Noble (and Ace, off) through Scavio (paid, once a day)
scripts/bestbuy_probe.py      one-shot manual probe from the trial (ZIP updated to 67205)
docs/PROJECT_HANDOFF.md       the full plan; docs/DECISIONS.md records owner decisions
```

Local: `pip install -e '.[dev]' && pytest -q`, then `pokemon-tracker run --dry-run`.
