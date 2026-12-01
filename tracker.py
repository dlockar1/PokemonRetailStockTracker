import argparse, json, math, datetime as dt
from pathlib import Path
import duckdb
ROOT=Path(__file__).parent

def distance(a,b,c,d):
    a,b,c,d=map(math.radians,(a,b,c,d))
    h=math.sin((c-a)/2)**2+math.cos(a)*math.cos(c)*math.sin((d-b)/2)**2
    return 3958.76*2*math.asin(min(1,math.sqrt(h)))

def run(path, db):
    cfg=json.loads((ROOT/'config.json').read_text()); con=duckdb.connect(db)
    con.execute('CREATE TABLE IF NOT EXISTS observations (store VARCHAR, product VARCHAR, observed TIMESTAMPTZ, status VARCHAR, price DOUBLE, source VARCHAR, evidence JSON, PRIMARY KEY(store,product,observed))')
    for line in Path(path).read_text().splitlines():
        if not line.strip(): continue
        r=json.loads(line); t=dt.datetime.fromisoformat(r['observed'].replace('Z','+00:00')); now=dt.datetime.now(dt.timezone.utc)
        if t.tzinfo is None or t>now or now-t>dt.timedelta(hours=2): continue
        if not r['source'].startswith('https://') or not r['store_address'] or not r['product_id']: continue
        if r['family']!='30th Celebration' or r['kind'] not in cfg['max_price'] or not r['sealed'] or r['marketplace']: continue
        if distance(cfg['center']['lat'],cfg['center']['lon'],r['lat'],r['lon'])>cfg['radius_miles']: continue
        if r['fulfillment'] not in ('pickup','shelf') or r['status'] not in ('in_stock','reported','out_of_stock','unknown'): continue
        if r['confidence'] not in ('official','credible_sighting'): continue
        if r['status']=='in_stock' and r['confidence']!='official': continue
        price=r['price']; status=r['status']; store=r['store_address']; product=r['product_id']
        if price is not None and (not isinstance(price,(int,float)) or not math.isfinite(price) or price<0): continue
        prev=con.execute('SELECT status,price,observed FROM observations WHERE store=? AND product=? ORDER BY observed DESC LIMIT 1',[store,product]).fetchone()
        con.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?)',[store,product,t,status,price,r['source'],json.dumps(r)])
        if prev and t<=prev[2]: continue
        if status in ('in_stock','reported') and price is not None and price<=cfg['max_price'][r['kind']] and (not prev or prev[:2]!=(status,price)):
            print(json.dumps(r))
    con.close()
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('observations'); p.add_argument('--db',default=str(ROOT/'inventory.duckdb')); a=p.parse_args(); run(a.observations,a.db)
