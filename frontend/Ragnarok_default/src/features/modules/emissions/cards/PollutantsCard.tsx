/**
 * PollutantsCard — SOx, NOx, dust and CO2 of a run: tonnes, cost, each limit with its shadow price, the abatement equipment, and the
 * generators that are not counted because nobody gave a factor. Every figure is the server's (`result.pollutants`).
 */
import React from 'react';
import type { PollutantResults } from 'lib/types';
import { usePersistedState } from 'shared/hooks/usePersistedState';

interface Props {
  data: PollutantResults;
  currencySymbol: string;
  /** Card id; scopes the saved choice to this card. */
  instanceId?: string;
}

const num = (v: number): string => v.toLocaleString(undefined, { maximumSignificantDigits: 5 });

export function PollutantsCard({ data, currencySymbol, instanceId = 'default' }: Props) {
  const [picked, setPicked] = usePersistedState(`ui:card:pollutants:${instanceId}:pollutant`, '');
  const shown = data.pollutants.find((p) => p.name === picked) ?? data.pollutants[1] ?? data.pollutants[0];
  const limits = data.pollutants.flatMap((p) => p.limits.map((l) => ({ ...l, pollutant: p.name })));
  const missing = data.pollutants.filter((p) => (p.notCounted?.length ?? 0) > 0);

  return (
    <div className="result-table-card" data-tour="pollutants">
      <table className="sg-table" data-table="pollutants">
        <thead><tr>
          <th>Pollutant</th><th className="sg-table__num">Emitted (t)</th><th className="sg-table__num">Removed (t)</th>
          <th className="sg-table__num">Cost ({currencySymbol})</th><th className="sg-table__num">Generators not counted</th>
        </tr></thead>
        <tbody>
          {data.pollutants.map((p) => (
            <tr key={p.name}>
              <td>{p.name}</td><td className="sg-table__num">{num(p.tonnes)}</td><td className="sg-table__num">{num(p.removed)}</td>
              <td className="sg-table__num">{num(p.cost)}</td><td className="sg-table__num">{p.notCounted ? p.notCounted.length : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {missing.map((p) => (
        <p key={p.name} className="result-table-card__note" role="note">
          {p.name} is not counted for {p.notCounted!.map((g) => g.name).join(', ')}: no emission factor is given.
        </p>
      ))}

      {limits.length > 0 && (
        <table className="sg-table" data-table="limits">
          <thead><tr>
            <th>Limit</th><th className="sg-table__num">Limit (t)</th><th className="sg-table__num">Used (t)</th><th>Status</th>
            <th className="sg-table__num">Shadow price ({currencySymbol}/t)</th>
          </tr></thead>
          <tbody>
            {limits.map((l) => (
              <tr key={`${l.pollutant}:${l.name}:${l.year ?? ''}`}>
                <td>{l.name}</td><td className="sg-table__num">{num(l.limit)}</td><td className="sg-table__num">{num(l.used)}</td>
                <td className={l.binding ? 'budget-status--binding' : 'budget-status--slack'}>{l.binding ? 'Binding' : 'Slack'}</td>
                <td className="sg-table__num">
                  {l.shadowPrice !== null ? num(l.shadowPrice)
                    : l.windows.length > 1 ? `${num(Math.min(...l.windows.map((w) => w.price)))} to ${num(Math.max(...l.windows.map((w) => w.price)))} by window`
                      : 'not reported'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {data.abatement.length > 0 && (
        <table className="sg-table" data-table="abatement">
          <thead><tr>
            <th>Equipment</th><th>On</th><th>Removes</th><th className="sg-table__num">Energy (MWh)</th>
            <th className="sg-table__num">Efficiency loss</th><th className="sg-table__num">Variable cost ({currencySymbol})</th>
          </tr></thead>
          <tbody>
            {data.abatement.map((e) => (
              <tr key={`${e.equipment}:${e.carrier ?? ''}:${e.generator ?? ''}`}>
                <td>{e.equipment}</td><td>{e.generator ?? e.carrier}</td>
                <td>{Object.entries(e.removal).map(([name, r]) => `${name} ${num(r * 100)}%`).join(', ')}</td>
                <td className="sg-table__num">{num(e.energyMwh)}</td>
                <td className="sg-table__num">{e.efficiencyLoss === null ? '—' : `${num(e.efficiencyLoss * 100)}%`}</td>
                <td className="sg-table__num">{e.variableCost === null ? 'not stated' : num(e.cost)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {shown && (
        <>
          <div className="sg-setting-row">
            <label className="sg-setting-label">By generator</label>
            <select className="sg-select" aria-label="Pollutant" value={shown.name} onChange={(e) => setPicked(e.target.value)}>
              {data.pollutants.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}
            </select>
          </div>
          <div className="rows-scroll">
            <table className="sg-table" data-table="generators">
              <thead><tr>
                <th>Generator</th><th>Carrier</th><th className="sg-table__num">Energy (MWh)</th><th className="sg-table__num">Emitted (t)</th>
                <th className="sg-table__num">kg/MWh electricity</th><th className="sg-table__num">Cost ({currencySymbol})</th>
              </tr></thead>
              <tbody>
                {shown.byGenerator.map((g) => (
                  <tr key={g.name}>
                    <td>{g.name}</td><td>{g.carrier}</td><td className="sg-table__num">{num(g.energyMwh)}</td><td className="sg-table__num">{num(g.tonnes)}</td>
                    <td className="sg-table__num">{g.kgPerMwh === null ? '—' : num(g.kgPerMwh)}</td><td className="sg-table__num">{num(g.cost)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <p className="result-table-card__note">{data.definition}</p>
    </div>
  );
}
