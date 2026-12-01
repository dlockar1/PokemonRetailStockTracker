# Owner decisions

**Dec 1, 2026** (Devon):
- **Repository:** standalone, `dlockar1/PokemonRetailStockTracker` (public). Whether to show it in the UIP is undecided, and nothing is wired to the UIP.
- **Alerts:** phone push through ntfy (secret topic). A GitHub issue per alert is the permanent record and the dedup state.
- **Sources:** free and permitted only to start. Best Buy official developer API first. Paid providers (Scavio etc.) wait until their current pricing and terms are checked and a monthly cap is approved.
- **Hosting:** GitHub Actions every 15 minutes (best effort).

Still open (from the handoff): monthly API credit or dollar cap; December purchase budget (optional); whether to expand direct online alerts beyond Amazon; Amazon authorized data source and ASINs; Costco/Ace/Dollar General stock semantics; the full store registry for non-Best Buy retailers.

**Design choices in v0.1:**
- **Center:** the ZIP 67205 centroid (37.7622, -97.4280), never a home address. Distances are computed here from each store's coordinates.
- **Best Buy "not listed":** Best Buy documents its store-availability call as returning only stores with stock, so a nearby store not in the list is treated as out of stock. It closes an alert only after two consecutive successful runs.
- **No state on disk:** open alerts live in the issues (hidden markers), and source health lives in the "Tracker status" issue. Runner restarts lose nothing.
