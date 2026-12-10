"""Decides whether a business website is broken, from what a check saw. Rules live in site_rules.json and are shared
with siterules.mjs (the browser checker), so every stage of the pipeline judges a site the same way.

    from siterules import classify, settle
    v = classify(status=200, title='Acme Plumbing', text='...visible page text...')
    v['verdict']  -> 'OK' | 'BROKEN' | 'CHECK' | 'UNVERIFIABLE'

BROKEN means a customer tapping the Website button would see a failure. CHECK means something looked wrong but it is
not proven. UNVERIFIABLE means the site blocked or could not be reached from our network (bot protection, firewall),
which says nothing about what real visitors see. Only BROKEN, confirmed twice (see settle), makes a "broken site" lead.
"""
import json, os, re, subprocess, time

RULES_VERSION = 2          # bump when the rules change; older stored verdicts are treated as unconfirmed
CONFIRM_GAP = 20 * 3600    # a site must fail twice, this far apart, before it is called broken

_R = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'site_rules.json'), encoding='utf-8'))
THIN = _R['thin_chars']
WALL_STATUS = set(_R['wall_status'])
WALL = re.compile(_R['wall'], re.I)
BROKEN = [(re.compile(r['re'], re.I), r['why'], r['say']) for r in _R['broken']]
NOT_FOUND = re.compile(_R['not_found_title'], re.I)
SPAM = re.compile(_R['spam'], re.I)

# Network errors, from a browser (net::ERR_...) or curl ("curl <exit code>: <message>")
E_PROXY = re.compile(r'upstream connect error|upstream request failed|ERR_TUNNEL_CONNECTION_FAILED|ERR_PROXY|proxy|tunnel', re.I)
E_RESOLVE = re.compile(r'ERR_NAME_NOT_RESOLVED|could not resolve host|\bcurl 6\b', re.I)
E_REFUSED = re.compile(r'ERR_CONNECTION_REFUSED|connection refused', re.I)
E_DROPPED = re.compile(r'ERR_CONNECTION_RESET|ERR_CONNECTION_CLOSED|ERR_EMPTY_RESPONSE|connection reset|empty reply|\bcurl (52|56)\b', re.I)
E_TIMEOUT = re.compile(r'timeout|timed out|\bcurl 28\b', re.I)
E_TLS = re.compile(r'ERR_SSL|ERR_CERT|\bSSL\b|certificate|\bcurl (35|51|58|60)\b', re.I)


# What a Google "Website" link points to, judged by its domain (not by text anywhere in the URL:
# "x.com/" used to match agavefreshmex.com, and "clover.com" fourleafclover.com).
SOCIAL_HOSTS = ('facebook.com', 'fb.com', 'fb.me', 'instagram.com', 'linktr.ee', 'yelp.com', 'nextdoor.com', 'tiktok.com', 'twitter.com',
                'x.com', 'youtube.com', 'youtu.be', 'linkedin.com', 'pinterest.com')
BOOKING_HOSTS = ('booksy.com', 'vagaro.com', 'styleseat.com', 'glossgenius.com', 'square.site', 'squareup.com', 'fresha.com', 'schedulicity.com',
                 'gocheckin.com', 'vidobooking.com', 'mindbodyonline.com', 'mindbody.io', 'toasttab.com', 'clover.com', 'doordash.com', 'ubereats.com',
                 'grubhub.com', 'menufy.com', 'chownow.com', 'pizzamico.com', 'order.online', 'business.site', 'wixsite.com', 'godaddysites.com',
                 'sites.google.com', 'weebly.com', 'weeblysite.com', 'localsearch.com', 'edan.io', 'jany.io', 'setmore.com', 'acuityscheduling.com',
                 'as.me', 'opentable.com', 'resy.com', 'booking.com', 'airbnb.com', 'vrbo.com', 'offeringtree.com', 'linkin.bio', 'carrd.co',
                 'beacons.ai', 'bit.ly', 'goo.gl', 'jobbersites.com', 'thumbtack.com', 'homeadvisor.com', 'angi.com')


def link_kind(url):
    """'none' | 'social' | 'booking/free page' | 'own site' for a business's website link."""
    url = (url or '').strip()
    if not url: return 'none'
    m = re.match(r'^(?:[a-z][a-z0-9+.-]*://)?([^/?#:@]+)', url, re.I)
    host = (m.group(1) if m else '').lower().rstrip('.')
    on = lambda hosts: any(host == d or host.endswith('.' + d) for d in hosts)
    if on(SOCIAL_HOSTS): return 'social'
    if on(BOOKING_HOSTS) or re.match(r'(www\.)?google\.[a-z.]+$', host) and '/maps' in url: return 'booking/free page'
    return 'own site'


def https_available(url, timeout=12):
    """True if the https:// version of url's host answers at all. Chrome (115+) upgrades http:// links to https://
    whenever that works, so a visitor only sees "Not secure" when it does not."""
    m = re.match(r'^(?:https?://)?([^/?#]+)', (url or '').strip(), re.I)
    if not m: return False
    r = subprocess.run(['curl', '-s', '-o', '/dev/null', '-m', str(timeout), '-w', '%{http_code}', '-A', 'Mozilla/5.0 Chrome/131', f'https://{m.group(1)}/'],
                       capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() not in ('', '000')


def _v(verdict, why, say=''):
    return {'verdict': verdict, 'why': why, 'say': say}


def alt_host(host):
    """The same address with or without 'www.'."""
    return host[4:] if host.lower().startswith('www.') else 'www.' + host


def classify(status=None, title='', text='', error='', dns=None, rendered=False, html_len=None, alt_dns=None):
    """status: HTTP status of the final page (0/None if none). title, text: page title and visible text.
    error: network error, if the page did not load. dns: DNS-over-HTTPS status for the host (3 = domain does not exist).
    rendered: True when text comes from a real browser (a blank page is then a real blank page).
    alt_dns: DNS status of alt_host(host), looked up when dns == 3: if that one exists, their site may just live there."""
    title, text, error = title or '', text or '', error or ''
    status = int(status or 0)
    if dns == 3 and alt_dns == 0:
        return _v('CHECK', 'This exact address does not exist, but the version with/without www. does: their site may work there')
    if dns == 3:
        return _v('BROKEN', 'Domain does not exist (expired)', "didn't load (the domain no longer exists)")
    if E_PROXY.search(error) or (len(text.strip()) < THIN and E_PROXY.search(f'{title} {text[:400]}')):
        return _v('UNVERIFIABLE', 'our network could not reach it')     # e.g. our own proxy's "502 upstream request failed"
    if error and not status:
        if E_RESOLVE.search(error):
            return _v('UNVERIFIABLE', 'DNS lookup failed on our side, but the domain exists') if dns in (0, None) else _v('CHECK', f'DNS error (status {dns})')
        if E_REFUSED.search(error): return _v('BROKEN', 'Server refuses connections (site down)', "didn't load")
        if E_DROPPED.search(error): return _v('UNVERIFIABLE', 'connection dropped (often a firewall blocking our network)')
        if E_TIMEOUT.search(error): return _v('CHECK', 'Timed out')
        if E_TLS.search(error): return _v('CHECK', 'Certificate/TLS error')
        return _v('CHECK', f'Could not load ({error[:60]})')
    thin = len(text.strip()) < THIN

    def seen(rx):                          # page text only counts on a near-empty page; the title always counts
        return rx.search(title) or (thin and rx.search(text))

    for rx, why, say in BROKEN:           # a recognised error page is proof, even behind a 403 (e.g. Cloudflare config errors)
        if seen(rx): return _v('BROKEN', why, say)
    if status in WALL_STATUS: return _v('UNVERIFIABLE', f'blocked our checker (HTTP {status})')
    if seen(WALL): return _v('UNVERIFIABLE', 'bot protection page')
    if status in (404, 410):
        if NOT_FOUND.search(title) or thin: return _v('BROKEN', f'Homepage returns "not found" (HTTP {status})', 'shows a "page not found" error')
        return _v('OK', f'loads (full page despite HTTP {status})')
    if status >= 500:
        if thin: return _v('BROKEN', f'Server error page (HTTP {status})', 'shows a server error page')
        return _v('OK', f'loads (full page despite HTTP {status})')
    if status >= 400: return _v('CHECK', f'HTTP {status}')
    if not status: return _v('CHECK', 'no response')
    if rendered and len(text.strip()) < 40 and (html_len or 0) < 2000:
        return _v('BROKEN', 'Loads a blank page', 'loads a blank page')
    if SPAM.search(title) or SPAM.search(text): return _v('CHECK', 'Shows gambling spam to us (may be cloaked: check on your phone)')
    return _v('OK', 'loads')


def settle(verdict, why, prev_first_fail, now=None):
    """Two-strike rule. Returns (verdict, why, first_fail). A BROKEN result only stands if the site also failed at
    least CONFIRM_GAP earlier (prev_first_fail); otherwise it is stored as CHECK until the next check.
    An OK result clears the failure; CHECK/UNVERIFIABLE keep the first failure time."""
    now = now or time.time()
    if verdict == 'BROKEN':
        first = prev_first_fail or now
        if now - first >= CONFIRM_GAP: return 'BROKEN', why, first
        due = time.strftime('%Y-%m-%d %H:%M', time.localtime(first + CONFIRM_GAP))
        return 'CHECK', f'Failed once: {why}. Not called broken until it fails again after {due}', first
    if verdict == 'OK': return verdict, why, None
    return verdict, why, prev_first_fail
