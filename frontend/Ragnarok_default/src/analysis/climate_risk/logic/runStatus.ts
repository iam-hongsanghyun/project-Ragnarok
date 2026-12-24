/**
 * Physical Risk: what a run without numbers means.
 *
 * CLIMADA is the only source of numbers. A run it cannot do ends as `error`
 * with the reason, and a peril it failed on has no `aaiAgg`: unknown damage,
 * never zero.
 */
import { PhysicalRunResult } from './types';

/** False when CLIMADA failed on this peril, so it has no numbers. */
export function isModelled(result: PhysicalRunResult): boolean {
  return result.aaiAgg != null;
}

/** The reason on a peril that was not modelled, without the engine's `failed: ` marker. */
export function notModelledReason(result: PhysicalRunResult): string {
  return (result.detail ?? 'the run gave no reason').replace(/^failed: /, '');
}

/** Run kinds as the report names them (`errors` / `results` keys). */
export type ReportKind = 'physical' | 'uncertainty' | 'costBenefit' | 'supplyChain' | 'calibration' | 'forecast';

const REPORT_KIND: Record<string, ReportKind> = {
  physical: 'physical',
  uncertainty: 'uncertainty',
  'cost-benefit': 'costBenefit',
  'supply-chain': 'supplyChain',
  calibration: 'calibration',
  forecast: 'forecast',
};

const listeners = new Set<(kind: ReportKind) => void>();

/** Tell the view a new run of `kind` replaces the saved one. */
export function notifyRunSubmitted(kind: string): void {
  const key = REPORT_KIND[kind];
  if (key) listeners.forEach((fn) => fn(key));
}

/** Listen for submitted runs; returns the unsubscribe function. */
export function onRunSubmitted(fn: (kind: ReportKind) => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}
