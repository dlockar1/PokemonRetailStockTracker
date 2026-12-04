# Owner decisions

**Dec 1, 2026** (Devon):
- **Repository:** standalone, `dlockar1/PokemonRetailStockTracker` (public). Whether to show it in the UIP is undecided, and nothing is wired to the UIP.
- **Alerts:** phone push through ntfy (secret topic). A GitHub issue per alert is the permanent record and the dedup state.
- **Sources:** free and permitted only to start. Best Buy official developer API first. Paid providers (Scavio etc.) wait until their current pricing and terms are checked and a monthly cap is approved.
- **Hosting:** GitHub Actions every 15 minutes (best effort).

**Dec 1, 2026, later** (Devon): add **Scavio**, but only **two pulls a day**, timed for his usual trips around **10:30 AM and 3:00 PM**. Implemented as two windows (10:00 to 10:50 and 2:30 to 3:20 CT), each pulled once by the first 15-minute run inside it, plus a summary push. Target (ETB, Day UPC, Night UPC once its name confirms "Night") and Dollar General (ETB by UPC; one store-list call covers the area). Ace and Costco are left out until their stock answers are understood. Walmart is left out because first-party local stock isn't established and per-store calls are costly. Hard cap: 1,000 credits a month (about 500 expected), and paid calls stop when the account has fewer than 25 left.

**Dec 1, 2026, evening** (Devon): watch the **Booster Bundle** too (limit **$35**), and add **Walmart, Barnes & Noble and Ace Hardware** to the paid check. Contracts come from the Scavio SDK spec (scavio 0.116.0), not guesses:
- Walmart: the nearest Walmart from `/walmart/stores`, then `/walmart/product` with `store_id` + `delivery_zip` (2 credits). Alert only for seller_type INTERNAL with `fulfillment.pickup`; `available_nearby` is a lead; a 404 means that store doesn't carry it.
- Barnes & Noble: `/barnesandnoble/store-availability` by EAN (0 + UPC) near 67205. `available` is a pickup flag, not a count, so a hit is "probable"; the title and price are fetched (1 credit) only when a store shows it.
- Ace: no ZIP search, so `/acehardware/store-stock` at anchor store 11482 with `nearby` (6 credits) gives units at that store and the 25 Ace lists as nearest. The top 3 stores with units are located and priced (3 credits each). A zero is only a miss because Ace answers 0 for unknown items.
- Target now looks up name and price only when some store shows stock (saves ~3 credits a check).
- Cap raised to 1,600 credits a month (about 1,500 expected). Dick's, Academy and GameStop have no Scavio endpoint and stay manual.

**Dec 1, 2026, discover run** (6 credits): Walmart.com itself sells the UPC (Day or Night at random, item 20887353294, $224.97), added. Walmart's Booster Bundle (20638470762) and ETB pages had marketplace sellers only; kept, alert only if Walmart itself sells with pickup. Target showed no first-party Booster Bundle or extra listings. Barnes & Noble's search returned no Pokémon items, so its EANs (0 + UPC) stay unconfirmed until a paid run. Ace lists the ETB (9129952, $79.99) and the UPC (9133642, $279.99, over the $250 limit, so not watched); no Booster Bundle.

**Dec 1, 2026, 11:17 CT** (Devon): turn **Ace off**, keep the rest. Ace cost 6 credits a check for the ETB alone (others 1-2 per product) and its zeros are ambiguous. Turned off through `paid_checks.retailers` in settings; the code stays. About 14 credits a check, ~850 a month; cap back to 1,000.

**Dec 1, 2026, 14:07 CT** (Devon shared a local-intelligence handoff). Acted on two facts it and the 11:18 run share:
- Dollar General's store search returns at most 25 stores; the run read "25 of 46". DG is the busiest ETB source nationally in the handoff's history, so the outer ring matters: four extra searches 18 mi out (1 credit each), merged by store number; the log reports how many of DG's 46 were read.
- Barnes & Noble answered eligible=false/available=false at both Wichita stores for every EAN, and its catalog lookup found no match (Nov 30 trial). Turned off until a real B&N product id is known (saves 3 credits).
- Cost about 15-16 credits a check, ~950 a month; cap 1,100.
- Not built (would need Devon's go-ahead): a drawing watcher (Target/Walmart online drawings), Costco, CVS, more Walmart stores, other sets' ETBs/UPCs.

**Dec 1, 2026, 14:25 CT** (Devon): drawings stay in his ChatGPT task (not built here). Add **Costco, CVS and more than one Walmart**, and watch **any set's ETB** ($100).
- Search-based collectors (`collectors/scavio_search.py`): one store's search returns every matching product with that store's stock, so new sets need no IDs. Names are classified (`core.classify`); multi-packs, cases, foreign-language, Pokemon Center exclusives and accessories are left out.
- Walmart: in-store pickup search at 4 Supercenters, two searches each. Costco: warehouse search, in-stock items only. CVS: the four standalone Wichita stores. Target and DG: ETB IDs from their searches, then the usual stock checks. Best Buy: free catalog search.
- A search lists only what it found, so an open alert at a fully searched store that no longer shows the item is a miss.
- About 40 credits a check (~2,400 a month): needs Devon's budget decision.

**Dec 1, 2026, 14:34 CT run: 24 false alerts.** Walmart's in-store search listed six old catalog ETBs (Vivid Voltage, Chilling Reign, Fusion Strike, "AST", two "placeholder" items) at a flat $69 at all four stores, plus marketplace offers. Being listed is not stock. Fix: a search row is only a candidate; the documented store-level product call (`fulfillment.pickup`, 2 credits) must confirm before anything alerts, at most 4 per check; names with "placeholder" are rejected; a row that says out of stock is out of stock. Issues #4-#27 closed as false alarms.

**Dec 1, 2026, 14:38 CT** (Devon): one paid check a day, in the morning (10:00-10:50 CT window). Measured 14:34 run: Target 6, Walmart 17, Dollar General 7 (all 46 DGs read), Costco 3, CVS 4 = 37 credits. Cap 1,300 a month.

**Dec 1, 2026, 14:50 CT** (Devon, from ChatGPT): add Costco item **2007500**; a large December shipment of UPCs is expected. Added as the 30th UPC, provisional: Costco's own name must contain "30th Celebration" and "Ultra" before any alert (not yet confirmed). Registered Costco items (2007500, 2007496) are now checked by item number every paid check, even when the keyword search misses them: name and online/page status (1 credit), warehouse price (1), warehouse stock status (1 each). About +3 credits a check. The log line shows Costco's name, warehouse status and online/page status.

**Dec 3, 2026** (Devon): Booster Bundle limit raised from $35 to **$49** (he bought four 30th Booster Bundles at $50).

**Dec 3, 2026** (Devon): done buying until February, so scheduled paid checks are paused until **Feb 1, 2027** (`paid_checks.paused_until`). The free Best Buy check keeps running; paid-now still works by hand.

Still open (from the handoff): monthly API credit or dollar cap; December purchase budget (optional); whether to expand direct online alerts beyond Amazon; Amazon authorized data source and ASINs; Costco/Ace/Dollar General stock semantics; the full store registry for non-Best Buy retailers.

**Design choices in v0.1:**
- **Center:** the ZIP 67205 centroid (37.7622, -97.4280), never a home address. Distances are computed here from each store's coordinates.
- **Best Buy "not listed":** Best Buy documents its store-availability call as returning only stores with stock, so a nearby store not in the list is treated as out of stock. It closes an alert only after two consecutive successful runs.
- **No state on disk:** open alerts live in the issues (hidden markers), and source health lives in the "Tracker status" issue. Runner restarts lose nothing.
