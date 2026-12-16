/**
 * The session's change stream, as plain data.
 *
 * Ragnarok holds the static workbook in browser memory and mirrors it to the
 * server session; temporal sheets are read from the server on demand. That was
 * fine while the user was the only author. Once an agent (Bifrost, MCP) writes to
 * the same session the two halves disagree in a way that looks like data loss:
 * the agent builds five buses, the server session HAS five buses, the temporal
 * sheets appear because those are fetched live — and the Bus grid reads 0 rows,
 * because nothing ever told the browser to re-read the static model.
 *
 * The journal publishes `session.version` with the ACTOR that caused it, so the
 * rule is: react when the change was not ours. That avoids the two traps a naive
 * "reload on every bump" would hit — a feedback loop against our own saves, and
 * discarding the user's in-progress edits each time they mirror them.
 *
 * No React here: `src/lib` is the pure-logic layer. The hook lives in
 * `shared/hooks/useSessionSync`.
 */
import { API_BASE } from 'lib/constants';
import { DEFAULT_SESSION_ID } from 'lib/api/session';

export interface SessionVersionEvent {
  sessionId: string;
  version: number;
  actor?: string;
  kind?: string;
  summary?: string;
  /** Another project took the place of the one that was loaded (an import, not an edit). */
  projectChanged?: boolean;
  sheets?: { name?: string; kind?: string }[];
}

/**
 * Subscribe to changes made by someone OTHER than this browser.
 * Returns an unsubscribe; a no-op when EventSource is unavailable.
 */
// One EventSource per session, shared by every subscriber: each open stream holds one of the
// browser's few connections to the origin, and a second stream can starve the page's own requests.
const shared = new Map<string, { source: EventSource; users: number }>();

function acquire(sessionId: string): EventSource | null {
  const entry = shared.get(sessionId);
  if (entry) {
    entry.users += 1;
    return entry.source;
  }
  try {
    const source = new EventSource(`${API_BASE}/api/events?session_id=${encodeURIComponent(sessionId)}`);
    shared.set(sessionId, { source, users: 1 });
    return source;
  } catch {
    return null; // no SSE (blocked, or an old browser): the app still works
  }
}

function release(sessionId: string): void {
  const entry = shared.get(sessionId);
  if (!entry) return;
  entry.users -= 1;
  if (entry.users <= 0) {
    entry.source.close();
    shared.delete(sessionId);
  }
}

/**
 * Subscribe to changes made by someone OTHER than this browser.
 * Returns an unsubscribe; a no-op when EventSource is unavailable.
 */
export function subscribeForeignSessionChanges(
  onForeignChange: (event: SessionVersionEvent) => void,
  sessionId: string = DEFAULT_SESSION_ID,
): () => void {
  const source = acquire(sessionId);
  if (!source) return () => undefined;
  const onVersion = (event: MessageEvent) => {
    let data: SessionVersionEvent;
    try {
      data = JSON.parse(event.data) as SessionVersionEvent;
    } catch {
      return;  // a malformed frame must not kill the stream
    }
    // 'user' is this browser mirroring its own edits. Reacting would fight the
    // user's typing and loop against our own writes.
    if (!data || data.actor === 'user') return;
    onForeignChange(data);
  };
  source.addEventListener('session.version', onVersion as EventListener);
  return () => {
    source.removeEventListener('session.version', onVersion as EventListener);
    release(sessionId);
  };
}

/**
 * Subscribe to the project's settings being changed by someone other than this browser (an agent's
 * `set_app_state`). Returns an unsubscribe; a no-op when EventSource is unavailable.
 */
export function subscribeAppStateChanges(
  onChange: () => void,
  sessionId: string = DEFAULT_SESSION_ID,
): () => void {
  const source = acquire(sessionId);
  if (!source) return () => undefined;
  const handler = () => onChange();
  source.addEventListener('session.appState', handler);
  return () => {
    source.removeEventListener('session.appState', handler);
    release(sessionId);
  };
}

/**
 * Something on the server other than this session's model or settings changed: installed tab modules,
 * plugins, runs and the queue, a module's datasets, or another session's model (`area: 'sessions'`).
 * The backend publishes one `server.changed` after every successful write, whoever made it
 * (`backend/app/change_events.py`), so an open screen re-reads instead of waiting for a reload.
 */
export interface ServerChangedEvent {
  area: string;
  path?: string;
  method?: string;
  actor?: string;
  /** For `area: 'sessions'`: the session whose model changed. */
  sessionId?: string;
  summary?: string;
  kind?: string;
}

/** The window event every view can listen to (`useServerChange`); App re-broadcasts the stream on it. */
export const SERVER_CHANGED_EVENT = 'ragnarok:server-changed';

/** Subscribe to `server.changed`. Returns an unsubscribe; a no-op when EventSource is unavailable. */
export function subscribeServerChanges(
  onChange: (event: ServerChangedEvent) => void,
  sessionId: string = DEFAULT_SESSION_ID,
): () => void {
  const source = acquire(sessionId);
  if (!source) return () => undefined;
  const handler = (event: MessageEvent) => {
    let data: ServerChangedEvent;
    try {
      data = JSON.parse(event.data) as ServerChangedEvent;
    } catch {
      return;
    }
    if (data && typeof data.area === 'string') onChange(data);
  };
  source.addEventListener('server.changed', handler as EventListener);
  return () => {
    source.removeEventListener('server.changed', handler as EventListener);
    release(sessionId);
  };
}
