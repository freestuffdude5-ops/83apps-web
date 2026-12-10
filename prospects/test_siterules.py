"""Tests for the shared broken-website rules: python3 test_siterules.py
Runs every case through siterules.py and siterules.mjs and checks both give the expected verdict."""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from siterules import classify, settle, CONFIRM_GAP

FULL = 'Family-owned plumbing in Daytona Beach since 1977. Water heaters, repipes, drain cleaning and leak detection. ' * 15
CASES = [
    # Working sites that the old rules called broken
    ('insurance site with "Renew now"', dict(status=200, title='Smith Insurance', text=FULL + ' Policy due? Renew Now online.'), 'OK'),
    ('"How It Works!" section', dict(status=200, title='Bright Pools', text=FULL + ' How It Works! Step 1: call us.'), 'OK'),
    ('Sedona location', dict(status=200, title='Taphouse', text=FULL + ' Visit our Sedona location.'), 'OK'),
    ('ordering temporarily disabled', dict(status=200, title='Joe\'s Pizza', text=FULL + ' Online ordering is temporarily disabled for the holiday.'), 'OK'),
    ('prices not published', dict(status=200, title='Roof Pros', text=FULL + ' Prices not published, call for a quote.'), 'OK'),
    ('email at jordan.com', dict(status=200, title='Jordan Law', text=FULL + ' Email info@jordan.com'), 'OK'),
    ('attorney named Judith', dict(status=200, title='Judith Smith, Attorney', text=FULL + ' Judicial review and appeals.'), 'OK'),
    ('reCAPTCHA notice on a full page', dict(status=200, title='Acme HVAC', text=FULL + ' This site is protected by reCAPTCHA.'), 'OK'),
    ('full page served with HTTP 404', dict(status=404, title='Acme HVAC | Home', text=FULL), 'OK'),
    ('full page served with HTTP 503', dict(status=503, title='Acme HVAC | Home', text=FULL), 'OK'),
    # Bot walls and firewalls: say nothing about real visitors
    ('Cloudflare "Just a moment"', dict(status=403, title='Just a moment...', text='Verifying you are human. This may take a few seconds.'), 'UNVERIFIABLE'),
    ('Cloudflare "Attention Required"', dict(status=403, title='Attention Required! | Cloudflare', text='Sorry, you have been blocked'), 'UNVERIFIABLE'),
    ('Vercel checkpoint', dict(status=429, title='Vercel Security Checkpoint', text='We\'re verifying your browser'), 'UNVERIFIABLE'),
    ('Digital Sentinel', dict(status=200, title='Connection Verification | Digital Sentinel', text='Please wait'), 'UNVERIFIABLE'),
    ('nginx 444, empty', dict(status=444, title='', text=''), 'UNVERIFIABLE'),
    ('bare 403', dict(status=403, title='', text='Forbidden'), 'UNVERIFIABLE'),
    ('connection reset', dict(error='page.goto: net::ERR_CONNECTION_RESET at https://x.com/'), 'UNVERIFIABLE'),
    ('www. missing but bare domain works', dict(error='page.goto: net::ERR_NAME_NOT_RESOLVED', dns=3, alt_dns=0), 'CHECK'),
    ('DNS failed here, domain exists', dict(error='page.goto: net::ERR_NAME_NOT_RESOLVED at http://x.com/', dns=0), 'UNVERIFIABLE'),
    ('our proxy\'s 502 "upstream request failed"', dict(status=502, title='', text='upstream request failed'), 'UNVERIFIABLE'),
    ('proxy tunnel failure', dict(error='page.goto: net::ERR_TUNNEL_CONNECTION_FAILED'), 'UNVERIFIABLE'),
    # Really broken
    ('domain gone (NXDOMAIN)', dict(error='page.goto: net::ERR_NAME_NOT_RESOLVED at http://x.com/', dns=3), 'BROKEN'),
    ('WordPress critical error', dict(status=500, title='WordPress › Error', text='There has been a critical error on this website.'), 'BROKEN'),
    ('Cloudflare origin DNS error', dict(status=530, title='Origin DNS error | x.com | Cloudflare', text='Error 1016'), 'BROKEN'),
    ('Cloudflare prohibited IP', dict(status=403, title='DNS points to prohibited IP | x.com | Cloudflare', text='Error 1000'), 'BROKEN'),
    ('Google business.site 404', dict(status=404, title='Error 404 (Not Found)!!1', text='404. That\'s an error.'), 'BROKEN'),
    ('plain 404 page', dict(status=404, title='404 - Page Not Found', text='Page not found'), 'BROKEN'),
    ('HugeDomains for sale', dict(status=200, title='acme.com is for sale | HugeDomains', text=FULL), 'BROKEN'),
    ('parked: buy this domain', dict(status=200, title='acme.com', text='Buy this domain. acme.com'), 'BROKEN'),
    ('nginx default page', dict(status=200, title='Welcome to nginx!', text='If you see this page, the nginx web server is successfully installed'), 'BROKEN'),
    ('"It works!" default page', dict(status=200, title='', text='It works!'), 'BROKEN'),
    ('Wix not connected', dict(status=200, title='', text='Looks like this domain isn\'t connected to a website yet!'), 'BROKEN'),
    ('Wix: isn\'t connected to a site', dict(status=200, title='', text='This domain isn\'t connected to a site yet'), 'BROKEN'),
    ('connection refused', dict(error='page.goto: net::ERR_CONNECTION_REFUSED'), 'BROKEN'),
    ('blank page in browser', dict(status=200, title='', text='', rendered=True, html_len=300), 'BROKEN'),
    ('thin 502', dict(status=502, title='502 Bad Gateway', text='502 Bad Gateway nginx'), 'BROKEN'),
    # Not proven either way
    ('timeout', dict(error='page.goto: Timeout 25000ms exceeded.'), 'CHECK'),
    ('curl timeout', dict(error='curl 28: Operation timed out'), 'CHECK'),
    ('gambling spam', dict(status=200, title='Situs Judi Slot Gacor', text=FULL), 'CHECK'),
    ('blank HTML from curl (JavaScript site)', dict(status=200, title='', text='', rendered=False), 'OK'),
]


def js_results():
    src = ("import { classify } from './siterules.mjs'; let s=''; process.stdin.on('data', d => s += d);"
           "process.stdin.on('end', () => { const cs = JSON.parse(s); console.log(JSON.stringify(cs.map(c => classify({ ...c, htmlLen: c.html_len, altDns: c.alt_dns })))); });")
    r = subprocess.run(['node', '--input-type=module', '-e', src], input=json.dumps([c for _, c, _ in CASES]), capture_output=True, text=True, cwd=HERE)
    if r.returncode: sys.exit('node failed: ' + r.stderr)
    return json.loads(r.stdout)


fails = 0
for (name, kw, want), js in zip(CASES, js_results()):
    py = classify(**kw)
    ok = py['verdict'] == want and js['verdict'] == want and py == js
    fails += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name:42} want {want:12} py {py['verdict']:12} js {js['verdict']:12} ({py['why']})")

# Link types, by domain
from siterules import link_kind
links = [('https://agavefreshmex.com/', 'own site'), ('https://www.fourleafclover.com', 'own site'), ('https://dogbooking.com', 'own site'),
         ('https://x.com/joespizza', 'social'), ('http://www.facebook.com/mattysgaragedoor', 'social'), ('https://m.facebook.com/p/x', 'social'),
         ('https://linktr.ee/lacatrina', 'social'), ('https://bgbrett4343.wixsite.com/daytona', 'booking/free page'),
         ('https://mysite.vagaro.com/bare', 'booking/free page'), ('https://lee-nails.business.site/', 'booking/free page'),
         ('https://www.google.com/maps/place/x', 'booking/free page'), ('', 'none'), ('www.acme-hvac.com', 'own site')]
for url, want in links:
    got = link_kind(url); ok = got == want; fails += not ok
    print(f"{'ok  ' if ok else 'FAIL'} link {url or '(empty)':45} -> {got}")

# https check (live network): example.com answers on https; a non-existent host does not
from siterules import https_available
for url, want in [('http://example.com/', True), ('http://this-domain-does-not-exist-83apps-test.com/', False)]:
    got = https_available(url); ok = got == want; fails += not ok
    print(f"{'ok  ' if ok else 'FAIL'} https_available {url} -> {got}")

# Fail-twice rule
t0 = 1_700_000_000
checks = [
    ('first failure is only CHECK', settle('BROKEN', 'x', None, now=t0)[0] == 'CHECK'),
    ('second failure an hour later is still CHECK', settle('BROKEN', 'x', t0, now=t0 + 3600)[0] == 'CHECK'),
    ('second failure a day later is BROKEN', settle('BROKEN', 'x', t0, now=t0 + CONFIRM_GAP)[0] == 'BROKEN'),
    ('working again clears the failure', settle('OK', 'loads', t0, now=t0 + 10)[2] is None),
    ('bot wall keeps the first failure time', settle('UNVERIFIABLE', 'wall', t0, now=t0 + 10)[2] == t0),
]
for name, ok in checks:
    fails += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}")
print('all passed' if not fails else f'{fails} failed')
sys.exit(1 if fails else 0)
