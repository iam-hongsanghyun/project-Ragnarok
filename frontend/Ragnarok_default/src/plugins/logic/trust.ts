/**
 * Which frontend plug-ins this browser may run.
 *
 * Installed plug-ins are saved in the project, so opening a project file, or an agent over MCP, can bring in
 * JavaScript that nobody on this machine chose. Such a package is listed but its code does not run until the
 * person allows it. One installed with "Install plugin…" in this browser is allowed by that act.
 *
 * The record is a consent of this browser, not a setting: it never travels with a project (`isProjectKey`),
 * because a project must not be able to allow its own code. It holds the SHA-256 of the package, so changed
 * code asks again.
 */
import { INSTALLED_KEY, TRUST_KEY } from 'app/project_settings/logic/pluginKeys';
import type { InstalledPlugin } from './types';

export { INSTALLED_KEY, TRUST_KEY } from 'app/project_settings/logic/pluginKeys';

const rotr = (x: number, n: number) => (x >>> n) | (x << (32 - n));

/** First 32 bits of the fractional part of the `root`-th root of each of the first `count` primes. */
function primeRoots(count: number, root: number): number[] {
  const out: number[] = [];
  for (let n = 2; out.length < count; n += 1) {
    let prime = true;
    for (let d = 2; d * d <= n; d += 1) if (n % d === 0) { prime = false; break; }
    if (prime) {
      const r = n ** (1 / root);
      out.push(((r - Math.floor(r)) * 2 ** 32) | 0);
    }
  }
  return out;
}
const H0 = primeRoots(8, 2);
const K = primeRoots(64, 3);

/** SHA-256 of a text (UTF-8) as hex. Written here because `crypto.subtle` is missing on a plain-http LAN address. */
export function sha256(text: string): string {
  const utf8 = unescape(encodeURIComponent(text));
  const words = new Int32Array((((utf8.length + 8) >> 6) + 1) * 16);
  for (let i = 0; i < utf8.length; i += 1) words[i >> 2] |= utf8.charCodeAt(i) << (24 - (i % 4) * 8);
  words[utf8.length >> 2] |= 0x80 << (24 - (utf8.length % 4) * 8);
  words[words.length - 2] = Math.floor((utf8.length * 8) / 2 ** 32);
  words[words.length - 1] = (utf8.length * 8) | 0;
  const h = Int32Array.from(H0);
  const w = new Int32Array(64);
  for (let block = 0; block < words.length; block += 16) {
    let [a, b, c, d, e, f, g, k] = Array.from(h);
    for (let i = 0; i < 64; i += 1) {
      if (i < 16) w[i] = words[block + i];
      else {
        const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
        const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
      }
      const t1 = (k + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i]) | 0;
      const t2 = ((rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
      k = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
    }
    [a, b, c, d, e, f, g, k].forEach((v, i) => { h[i] = (h[i] + v) | 0; });
  }
  return Array.from(h).map((v) => (v >>> 0).toString(16).padStart(8, '0')).join('');
}

const hashes = new WeakMap<InstalledPlugin, string>(); // a package is never changed in place

/** Hash of what a plug-in is: its id, manifest and every file. */
export function pluginHash(plugin: InstalledPlugin): string {
  let hash = hashes.get(plugin);
  if (hash === undefined) {
    const files = Object.keys(plugin.files ?? {}).sort().map((name) => [name, plugin.files[name]]);
    hash = sha256(JSON.stringify([plugin.id, plugin.manifest, files]));
    hashes.set(plugin, hash);
  }
  return hash;
}

function read<T>(key: string): T | null {
  try {
    const raw = window.localStorage.getItem(key);
    return raw === null ? null : (JSON.parse(raw) as T);
  } catch {
    return null;
  }
}

function trusted(): Record<string, string> {
  const value = read<Record<string, string>>(TRUST_KEY);
  return value && typeof value === 'object' ? value : {};
}

export function isTrusted(plugin: InstalledPlugin): boolean {
  return trusted()[plugin.id] === pluginHash(plugin);
}

/** Record the person's decision to run this package. Returns false when the browser could not store it. */
export function trustPlugin(plugin: InstalledPlugin): boolean {
  try {
    window.localStorage.setItem(TRUST_KEY, JSON.stringify({ ...trusted(), [plugin.id]: pluginHash(plugin) }));
    return true;
  } catch {
    return false;
  }
}

/**
 * Once per browser, at boot and before any project's settings are read: plug-ins that are here from before
 * packages travelled with a project were all installed by the person in this browser, so they stay allowed.
 */
export function trustPluginsInstalledHere(): void {
  if (window.localStorage.getItem(TRUST_KEY) !== null) return;
  const here = read<InstalledPlugin[]>(INSTALLED_KEY);
  const allowed = Object.fromEntries((Array.isArray(here) ? here : []).filter((p) => p?.id).map((p) => [p.id, pluginHash(p)]));
  try {
    window.localStorage.setItem(TRUST_KEY, JSON.stringify(allowed));
  } catch { /* full: they ask once */ }
}
