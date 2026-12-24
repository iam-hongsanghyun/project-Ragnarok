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
  /** The operation in one line. */
  text: string;
  time: string;
  actor: string;
  /** The tool that applied it. */
  source: string;
  series: boolean;
  /** The rows it acts on; of a series: the means. */
  cells: { name: string; original: LogValue; value: LogValue }[];
  /** Rows whose value was changed afterwards outside the log; it is their new original. */
  typed: string[];
  /** Rows that are not in the model any more. */
  gone: string[];
  /** Hours of a series that were changed afterwards, by asset. */
  typedHours: Record<string, number>;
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

/** The entries of one part, or those on one sheet and column, the oldest first. */
export const getLog = async (of: { function?: LogPart; sheet?: string; column?: string }): Promise<LogEntry[]> => (
  (await call<{ entries: LogEntry[] }>(`?${new URLSearchParams({ session_id: DEFAULT_SESSION_ID, ...of })}`)).entries
);

export interface LogChange {
  removed: number[];
  /** Cells with another value than before. */
  changed: number;
  entries: LogEntry[];
}

export const removeEntry = (part: LogPart, entry: number) => call<LogChange>('/remove', { function: part, entry });

/** Take out every entry of the part after `entry`; `null`: all of them, back to the original. */
export const goBack = (part: LogPart, entry: number | null) => call<LogChange>('/back', { function: part, entry });
