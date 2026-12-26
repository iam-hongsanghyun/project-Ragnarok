/**
 * Start → end times and duration of a run, for History and Queue rows.
 *
 * Renders `14:02:07 → 14:09:19` plus a `7m 12s` chip. While a run is still going
 * (`live`, no end time) it shows `started 14:02:07` and a ticking `running 3m 10s`. Renders
 * nothing when there is no start time (queued runs, imports, older runs).
 */
import React, { useEffect, useState } from 'react';
import { formatClock, formatDuration, formatTimeRange, secondsBetween } from 'app/utils/formatDuration';
import { formatInstant } from 'app/utils/helpers';

interface RunTimingProps {
  startedAt?: string | null;
  finishedAt?: string | null;
  /** Duration from the backend; computed from the two times when absent. */
  durationSeconds?: number | null;
  /** The run is in progress: tick the elapsed time every second. */
  live?: boolean;
}

export function RunTiming({ startedAt, finishedAt, durationSeconds, live = false }: RunTimingProps) {
  const ticking = live && !!startedAt && !finishedAt;
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return undefined;
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [ticking]);

  const start = formatClock(startedAt);
  if (!start) return null;
  const range = finishedAt ? formatTimeRange(startedAt as string, finishedAt) : null;
  const seconds = finishedAt
    ? durationSeconds ?? secondsBetween(startedAt, finishedAt)
    : ticking ? secondsBetween(startedAt, null, nowMs) : null;
  const duration = formatDuration(seconds);

  const title = [
    `Started ${formatInstant(startedAt)}`,
    finishedAt ? `Finished ${formatInstant(finishedAt)}` : null,
    duration ? `${finishedAt ? 'Took' : 'Running for'} ${duration}` : null,
  ].filter(Boolean).join('\n');

  // `→` marks a time range here (start → end), the one use the UI rules allow.
  return (
    <span className="history-row-timing" title={title}>
      <span className="history-row-time">{range ?? `started ${start}`}</span>
      {duration && (
        <span className="history-row-chip">{finishedAt ? duration : `running ${duration}`}</span>
      )}
    </span>
  );
}
