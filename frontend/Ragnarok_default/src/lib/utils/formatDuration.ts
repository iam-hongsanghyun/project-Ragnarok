/**
 * Formatting for run timing in History and Queue: wall-clock start/end times
 * and the time a solve took.
 */

/** Seconds → a compact duration: `42s`, `7m 12s`, `1h 05m`, `2d 3h`. */
export function formatDuration(seconds: number | null | undefined): string | null {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return null;
  const s = Math.round(seconds);
  if (s < 60) return `${s}s`;
  const mins = Math.floor(s / 60);
  if (mins < 60) return `${mins}m ${String(s % 60).padStart(2, '0')}s`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ${String(mins % 60).padStart(2, '0')}m`;
  return `${Math.floor(hrs / 24)}d ${hrs % 24}h`;
}

/** Seconds between two ISO timestamps (`end` defaults to now), or null when unusable. */
export function secondsBetween(startIso: string | null | undefined, endIso?: string | null, nowMs: number = Date.now()): number | null {
  if (!startIso) return null;
  const start = new Date(startIso).getTime();
  const end = endIso ? new Date(endIso).getTime() : nowMs;
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
  return (end - start) / 1000;
}

/**
 * An ISO timestamp as a local wall-clock time: `14:02:07` when it falls on the
 * same day as `now`, otherwise `Nov 28, 14:02` (the date matters once it's older).
 */
export function formatClock(iso: string | null | undefined, now: Date = new Date()): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (!Number.isFinite(d.getTime())) return null;
  const sameDay =
    d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  return sameDay
    ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
    : d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
}

/**
 * A start → end range that names each date once: `14:02:07 → 14:09:19` today,
 * `Nov 26, 13:16 → 14:20` within one earlier day, and `Nov 27, 11:02 → Nov 29, 12:07`
 * across days. Seconds appear only for runs that started today.
 */
export function formatTimeRange(startIso: string, endIso: string, now: Date = new Date()): string | null {
  const start = formatClock(startIso, now);
  const s = new Date(startIso);
  const e = new Date(endIso);
  if (!start || !Number.isFinite(e.getTime())) return start;
  const startToday =
    s.getFullYear() === now.getFullYear() && s.getMonth() === now.getMonth() && s.getDate() === now.getDate();
  const endSameDayAsStart =
    e.getFullYear() === s.getFullYear() && e.getMonth() === s.getMonth() && e.getDate() === s.getDate();
  const end = endSameDayAsStart
    ? e.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', ...(startToday ? { second: '2-digit' } : {}), hour12: false })
    : e.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
  return `${start} → ${end}`;
}
