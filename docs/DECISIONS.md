# Owner decisions

**Dec 1, 2026** (Devon):
- **Repository:** standalone, `dlockar1/PokemonRetailStockTracker` (public). Whether to show it in the UIP is undecided, and nothing is wired to the UIP.
- **Alerts:** phone push through ntfy (secret topic). A GitHub issue per alert is the permanent record and the dedup state.
- **Sources:** free and permitted only to start. Best Buy official developer API first. Paid providers (Scavio etc.) wait until their current pricing and terms are checked and a monthly cap is approved.
- **Hosting:** GitHub Actions every 15 minutes (best effort).

**Dec 1, 2026, later** (Devon): add **Scavio**, but only **two pulls a day**, timed for his usual trips around **10:30 AM and 3:00 PM**. Implemented as two windows (10:00 to 10:50 and 2:30 to 3:20 CT), each pulled once by the first 15-minute run inside it, plus a summary push. Target (ETB, Day UPC, Night UPC once its name confirms "Night") and Dollar General (ETB by UPC; one store-list call covers the area). Ace and Costco are left out until their stock answers are understood. Walmart is left out because first-party local stock isn't established and per-store calls are costly. Hard cap: 1,000 credits a month (about 500 expected), and paid calls stop when the account has fewer than 25 left.

Still open (from the handoff): monthly API credit or dollar cap; December purchase budget (optional); whether to expand direct online alerts beyond Amazon; Amazon authorized data source and ASINs; Costco/Ace/Dollar General stock semantics; the full store registry for non-Best Buy retailers.

**Design choices in v0.1:**
- **Center:** the ZIP 67205 centroid (37.7622, -97.4280), never a home address. Distances are computed here from each store's coordinates.
- **Best Buy "not listed":** Best Buy documents its store-availability call as returning only stores with stock, so a nearby store not in the list is treated as out of stock. It closes an alert only after two consecutive successful runs.
- **No state on disk:** open alerts live in the issues (hidden markers), and source health lives in the "Tracker status" issue. Runner restarts lose nothing.
