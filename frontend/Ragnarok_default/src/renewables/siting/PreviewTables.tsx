/** What a plan gives, in tables: MW and plants by bus and carrier, what is left out and why, rows that cannot be used, and every plant. */
import React, { useState } from 'react';
import type { MixFacts, MixValue, Preview } from './api';
import { mw } from './logic/plan';

/** Rows drawn at once; the button draws as many more. Every row can be reached. */
const STEP = 200;

function Table({ head, rows, numbers = [] }: { head: string[]; rows: Array<Array<string | number>>; numbers?: number[] }) {
  const [shown, setShown] = useState(STEP);
  return (
    <div className="scr-table-scroll">
      <table className="data-table">
        <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.slice(0, shown).map((r, i) => <tr key={i}>{r.map((c, k) => <td key={k} className={numbers.includes(k) ? 'scr-num' : undefined}>{c}</td>)}</tr>)}</tbody>
      </table>
      {rows.length > shown && <button className="tb-btn" onClick={() => setShown(shown + STEP)}>Show more ({(rows.length - shown).toLocaleString('en-US')} left)</button>}
    </div>
  );
}

/** Unit of the residual-load term. */
const TERM = { squares: ['squares', 'MW2h'], peak: ['peak', 'MW'], above_zero: ['above zero', 'MWh'] } as const;

/** The mix beside the best for each term alone, and the residual load before and after. */
function MixTables({ mix }: { mix: MixFacts }) {
  const { values, shape, residual } = mix;
  const unit = shape ? TERM[shape] : null;
  const ways: Array<[string, MixValue | undefined]> = [['This mix', values.mix], ['Best for generation alone', values.generation], ['Best for the residual load alone', values.residual]];
  return (
    <div className="scr-card">
      <h3>Best mix</h3>
      <p className="scr-hint">{mw(mix.generationMwh)} MWh of generation over the snapshots, without the weights by hour. The table has them, as the choice was made with them.</p>
      <Table
        head={['', 'Generation (weighted MWh)', ...(unit ? [`Residual load: ${unit[0]} (weighted ${unit[1]})`] : [])]} numbers={[1, 2]}
        rows={ways.flatMap(([name, v]) => (v ? [[name, mw(v.generation), ...(unit && v.residual !== undefined ? [mw(v.residual)] : [])]] : []))}
      />
      {residual && (
        <Table
          head={['Residual load', 'Peak before (MW)', 'after', 'Above zero before (MWh)', 'after ', 'Surplus before (MWh)', 'after  ']} numbers={[1, 2, 3, 4, 5, 6]}
          rows={residual.map((r) => [r.region || 'Whole system', mw(r.before.peakMw), mw(r.after.peakMw), mw(r.before.aboveZeroMwh), mw(r.after.aboveZeroMwh), mw(r.before.surplusMwh), mw(r.after.surplusMwh)])}
        />
      )}
      <Table head={['Region', 'Carrier', 'Total (MW)', 'Potential (MW)']} numbers={[2, 3]} rows={mix.totals.map((t) => [t.region || 'All', t.carrier, mw(t.totalMw), mw(t.potentialMw)])} />
      <details>
        <summary className="scr-label">By bus</summary>
        <Table head={['Bus', 'Carrier', 'Chosen (MW)', 'Potential (MW)']} numbers={[2, 3]} rows={mix.buses.map((b) => [b.bus, b.carrier, mw(b.chosenMw), mw(b.potentialMw)])} />
      </details>
    </div>
  );
}

export function PreviewTables({ preview, currency }: { preview: Preview; currency: string }) {
  const { groups, leftOutByReason, leftOut, problems, plants, limits, notes } = preview;
  const stands = groups.some((g) => g.stands > 0);
  const priced = plants.some((p) => p.cost !== null);
  return (
    <>
      {notes.length > 0 && <ul className="scr-list">{notes.map((n) => <li key={n}>{n}</li>)}</ul>}
      {preview.mix && <MixTables mix={preview.mix} />}
      <div className="scr-grid-2">
        <div className="scr-card">
          <h3>By bus and carrier</h3>
          <Table
            head={['Bus', 'Carrier', 'MW', 'Plants', 'Availability', 'Distance (km)', ...(stands ? ['Stands (MW)'] : [])]} numbers={[2, 3, 4, 5, 6]}
            rows={groups.map((g) => [g.bus, g.carrier, mw(g.mw), g.plants, g.availability.toFixed(3), g.distanceKm.toFixed(1), ...(stands ? [mw(g.stands)] : [])])}
          />
        </div>
        <div className="scr-card">
          <h3>Left out</h3>
          {leftOutByReason.length === 0 ? <p className="scr-hint">Every MW is attached to a bus.</p> : (
            <>
              <Table head={['Why', 'Carrier', 'MW', 'Places']} numbers={[2, 3]} rows={leftOutByReason.map((r) => [r.reason, r.carrier, mw(r.mw), r.places])} />
              <details>
                <summary className="scr-label">Each place</summary>
                <Table head={['Row', 'Place', 'Carrier', 'MW', 'Why']} numbers={[0, 3]} rows={leftOut.map((r) => [r.row ?? '', r.name, r.carrier, mw(r.mw), r.reason])} />
              </details>
            </>
          )}
          {problems.length > 0 && (
            <>
              <h3>{preview.totals.cells ? 'Cells' : `${problems.length} rows`} that cannot be used</h3>
              <Table head={['Row', 'Place', 'Why']} numbers={[0]} rows={problems.map((r) => [r.row ?? '', r.name, r.reason])} />
            </>
          )}
        </div>
      </div>
      {plants.length > 0 && (
        <details className="scr-card">
          <summary>Every plant ({plants.length.toLocaleString('en-US')})</summary>
          <Table
            head={['Plant', 'Bus', 'Carrier', 'Class', 'MW', 'Availability', 'Distance (km)', ...(priced ? [`Cost (${currency}/MW)`] : [])]} numbers={[4, 5, 6, 7]}
            rows={plants.map((p) => [p.name, p.bus, p.carrier, p.class, mw(p.mw), p.availability.toFixed(3), p.distanceKm.toFixed(1), ...(priced ? [p.cost === null ? '' : mw(p.cost)] : [])])}
          />
        </details>
      )}
      {limits.length > 0 && (
        <details className="scr-card">
          <summary>Limits for the market simulation ({limits.length})</summary>
          <Table head={['Bus', 'Carrier', 'Total (MW)', 'of which stands']} numbers={[2, 3]} rows={limits.map((l) => [String(l.bus), String(l.applies_to), mw(Number(l.mw)), mw(Number(l.stands))])} />
        </details>
      )}
    </>
  );
}
