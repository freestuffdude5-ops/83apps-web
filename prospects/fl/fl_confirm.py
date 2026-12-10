"""Stage 2b: re-check suspicious websites with a real browser (gmaps/check_sites.mjs, shared rules in ../site_rules.json).
Takes, for businesses that matter (open, active in the last year, 2+ reviews):
  - quick-check results that are not OK (BROKEN/CHECK/UNVERIFIABLE from fl_sites.py), and
  - first failures waiting for their second check (a site is only called BROKEN after failing twice, 20+ hours apart).
With --recheck it also re-checks every site currently marked BROKEN or CHECK, whatever checked it before. Run that once
after a rules change to clear out sites that were wrongly marked broken.

    python3 fl_confirm.py [--db data/fl.db] [--chunk 300] [--limit N] [--recheck]

Every run writes data/confirm-report-<time>.csv: each site whose verdict changed, old and new, with the reason.
Run it again a day later to confirm the first failures. Then run fl_othersite.py (drops businesses whose
real site is on another domain) and re-run fl_export.py.
"""
import csv, json, os, re, sqlite3, subprocess, sys, argparse, time, collections
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from siterules import settle, RULES_VERSION, CONFIRM_GAP

ap = argparse.ArgumentParser()
ap.add_argument('--db', default=os.path.join(HERE, 'data', 'fl.db'))
ap.add_argument('--chunk', type=int, default=300)
ap.add_argument('--limit', type=int, default=0)
ap.add_argument('--recheck', action='store_true', help='re-check every BROKEN/CHECK site with the current rules')
args = ap.parse_args()
db = sqlite3.connect(args.db, timeout=120)
for _c, _t in (('first_fail', 'REAL'), ('rules', 'INTEGER')):
    try: db.execute(f'ALTER TABLE sites ADD COLUMN {_c} {_t}')
    except sqlite3.OperationalError: pass
db.execute("UPDATE sites SET first_fail=ts WHERE verdict='BROKEN' AND first_fail IS NULL AND rules IS NULL")
db.commit()
os.makedirs(os.path.join(HERE, 'data', 'shots'), exist_ok=True)

now = time.time()
pick = ["(s.method='curl' AND s.verdict IN ('BROKEN','CHECK','UNVERIFIABLE'))",
        f"(s.verdict='CHECK' AND s.first_fail IS NOT NULL AND s.first_fail <= {now - CONFIRM_GAP})"]
if args.recheck: pick.append("(s.verdict IN ('BROKEN','CHECK'))")
rows = db.execute(f"""SELECT s.url, s.host, s.verdict, s.why, s.first_fail, GROUP_CONCAT(DISTINCT p.name) FROM sites s
  JOIN places p ON p.website = s.url JOIN activity a ON a.cid = p.cid
  WHERE ({' OR '.join(pick)}) AND p.closed=0 AND a.newest_days<=365 AND COALESCE(p.reviews,a.total_reviews,0)>=2
  GROUP BY s.url ORDER BY CASE s.verdict WHEN 'BROKEN' THEN 0 WHEN 'CHECK' THEN 1 ELSE 2 END, MAX(COALESCE(p.reviews,a.total_reviews,0)) DESC""").fetchall()
if args.limit: rows = rows[:args.limit]
print(len(rows), 'sites to confirm in a browser', flush=True)

report_path = os.path.join(HERE, 'data', time.strftime('confirm-report-%Y%m%d-%H%M.csv'))
report = csv.writer(open(report_path, 'w', newline='', encoding='utf-8'))
report.writerow(['website', 'business', 'old_verdict', 'old_reason', 'new_verdict', 'new_reason', 'browser_saw'])
moves = collections.Counter()
for i in range(0, len(rows), args.chunk):
    part = rows[i:i + args.chunk]
    before = {u: (v, w, ff, names) for u, h, v, w, ff, names in part}
    inp, out = os.path.join(HERE, 'data', 'confirm-in.json'), os.path.join(HERE, 'data', 'confirm-out.json')
    json.dump([dict(cid=u, name=re.sub(r'[^a-z0-9]+', '-', (h or '').lower())[:40], website=u) for u, h, *_ in part], open(inp, 'w'))
    if os.path.exists(out): os.remove(out)
    subprocess.run(['node', os.path.join(HERE, '..', 'gmaps', 'check_sites.mjs'), inp, out], cwd=os.path.join(HERE, 'data'), capture_output=True, timeout=7200)
    if not os.path.exists(out): print('chunk failed', i); continue
    for r in json.load(open(out)):
        old_v, old_why, old_ff, names = before.get(r['website'], (None, None, None, ''))
        verdict, why, first_fail = settle(r['verdict'], r.get('why'), old_ff)
        db.execute('UPDATE sites SET verdict=?, why=?, status=?, final=?, title=?, method=?, ts=?, first_fail=?, rules=? WHERE url=?',
                   (verdict, why, r.get('status') or 0, (r.get('final') or '')[:300], r.get('title'), 'browser', time.time(), first_fail, RULES_VERSION, r['website']))
        moves[(old_v, verdict)] += 1
        if verdict != old_v:
            report.writerow([r['website'], names, old_v, old_why, verdict, why, (r.get('snippet') or r.get('title') or '')[:160]])
    db.commit()
    print(f'{i + len(part)}/{len(rows)}', flush=True)
print('verdict changes (old -> new):')
for (a, b), n in sorted(moves.items(), key=lambda x: -x[1]): print(f'  {a or "-":>12} -> {b:<12} {n}')
print('report:', report_path)
print(db.execute("SELECT verdict, method, COUNT(*) FROM sites GROUP BY 1,2").fetchall())
