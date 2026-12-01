"""One-shot Best Buy API feasibility probe. No automatic purchasing."""
import os, json, getpass, datetime, time, urllib.request, urllib.parse, urllib.error
from pathlib import Path

BASE = 'https://api.bestbuy.com/v1'
PRODUCTS = {6685559: 100, 6685563: 250}
ZIP = '67205'  # the tracker's documented center ZIP (was 67202 in the trial)
RADIUS = 30

def fetch(path, key, **params):
    url = BASE + path + '?' + urllib.parse.urlencode(dict(params, apiKey=key))
    time.sleep(.3)
    try:
        with urllib.request.urlopen(url, timeout=25) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'HTTP {exc.code} for {path}') from None
    except (OSError, ValueError) as exc:
        raise RuntimeError(f'{type(exc).__name__} for {path}') from None

def classify(product, inventory, ceiling):
    if not isinstance(inventory.get('stores'), list):
        raise ValueError('Missing stores list')
    price = product.get('salePrice')
    result = []
    for store in inventory['stores']:
        distance = store.get('distance')
        if not isinstance(distance, (int, float)) or not 0 <= distance <= RADIUS:
            continue
        result.append(dict(store_id=store.get('storeID'), name=store.get('name'), address=store.get('address'), city=store.get('city'), distance=distance, low_stock=store.get('lowStock'), price=price, eligible=isinstance(price,(int,float)) and not isinstance(price,bool) and 0 < price <= ceiling, pickup_eligible=inventory.get('ispuEligible')))
    return result

def main():
    key = os.environ.get('BESTBUY_API_KEY') or getpass.getpass('Best Buy API key (hidden): ')
    if not key.strip():
        raise SystemExit('API key required')
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    report = {'observed_at_utc': stamp, 'zip': ZIP, 'radius': RADIUS, 'products': {}}
    try:
        report['store_discovery'] = fetch(f'/stores(area({ZIP},{RADIUS}))', key, format='json', show='storeId,name,address,city,region,postalCode,distance,storeType', pageSize=100)
    except RuntimeError as exc:
        report['store_discovery_error'] = str(exc)
    for sku, ceiling in PRODUCTS.items():
        row = report['products'][str(sku)] = {'ceiling': ceiling}
        try:
            row['catalog'] = fetch(f'/products/{sku}.json',key)
            row['inventory'] = fetch(f'/products/{sku}/stores.json',key,postalCode=ZIP)
            row['local_results'] = classify(row['catalog'],row['inventory'],ceiling)
            row['status'] = 'returned_local_stock' if row['local_results'] else 'no_local_stock_returned'
            print(sku, row['status'], row['catalog'].get('name'), row['local_results'])
        except (RuntimeError, ValueError, TypeError) as exc:
            row['status'] = 'unknown'; row['error'] = str(exc); print(sku, 'UNKNOWN:', exc)
    path = Path(f'bestbuy_probe_{stamp}.json')
    # Remove any reflected credential before writing.
    path.write_text(json.dumps(report, indent=2).replace(key, '[REDACTED]'), encoding='utf-8')
    print('Report:', path)

if __name__ == '__main__':
    main()
