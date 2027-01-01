/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { AdequacyCard } from './cards/AdequacyCard';
import { ConvergenceCard } from './cards/ConvergenceCard';
import { CorrelatedSamplingCard } from './cards/CorrelatedSamplingCard';
import { ElccCard } from './cards/ElccCard';
import { OutageMcCard } from './cards/OutageMcCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'adequacy',
    title: 'Resource adequacy (LOLE / EENS)',
    places: { run: { order: 80, shows: (r) => !!r.adequacy } },
    render: (p) => (
      p.results.adequacy
      ? <AdequacyCard data={p.results.adequacy} />
      : <Missing>No adequacy study (needs renewable generators with time-varying availability).</Missing>
    ),
  },
  {
    kind: 'outage-mc',
    title: 'Outage Monte Carlo (LOLE / EUE distribution)',
    places: { run: { order: 240, shows: (r) => !!r.outageMc?.enabled } },
    render: (p) => (
      p.results.outageMc?.enabled
      ? <OutageMcCard data={p.results.outageMc} />
      : <Missing>This run was not a thermal forced-outage Monte Carlo study.</Missing>
    ),
  },
  {
    kind: 'correlated-sampling',
    title: 'Correlated sampling (weather-driven stress)',
    places: { run: { order: 250, shows: (r) => !!r.correlatedSampling?.enabled } },
    render: (p) => (
      p.results.correlatedSampling?.enabled
      ? <CorrelatedSamplingCard data={p.results.correlatedSampling} />
      : <Missing>This run was not a correlated multi-driver Monte Carlo study.</Missing>
    ),
  },
  {
    kind: 'elcc',
    title: 'ELCC / capacity credit',
    places: { run: { order: 270, shows: (r) => !!r.elcc?.enabled } },
    render: (p) => (
      p.results.elcc?.enabled
      ? <ElccCard data={p.results.elcc} />
      : <Missing>This run was not an ELCC / capacity-credit study.</Missing>
    ),
  },
  {
    kind: 'convergence',
    title: 'Convergence sampling (batched Monte Carlo + maintenance)',
    places: { run: { order: 280, shows: (r) => !!r.convergenceSampling?.enabled } },
    render: (p) => (
      p.results.convergenceSampling?.enabled
      ? <ConvergenceCard data={p.results.convergenceSampling} />
      : <Missing>This run was not a convergence-controlled sampling study.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
