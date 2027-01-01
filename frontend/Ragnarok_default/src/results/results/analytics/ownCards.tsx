/** The result cards of the dashboard itself: cost, capacity, prices and energy of a run. Each other function offers its own. */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { CapacityByPeriodCard } from './cards/CapacityByPeriodCard';
import { CapacityExpansionCard } from './cards/CapacityExpansionCard';
import { CarrierAnalysisCard } from './cards/CarrierAnalysisCard';
import { Co2ShadowCard } from './cards/Co2ShadowCard';
import { CommitmentCard } from './cards/CommitmentCard';
import { CostBreakdownCard } from './cards/CostBreakdownCard';
import { EnergyBalanceCard } from './cards/EnergyBalanceCard';
import { GeneratorEconomicsCard } from './cards/GeneratorEconomicsCard';
import { KpiStripCard } from './cards/KpiStripCard';
import { LoadAnalysisCard } from './cards/LoadAnalysisCard';
import { MeritOrderCard } from './cards/MeritOrderCard';
import { PathwayOverviewCard } from './cards/PathwayOverviewCard';
import { RampCard } from './cards/RampCard';
import { RawSheetsCard } from './cards/RawSheetsCard';
import { ServerDurationCurveCard } from './cards/ServerDurationCurveCard';
import { SetpointDualsCard } from './cards/SetpointDualsCard';
import { StatisticsCard } from './cards/StatisticsCard';
import { CompositesCard } from 'app/composites/cards/CompositesCard';
import { RetirementCard } from 'app/retirement/cards/RetirementCard';
import { dualSheetsOf } from './logic/dualViews';
import type { DurationCurveCardData } from './logic/dashboard/types';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'kpi-strip',
    title: 'KPIs',
    render: (p) => <KpiStripCard currencySymbol={p.currencySymbol} runName={p.runName} period={p.period} />,
  },
  {
    kind: 'duration-curve',
    title: (card) => ((card as DurationCurveCardData).source === 'price' ? 'Price duration curve' : 'Load duration curve'),
    render: (p) => (
      p.runName
      ? <ServerDurationCurveCard runName={p.runName} source={(p.card as DurationCurveCardData).source} currencySymbol={p.currencySymbol} period={p.period} />
      : <Missing>The duration curve needs a stored run.</Missing>
    ),
  },
  {
    kind: 'merit-order',
    title: 'Merit order (supply stack)',
    totals: true,
    render: (p) => (
      <MeritOrderCard
        entries={p.results.meritOrder ?? []}
        systemLoad={p.totals?.meritOrder?.systemPeakLoadMw ?? undefined}
        totalMw={p.totals?.meritOrder?.totalMw ?? null}
        marginalCostRange={p.totals?.meritOrder
          ? { min: p.totals.meritOrder.minMarginalCost, max: p.totals.meritOrder.maxMarginalCost }
          : null}
        currencySymbol={p.currencySymbol}
      />
    ),
  },
  {
    kind: 'co2-shadow',
    title: 'CO₂ shadow price',
    addable: { label: 'CO₂ shadow price', order: 50 },
    render: (p) => (
      <Co2ShadowCard
        currencySymbol={p.currencySymbol}
        shadow={p.results.co2Shadow ?? {
          found: false,
          constraint_name: null,
          shadow_price: 0,
          explicit_price: 0,
          cap_ktco2: null,
          status: 'none',
          note: 'No CO₂ shadow price for this run.',
        }}
      />
    ),
  },
  {
    kind: 'generator-economics',
    title: 'Asset economics (revenue & recovery)',
    places: { run: { order: 360, shows: (r) => !!r.generatorEconomics && (r.generatorEconomics.generators.length > 0 || r.generatorEconomics.storage.length > 0) } },
    render: (p) => (
      p.results.generatorEconomics
      ? <GeneratorEconomicsCard data={p.results.generatorEconomics} currencySymbol={p.currencySymbol} />
      : <Missing>No asset economics available for this run.</Missing>
    ),
  },
  {
    kind: 'statistics',
    title: 'PyPSA statistics (per-carrier metrics)',
    places: { run: { order: 370, shows: (r) => !!r.statistics && r.statistics.rows.length > 0 } },
    render: (p) => (
      p.results.statistics
      ? <StatisticsCard data={p.results.statistics} runName={p.runName} instanceId={p.card.id} />
      : <Missing>No statistics available for this run.</Missing>
    ),
  },
  {
    kind: 'raw-sheets',
    title: 'Imported raw sheets (unrecognised)',
    places: { run: { order: 30, shows: (r) => Object.keys(r.rawSheets ?? {}).length > 0 } },
    render: (p) => (
      p.results.rawSheets && Object.keys(p.results.rawSheets).length > 0
      ? <RawSheetsCard data={p.results.rawSheets} />
      : <Missing>No unrecognised sheets in this import.</Missing>
    ),
  },
  {
    kind: 'commitment',
    title: 'Unit commitment (starts & on/off)',
    places: { run: { order: 140, shows: (r) => !!r.commitment && r.commitment.generators.length > 0 } },
    render: (p) => (
      p.results.commitment
      ? <CommitmentCard data={p.results.commitment} />
      : <Missing>No committable units in this run.</Missing>
    ),
  },
  {
    kind: 'setpoint-duals',
    title: 'Ramp and set-point duals (shadow prices)',
    addable: { label: 'Ramp / set-point duals', order: 90 },
    places: { run: { order: 70, shows: (r) => dualSheetsOf(r).length > 0 } },
    render: (p) => <SetpointDualsCard results={p.results} runName={p.runName} period={p.period} currencySymbol={p.currencySymbol} />,
  },
  {
    kind: 'energy-balance',
    title: 'Energy balance (by carrier)',
    places: { run: { order: 450, shows: (r) => !!r.energyBalance && r.energyBalance.carriers.length > 0 } },
    render: (p) => (
      p.results.energyBalance
      ? <EnergyBalanceCard data={p.results.energyBalance} />
      : <Missing>This run is single-carrier — no sector-coupling balance.</Missing>
    ),
  },
  {
    kind: 'retirement',
    title: 'Economic retirement',
    places: { run: { order: 210, shows: (r) => !!r.retirement } },
    render: (p) => (
      p.results.retirement
      ? <RetirementCard data={p.results.retirement} currencySymbol={p.currencySymbol} />
      : <Missing>No unit could retire in this run.</Missing>
    ),
  },
  {
    kind: 'ramp',
    title: 'Ramp-rate limits (timestep-weighted)',
    places: { run: { order: 260, shows: (r) => !!r.ramp?.enabled } },
    render: (p) => (
      p.results.ramp?.enabled
      ? <RampCard data={p.results.ramp} />
      : <Missing>This run did not enforce ramp-rate limits.</Missing>
    ),
  },
  {
    kind: 'capacity-expansion',
    title: 'Capacity expansion',
    totals: true,
    places: { run: { order: 350, shows: (r) => (r.expansionResults?.length ?? 0) > 0 } },
    render: (p) => (
      p.results.expansionResults && p.results.expansionResults.length > 0
      ? <CapacityExpansionCard assets={p.results.expansionResults} currencySymbol={p.currencySymbol} totals={p.totals?.expansion ?? null} />
      : <Missing>No capacity expansion in this run.</Missing>
    ),
  },
  {
    kind: 'capacity-by-period',
    title: 'Capacity by period',
    places: { run: { order: 300, shows: (r) => !!r.pathway?.enabled } },
    render: (p) => (
      p.results.pathway?.enabled
      ? <CapacityByPeriodCard model={p.model} results={p.results} instanceId={p.card.id} />
      : <Missing>Pathway not enabled.</Missing>
    ),
  },
  {
    kind: 'pathway-overview',
    title: 'Pathway: all periods',
    places: { run: { order: 310, shows: (r) => !!r.pathway?.enabled, height: () => ({ height: 210 }) } },
    render: (p) => (
      p.results.pathway?.enabled
      ? <PathwayOverviewCard results={p.results} runName={p.runName} currencySymbol={p.currencySymbol} />
      : <Missing>Pathway not enabled.</Missing>
    ),
  },
  {
    kind: 'composites',
    title: 'Composites (output, starts, BESS cycles, H2 share, LCOH)',
    places: { run: { order: 330, shows: (_, model) => (model?.RAGNAROK_PLANTS?.length ?? 0) > 0,
      // Sized to its table (header, one line per composite, the note), not to the width.
      height: (_, model) => ({ height: Math.min(560, 130 + 34 * (model?.RAGNAROK_PLANTS?.length ?? 1)), autoHeight: false }),
    } },
    render: (p) => <CompositesCard runName={p.runName} period={p.period} currencySymbol={p.currencySymbol} />,
  },
  {
    kind: 'cost-breakdown',
    title: 'Cost breakdown',
    places: { run: { order: 340, shows: (r) => (r.costBreakdown ?? []).some((l) => l.value !== 0), height: (r) => ({ height: Math.min(560, 90 + 30 * ((r.costBreakdown ?? []).filter((l) => l.value !== 0).length + 1)), autoHeight: false }) } },
    render: (p) => <CostBreakdownCard results={p.results} currencySymbol={p.currencySymbol} />,
  },
  {
    kind: 'carrier-analysis',
    title: 'Carrier performance',
    places: { run: { order: 550 } },
    render: (p) => <CarrierAnalysisCard runName={p.runName} period={p.period} currencySymbol={p.currencySymbol} />,
  },
  {
    kind: 'load-analysis',
    title: 'Load analysis',
    addable: { label: 'Load analysis', order: 60 },
    render: (p) => <LoadAnalysisCard runName={p.runName} period={p.period} currencySymbol={p.currencySymbol} />,
  },
];
