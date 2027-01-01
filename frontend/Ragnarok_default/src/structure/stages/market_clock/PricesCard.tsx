/** The mean price of each simulated day by place, and every price of a run by hour. */
import React from 'react';
import type { EChartsCoreOption } from 'echarts/core';
import { buildTimeSeriesOption } from 'app/charts/options';
import { readChartTheme } from 'app/charts/theme';
import { useEChart } from 'app/charts/echarts/useEChart';
import type { RunStep } from 'app/market_cards/api';
import type { RunCardProps } from 'app/market_cards/cards';
import { RunTable } from 'app/market_cards/RunTable';

const COLORS = ['#2563eb', '#d97706', '#059669', '#7c3aed', '#dc2626', '#0891b2', '#a16207', '#be185d'];

/** One row per simulated day, one series per place. */
export function dailyPrices(log: readonly RunStep[]): { days: string[]; places: string[]; rows: Record<string, number>[] } {
  const steps = log.filter((s) => s.info.price);
  const places = Array.from(new Set(steps.flatMap((s) => Object.keys(s.info.price ?? {})))).sort();
  return { days: steps.map((s) => s.start.slice(0, 10)), places, rows: steps.map((s) => s.info.price ?? {}) };
}

export function priceOption({ days, places, rows }: ReturnType<typeof dailyPrices>): EChartsCoreOption | null {
  if (days.length === 0) return null;
  const option = buildTimeSeriesOption({
    xLabels: days, rows: days.map((day) => ({ label: day, timestamp: day })),
    series: places.map((p, k) => ({ key: `s${k}`, label: p || 'System', color: COLORS[k % COLORS.length] })),
    mode: 'line', stacked: false, yAxisTitle: 'currency/MWh', showAxisLabels: true, xLabelAngle: 0, theme: readChartTheme(),
  });
  // The builder draws a missing value as 0. A place without a price on a day (the price rule changed) needs a gap there.
  const series = (option.series as object[]).map((s, k) => ({ ...s, data: rows.map((r) => r[places[k]] ?? null) }));
  return { ...option, series };
}

export function PricesCard({ run, done, detail }: RunCardProps) {
  const daily = React.useMemo(() => dailyPrices(detail.log), [detail.log]);
  const option = React.useMemo(() => priceOption(daily), [daily]);
  const host = useEChart<HTMLDivElement>(option);
  return (
    <>
      <p className="msim-note">{daily.days.length === 0 ? 'No day is simulated yet.' : 'Mean price of each simulated day, weighted by hours.'}</p>
      <div ref={host} className="echart-host" role="img" aria-label="Mean price by day" style={{ minHeight: daily.days.length ? 240 : 0 }} />
      <RunTable run={run} done={done} table="prices" filters={['name', 'place']} columns={['snapshot', 'name', 'place', 'value']} />
    </>
  );
}
