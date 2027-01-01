/**
 * CapacityByPeriodCard — for pathway runs, shows total installed capacity
 * (MW) per investment period, stacked by carrier or by generator. Includes
 * every generator regardless of extendability; the Capacity Expansion
 * section below this chart already focuses on the new investments.
 *
 * Activity rule for a generator g at period P:
 *   active = build_year ≤ P < build_year + lifetime   (app/retirement/age.ts, as the solve reads it)
 *   capacity = p_nom_opt if p_nom_extendable, else p_nom
 */
import React, { useMemo } from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { GridRow, RunResults, TimeSeriesRow, WorkbookModel } from 'app/types';
import { existsIn } from 'app/retirement/age';
import { carrierColor, hashColor, numberValue, resolvedColor, stringValue } from 'app/utils/helpers';
import { InteractiveTimeSeriesCard } from 'app/charts/InteractiveTimeSeriesCard';

interface Props {
  model: WorkbookModel;
  results: RunResults;
  /** Card id; scopes the saved choice to this card. */
  instanceId?: string;
}

type GroupMode = 'carrier' | 'generator';

interface GenSpec {
  name: string;
  carrier: string;
  /** As in the sheet: the age rule reads a blank. */
  buildYear: unknown;
  lifetime: unknown;
  pNom: number;
  pNomOpt: number;
  extendable: boolean;
  color: string;
}

function parseGenerator(
  row: GridRow,
  optStatic: Record<string, Record<string, unknown>>,
): GenSpec | null {
  const name = stringValue(row.name);
  if (!name) return null;
  const extendable =
    row.p_nom_extendable === true ||
    String(row.p_nom_extendable ?? '').toLowerCase() === 'true';
  const pNom = numberValue(row.p_nom);
  const optAttrs = optStatic[name] ?? {};
  const optRaw = optAttrs.p_nom_opt;
  const pNomOpt =
    optRaw !== undefined && optRaw !== null && optRaw !== '' ? Number(optRaw) : pNom;
  return {
    name,
    carrier: stringValue(row.carrier) || 'Other',
    buildYear: row.build_year,
    lifetime: row.lifetime,
    pNom: Number.isFinite(pNom) ? pNom : 0,
    pNomOpt: Number.isFinite(pNomOpt) ? pNomOpt : 0,
    extendable,
    color: resolvedColor(row.color, row.carrier),
  };
}

function activeCapacity(g: GenSpec, period: number): number {
  if (!existsIn(g.buildYear, g.lifetime, period)) return 0;
  const cap = g.extendable ? g.pNomOpt : g.pNom;
  return cap > 0 ? cap : 0;
}

export function CapacityByPeriodCard({ model, results, instanceId = 'default' }: Props) {
  const [groupMode, setGroupMode] = usePersistedState<GroupMode>(`ui:card:capacity-by-period:${instanceId}:group-mode`, 'carrier');

  const periods = useMemo(() => results.pathway?.periods ?? [], [results.pathway]);
  const optStatic = useMemo(
    () => results.outputs?.static?.generators ?? {},
    [results.outputs],
  );

  const generators = useMemo(
    () => (model.generators ?? []).map((row) => parseGenerator(row, optStatic)).filter((g): g is GenSpec => !!g),
    [model.generators, optStatic],
  );

  const { rows, series } = useMemo(() => {
    if (!periods.length) return { rows: [] as TimeSeriesRow[], series: [] };

    const keys = new Set<string>();
    const tableRows: TimeSeriesRow[] = periods.map((period) => {
      const row: TimeSeriesRow = { label: String(period), timestamp: String(period) };
      for (const g of generators) {
        const cap = activeCapacity(g, period);
        if (cap <= 0) continue;
        const key = groupMode === 'carrier' ? g.carrier : g.name;
        row[key] = (Number(row[key]) || 0) + cap;
        keys.add(key);
      }
      return row;
    });

    const keyList = Array.from(keys);
    const seriesList = keyList.map((k) => {
      if (groupMode === 'carrier') return { key: k, label: k, color: carrierColor(k) };
      const sample = generators.find((g) => g.name === k);
      return { key: k, label: k, color: sample?.color ?? hashColor(k) };
    });

    const totals: Record<string, number> = {};
    for (const r of tableRows) for (const k of keyList) totals[k] = (totals[k] ?? 0) + (Number(r[k]) || 0);
    seriesList.sort((a, b) => (totals[b.key] ?? 0) - (totals[a.key] ?? 0));

    return { rows: tableRows, series: seriesList };
  }, [periods, generators, groupMode]);

  if (!periods.length || rows.length === 0 || series.length === 0) {
    return (
      <p style={{ color: 'var(--muted)', fontSize: '0.85rem' }}>
        No capacity to display — confirm the pathway run produced
        <code> p_nom_opt</code> values.
      </p>
    );
  }

  return (
    <div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center', marginBottom: 12 }}>
        <div className="period-pill-row" role="group" aria-label="Group capacity by">
          <button
            className={`tb-btn period-pill${groupMode === 'carrier' ? '' : ' tb-btn--muted'}`}
            onClick={() => setGroupMode('carrier')}
          >
            By carrier
          </button>
          <button
            className={`tb-btn period-pill${groupMode === 'generator' ? '' : ' tb-btn--muted'}`}
            onClick={() => setGroupMode('generator')}
          >
            By generator
          </button>
        </div>
      </div>
      <InteractiveTimeSeriesCard
        title={`Capacity over investment periods (${groupMode === 'carrier' ? 'by carrier' : 'by generator'})`}
        description="MW"
        data={rows}
        series={series}
        mode="bar"
        stacked
        yAxisTitle="MW"
      />
    </div>
  );
}
