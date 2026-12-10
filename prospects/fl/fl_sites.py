"""Stage 2: quick website check for every business whose Google profile links its own website.
DNS (Google DoH, cross-checked with Cloudflare) + one HTTP request, classified with the same rules as gmaps/check_sites.mjs.
Verdicts: OK / BROKEN / CHECK / UNVERIFIABLE, decided by the shared rules in ../siterules.py (site_rules.json).
A site is only stored as BROKEN once it has failed twice, 20+ hours apart (siterules.settle); a first failure is CHECK.
CHECK and UNVERIFIABLE are later re-checked with a real browser (fl_confirm.py).

    python3 fl_sites.py [--db data/fl.db] [--workers 24] [--limit N]
Resumable: sites already in the `sites` table are skipped.
"""
import json, re, sqlite3, subprocess, sys, os, time, threading, argparse, urllib.request, urllib.parse, random
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from siterules import classify, settle, alt_host, link_kind, https_available, RULES_VERSION

ap = argparse.ArgumentParser()
ap.add_argument('--db', default=os.path.join(HERE, 'data', 'fl.db'))
ap.add_argument('--workers', type=int, default=24)
ap.add_argument('--limit', type=int, default=0)
ap.add_argument('--minreviews', type=int, default=0, help='skip sites whose businesses all have fewer reviews (unknown counts are kept)')
ap.add_argument('--shard', default='', help='i/n: process only every n-th site starting at i (run several processes in parallel)')
ap.add_argument('--quality', action='store_true', help='re-fetch working sites that have no quality signals yet (active businesses, most reviews first)')
args, _unknown = ap.parse_known_args()

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36'

db = sqlite3.connect(args.db, check_same_thread=False, timeout=120)
db.execute('PRAGMA journal_mode=WAL')
db.execute('PRAGMA synchronous=NORMAL')
db.execute('CREATE TABLE IF NOT EXISTS sites(url TEXT PRIMARY KEY, host TEXT, dns INTEGER, status INTEGER, final TEXT, title TEXT, verdict TEXT, why TEXT, method TEXT, ts REAL)')
for _c, _t in (('https', 'INTEGER'), ('viewport', 'INTEGER'), ('generator', 'TEXT'), ('copyright', 'INTEGER'), ('bytes', 'INTEGER'), ('ms', 'INTEGER'), ('emails', 'TEXT'), ('facebook', 'TEXT'), ('instagram', 'TEXT'), ('first_fail', 'REAL'), ('rules', 'INTEGER')):
    try: db.execute(f'ALTER TABLE sites ADD COLUMN {_c} {_t}')
    except sqlite3.OperationalError: pass
# Verdicts from before the shared rules (rules IS NULL): a stored BROKEN counts as one failure at the time it was seen.
db.execute("UPDATE sites SET first_fail=ts WHERE verdict='BROKEN' AND first_fail IS NULL AND rules IS NULL")
db.commit()
lock = threading.Lock()
dns_cache = {}

EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}')
JUNK = ('sentry', 'wixpress', 'example.', 'domain.com', 'email.com', 'yourdomain', 'schema.org', '.png', '.jpg', '.gif', '.webp', '.svg', 'u003', 'your@', 'name@', 'user@', 'sample', 'test@', 'godaddy', 'wordpress')
BUILDERS = [(r'wixstatic|wix\.com|x-wix', 'Wix'), (r'squarespace', 'Squarespace'), (r'godaddysites|websitebuilder\.godaddy|img1\.wsimg\.com', 'GoDaddy'), (r'weebly', 'Weebly'),
            (r'wp-content|wp-includes', 'WordPress'), (r'cdn\.shopify|shopify', 'Shopify'), (r'multiscreensite|dudaone|duda\.co', 'Duda'), (r'sites\.google\.com', 'Google Sites'), (r'webflow', 'Webflow'), (r'jimdo', 'Jimdo')]


def quality(body, final, ms):
    """Website quality signals from the homepage HTML we already fetched."""
    b = body[:400000]; low = b.lower()
    gen = next((n for p, n in BUILDERS if re.search(p, low)), None)
    years = [int(y) for y in re.findall(r'(?:©|&copy;|&#169;|copyright)[^<0-9]{0,40}((?:19|20)\d{2})', b, re.I) if 1996 <= int(y) <= 2027]
    emails = []
    for e in EMAIL_RE.findall(b):
        e = e.lower().strip('.')
        if any(j in e for j in JUNK) or e in emails: continue
        emails.append(e)
    fb = re.search(r'https?://(?:www\.)?facebook\.com/(?!tr\?|sharer|plugins|dialog|share)[A-Za-z0-9._/-]{3,}', b)
    ig = re.search(r'https?://(?:www\.)?instagram\.com/(?!p/|explore)[A-Za-z0-9._/-]{2,}', b)
    return dict(https=int(final.startswith('https')), viewport=int('name="viewport"' in low or "name='viewport'" in low), generator=gen,
                copyright=max(years) if years else None, bytes=len(body), ms=ms, emails=','.join(emails[:3]), facebook=fb.group(0) if fb else None, instagram=ig.group(0) if ig else None)


def doh(host):
    if host in dns_cache: return dns_cache[host]
    st = None
    for base in ('https://dns.google/resolve?name=%s&type=A', 'https://cloudflare-dns.com/dns-query?name=%s&type=A'):
        for _ in range(2):
            try:
                req = urllib.request.Request(base % host, headers={'accept': 'application/dns-json'})
                st = json.load(urllib.request.urlopen(req, timeout=12)).get('Status'); break
            except Exception:
                time.sleep(1)
        if st is not None: break
    dns_cache[host] = st
    return st


def fetch(url, ua=UA):
    cmd = ['curl', '-sS', '-L', '-m', '20', '--max-redirs', '6', '-A', ua, '-H', 'Accept-Language: en-US,en', '-o', '-', '-w', '\n@@%{http_code}@@%{url_effective}', '--max-filesize', '400000', url]
    r = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    out = r.stdout
    m = re.search(r'\n@@(\d+)@@(.*)$', out, re.S)
    body = out[:m.start()] if m else out
    return (int(m.group(1)) if m else 0), (m.group(2).strip() if m else ''), body, r.returncode, (r.stderr or '')[:200]


def check(url):
    try: host = urllib.parse.urlparse(url).hostname or ''
    except Exception: host = ''
    if not host: return dict(url=url, host='', dns=None, status=0, final='', title='', verdict='UNVERIFIABLE', why='bad URL')
    last = None
    for i in range(2):
        _t0 = time.time()
        status, final, body, rc, err = fetch(url, UA if i == 0 else 'Mozilla/5.0')   # some Cloudflare sites 520 a spoofed Chrome UA only
        _ms = int((time.time() - _t0) * 1000)
        title = (re.search(r'<title[^>]*>(.*?)</title>', body, re.S | re.I) or [None, ''])[1]
        title = re.sub(r'\s+', ' ', title).strip()[:100]
        text = re.sub(r'<(script|style|noscript)[^>]*>.*?</\1>', ' ', body, flags=re.S | re.I)
        text = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', text)).strip()[:4000]
        error = '' if status else f'curl {rc}: {err}'
        c = classify(status, title, text, error)
        last = dict(url=url, host=host, dns=None, status=status, final=final[:300], title=title, verdict=c['verdict'], why=c['why'])
        if c['verdict'] == 'OK' or (c['verdict'] == 'CHECK' and 'spam' in c['why']):
            last.update(quality(body, final, _ms))
            if not last['https'] and https_available(final or url): last['https'] = 1     # Chrome upgrades to https by itself
            return last
        if i == 0: time.sleep(2)
    path = urllib.parse.urlparse(url).path.strip('/')
    if path and last['status']:        # dead inner page (e.g. /ormond-beach/): if the homepage works, the business has a site
        home = urllib.parse.urlparse(url)._replace(path='/', query='', fragment='').geturl()
        hs, hf, hb, hrc, herr = fetch(home, 'Mozilla/5.0')
        ht = re.sub(r'\s+', ' ', (re.search(r'<title[^>]*>(.*?)</title>', hb, re.S | re.I) or [None, ''])[1]).strip()[:100]
        htx = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', re.sub(r'<(script|style|noscript)[^>]*>.*?</\1>', ' ', hb, flags=re.S | re.I))).strip()[:4000]
        if classify(hs, ht, htx, '' if hs else f'curl {hrc}: {herr}')['verdict'] == 'OK':
            last.update(verdict='OK', why='Listed page is dead but the homepage works: has a website (not a lead)', final=hf[:300], title=ht, status=hs)
            return last
    if not last['status']:             # DNS is only looked up if the page can't be loaded (saves a TLS handshake per site)
        st = doh(host)
        c = classify(0, '', '', error, dns=st, alt_dns=doh(alt_host(host)) if st == 3 else None)
        last.update(dns=st, verdict=c['verdict'], why=c['why'])
    return last


def kind_of(w):
    return link_kind(w)          # by domain: see siterules.link_kind


if __name__ == '__main__':
    done = {r[0] for r in db.execute('SELECT url FROM sites')}
    prev_fail = dict(db.execute('SELECT url, first_fail FROM sites WHERE first_fail IS NOT NULL'))
    urls = [w for (w, _) in db.execute("SELECT website, MAX(COALESCE(reviews, 2)) m FROM places WHERE website IS NOT NULL AND website<>'' AND closed=0 GROUP BY website HAVING m >= ? ORDER BY m DESC", (args.minreviews,))]
    todo = [u for u in urls if kind_of(u) == 'own site' and u not in done]
    if args.quality:
        okq = {u for (u,) in db.execute("SELECT url FROM sites WHERE verdict='OK' AND viewport IS NULL")}
        act = {c for (c,) in db.execute('SELECT cid FROM activity WHERE newest_days<=365')}
        ranked = db.execute("SELECT website, MAX(reviews) m FROM places WHERE website<>'' AND closed=0 AND reviews>=10 GROUP BY website ORDER BY m DESC").fetchall()
        todo = [u for u, _ in ranked if u in okq]
    if args.shard:
        _i, _n = map(int, args.shard.split('/')); todo = todo[_i::_n]
    if args.limit: todo = todo[:args.limit]
    print(len(todo), 'sites to check;', len(done), 'already done', flush=True)
    n = 0
    def retry(fn):
        for _ in range(60):
            try: return fn()
            except sqlite3.OperationalError as e:
                if 'locked' not in str(e) and 'busy' not in str(e): raise
                time.sleep(0.5 + random.random())
    SQL = 'INSERT OR REPLACE INTO sites(url,host,dns,status,final,title,verdict,why,method,ts,https,viewport,generator,copyright,bytes,ms,emails,facebook,instagram,first_fail,rules) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)'
    buf = []
    def flush():
        rows = buf[:]; del buf[:]
        if rows: retry(lambda: (db.executemany(SQL, rows), db.commit()))      # one short transaction, so other processes never wait long
    def work(u):
        global n
        try: r = check(u)
        except Exception as e: r = dict(url=u, host='', dns=None, status=0, final='', title='', verdict='UNVERIFIABLE', why=f'checker error {str(e)[:60]}')
        verdict, why, first_fail = settle(r['verdict'], r['why'], prev_fail.get(u))
        with lock:
            buf.append((r['url'], r['host'], r['dns'], r['status'], r['final'], r['title'], verdict, why, 'curl', time.time(),
                        r.get('https'), r.get('viewport'), r.get('generator'), r.get('copyright'), r.get('bytes'), r.get('ms'), r.get('emails'), r.get('facebook'), r.get('instagram'),
                        first_fail, RULES_VERSION))
            n += 1
            if len(buf) >= 50: flush()
            if n % 400 == 0: print(n, flush=True)
    with ThreadPoolExecutor(args.workers) as ex: list(ex.map(work, todo))
    flush()
    from collections import Counter
    print(Counter(v for (v,) in db.execute('SELECT verdict FROM sites')))
