// Checks the pre-send website re-check in all three Apps Script files:  node test_sitecheck.cjs
//  1. each file's SITE_RULES_ is an exact copy of ../site_rules.json (the rules every other stage uses)
//  2. siteState_ gives the right answer for working sites, bot walls and really broken sites
const fs = require('fs'), vm = require('vm'), path = require('path');
const rules = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'site_rules.json'), 'utf8'));
delete rules._about;
const full = '<p>' + 'Family-owned plumbing in Daytona Beach since 1977. Water heaters, repipes and drain cleaning. '.repeat(15) + '</p>';
const page = (title, body) => `<html><head><title>${title}</title><script>var notFound="not found expired for sale"</script></head><body>${body}</body></html>`;
const CASES = [
  ['working site that says "Renew now"', { code: 200, body: page('Smith Insurance', full + '<a>Renew Now</a>') }, 'ok'],
  ['working site, scripts mention "not found"', { code: 200, body: page('Acme HVAC', full) }, 'ok'],
  ['working site with "How It Works!"', { code: 200, body: page('Bright Pools', full + '<h2>How It Works!</h2>') }, 'ok'],
  ['full page served with 404', { code: 404, body: page('Acme HVAC | Home', full) }, 'ok'],
  ['Cloudflare challenge', { code: 403, body: page('Just a moment...', 'Verifying you are human') }, 'unknown'],
  ['Vercel checkpoint (429)', { code: 429, body: page('Vercel Security Checkpoint', '') }, 'unknown'],
  ['timeout', { error: 'Timeout: http://x.example', code: 0, body: '' }, 'unknown'],
  ['domain gone', { error: 'DNS error: http://x.example', code: 0, body: '' }, 'broken'],
  ['WordPress critical error', { code: 500, body: page('WordPress › Error', 'There has been a critical error on this website.') }, 'broken'],
  ['domain for sale', { code: 200, body: page('acme.com is for sale | HugeDomains', full) }, 'broken'],
  ['404 page', { code: 404, body: page('404 Not Found', '<h1>Not Found</h1>') }, 'broken'],
  ['tiny blank page', { code: 200, body: '<html><body></body></html>' }, 'broken'],
];
let fails = 0;
const ok = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fails++; };
for (const f of ['Code.gs', 'Drafts.gs', 'Outreach.gs']) {
  const src = fs.readFileSync(path.join(__dirname, f), 'utf8');
  const lit = src.match(/^const SITE_RULES_ = (.*);$/m);
  ok(lit && JSON.stringify(JSON.parse(lit[1])) === JSON.stringify(rules), `${f}: SITE_RULES_ matches site_rules.json`);
  const fn = src.slice(src.indexOf('function siteState_('), src.indexOf('function recheckClaims_('));
  const ctx = {}; vm.createContext(ctx);
  vm.runInContext(`const SITE_RULES_ = ${lit[1]};\n${fn}\nthis.siteState_ = siteState_;`, ctx);
  for (const [name, res, want] of CASES) {
    const got = ctx.siteState_(res);
    ok(got === want, `${f}: ${name} -> ${got}${got === want ? '' : ' (want ' + want + ')'}`);
  }
}
console.log(fails ? `${fails} failed` : 'all passed');
process.exit(fails ? 1 : 0);
