"""Does a business have a working website somewhere other than the link in its listing?
Directory links go stale: Lagerheads Bar & Grill (Ormond Beach) was listed as lagerheadsbarandgrill.com (404) while its
real site, lagerheadsbargrill.com, worked. Before calling a business "broken site" or "no website", try the domains it
would likely use. A guess only counts if the page loads and shows the business's phone number (or, with no phone,
every distinctive word of its name plus its city), so a same-name business in another state is not a match.

    from othersite import find_other_site
    find_other_site("Lagerheads Bar And Grill", "(386) 265-1977", "Ormond Beach", "https://www.lagerheadsbarandgrill.com/")
"""
import html, re, subprocess, urllib.parse
from concurrent.futures import ThreadPoolExecutor

UA = 'Mozilla/5.0'
FILLER = {'the', 'and', 'of', 'llc', 'inc', 'co', 'corp', 'pa', 'pllc', 'ltd', 'a', 'an', 'at', 'by', 'in', 'on'}
GENERIC = FILLER | {'services', 'service', 'company', 'fl', 'florida', 'beach', 'shop', 'store', 'center', 'bar', 'grill',
                    'restaurant', 'salon', 'spa', 'auto', 'group', 'north', 'south', 'east', 'west', 'new', 'my', 'your'}
PARKED = re.compile(r'domain (is )?for sale|buy this domain|parked free|domain has expired|this domain|hugedomains|'
                    r'sedo|dan\.com|godaddy|coming soon|under construction|site not found|website expired', re.I)


def _words(name):
    return [w for w in re.sub(r'[^a-z0-9 ]', ' ', name.lower().replace('&', ' and ').replace("'", '')).split() if w]


def _host(u):
    h = (urllib.parse.urlsplit(u or '').hostname or '').lower()
    return h[4:] if h.startswith('www.') else h


def guesses(name, city=''):
    w = _words(name)
    nofill = [x for x in w if x not in FILLER] or w
    core = [x for x in w if x not in GENERIC] or nofill
    c = re.sub(r'[^a-z]', '', (city or '').lower())
    bases = [''.join(w), ''.join(nofill), ''.join(core), ''.join(nofill[:3]), ''.join(nofill[:2]), ''.join(core[:2])]
    if len(nofill) > 1: bases.append('-'.join(nofill))
    out = []
    for b in dict.fromkeys(bases):
        if len(b.replace('-', '')) < 5: continue
        out += [f'{b}.com', f'{b}fl.com', f'{b}{c}.com' if c else None, f'{b}.net']
    return [d for d in dict.fromkeys(out) if d]


def _fetch(url):
    try:
        p = subprocess.run(['curl', '-sSL', '-m', '12', '-A', UA, '-w', '\n@@%{http_code} %{url_effective}', url],
                           capture_output=True, text=True, errors='replace', timeout=20)
        body, _, tail = p.stdout.rpartition('\n@@')
        code, _, eff = tail.partition(' ')
        return int(code or 0), eff.strip(), body
    except Exception:
        return 0, url, ''


def belongs(body, name, phone='', city=''):
    """'phone' if the page shows the phone number, 'name' if (without a phone) it names the business and city, else None."""
    digits = re.sub(r'\D', '', phone or '')[-10:]
    if len(digits) == 10:
        return 'phone' if digits in re.sub(r'\D', '', body) or digits[3:] in re.sub(r'\D', '', body) and digits[:3] in body else None
    text = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', body))).lower()
    key = [w for w in _words(name) if w not in GENERIC and len(w) > 2] or _words(name)
    if key and city and city.lower() in text and all(re.search(r'\b' + re.escape(k), text) for k in key[:3]):
        return 'name'
    return None


def find_other_site(name, phone='', city='', listed=''):
    """Returns (url, how) for a working site of this business on another domain, or (None, None)."""
    skip = _host(listed)
    doms = [d for d in guesses(name, city) if d != skip]

    def one(d):
        code, eff, body = _fetch('https://' + d + '/')
        if code != 200: code, eff, body = _fetch('http://' + d + '/')
        if code != 200 or len(body) < 500 or _host(eff) == skip: return None
        if PARKED.search(body[:20000]) and not belongs(body, name, phone, city): return None
        how = belongs(body, name, phone, city)
        if not how and phone:      # phone often lives on the contact/locations page; only look if the homepage names the business
            t = (re.search(r'(?is)<title[^>]*>(.*?)</title>', body) or [None, ''])[1].lower()
            key = [w for w in _words(name) if w not in GENERIC and len(w) > 2][:2]
            if key and all(k in re.sub(r'[^a-z0-9]', '', t) for k in key):
                for sub in ('contact', 'contact-us', 'locations', 'about', 'about-us'):
                    c2, _, b2 = _fetch(eff.rstrip('/') + '/' + sub)
                    if c2 == 200 and belongs(b2, name, phone, city): how = 'phone'; break
        return (eff, how) if how else None

    with ThreadPoolExecutor(6) as ex:
        for r in ex.map(one, doms):
            if r: return r
    return None, None


if __name__ == '__main__':
    import sys
    print(find_other_site(*sys.argv[1:]))
