// Tests the exact website link from each Google Business Profile, like a customer tapping "Website".
// Strict: "BROKEN" only for failures anyone would see; proxy/bot-wall problems are "UNVERIFIABLE".
// The rules are in ../site_rules.json (shared with the Python stages). fl_confirm.py adds the fail-twice rule on top.
//   node check_sites.mjs targets.json checked.json
import { chromium } from 'playwright';
import fs from 'node:fs';
import { classify, altHost } from '../siterules.mjs';

const [inFile, outFile] = process.argv.slice(2);
const targets = JSON.parse(fs.readFileSync(inFile, 'utf8'));
const done = fs.existsSync(outFile) ? JSON.parse(fs.readFileSync(outFile, 'utf8')) : [];
const seen = new Set(done.map((d) => d.cid));
fs.mkdirSync('shots', { recursive: true });
const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40);

async function dns(host) {
  // Google, then Cloudflare: a domain only counts as gone if a resolver positively says NXDOMAIN (3)
  for (const base of ['https://dns.google/resolve?type=A&name=', 'https://cloudflare-dns.com/dns-query?type=A&name=']) {
    for (let i = 0; i < 2; i++) {
      try { const j = await (await fetch(base + host, { headers: { accept: 'application/dns-json' } })).json(); return j.Status; } catch {}
    }
  }
  return null;
}

const browser = await chromium.launch({ args: ['--ignore-certificate-errors'] });
const ctx = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1280, height: 860 },
  userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36' });
// Second try uses the browser's own user agent: some Cloudflare setups answer a spoofed Chrome UA with a 520
// while every real visitor gets the page (All Volusia & Flagler AC, Dec 2026).
const ctx2 = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1280, height: 860 } });

async function visit(url, context = ctx) {
  const page = await context.newPage();
  const r = {};
  try {
    const resp = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 25000 });
    await page.waitForTimeout(2500);
    r.status = resp ? resp.status() : null; r.final = page.url(); r.title = (await page.title()).slice(0, 100);
    // Frames too: a forwarded domain often shows the real site inside a full-page <frame> (ProBodies, Dec 2026)
    const parts = [];
    for (const f of page.frames()) parts.push(await f.evaluate(() => (document.body ? document.body.innerText : '')).catch(() => ''));
    r.text = parts.join(' ').replace(/\s+/g, ' ').slice(0, 4000);
    r.htmlLen = await page.evaluate(() => document.documentElement.outerHTML.length);
    r.page = page;
  } catch (e) { r.error = String(e.message).split('\n')[0].slice(0, 160); await page.close(); }
  return r;
}

async function check(t) {
  const out = { ...t };
  let host; try { host = new URL(t.website).hostname; } catch { out.verdict = 'UNVERIFIABLE'; out.why = 'bad URL'; return out; }
  const st = await dns(host);
  out.dns = st;
  if (st === 3) {
    const c = classify({ dns: 3, altDns: await dns(altHost(host)) });
    out.verdict = c.verdict; out.why = c.verdict === 'BROKEN' ? 'Domain does not exist (expired): browsers show "server can\'t be found"' : c.why; out.say = c.say;
    return out;
  }
  let v, c;
  for (let i = 0; i < 2; i++) {
    if (v && v.page) await v.page.close();
    v = await visit(t.website, i ? ctx2 : ctx);
    c = classify({ status: v.status, title: v.title, text: v.text, error: v.error, dns: st, rendered: true, htmlLen: v.htmlLen });
    if (c.verdict === 'OK') break;
    if (i === 0) await new Promise((r) => setTimeout(r, 3000));
  }
  // A dead inner page (e.g. /ormond-beach/) is not a dead website: if the homepage works, the business has a site.
  if (c.verdict !== 'OK' && new URL(t.website).pathname.replace(/\/+$/, '') !== '') {
    const home = await visit(new URL(t.website).origin + '/', ctx2);
    const hc = classify({ status: home.status, title: home.title, text: home.text, error: home.error, dns: st, rendered: true, htmlLen: home.htmlLen });
    if (home.page) await home.page.close();
    if (hc.verdict === 'OK') {
      if (v.page) await v.page.close();
      return { ...out, verdict: 'OK', why: 'Listed page is dead but the homepage works: has a website (not a lead)', listed_dead: true, final: home.final, title: home.title, status: home.status };
    }
  }
  out.verdict = c.verdict; out.why = c.why; out.say = c.say;
  out.final = v.final; out.title = v.title; out.status = v.status;
  if (c.verdict !== 'OK') out.snippet = (v.text || v.error || '').slice(0, 200);
  if (v.page) {
    if (c.verdict === 'BROKEN' || c.verdict === 'CHECK') { const f = `shots/${slug(t.name)}.jpg`; await v.page.screenshot({ path: f, type: 'jpeg', quality: 65 }); out.shot = f; }
    await v.page.close();
  }
  return out;
}

const queue = targets.filter((t) => !seen.has(t.cid));
const results = [...done];
let i = 0;
async function worker() {
  while (i < queue.length) {
    const t = queue[i++];
    let r; try { r = await Promise.race([check(t), new Promise((_, j) => setTimeout(() => j(new Error('check timed out')), 150000))]); } catch (e) { r = { ...t, verdict: 'UNVERIFIABLE', why: String(e).slice(0, 100) }; }
    results.push(r);
    if (results.length % 10 === 0) fs.writeFileSync(outFile, JSON.stringify(results, null, 1));
    if (r.verdict !== 'OK') console.log(`${r.verdict.padEnd(12)} ${r.name.slice(0, 34).padEnd(34)} ${r.website}  ${r.why}`);
  }
}
await Promise.all(Array.from({ length: 8 }, worker));
fs.writeFileSync(outFile, JSON.stringify(results, null, 1));
await browser.close();
console.log('done', results.length);
