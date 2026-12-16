/**
 * Wording for a running solve's progress and for the duration of similar past runs (Queue rows).
 */
import { RunEstimate, RunProgress } from 'lib/types';

const PHASE_LABELS: Record<RunProgress['phase'], string> = {
  building: 'Building model',
  solving: 'Solving',
  crossover: 'Crossover',
  results: 'Storing results',
};

/** Seconds → a rounded duration for an approximation: `40s`, `12m`, `1h 05m`, `2d 3h`. */
export function formatApprox(seconds: number | null | undefined): string | null {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return null;
  if (seconds < 57.5) return `${Math.max(5, Math.round(seconds / 5) * 5)}s`;
  const mins = Math.max(1, Math.round(seconds / 60));
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ${String(mins % 60).padStart(2, '0')}m`;
  return `${Math.floor(hrs / 24)}d ${hrs % 24}h`;
}

/** The phase of a running solve, with its window for a rolling horizon and its stage in a chain: `ST: Solving window 8 of 53`. */
export function progressLabel(progress: RunProgress): string {
  if (progress.parts) {
    const over = progress.parts.filter((p) => p.status === 'done' || p.status === 'error').length;
    return `Periods: ${over} of ${progress.parts.length} finished`;
  }
  return progress.part ? `${progress.part}: ${phaseLabel(progress)}` : phaseLabel(progress);
}

/** One investment period of a chain whose periods are solved side by side: `2040: waiting`, `MT 2030: Solving`. */
export function partLabel(part: NonNullable<RunProgress['parts']>[number]): string {
  if (part.status === 'running') return part.progress ? progressLabel(part.progress) : `${part.name}: starting`;
  return `${part.name}: ${part.status === 'error' ? 'failed' : part.status}`;
}

function phaseLabel(progress: RunProgress): string {
  const label = PHASE_LABELS[progress.phase] ?? progress.phase;
  const { solveIndex, solveCount, phase } = progress;
  if (phase === 'results') return label;
  if (solveCount != null && solveCount > 1) {
    // While a model is being built, the window named is the one being built, not the one just solved.
    const current = Math.min(solveCount, (solveIndex ?? 0) + (phase === 'building' ? 1 : 0));
    return phase === 'crossover' || phase === 'building'
      ? `${label}, window ${current} of ${solveCount}`
      : `${label} window ${current} of ${solveCount}`;
  }
  return solveIndex != null && solveIndex > 1 ? `${label} (solve ${solveIndex})` : label;
}

/** What the solver last reported, or null when it reported nothing (PDLP, another solver, not solving). */
export function progressDetail(progress: RunProgress): string | null {
  if (progress.phase !== 'solving') return null;
  switch (progress.method) {
    case 'presolve':
      return 'presolve';
    case 'ipm':
      return `iteration ${progress.iteration ?? 0}, error ${(progress.error ?? 0).toExponential(1)}`;
    case 'simplex':
      return `simplex iteration ${(progress.iteration ?? 0).toLocaleString('en-US')}`;
    case 'mip':
      return progress.gap == null ? 'no integer solution yet' : `gap ${(progress.gap * 100).toFixed(2)}%`;
    default:
      return null;
  }
}

/** Percent for the bar, or null when the solve has no meaningful fraction (simplex, MILP, PDLP). */
export function progressPercent(progress: RunProgress): number | null {
  const f = progress.fraction;
  if (f == null || !Number.isFinite(f)) return null;
  return Math.round(Math.min(1, Math.max(0, f)) * 100);
}

/** `similar runs took about 12m`, with the spread for the tooltip; null without comparable runs. */
export function estimateText(estimate: RunEstimate | null | undefined): { text: string; title: string } | null {
  const about = formatApprox(estimate?.seconds);
  if (!estimate || !about) return null;
  const runs = `${estimate.runs} run${estimate.runs === 1 ? '' : 's'}`;
  const low = formatApprox(estimate.lowSeconds);
  const high = formatApprox(estimate.highSeconds);
  const spread = low === high ? about : `${low} to ${high}`;
  return {
    text: `similar runs took about ${about}`,
    title: `From ${runs} in History with the same solver and run modes and about the same size (${spread}). An approximation, not a limit.`,
  };
}
