# Pokémon Retail Stock Tracker
## Comprehensive project handoff and implementation plan
**Baseline:** November 30, 2026 | **Priority window:** December 2026 | **Status:** feasibility trial completed; production collectors not implemented

## 1. Executive summary

Build a standalone Python inventory intelligence service to maximize opportunities to acquire sealed Pokémon TCG 30th Celebration ETBs and UPCs during December, subject to price ceilings, an independently chosen spending budget, and retailer purchase limits. The service complements existing ChatGPT monitoring with structured API observations, faster permitted polling, persistent history, retailer-specific confidence rules and actionable notifications. No automatic purchasing, checkout automation or limit circumvention.

A 50-credit Scavio playground trial ended with zero credits remaining. It demonstrated useful inventory interfaces but did not establish physical accuracy across retailers. Start with Target, Best Buy and Dollar General; add Costco and Ace after resolving their ambiguous inventory semantics. Amazon is the highest-priority online research track. Do not subscribe to a paid API until coverage, permitted access, pricing and credit consumption are quantified.

## 2. Governing requirements

| Product | Maximum advertised unit price (USD, before tax) |
|---|---:|
| Standalone 30th Celebration ETB | $100 |
| Qualifying ETB bundle | $150 |
| Day UPC | $250 |
| Night UPC | $250 |
| Other verified 30th Celebration UPC | $250 |

- Local scope: 30 straight-line miles from a documented ZIP 67205 centroid in Wichita, Kansas; include nearby towns and Derby. Do not use a private home address. Store distance must be independently computed or clearly labeled as provider distance.
- Online scope: Amazon US first-party, sold by Amazon.com, not merely fulfilled by Amazon. Other nationwide online opportunities can appear in intelligence; expanding direct online alerts beyond Amazon is a configurable future decision.
- Local alerts require verified local shelf or pickup evidence, exact sealed product, qualifying price, store address and timestamp. Exclude shipping-only, ship-to-store, marketplace sellers, unrelated sets, singles, opened products and generic assortments without exact identity.
- Report bundle contents, ETB count, purchase limit, available quantity (or unknown), price per unit, direct product link and confidence. Do not assume quantity is a purchase limit or a guarantee. Distinguish preorder/backorder from immediate availability.
- Prioritize low prices and multi-unit opportunities; no assumed monthly spending commitment. Tax, shipping, membership fees and conditional discounts should be separate fields. Do not apply unverified promotions to threshold decisions.
- Alert only on new qualifying availability or meaningful changes; suppress duplicates. A daily intelligence report can say no meaningful changes. Never claim a live restock based solely on a listing or historical event.

## 3. Existing monitoring and artifacts

The conversation established three complementary monitoring tasks: hourly Wichita stock alerts, hourly Amazon stock alerts, and daily nationwide restock intelligence (around 8 AM Central). The latest requested thresholds are $100/$150/$250. Their live configuration should be checked in Tasks before deployment; previous assistant confirmations are not an independent audit of saved task state. Keep these running while the API service is developed. No changes to tasks are made by this handoff.

Existing local artifacts inspected:
- `PokemonRetailStockTracker_Starter.zip`: README, config.json, tracker.py, requirements.txt, .gitignore. A JSONL ingestion/filtering scaffold using DuckDB; no live collectors or notification delivery. Original ETB ceiling applies to bundles and needs revision. Unknown observations can reset deduplication; fix this. Original freshness limit two hours is too permissive for fast online drops.
- `bestbuy_probe.py`: one-shot official API probe with catalog, store discovery and product/store requests; credentials via environment or hidden prompt, redaction on output. ZIP currently 67202; change to 67205. Validate endpoint contracts and response semantics before interpreting returned stores as stock. Credentials pending at last discussion.
- Raw playground exports: `Pasted markdown(20261130-*.md)` and screenshots/PDFs. Preserve sanitized originals as fixtures, not live observations. Some Markdown exports contain escaped HTML and malformed JSON when naively decoded; preserve original bytes and normalize carefully.

## 4. Product identity registry seed

IDs are strings; preserve leading zeros. UPC-A and EAN-13 are different representations of a barcode, not retailer SKU IDs. Verify check digits and exact packaging before activating mappings.

| Retailer | Product | Identifier | Evidence / caveat |
|---|---|---|---|
| Manufacturer | ETB | UPC 196214158801 | DG and Walmart response |
| Manufacturer | Day UPC | UPC 196214158702; EAN 0196214158702 | Prior Target test; B&N accepted EAN but not eligible |
| Manufacturer | Night UPC | UPC 196214158719 | Prior research; verify independently |
| Target | ETB | TCIN 1010892076; DPCI 361-00-8095 | Raw search $69.99; availability zero |
| Target | Day UPC | TCIN 1012850570; DPCI 361-00-7957 | Prior test $249.99 |
| Target | UPC variant | TCIN 1012850572 | Raw availability zero; verify Night identity in catalog |
| Best Buy | ETB | SKU 6685559 | Raw availability response |
| Best Buy | Random Day/Night UPC | SKU 6685563 | Raw response; cannot guarantee variant |
| Walmart | ETB | Item 20640569221 | Raw response; marketplace offer only |
| Walmart | Day / Night UPC | 21325351538 / 20754568004 | Prior discovery; revalidate |
| Dollar General | ETB | SKU 44434201; UPC 196214158801 | Raw product response $50 |
| Costco | ETB + booster bundle | Item 2007496 | Prior warehouse price $57.49; verify contents |
| Ace Hardware | ETB | Item 9129952 | Raw stock response; prior listing $79.99 |
| Amazon | ETB / bundles / UPCs | ASINs pending | Exact first-party listing discovery required |

Direct listing seeds: [Target ETB](https://www.target.com/p/-/A-1010892076), [Target Day UPC](https://www.target.com/p/-/A-1012850570), [Best Buy ETB](https://www.bestbuy.com/product/pokemon-trading-card-game-30th-celebration-elite-trainer-box/JJG2TL8XCJ), [Best Buy UPC](https://www.bestbuy.com/product/pokemon-trading-card-game-30th-celebration-ultra-premium-collection-day-or-night-1-ultra-premium-collection-per-order-styles-may-vary/JJG2TL8254), [Walmart ETB](https://www.walmart.com/ip/20640569221), [DG ETB](https://www.dollargeneral.com/p/pokemon-trading-card-game-30th-celebration-elite-trainer-box/196214158801). Listing links do not establish availability.

## 5. Retailer integration matrix and trial findings

All observations below are historical November 30 tests, not current inventory. Costs are observed playground credits per request unless explicitly marked documented or unknown. Exact paths, HTTP verbs, authentication, quotas and billing must be checked against current vendor documentation; do not invent endpoints.

| Retailer | Interface / inputs | Credits | Result / decision |
|---|---|---:|---|
| Target | Search keyword/DPCI; Product TCIN; Store Availability TCIN, ZIP, radius | 1 each observed | Primary; regional batch, separate price and inventory |
| Best Buy | Store Availability SKU, ZIP | 2 observed | Primary; positive control; official API preferred if access works |
| Dollar General | Product UPC, store ID; regional Stores discovery | 1 product | Primary with sellability conflict rules |
| Costco | Availability and Warehouse Prices, item and warehouse | Verify | High priority; price validated in prior test, stock unresolved |
| Ace | Store Stock product code, anchor/explicit store IDs, nearby | 6 observed for 26 | High priority after positive control |
| Walmart | Stores; Product item ID/domain/ZIP/store ID; Offers | 2 product, 1 offers | Medium; marketplace and expensive per-store coverage |
| Barnes & Noble | Store Availability EAN, near ZIP; Product | 1 availability | Secondary; ineligible does not prove OOS |
| CVS | Search query/store/page; Store Stock SKU list/store ID | 1 each | Secondary; batch consistency, no qualifying IDs |
| Walgreens | Search; Product ID/URL; Store Stock product ID and up to 20 stores | 2 search/product, 4 stock documented | Secondary; exact IDs missing |
| Sam's Club | Search query; Product item ID/club ID | 2 each documented | Secondary; no qualifying ID |
| Home Depot | Search query/store; Store Availability item/store/ZIP | 2 each documented | Deferred; irrelevant sampled products |
| Lowe's | Search query/category, store ID, ZIP; Product item/store/ZIP | 2 documented | Deferred; localization error |
| Amazon | Authorized first-party offer/availability source | Unknown | Highest online priority; not tested in Scavio trial |
| GameStop, Academy Sports, local shops, Pokémon Center | Official pages, permitted APIs or public posts | Unknown | Discovery backlog; no validated collector |

### Target
Raw exports `201756`, `201915`, `202756` show ETB catalog identity, $69.99 first-party price and zero inventory across four stores for ETB and UPC variant. Prior Day UPC test also returned zero. Positive control TCIN 94972371 (30th anniversary battle figures, not cards) reportedly returned quantities 7, 9, 4, 10. Catalog and inventory must be joined with independent timestamps. Store IDs 1945 NW (2727 N Maize Rd), 1943 Maple (7575 Maple St), 1944 NE, 2448 Derby. Do not treat pickup unavailability as proof of no shelf stock when shelf quantity is independently positive.

### Best Buy
Raw exports `210428`, `210703`, `211108`: ETB and random UPC returned eight stores, all `unknown` with `sku_not_in_store_results`. Positive control SKU 6487494 returned local in-stock at NW 1513 and East 51; quantity null, same-day pickup date. Six of eight stores had in-stock/limited status nationally in response. Only two within radius. Missing SKU is unknown, not OOS. Exclude `ship_to_store`; never turn null quantity into zero. Official API key pending; use probe only after credentials and terms verified. Official catalog availability flags alone do not prove store inventory.

### Dollar General
Documented `/api/v1/dollargeneral/product` accepts UPC and store ID, returns price, quantity, in_stock, stock_status, is_sellable, nearby stock and promotions. Raw `213636`: store 2531, $50, quantity 0, in_stock false, stock_status 1, is_sellable false. Regional discovery (26-mile request, 25-result limit) identified store 3144, 4520 E 13th St N, Wichita. Raw `214217` and `230748`: both $50, quantity 2, in_stock true, stock_status 2, is_sellable false, nearby stores with stock 0. User visited around 4:30 PM CT; employee reported no product and did not check back room or SKU. Final recheck still two. Classify as persistent questionable inventory, not proven phantom stock. Both endpoints may share upstream data. Suppress standard actionable alert when sellability is false; retain low-priority lead and field-test history. Offer 549948: spend $75 on toys, 25% off, expires Dec 24; eligibility for ETBs not established, so do not use discounted price. Expand store registry beyond truncated discovery response.

### Costco
Prior test: warehouse 1200 Wichita, item 2007496. Availability returned `no_record`, empty channels. Warehouse Prices returned found true, warehouse available true, local $57.49, online price 0 (normalize to null). Price endpoint flag does not prove stock. Prior Nov 21 transit report of 240 is historical, not live. Require corroborating shelf/warehouse evidence; record allocations separately. Verify membership and bundle contents.

### Ace Hardware
Raw `213151`: product 9129952, anchor 09476 (1230 S Woodlawn), nearby true, 26 stores, zero units, no failed stores, six credits. Provider notes zero can also mean unrecognized product/store. Need known-stock positive control and explicit local price. Filter all stores geographically; do not assume nearby results within radius.

### Walmart
Prior Stores discovery 17 results, 15 within radius (11 Supercenters, four Neighborhood Markets). Maize store 3283 used. Raw `212806`: ETB 20640569221, $116.99, seller Unbeatable deals, marketplace, pickup/nearby false despite online IN_STOCK. Offers test reportedly returned same external offer despite 27 total offers. Reject; first-party inventory not established. Separate seller, local pickup, shipping and price; never infer local inventory from online stock. Find cheaper permitted regional source before polling all stores.

### Barnes & Noble
Raw `211411`: EAN 0196214158702, stores 3500 New Market Square (2441 N Maize Rd Suite 601), 2319 Bradley Fair (1920 N Rock Rd), both eligible false/available false. Product lookup reportedly no match. Unknown for shelf availability; defer until catalog identity validated.

### CVS
Documented `/api/v1/cvs/search` and `/api/v1/cvs/stock`. Search Pokemon at default store 7019 (location unverified) reported 24 results over two pages, 23 unique due to duplicate plush. Nine TCG products; 30th Mini Tin 662589 $14.29 and Knockout Collection 619797 $14.99, neither qualifying. Batch up to 20 SKUs per store; one credit. Positive controls 804830, 656981, 715217, 875745 returned shelf quantities 70, 8, 1, 4; negatives 662589, 619797, 981835 zero. Batch matched search exactly; all pickup zero. Local candidate store 10077 returned all seven zero, not proof valid localization. Verify official store IDs and distinguish standalone vs Target pharmacies. Secondary until exact qualifying SKU found.

### Walgreens
Documented `/api/v1/walgreens/search`, `/api/v1/walgreens/product`, `/api/v1/walgreens/stock`. Search Pokemon returned 49 results, seven TCG, no exact qualifying product. Raw `225818`: generic ETB product 300455939, SKU 400678463, GTIN 00820650856570, actually Temporal Forces Iron Leaves, not 30th. Null price, not sold online. UPC input to Product failed; use retailer product ID. Stock batch up to 20 stores, four credits; not tested. Local pricing not established.

### Sam's Club, Home Depot, Lowe's
Sam's `/api/v1/samsclub/search` default club 4774 ZIP 10034, 22 direct results, 44 with recommendations, no Pokémon TCG. `/api/v1/samsclub/product` documented local club shelf price, fulfillment, aisle, UPC and quantity capped at 8 (8+); untested. Home Depot search default Cumberland GA store 121, 233 matches, first 12 irrelevant merchandise, online/ship-to-store; not exhaustive. US exact units/aisle not established (documentation Canada-specific). Lowe's `/api/v1/lowes/product` documented local quantity, aisle/bay, nearby stores, price; search failed because store ID and ZIP required. No successful test. Defer both hardware chains except Ace.

## 6. Restock intelligence layer

Prior conversation identified these leads, not independently refreshed for this handoff:
- [RestockR set history](https://www.restockr.app/pokemon-restocks/sets/30th-celebration): previously reported 60 online detections in 30 days, 15 in seven days; Amazon 28, Target 21. These are tracker events, not delivered units or a representative census.
- [Cardboard Alpha Walmart](https://cardboardalpha.com/drops/retailers/walmart), [PokeRestock news](https://pokerestockapp.com/pokemon/drop-news/), [Best Buy drop calendar](https://cardboardalpha.com/drops/retailers/bestbuy): leads for scheduled drops and drawings. Verify official retailer terms and dates before alerting.
- Prior report described Dec 3 Walmart drawing results (entries closed) and Dec 4 Binder Collection/tin release. These are unverified here and not announced ETB/UPC replenishments. No verified December ETB/UPC reprint or Wichita shipment schedule was established. Historical Wednesday drawings and overnight detections are hypotheses, not schedules.
- Academy Sports emerged as a possible ETB retailer; investigate exact IDs and permitted access.
- Prior preferred acquisition prices: DG $50 ETB, Costco $57.49 bundle, Ace $79.99 ETB, Target $69.99 ETB/$249.99 UPC, Amazon historical UPC $179.99–$250. Not current offers.

## 7. Architecture and data governance (proposed)

```text
Retailer APIs / authorized providers / public evidence
  -> source adapters -> immutable sanitized raw response + run metadata
  -> normalized product/store/offer observations -> confidence + eligibility
  -> durable state transitions -> transactional alert outbox -> notification
  -> historical analytics, source health, cost ledger, manual field validation
```

Use Python 3.11+, typed models, httpx or requests, pytest, DuckDB for single-writer local MVP. Use PostgreSQL or another transactional persistent service if multiple workers are needed. Store UTC timestamps, display America/Chicago. Use decimal or integer cents for money. Store all IDs as strings. No API secrets in Git, URLs in logs, fixtures or alerts. Use environment variables or deployment secret manager; redact response credentials. Respect terms, rate limits, robots where applicable, and access controls. Do not bypass CAPTCHA, authentication or retailer restrictions. Verify Scavio contractual permissions and freshness; vendor proxy data is not direct retailer evidence.

### Tables
- `products`: canonical ID, set, kind (ETB/ETB_BUNDLE/UPC), variant, barcode, sealed, ETB count, contents, active, evidence.
- `retailer_products`: retailer, native ID, canonical ID, source URL, identity status, verified_at, effective dates.
- `stores`: retailer, native store ID, address, coordinates, distance, geocode source, verified_at, active.
- `sources`: provider, endpoint, cost, limits, schema version, permitted use, freshness expectations.
- `collector_runs`: run ID, source, request fingerprint, start/end, HTTP status, credits, error, response hash, coverage expected/returned.
- `observations`: ID, run ID, product/store/channel/seller, price cents, currency, quantity nullable, quantity cap, raw stock status, sellability nullable, pickup date, shipping status, source URL, observed_at, provider timestamp, normalized status, confidence, reason codes.
- `availability_state`: stable offer key, last known state, last valid observation, last alert fingerprint, last confirmed OOS, consecutive errors, expiry.
- `alert_outbox`: unique event key, payload, delivery state, attempts, next retry, delivered_at; idempotent delivery where supported.
- `field_checks`: visit time, store/product, employee lookup, shelf/backroom check, outcome, evidence, limitations.
- `credit_ledger`: actual billed credits, endpoint, period, budget, remaining, forecast.
- `restock_events`: announced/observed/historical/rumor, product, retailer, geography, event time, publication time, source, confidence, dedup key.
- Optional `acquisitions`: manual purchase date, product, quantity, actual cost, tax/shipping, receipt reference; no purchase execution.

### Normalization and alert rules
Separate inventory status from confidence and price eligibility. Status: in_stock, out_of_stock, limited, preorder, backorder, reported, unknown, conflicting. Confidence: physically confirmed, high, probable, questionable, unknown. Physical confirmation is historical and expires; it is not a permanent live signal.

| Signal | Treatment |
|---|---|
| Validated local pickup, exact item, qualifying price, first party | High; immediate alert |
| Positive shelf count, validated store/product, no conflict | Probable; caveated alert |
| Credible recent shelf sighting | Reported; timestamp and source, separate from confirmed stock |
| DG quantity >0 and sellable false | Conflicting; no standard stock alert |
| Costco price flag only / Ace ambiguous zero | Unknown until corroborated |
| Best Buy SKU missing / B&N ineligible / HTTP error | Unknown, not OOS |
| Walmart marketplace / Amazon third party / ship-to-store | Ineligible |
| Price null, zero placeholder, stale, or identity unverified | No actionable alert |

State machine: new qualifying offer -> alert; confirmed OOS followed by qualifying restock -> alert; meaningful price decrease, threshold crossing or verified quantity increase -> configurable alert. Unknown/error does not reset last valid state or create a new restock. Expire stale observations without declaring OOS. Suggested initial freshness: online 5 minutes, local 30 minutes, sightings 2 hours (tune after measurement). Track provider caching separately. Repeated questionable signals should not spam. Use retailer+store/channel+canonical product+seller as stable key; distinguish variants and bundle sizes. Alert message includes price, quantity/limit, confidence, observed time, link, address or online channel and caveat. Never promise stock will remain available.

## 8. Credit and operating cost model

Trial balance zero. Paid plan rates and monthly allowance not verified. Model credits before dollars; let P be monthly plan cost and C included credits. Effective unit cost P/C is only an approximation; account for overage, minimum subscription and unused credits. December has 31 days.

| Example polling workload | Credits/cycle | Hourly for 31 days | Every 15 min for 31 days |
|---|---:|---:|---:|
| Target 3 SKUs regional availability | 3 | 2,232 | 8,928 |
| Best Buy 2 SKUs regional Scavio | 4 | 2,976 | 11,904 |
| DG 10 stores x 1 ETB | 10 | 7,440 | 29,760 |
| Ace one regional batch | 6 | 4,464 | 17,856 |
| Walmart 15 stores x 3 SKUs x 2 credits | 90 | 66,960 | 267,840 |
| Combined illustrative workload | 113 | 84,072 | 336,288 |

These are scenarios, not recommended subscriptions; exclude catalog, discovery, retries, promotions, Amazon and other retailers. Example daily Target price refresh for 3 SKUs adds 93 credits/month. DG 25 stores hourly would cost 18,600 credits/month for one SKU. Formula: `credits_per_request * requests_per_cycle * cycles_per_day * days`. Add 10–20% planning reserve, but enforce actual hard cap. Compare plan allowance and marginal overage before purchase. No assumed API budget.

Optimization: prefer permitted official/free sources; cache catalog/store registry; batch Target/Best Buy/Ace; poll price less often unless stock appears; use low-frequency baseline plus event-triggered bounded bursts; prioritize verified high-yield stores; stop repeated unresolved endpoints; record every billed call including failures. Do not assume historical peak windows justify zero coverage outside them. Amazon high-frequency polling only if an authorized source supports it. Validate rate limits, freshness and seller identity; do not assume Amazon advertising/affiliate APIs expose real-time stock or are available to this project.

## 9. Implementation roadmap with gates

| Phase | Deliverable | Acceptance gate |
|---|---|---|
| 1 (complete as exploratory trial) | Feasibility notes and fixtures | Trial balance zero; limitations documented |
| 2 (current) | Handoff, registry schema, configuration | Thresholds, scope, source provenance and IDs reviewed |
| 3 | Complete initial store/product registry | Exact IDs, coordinates, source evidence; no unverified active mappings |
| 4 | Cost and access decision | Current vendor terms/plan verified; user approves cap; official Best Buy probe attempted if key available |
| 5 | Core ingestion/state engine | Fixture tests, unknown handling, dedup, price ceilings, persistence pass |
| 6 | Target + Best Buy + DG adapters | Positive/negative controls; valid local mapping; price joins; no false actionable DG conflict |
| 7 | Amazon authorized source + Costco/Ace | First-party orderability verified; ambiguous warehouse/zero semantics resolved or remain non-alerting |
| 8 | Notifications and deployment | Durable outbox, retries, test notification, source health, budget circuit breaker, no secrets in repo |
| 9 | Field validation and expansion | Log real visits/orders manually; evaluate accuracy; add Walmart/secondary sources only if useful |

December fast path: do not wait for every retailer. Build registry and core first, use existing ChatGPT alerts in parallel, release a small validated collector MVP, then expand. Suggested first three development sessions: (1) inspect starter ZIP and create config/schema/tests; (2) implement fixture-backed Target and DG adapters plus official Best Buy probe if key arrives; (3) enable one permitted live source with approved budget, dry-run alerts and validate delivery. No calendar guarantee; access and budget are gates.

## 10. Repository and deployment proposal

```text
PokemonRetailStockTracker/
  README.md  PROJECT_HANDOFF.md  pyproject.toml  .env.example  .gitignore
  config/{settings.yaml,products.csv,stores.csv,sources.yaml}
  src/pokemon_tracker/{cli.py,models.py,registry.py,normalize.py,state.py,alerts.py,cost.py}
  src/pokemon_tracker/collectors/{base.py,target.py,bestbuy.py,dollargeneral.py,amazon.py,costco.py,ace.py}
  tests/{fixtures/,test_normalize.py,test_state.py,test_cost.py,test_collectors.py}
  migrations/  scripts/  docs/  .github/workflows/
```

Proposed CLI: `registry validate`, `collect --retailer target --dry-run`, `replay --fixture ...`, `alerts drain`, `health`, `cost forecast`. Keep network off by default in tests. Local persistent scheduler or small hosted worker for permitted 5–15 minute polling; GitHub Actions for CI and slower scheduled jobs, not guaranteed real-time. Avoid ephemeral database loss; persistent disk or managed DB, backups and restore test. Discord webhook or email/push delivery is a proposed choice, not yet selected. Send a test alert before production. Optional future UIP integration via read-only summary/export; standalone repo remains authoritative. No repository or deployment was created by this handoff.

## 11. Test and operational acceptance checklist

- [ ] Boundary prices 100/150/250 pass; one cent over fails; bundle type correctly identified.
- [ ] Unknown price, wrong set, generic ETB, marketplace, shipping-only, invalid store and outside-radius records cannot trigger actionable alerts.
- [ ] Target positive control passes; Best Buy missing SKU remains unknown; DG persistent conflict suppressed; Costco price-only and Ace ambiguous zero remain non-actionable.
- [ ] CVS positive shelf with pickup zero is not discarded solely for pickup; no unverified qualifying ID activated.
- [ ] Timeout, 429, 401, malformed response, partial batch and stale cache do not become OOS; bounded retry/backoff with jitter and Retry-After.
- [ ] Repeated observations produce one alert; unknown gap does not retrigger; genuine OOS/restock does; restart preserves state.
- [ ] Alert delivery failure retried without uncontrolled duplicates; credit cap stops paid calls; health alert distinguishes outage from no stock.
- [ ] Field checks distinguish purchase, verified shelf, employee lookup, no shelf seen, and inconclusive visit. Measure actionable-alert precision among checked cases, median detection-to-alert latency, coverage and cost per useful alert. Do not infer recall without ground truth.
- [ ] Manual spending and purchase limits respected; no automated purchases or checkout.

## 12. Evidence and outstanding decisions

Raw source index (filenames use prefix `Pasted markdown(20261130-` and suffix `).md`): 201756 Target ETB search; 201915 Target ETB stock; 202417 Target control catalog; 202756 Target UPC variant stock; 210428 Best Buy ETB; 210703 Best Buy UPC; 211108 Best Buy control; 211411 B&N; 212806 Walmart; 213151 Ace; 213636 DG 2531; 214217 DG 3144; 225818 Walgreens; 230246 CVS search page 2; 230748 DG final. Other tests, costs, screenshots and historical intelligence are carried forward from conversation notes and must be revalidated where not backed by these exports. No fresh retailer search was performed for this documentation task. The trial was exploratory, not an exhaustive audit; do not equate API success with stock accuracy.

Outstanding user decisions: monthly API credit/dollar cap, December purchase budget (if desired), preferred notification channel, hosting environment, and whether to expand online direct alerts beyond Amazon. Outstanding technical blockers: Best Buy credentials, current Scavio pricing/terms, Amazon authorized data source and ASINs, full store registry, exact UPC variant mappings, Costco/Ace semantics, DG sellability meaning, physical validation. Defaults proposed here (freshness windows, stack, polling examples, deployment and confidence policy) are design recommendations, not already implemented or approved.

**Next action:** use this document with the existing starter ZIP to establish the repository baseline, update the configuration for the $150 bundle ceiling and ZIP 67205, create the verified product/store registry, and build fixture-backed collectors before purchasing credits.
