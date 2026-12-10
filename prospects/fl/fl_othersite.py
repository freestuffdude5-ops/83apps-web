"""Stage 2c: before a business is called a lead, make sure it has no working website on another domain.
Listing links go stale (Lagerheads Bar & Grill: listed lagerheadsbarandgrill.com is a 404, the real lagerheadsbargrill.com
works). For each would-be lead (open, active in the last year, enough reviews, and no site / social / booking / broken),
tries the domains the business would likely use (../othersite.py) and accepts one only if the page shows the business's
phone number. Found sites go into table `othersite`; fl_export.py then drops those businesses from the leads.

    python3 fl_othersite.py [--db data/fl.db] [--minreviews 2] [--limit N] [--redo]

Run after fl_confirm.py, before fl_export.py. Slow-ish (~20 small fetches per business), so results are cached.
"""
import os, sqlite3, sys, time, argparse
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from othersite import find_other_site
from siterules import link_kind

ap = argparse.ArgumentParser()
ap.add_argument('--db', default=os.path.join(HERE, 'data', 'fl.db'))
ap.add_argument('--minreviews', type=int, default=2)
ap.add_argument('--limit', type=int, default=0)
ap.add_argument('--redo', action='store_true', help='re-check businesses already looked up')
args = ap.parse_args()
db = sqlite3.connect(args.db, timeout=120)
db.execute('CREATE TABLE IF NOT EXISTS othersite(cid TEXT PRIMARY KEY, url TEXT, how TEXT, ts REAL)')

rows = db.execute("""SELECT p.cid, p.name, p.phone, p.city, p.website, s.verdict FROM places p
  JOIN activity a ON a.cid = p.cid LEFT JOIN sites s ON s.url = p.website
  WHERE p.closed=0 AND COALESCE(p.temp_closed,0)=0 AND a.newest_days<=365 AND COALESCE(p.reviews,a.total_reviews,0)>=?
  ORDER BY COALESCE(p.reviews,a.total_reviews,0) DESC""", (args.minreviews,)).fetchall()
done = set() if args.redo else {c for (c,) in db.execute('SELECT cid FROM othersite')}
todo = [r for r in rows if r[0] not in done and (link_kind(r[4] or '') in ('none', 'social', 'booking/free page') or r[5] == 'BROKEN')]
if args.limit: todo = todo[:args.limit]
print(len(todo), 'would-be leads to look for another site', flush=True)


def one(r):
    cid, name, phone, city, website, _ = r
    try: url, how = find_other_site(name or '', phone or '', city or '', website or '')
    except Exception: url, how = None, None
    return cid, name, url, how


found = 0
with ThreadPoolExecutor(4) as ex:
    for i, (cid, name, url, how) in enumerate(ex.map(one, todo), 1):
        db.execute('INSERT OR REPLACE INTO othersite VALUES (?,?,?,?)', (cid, url, how, time.time()))
        if url: found += 1; print(f'  has a site elsewhere: {name[:40]:40} {url}', flush=True)
        if i % 50 == 0: db.commit(); print(f'{i}/{len(todo)}', flush=True)
db.commit()
print(f'done: {found} of {len(todo)} have a working site on another domain (dropped from leads by fl_export.py)')
