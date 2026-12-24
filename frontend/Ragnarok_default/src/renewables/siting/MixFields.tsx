/** The best mix within a stated total: how much of each carrier, and what is best. */
import React from 'react';
import type { WorkbookModel } from 'app/types';
import { stringValue } from 'app/utils/helpers';
import { Choice, Line, Num, valuesOf } from './fields';
import { HourWeights } from './HourTable';
import { type Mix, type Way, withNumber } from './logic/plan';

/** How the server calls the buses without a region. */
const NO_REGION = '(no region)';

interface Props { mix: Mix; onMix: (fields: Partial<Mix>) => void; model: WorkbookModel; busColumns: string[]; carriers: string[]; way: Way }

export function MixFields({ mix, onMix, model, busColumns, carriers, way }: Props) {
  const buses = model.buses ?? [];
  const regions = mix.regionColumn ? [...valuesOf(buses, mix.regionColumn), ...(buses.some((b) => !stringValue(b[mix.regionColumn])) ? [NO_REGION] : [])] : [];
  const standing = Array.from(new Set((model.generators ?? []).map((g) => stringValue(g.carrier) || '(blank)'))).sort();
  if (way === 'expansion') return <p className="scr-hint">Not for expansion: there the run chooses the MW of each plant itself, with its costs and the grid. A total for a carrier is a constraint of the run.</p>;
  return (
    <>
      <label className="scr-label"><input type="checkbox" checked={mix.on} onChange={(e) => onMix({ on: e.target.checked })} /> Enter only a stated total, from the best places</label>
      {mix.on && (
        <>
          <p className="scr-hint">It looks at generation and load only. It sees neither the grid nor costs.</p>
          <Line label="The totals hold">
            <Choice label="The totals hold" value={mix.by} options={[['', 'Choose'], ['all', 'for all buses together'], ['region', 'for each region']]} onChange={(by) => onMix({ by })} />
          </Line>
          {(mix.by === 'region' || mix.scope === 'region') && (
            <Line label="Region in the sheet buses">
              <Choice label="Region column of the mix" value={mix.regionColumn} options={[['', 'Choose'], ...busColumns.map((c): [string, string] => [c, c])]} onChange={(regionColumn) => onMix({ regionColumn })} />
            </Line>
          )}
          {mix.by === 'all' && carriers.map((c) => (
            <Line key={c} label={`Total ${c} (MW)`}><Num label={`Total ${c} (MW)`} placeholder="all of it" value={mix.totalMw[c]} onChange={(v) => onMix({ totalMw: withNumber(mix.totalMw, c, v) })} /></Line>
          ))}
          {mix.by === 'region' && regions.length > 0 && (
            <div className="scr-table-scroll">
              <table className="data-table">
                <thead><tr><th>Total (MW)</th>{carriers.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                <tbody>
                  {regions.map((r) => (
                    <tr key={r}><td>{r}</td>{carriers.map((c) => (
                      <td key={c}><Num label={`Total ${c} in ${r} (MW)`} value={mix.regionMw[r]?.[c]} onChange={(v) => onMix({ regionMw: { ...mix.regionMw, [r]: withNumber(mix.regionMw[r] ?? {}, c, v) } })} /></td>
                    ))}</tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {mix.by && <p className="scr-hint">A carrier without any total enters whole.</p>}

          <Line label="Weight of generation"><Num label="Weight of generation" placeholder="off" value={mix.generationWeight} onChange={(generationWeight) => onMix({ generationWeight })} /></Line>
          <Line label="Weight of the residual load"><Num label="Weight of the residual load" placeholder="off" value={mix.residualWeight} onChange={(residualWeight) => onMix({ residualWeight })} /></Line>
          <p className="scr-hint">One alone or both. Each is measured by its own range, from the best to the worst it has where only one of them counts, so 1 and 1 count alike.</p>
          <HourWeights label="Generation" table={mix.generationHours} onTable={(generationHours) => onMix({ generationHours })} />

          <Line label="Of the residual load counts">
            <Choice label="What counts of the residual load" value={mix.shape} options={[['', 'Choose'], ['squares', 'its squares: large MW count more'], ['peak', 'its peak'], ['above_zero', 'the part above zero']]} onChange={(shape) => onMix({ shape })} />
          </Line>
          <p className="scr-hint">Its plain sum is not offered: it falls by exactly what is generated, so it is the first weight again.</p>
          <Line label="Residual load of">
            <Choice label="Residual load of" value={mix.scope} options={[['', 'Choose'], ['system', 'the whole system'], ['region', 'each region on its own']]} onChange={(scope) => onMix({ scope })} />
          </Line>
          <span className="scr-label">Taken off the load first: plants of the model</span>
          <div className="scr-field-row">
            <label className="scr-label"><input type="checkbox" checked={mix.standingCarriers?.length === 0} onChange={(e) => onMix({ standingCarriers: e.target.checked ? [] : null })} /> None</label>
            {standing.map((c) => (
              <label key={c} className="scr-label">
                <input type="checkbox" aria-label={`Take off ${c}`} checked={mix.standingCarriers?.includes(c) ?? false}
                  onChange={(e) => { const rest = (mix.standingCarriers ?? []).filter((x) => x !== c); onMix({ standingCarriers: e.target.checked ? [...rest, c] : rest.length ? rest : null }); }} /> {c}
              </label>
            ))}
          </div>
          <HourWeights label="Residual load" table={mix.residualHours} onTable={(residualHours) => onMix({ residualHours })} />
          {mix.residualHours && mix.shape === 'peak' && <p className="scr-hint">For the peak a weight scales the MW of the hour: with 0.5, 100 MW count like 50 MW elsewhere. An hour of weight 0 is not looked at.</p>}
        </>
      )}
    </>
  );
}
