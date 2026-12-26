import React, { useMemo } from 'react';
import { MixItem } from 'app/types';
import { buildDonutOption } from 'app/charts/options';
import { readChartTheme } from 'app/charts/theme';
import { useEChart } from 'app/charts/echarts/useEChart';

export function DonutChart({ data, unit }: { data: MixItem[]; unit?: string }) {
  const option = useMemo(
    () => buildDonutOption({ data, unit, theme: readChartTheme() }),
    [data, unit],
  );
  const hostRef = useEChart<HTMLDivElement>(option);

  return (
    <div className="donut-layout">
      <div ref={hostRef} className="donut-chart" role="img" aria-label="Mix chart" />
      <div className="legend-list">
        <div className="map-legend-title" style={{ marginBottom: 4 }}>
          {unit ? `Breakdown (${unit})` : 'Breakdown'}
        </div>
        {data.map((item) => (
          <div key={item.label} className="legend-item">
            <span className="legend-swatch" style={{ backgroundColor: item.color }} />
            <span>{item.label}</span>
            <strong>{Math.round(item.value).toLocaleString()}</strong>
          </div>
        ))}
      </div>
    </div>
  );
}
