/** P2XRunResults — the Power-to-X part of the composite results of a run: levelised cost and RFNBO compliance, when the model has a P2X chain. */
import React from 'react';
import type { CompositeRunResultsProps } from 'app/composites/CompositesView';
import { P2XResultsPanel } from './P2XResultsPanel';
import './p2x.css';

export function P2XRunResults({ model, runs, run }: CompositeRunResultsProps) {
  if ((model.RAGNAROK_P2X?.length ?? 0) === 0) return null;
  return (
    <section className="cmp-section">
      <h3>Power-to-X: levelised cost and RFNBO compliance</h3>
      <P2XResultsPanel runs={runs} run={run} />
    </section>
  );
}
