# Pokémon Retail Stock Tracker — Phase 1 starter

Purpose: detect sealed 30th Celebration ETBs <= $100 and UPCs <= $250 within 30 straight-line miles of Wichita. No marketplace, shipping-only or automatic purchases. Costco ETB bundles count as ETBs.

## Run
`python -m pip install -r requirements.txt`

`python tracker.py observations.jsonl`

Each JSONL row requires family (30th Celebration), kind (ETB or UPC), sealed (boolean), marketplace (boolean), store_address, lat, lon, product_id (stable retailer-specific identifier), observed (ISO timestamp with timezone), price (USD number or null), source (HTTPS evidence URL), fulfillment (pickup or shelf), confidence (official or credible_sighting), status (in_stock, reported, out_of_stock, unknown). Use reported for sightings. The input producer must verify all fields and evidence. The program does not independently verify them. It prints qualifying new state/price changes and stores observations in DuckDB. Stale inputs older than two hours are ignored. Unknown observations can reset deduplication; production should improve this behavior. No delivery integration yet.

## Roadmap
1. Verify official product names, UPCs and retailer SKUs; build store registry with addresses and coordinates.
2. Evaluate retailer-permitted inventory sources and access terms; implement one collector at a time, starting with Best Buy and Target where supported. Never bypass access controls. Treat unavailable sources as unknown, not out of stock.
3. Add local shops and warehouse sources; validate against actual local pickup/shelf evidence.
4. Add durable alert outbox, Discord/email delivery, source health, retry/backoff, tests, and scheduling at 5–15 minutes where allowed. Deploy only after validation. GitHub Actions scheduling is best effort, not real time.
5. Add historical reporting and optional UIP integration.

This is a starter ingestion and filtering scaffold, not a live retailer scraper. No verified product IDs or store registry are included; no retailer connections or notification delivery have been tested.
