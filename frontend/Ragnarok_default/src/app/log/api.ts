/** The log of what is applied to the model (backend/app/log, `/api/function-log`). It reads the SESSION: push the working model first. */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';

export type LogPart = 'model' | 'network' | 'generation' | 'renewables' | 'storage' | 'demand' | 'policy';
export type LogValue = string | number | boolean | null;

export interface LogEntry {
  /** Its number, in order of time. */
  id: number;
  function: LogPart;
  kind: string;
  sheet: string;
  /** Blank for a time series sheet. */
  column: string;
  /** What the user entered. */
  parameters?: Record<string, unknown>;
  /** The operation in one line. */
  text: string;
  time: string;
  actor: string;
  /** The tool that applied it. */
  source: string;
  /** Follows other values and goes with them; it cannot be removed. */
  automatic?: boolean;
  series: boolean;
  /** The rows it acts on; of a series: the means. A snapshot is named by its place; `label` is its time. */
  cells: { name: string; label?: string; original: LogValue; value: LogValue }[];
  /** Rows whose value was changed afterwards outside the log; it counts as their original from then on. */
  typed: string[];
  /** The original of before of these rows, and of those in `typedHours`. */
  earlier: Record<string, LogValue>;
  /** Rows that are not in the model any more. */
  gone: string[];
  /** Hours of a series that were changed afterwards, by asset. */
  typedHours: Record<string, number>;
}

/** A value typed over an original. It can be taken back: the original of before then counts again. */
export interface TypedValue {
  function: LogPart;
  sheet: string;
  column: string;
  name: string;
  label?: string;
  series: boolean;
  /** How many values of a series. */
  hours: number;
  /** The original of before, and the typed value; of a series: the means. */
  original: LogValue;
  value: LogValue;
}

/** What a part shows: its entries, the oldest first, and the values typed over its originals. */
export interface LogOf {
  entries: LogEntry[];
  typed: TypedValue[];
}

async function call<T>(path: string, body?: Record<string, unknown>): Promise<T> {
  const resp = await fetch(`${API_BASE}/api/function-log${path}`, body && {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessionId: DEFAULT_SESSION_ID, ...body }),
  });
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try { detail = (await resp.json())?.detail ?? detail; } catch { /* non-JSON */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<T>;
}

/** The log of one part, or what is on one sheet and column. */
export const getLog = (of: { function?: LogPart; sheet?: string; column?: string }) => (
  call<LogOf>(`?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, ...of })}`)
);

export interface LogChange extends LogOf {
  removed: number[];
  /** Cells with another value than before. */
  changed: number;
}

export const removeEntry = (part: LogPart, entry: number) => call<LogChange>('/remove', { function: part, entry });

export const takeBack = (part: LogPart, { sheet, column, name }: TypedValue) => call<LogChange>('/typed/remove', { function: part, sheet, column, name });

/** One state of a part: what it is after one change. */
export interface LogPoint {
  id: number;
  /** The point it was made from; 0: the start. */
  parent: number;
  branch: number;
  kind: string;
  /** What was done. */
  text: string;
  time: string;
  actor: string;
  source: string;
  /** It leads to the present point. */
  acts: boolean;
}

export interface LogBranch { id: number; name: string; /** The point it leaves from. */ start: number; /** Its last point. */ tip: number }

export interface LogTree {
  id: LogPart;
  label: string;
  /** The present point; 0: the start, before the first point. */
  here: number;
  branches: LogBranch[];
  /** The oldest first. */
  points: LogPoint[];
}

/** One line of what a point did. */
export interface LogDid {
  what: string;
  text?: string;
  state?: string;
  sheet: string;
  column?: string;
  name?: string;
  names?: string[];
  /** Changed values of a series. */
  values?: number;
  before?: LogValue;
  after?: LogValue;
}

export const getTree = (part: LogPart) => call<{ parts: LogTree[] }>(`/tree?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, function: part })}`).then((r) => r.parts[0]);

export const getPoint = (part: LogPart, point: number) => (
  call<{ did: LogDid[] }>(`/tree/point?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, function: part, point: String(point) })}`).then((r) => r.did)
);

/** Bring a part to a point, or to the last point of a branch. The other parts stay where they are. */
export const goTo = (part: LogPart, to: { point: number } | { branch: number }) => call<{ changed: number; absent: string[]; tree: { parts: LogTree[] } }>('/tree/go', { places: [{ function: part, ...to }] });

export const nameBranch = (part: LogPart, branch: number, name: string) => call<{ parts: LogTree[] }>('/tree/name', { function: part, branch, name }).then((r) => r.parts[0]);

/** Take out every entry of the part after `entry`; `null`: all of them, back to the original. */
export const goBack = (part: LogPart, entry: number | null) => call<LogChange>('/back', { function: part, entry });
