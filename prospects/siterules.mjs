// JavaScript twin of siterules.py: same rules (site_rules.json), same decisions. test_siterules.py checks they agree.
//   import { classify } from '../siterules.mjs';
//   classify({ status, title, text, error, dns, rendered, htmlLen }) -> { verdict, why, say }
import fs from 'node:fs';

const R = JSON.parse(fs.readFileSync(new URL('./site_rules.json', import.meta.url), 'utf8'));
const THIN = R.thin_chars;
const WALL_STATUS = new Set(R.wall_status);
const WALL = new RegExp(R.wall, 'i');
const BROKEN = R.broken.map((r) => [new RegExp(r.re, 'i'), r.why, r.say]);
const NOT_FOUND = new RegExp(R.not_found_title, 'i');
const SPAM = new RegExp(R.spam, 'i');

const E_PROXY = /upstream connect error|upstream request failed|ERR_TUNNEL_CONNECTION_FAILED|ERR_PROXY|proxy|tunnel/i;
const E_RESOLVE = /ERR_NAME_NOT_RESOLVED|could not resolve host|\bcurl 6\b/i;
const E_REFUSED = /ERR_CONNECTION_REFUSED|connection refused/i;
const E_DROPPED = /ERR_CONNECTION_RESET|ERR_CONNECTION_CLOSED|ERR_EMPTY_RESPONSE|connection reset|empty reply|\bcurl (52|56)\b/i;
const E_TIMEOUT = /timeout|timed out|\bcurl 28\b/i;
const E_TLS = /ERR_SSL|ERR_CERT|\bSSL\b|certificate|\bcurl (35|51|58|60)\b/i;

const v = (verdict, why, say = '') => ({ verdict, why, say });

export const altHost = (host) => (host.toLowerCase().startsWith('www.') ? host.slice(4) : 'www.' + host);

export function classify({ status = 0, title = '', text = '', error = '', dns = null, rendered = false, htmlLen = null, altDns = null } = {}) {
  title = title || ''; text = text || ''; error = error || ''; status = Number(status || 0);
  if (dns === 3 && altDns === 0) return v('CHECK', 'This exact address does not exist, but the version with/without www. does: their site may work there');
  if (dns === 3) return v('BROKEN', 'Domain does not exist (expired)', "didn't load (the domain no longer exists)");
  // e.g. our own proxy's "502 upstream request failed" page
  if (E_PROXY.test(error) || (text.trim().length < THIN && E_PROXY.test(`${title} ${text.slice(0, 400)}`))) return v('UNVERIFIABLE', 'our network could not reach it');
  if (error && !status) {
    if (E_RESOLVE.test(error)) return (dns === 0 || dns === null || dns === undefined) ? v('UNVERIFIABLE', 'DNS lookup failed on our side, but the domain exists') : v('CHECK', `DNS error (status ${dns})`);
    if (E_REFUSED.test(error)) return v('BROKEN', 'Server refuses connections (site down)', "didn't load");
    if (E_DROPPED.test(error)) return v('UNVERIFIABLE', 'connection dropped (often a firewall blocking our network)');
    if (E_TIMEOUT.test(error)) return v('CHECK', 'Timed out');
    if (E_TLS.test(error)) return v('CHECK', 'Certificate/TLS error');
    return v('CHECK', `Could not load (${error.slice(0, 60)})`);
  }
  const thin = text.trim().length < THIN;
  const seen = (rx) => rx.test(title) || (thin && rx.test(text));   // page text only counts on a near-empty page
  for (const [rx, why, say] of BROKEN) if (seen(rx)) return v('BROKEN', why, say);   // a recognised error page is proof, even behind a 403
  if (WALL_STATUS.has(status)) return v('UNVERIFIABLE', `blocked our checker (HTTP ${status})`);
  if (seen(WALL)) return v('UNVERIFIABLE', 'bot protection page');
  if (status === 404 || status === 410) {
    if (NOT_FOUND.test(title) || thin) return v('BROKEN', `Homepage returns "not found" (HTTP ${status})`, 'shows a "page not found" error');
    return v('OK', `loads (full page despite HTTP ${status})`);
  }
  if (status >= 500) {
    if (thin) return v('BROKEN', `Server error page (HTTP ${status})`, 'shows a server error page');
    return v('OK', `loads (full page despite HTTP ${status})`);
  }
  if (status >= 400) return v('CHECK', `HTTP ${status}`);
  if (!status) return v('CHECK', 'no response');
  if (rendered && text.trim().length < 40 && (htmlLen || 0) < 2000) return v('BROKEN', 'Loads a blank page', 'loads a blank page');
  if (SPAM.test(title) || SPAM.test(text)) return v('CHECK', 'Shows gambling spam to us (may be cloaked: check on your phone)');
  return v('OK', 'loads');
}
