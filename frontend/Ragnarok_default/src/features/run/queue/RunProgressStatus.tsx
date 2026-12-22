/**
 * Live progress of a running solve in a Queue row: the phase, what the solver last reported, and a bar where a
 * fraction means something (interior point: accuracy reached; rolling horizon: windows done). Simplex and MILP
 * get no bar, because neither says how much is left.
 */
import React from 'react';
import { RunProgress } from 'lib/types';
import { formatApprox, partLabel, progressDetail, progressLabel, progressPercent } from 'lib/utils/runProgress';

export function RunProgressStatus({ progress }: { progress: RunProgress }) {
  const detail = progressDetail(progress);
  const percent = progressPercent(progress);
  const left = formatApprox(progress.remainingSeconds);
  if (progress.parts) {
    return (
      <span className="history-row-timing">
        <span className="history-row-chip history-row-chip--tag">{progressLabel(progress)}</span>
        {progress.parts.map((p) => <span key={p.name} className="history-row-time">{partLabel(p)}</span>)}
      </span>
    );
  }
  const windows = (progress.solveCount ?? 0) > 1;
  const title = percent == null
    ? undefined
    : windows
      ? `${percent}% of the windows solved`
      : `${percent}% of the accuracy the solver stops at. This is not a share of the time: late iterations can be slower.`;
  return (
    <span className="history-row-timing" title={title}>
      <span className="history-row-chip history-row-chip--tag">{progressLabel(progress)}</span>
      {percent != null && (
        <span
          className="run-progress-bar"
          role="progressbar"
          aria-label={windows ? 'Windows solved' : 'Solver accuracy reached'}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
        >
          <span className="run-progress-fill" style={{ width: `${percent}%` }} />
        </span>
      )}
      {detail && <span className="history-row-time">{detail}</span>}
      {left && <span className="history-row-time">about {left} left</span>}
    </span>
  );
}
