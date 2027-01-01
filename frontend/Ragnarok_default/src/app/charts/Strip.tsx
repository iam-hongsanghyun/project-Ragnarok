/** When a unit is in a state, as one filled strip over the snapshots of a run. */
import React from 'react';
import type { CommitmentSegment } from 'app/types';

/** Start index and length of every in-maintenance run. */
export function maintenanceSpans(segments: CommitmentSegment[]): Array<{ start: number; length: number }> {
  const out: Array<{ start: number; length: number }> = [];
  let at = 0;
  for (const s of segments) {
    if (s.on) out.push({ start: at, length: s.length });
    at += s.length;
  }
  return out;
}

/** Number of snapshots a run-length encoding covers. */
export function segmentTotal(segments: CommitmentSegment[]): number {
  return segments.reduce((a, s) => a + s.length, 0);
}

export function Strip({ segments, total, label }: { segments: CommitmentSegment[]; total: number; label: string }) {
  const W = 360, H = 16;
  const spans = maintenanceSpans(segments);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} preserveAspectRatio="none" style={{ display: 'block', minWidth: 160 }} role="img" aria-label={label}>
      <rect x={0} y={0} width={W} height={H} fill="var(--border,#e5e7eb)" fillOpacity={0.35} />
      {spans.map((s) => (
        <rect key={s.start} x={(s.start / (total || 1)) * W} y={0} width={Math.max((s.length / (total || 1)) * W, 1)} height={H} fill="var(--accent,#b45309)">
          <title>{`Snapshots ${s.start} to ${s.start + s.length - 1} (${s.length})`}</title>
        </rect>
      ))}
    </svg>
  );
}
