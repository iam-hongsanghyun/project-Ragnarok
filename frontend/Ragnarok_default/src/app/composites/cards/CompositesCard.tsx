/**
 * CompositesCard — one row per composite asset (BESS, CCGT / OCGT, gas + H2 co-firing, P2X chain, hydro cascade) of a stored run.
 *
 * Everything is served by `GET /api/build/plant/results/{run}` (a server-side groupby over the `plant` column); the browser only
 * formats it: output and capacity factor, starts by tier and the start cost, BESS equivalent cycles, H2 share and avoided CO2 for
 * co-firing, LCOH / product cost for a P2X chain, a second table with the water balance of every dam of a hydro cascade, and for a plant with
 * operating configurations the time, output, fuel and cost of each configuration and transition, with a strip of the configuration of every snapshot. A value that does not apply to a composite is a dash.
 */
import React from 'react';
import { fetchPlantResults, type ConfigurationsResult, type DamResult, type PlantResult } from 'app/composites/api';
import { useAsync } from 'app/hooks/useAsync';

interface Props {
  runName?: string | null;
  period?: number | null;
  currencySymbol: string;
  /** Only the plants of this part of the power system. */
  part?: string;
}

const num = (v: number | undefined | null, digits = 1): string =>
  v === undefined || v === null || !Number.isFinite(v) ? '—' : (Number(v.toFixed(digits)) + 0).toLocaleString(undefined, { maximumFractionDigits: digits });
const pct = (v: number | undefined | null): string => (v === undefined || v === null || !Number.isFinite(v) ? '—' : `${(v * 100).toLocaleString(undefined, { maximumFractionDigits: 1 })} %`);

/** "hot 3, warm 1, cold 0 (cost 12,000)" for a plant with start tiers; a plain count when no tier costs are set. */
function startsText(p: PlantResult): string {
  if (p.startCosts) {
    const tiers = Object.entries(p.startCosts.starts).map(([k, n]) => `${k} ${n}`).join(', ');
    return `${tiers}; cost ${num(p.startCosts.startCost, 0)}`;
  }
  return p.starts !== undefined ? num(p.starts, 0) : '—';
}

function fuelText(p: PlantResult): string {
  if (!p.fuel || !p.cofiring) return '—';                 // a plain CCGT / OCGT burns gas only: nothing to blend or avoid
  return `H2 ${pct(p.fuel.h2EnergyShare)} of fuel; avoided ${num(p.emissions?.avoidedT, 0)} tCO2 (${pct(p.emissions?.avoidedShare)})`;
}

function productText(p: PlantResult): string {
  if (!p.p2x) return '—';
  const parts = [p.p2x.lcohPerKg === null ? 'LCOH: a cost is missing' : `LCOH ${num(p.p2x.lcohPerKg, 2)} per kg H2`];
  for (const [prod, v] of Object.entries(p.p2x.products)) parts.push(v.costPerTonne === null ? `${prod}: a cost is missing` : `${prod} ${num(v.costPerTonne, 0)} per t`);
  return parts.join('; ');
}

/** The water balance of a cascade, one row per dam: inflow + arrivals = turbined + spilled + change in storage. */
function DamTable({ plantId, dams, currency }: { plantId: string; dams: DamResult[]; currency: string }) {
  return (
    <>
      <table className="sg-table" aria-label={`Dams of ${plantId}`}>
        <thead>
          <tr>
            <th>Dam of {plantId}</th><th>Flows to</th><th className="sg-table__num">Output (MWh)</th>
            <th className="sg-table__num">Inflow (m3)</th><th className="sg-table__num">From upstream (m3)</th><th className="sg-table__num">Turbined (m3)</th><th className="sg-table__num">Spilled (m3)</th>
            <th className="sg-table__num">Volume at start (m3)</th><th className="sg-table__num">Volume at end (m3)</th><th className="sg-table__num">Release, min to max (m3/s)</th>
            <th className="sg-table__num">Water value ({currency}/m3)</th>
          </tr>
        </thead>
        <tbody>
          {dams.map((d) => (
            <tr key={d.name}>
              <td>{d.name}</td><td>{d.downstream ?? 'outlet'}</td><td className="sg-table__num">{num(d.generationMwh, 0)}</td>
              <td className="sg-table__num">{num(d.inflowM3, 0)}</td><td className="sg-table__num">{num(d.arrivalsM3, 0)}</td><td className="sg-table__num">{num(d.turbinedM3, 0)}</td><td className="sg-table__num">{num(d.spilledM3, 0)}</td>
              <td className="sg-table__num">{num(d.startVolumeM3, 0)}</td><td className="sg-table__num">{num(d.endVolumeM3, 0)}</td><td className="sg-table__num">{num(d.minReleaseM3s)} to {num(d.maxReleaseM3s)}</td>
              <td className="sg-table__num">{num(d.waterValuePerM3, 4)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="result-table-card__note">Inflow + water from upstream = turbined + spilled + change in volume. The water value is the average worth of one more m3 at the dam (the shadow price of its water balance).</p>
    </>
  );
}

/** Which configuration the plant was in, snapshot by snapshot: one lane per state, one bar per stretch of time in it. */
function ConfigurationStrip({ plantId, series, lanes }: { plantId: string; series: NonNullable<ConfigurationsResult['series']>; lanes: string[] }) {
  const { configuration: state, snapshots } = series;
  const bars: Array<{ lane: number; from: number; to: number }> = [];
  state.forEach((s, i) => {
    const lane = lanes.indexOf(s);
    const last = bars[bars.length - 1];
    if (last && last.lane === lane) last.to = i + 1;
    else bars.push({ lane, from: i, to: i + 1 });
  });
  return (
    <div className="cmp-strip" role="img" aria-label={`Configuration of ${plantId} in every snapshot, from ${snapshots[0]} to ${snapshots[snapshots.length - 1]}`}>
      <div className="cmp-strip__lanes">{lanes.map((l) => <span key={l}>{l}</span>)}</div>
      <svg className="cmp-strip__plot" viewBox={`0 0 ${state.length} ${lanes.length}`} preserveAspectRatio="none" style={{ height: `${lanes.length * 20}px` }}>
        {bars.filter((b) => b.lane >= 0).map((b) => (
          <rect key={b.from} x={b.from} y={b.lane + 0.15} width={b.to - b.from} height={0.7}><title>{`${lanes[b.lane]}: ${snapshots[b.from]} to ${snapshots[b.to - 1]} (${b.to - b.from} snapshots)`}</title></rect>
        ))}
      </svg>
    </div>
  );
}

/** What a plant did in each of its operating configurations and transitions. The rows add up to the plant. */
function ConfigurationTable({ plantId, found, currency }: { plantId: string; found: ConfigurationsResult; currency: string }) {
  if (!found.used) return <p className="result-table-card__note">{plantId}: {found.note}</p>;
  const ways = found.transitions.map((t) => ({ ...t, name: `${t.from} → ${t.to}`, lane: `${t.from} -> ${t.to}` }));
  const states = new Set(found.series?.configuration ?? []);
  const lanes = [...found.byConfiguration.map((c) => c.name), ...ways.filter((t) => states.has(t.lane)).map((t) => t.lane), 'off'];
  const cells = (r: { hours: number; generationMwh: number; fuelMwhTh: number; meanEfficiency: number | null; variableOmCost: number }) => (
    <><td className="sg-table__num">{num(r.hours, 1)}</td><td className="sg-table__num">{num(r.generationMwh, 0)}</td><td className="sg-table__num">{num(r.fuelMwhTh, 0)}</td>
      <td className="sg-table__num">{pct(r.meanEfficiency)}</td><td className="sg-table__num">{num(r.variableOmCost, 0)}</td></>
  );
  return (
    <>
      <table className="sg-table" aria-label={`Configurations of ${plantId}`}>
        <thead>
          <tr>
            <th>Configuration of {plantId}</th><th className="sg-table__num">Times entered</th><th className="sg-table__num">Hours</th><th className="sg-table__num">Output (MWh)</th>
            <th className="sg-table__num">Fuel (MWh_th)</th><th className="sg-table__num">Mean efficiency</th><th className="sg-table__num">Variable O&amp;M ({currency})</th><th className="sg-table__num">Transition cost ({currency})</th>
          </tr>
        </thead>
        <tbody>
          {found.byConfiguration.map((c) => <tr key={c.name}><td title={`${num(c.minMw)} to ${num(c.maxMw)} MW`}>{c.name}</td><td className="sg-table__num">{num(c.entries)}</td>{cells(c)}<td className="sg-table__num">—</td></tr>)}
          {ways.map((t) => <tr key={t.name}><td>{t.name}</td><td className="sg-table__num">{num(t.count)}</td>{cells(t)}<td className="sg-table__num">{num(t.cost, 0)}</td></tr>)}
          <tr><td>off</td><td className="sg-table__num">—</td><td className="sg-table__num">{num(found.offHours)}</td><td colSpan={5} /></tr>
          <tr><td><strong>Plant</strong></td><td className="sg-table__num">{num(found.transitionCount)}</td><td className="sg-table__num">—</td><td className="sg-table__num">{num(found.generationMwh, 0)}</td>
            <td className="sg-table__num">{num(found.fuelMwhTh, 0)}</td><td className="sg-table__num">{pct(found.meanEfficiency)}</td><td className="sg-table__num">{num(found.variableOmCost, 0)}</td><td className="sg-table__num">{num(found.transitionCost, 0)}</td></tr>
        </tbody>
      </table>
      {found.series && found.series.configuration.length > 0 && <ConfigurationStrip plantId={plantId} series={found.series} lanes={lanes} />}
    </>
  );
}

export function CompositesCard({ runName, period, currencySymbol, part }: Props) {
  const { data, loading, error } = useAsync(runName ? `${runName}|${period ?? ''}|composites|${part ?? ''}` : null,
    () => (part ? fetchPlantResults(runName as string, undefined, period ?? null, part) : fetchPlantResults(runName as string, undefined, period ?? null)));
  if (!runName) return <p className="dashboard-cell-missing">Composite results are read from a stored run; this result has none.</p>;
  if (error) return <p className="dashboard-cell-missing" role="alert">{/no plants/i.test(error) ? 'This run has no composite assets.' : /no plant of/i.test(error) ? 'This run has no composite of these types.' : `Could not load the composites: ${error}`}</p>;
  if (loading || !data) return <p className="dashboard-cell-missing" aria-busy="true">Loading the composites…</p>;
  if (data.plants.length === 0) return <p className="dashboard-cell-missing">This run has no composite assets.</p>;
  const cur = currencySymbol;

  return (
    <div className="result-table-card" data-tour="composites-card">
      <table className="sg-table">
        <thead>
          <tr>
            <th>Composite</th><th>Type</th>
            <th className="sg-table__num">Capacity (MW)</th><th className="sg-table__num">Output (MWh)</th><th className="sg-table__num">Capacity factor</th>
            <th>Starts (by tier)</th><th className="sg-table__num">BESS cycles</th><th>Fuel and CO2 (co-firing)</th><th>Product cost (P2X)</th>
            <th className="sg-table__num">Total cost ({cur})</th>
          </tr>
        </thead>
        <tbody>
          {data.plants.map((p) => (
            <tr key={p.plantId}>
              <td title={p.label}>{p.plantId}</td>
              <td>{p.type ?? 'imported'}</td>
              <td className="sg-table__num">{num(p.capacityMwEl)}</td>
              <td className="sg-table__num" title={p.electricityInMwh !== undefined ? `H2 output; electricity in ${num(p.electricityInMwh, 0)} MWh` : undefined}>{num(p.generationMwh, 0)}</td>
              <td className="sg-table__num">{pct(p.capacityFactor)}</td>
              <td>{startsText(p)}</td>
              <td className="sg-table__num">{p.storage ? num(p.storage.equivalentCycles, 2) : '—'}</td>
              <td>{fuelText(p)}</td>
              <td>{productText(p)}</td>
              <td className="sg-table__num" title={`operating ${num(p.operatingCost, 0)}, fixed ${num(p.fixedCost, 0)}, fuel ${num(p.fuelCost, 0)}, commitment ${num(p.commitmentCost ?? 0, 0)}${p.totalCostNote ? `. ${p.totalCostNote}` : ''}`}>{num(p.totalCost, 0)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.plants.map((p) => (p.dams ? <DamTable key={p.plantId} plantId={p.plantId} dams={p.dams} currency={cur} /> : null))}
      {data.plants.map((p) => (p.configurations ? <ConfigurationTable key={`${p.plantId}:configurations`} plantId={p.plantId} found={p.configurations} currency={cur} /> : null))}
      {data.plants.flatMap((p) => p.warnings.map((w) => <p key={`${p.plantId}:${w}`} className="result-table-card__note">{p.plantId}: {w}</p>))}
      <p className="result-table-card__note">
        Costs cover the window of the run ({num(data.windowYears, 4)} years). Start tiers follow the solved on/off status; the start cost is the sum over
        the tiers, of which PyPSA's own start_up_cost is the hot cost. Avoided CO2 compares the same dispatch burnt as 100 % gas.
      </p>
    </div>
  );
}
