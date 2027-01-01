/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { MaintenanceCard } from './cards/MaintenanceCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'maintenance',
    title: 'Maintenance schedule (maintainable units)',
    totals: true,
    addable: { label: 'Maintenance schedule', order: 70, experimental: true },
    places: { run: { order: 50, shows: (r) => !!r.maintenance && r.maintenance.units.length > 0 } },
    render: (p) => (
      p.results.maintenance
      ? <MaintenanceCard data={p.results.maintenance} hoursInMaintenance={p.totals?.maintenance?.hoursInMaintenance ?? null} />
      : <Missing>No maintainable units in this run (set <code>maintainable</code> on a generator, link or process).</Missing>
    ),
  },
];
