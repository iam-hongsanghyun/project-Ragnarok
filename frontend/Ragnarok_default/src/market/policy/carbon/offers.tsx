/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import type { ModelSetting } from 'app/run_settings/logic/modelSettings';
import { readCarbonLibraryFromModel, writeCarbonLibraryToModel } from './carbon_pricing/logic/carbonLibrary';
import { EmissionsBreakdownCard } from './emissions/cards/EmissionsBreakdownCard';
import { PollutantsCard } from './emissions/cards/PollutantsCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'emissions-breakdown',
    title: 'Emissions by generator / carrier',
    totals: true,
    places: { run: { order: 160, shows: (r) => !!r.emissionsBreakdown && (r.emissionsBreakdown.byCarrier.length > 0 || r.emissionsBreakdown.byGenerator.length > 0) } },
    render: (p) => (
      p.results.emissionsBreakdown
      ? <EmissionsBreakdownCard data={p.results.emissionsBreakdown} totals={p.totals?.emissions ?? null} instanceId={p.card.id} />
      : <Missing>No emissions breakdown available.</Missing>
    ),
  },
  {
    kind: 'pollutants',
    title: 'SOx, NOx, dust and CO2: emissions, cost, limits',
    places: { run: { order: 190, shows: (r) => !!r.pollutants } },
    render: (p) => (
      p.results.pollutants
      ? <PollutantsCard data={p.results.pollutants} currencySymbol={p.currencySymbol} instanceId={p.card.id} />
      : <Missing>This run has no pollutant rules (Market &amp; Policy, SOx, NOx and dust).</Missing>
    ),
  },
];

export const modelSettings: readonly ModelSetting[] = [{ key: 'carbonLibrary', read: readCarbonLibraryFromModel, write: writeCarbonLibraryToModel }];
