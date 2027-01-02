/**
 * Makes this page the frame of a case, where it is one. Imported before everything else (`index.tsx`), since files read the store of the settings while they load.
 *
 *   - `localStorage` and `sessionStorage` are replaced by stores in the memory of the frame. The app fills them from the copy and saves them into the copy, like those of the
 *     browser in the project, which are not touched. Keys of the person (API keys, training) are taken along to read.
 *   - The database of the browser is not there: what an older build left in it is of the project.
 *   - Every request names the copy in its header, and the server refuses what would reach anything else (`backend/app/session/in_case.py`). What was refused is shown in the
 *     window, also where the page itself says nothing.
 */
import { IN_CASE, PLACE_SESSION } from './session';

/** The store of a browser, in memory. */
export class MemoryStorage implements Storage {
  private held = new Map<string, string>();
  [name: string]: unknown;
  get length() { return this.held.size; }
  key(index: number) { return Array.from(this.held.keys())[index] ?? null; }
  getItem(key: string) { return this.held.get(String(key)) ?? null; }
  setItem(key: string, value: string) { this.held.set(String(key), String(value)); }
  removeItem(key: string) { this.held.delete(String(key)); }
  clear() { this.held.clear(); }
}

/** Of the person, not of a project. The permission to run the code of a plug-in is not among them, so none runs in a case. */
const OF_THE_PERSON = ['ragnarok:secret:', 'ragnarok:training:', 'ragnarok:tour:', 'ragnarok:build-id', 'ragnarok:config:'];

/** What the frame tells the window around it. */
export type FrameNews =
  | { what: 'ready' } | { what: 'failed'; text: string } | { what: 'refused'; text: string } | { what: 'page'; functionId: string | null } | { what: 'escape' };
export const FRAME_NEWS = 'ragnarok-case';
export function tellWindow(news: FrameNews): void {
  window.frameElement?.dispatchEvent(new CustomEvent<FrameNews>(FRAME_NEWS, { detail: news }));
}

/** Refuse what the page would do by itself, without a request that the server could refuse. Does nothing in the project. */
export function refuseInCase(why: string): void {
  if (!IN_CASE) return;
  const text = `This cannot be done in a case: ${why}. Nothing was changed.`;
  tellWindow({ what: 'refused', text });
  throw new Error(text);
}

/** Requests that write and are not answered yet: the window waits for them before it takes the edits over. */
const writing = new Set<Promise<unknown>>();
export async function allWritten(): Promise<void> {
  while (writing.size > 0) await Promise.allSettled(Array.from(writing));
}

/** Why the server did not take a write, while `taken` listens. */
let notTaken: string[] | null = null;
/** Do this work and wait for what it writes. Throws the reason of a write that was not taken, also where the page that sent it only shows it. */
export async function taken(work: () => Promise<unknown>): Promise<void> {
  const said: string[] = [];
  notTaken = said;
  try {
    await work();
    await allWritten();
  } finally { notTaken = null; }
  if (said.length > 0) throw new Error(said.join(' '));
}
/** Write what a page held that is being left. The window waits for it, and says where it was not taken. */
export function writeOnLeaving(work: () => Promise<unknown>): void {
  const held: Promise<unknown> = work().catch((e) => tellWindow({ what: 'refused', text: e instanceof Error ? e.message : String(e) })).finally(() => writing.delete(held));
  writing.add(held);
}
async function noteRefusal(said: string[], r: Response): Promise<void> {
  const body = (await r.clone().json().catch(() => null)) as { detail?: unknown } | null;
  said.push(typeof body?.detail === 'string' ? body.detail : `The server did not take an edit (HTTP ${r.status}).`);
}

export function caseFetch(send: typeof fetch): typeof fetch {
  return (input, init) => {
    const request = typeof input === 'object' && 'headers' in input ? input : null;
    const url = request?.url ?? String(input);
    if (!new URL(url, window.location.href).pathname.includes('/api/')) return send(input, init);
    const headers = new Headers(init?.headers ?? request?.headers);
    headers.set('X-Ragnarok-Session', PLACE_SESSION);
    const answer = send(input, { ...init, headers });
    const method = (init?.method ?? request?.method ?? 'GET').toUpperCase();
    if (method !== 'GET') {
      const said = notTaken;
      const held = answer.then((r) => (said && !r.ok ? noteRefusal(said, r) : undefined), (e) => { said?.push(String(e)); }).finally(() => writing.delete(held));
      writing.add(held);
    }
    void answer.then(async (r) => {
      if (r.status !== 409) return;
      const said = (await r.clone().json().catch(() => null)) as { detail?: unknown } | null;
      if (typeof said?.detail === 'string' && said.detail.includes(' a case')) tellWindow({ what: 'refused', text: said.detail });
    }, () => undefined);
    return answer;
  };
}

if (IN_CASE) {
  const kept = new MemoryStorage();
  try {
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const key = window.localStorage.key(i)!;
      if (OF_THE_PERSON.some((p) => key.startsWith(p))) kept.setItem(key, window.localStorage.getItem(key)!);
    }
  } catch { /* the browser has no store */ }
  const put = (name: string, value: unknown) => Object.defineProperty(window, name, { value, configurable: true });
  put('localStorage', kept);
  put('sessionStorage', new MemoryStorage());
  put('indexedDB', undefined);
  window.fetch = caseFetch(window.fetch.bind(window));
}
