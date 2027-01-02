/**
 * A POST with a JSON body, and the reader of its answer: a refused request throws with the reason the server gives.
 * A body that names no session gets that of the place: without one the server would take its default.
 */
import { API_BASE } from 'app/constants';
import { PLACE_SESSION } from 'app/place/session';

export async function postJson<T>(path: string, body: object): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId: PLACE_SESSION, ...body }),
  });
  return readJson<T>(resp);
}

export async function readJson<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(`${resp.status}: ${detail}`);
  }
  return resp.json() as Promise<T>;
}

/** The reason the server gives for a refused request, or `fallback` when it gives none. */
export async function refusalText(resp: Response, fallback: string): Promise<string> {
  let detail: unknown = '';
  try { detail = (await resp.json()).detail; } catch { /* non-JSON body */ }
  return typeof detail === 'string' && detail ? detail : fallback;
}

/** As `postJson`, with the server's reason alone as the message, or `fallback` when it gives none. */
export async function postOr<T>(path: string, body: Record<string, unknown>, fallback: string): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: PLACE_SESSION, ...body }),
  });
  if (!resp.ok) throw new Error(await refusalText(resp, `${fallback} (HTTP ${resp.status})`));
  return resp.json() as Promise<T>;
}
