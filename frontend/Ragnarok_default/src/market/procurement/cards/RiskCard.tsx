/** The cost of the plan and of other mixes of contracts in the scenarios. Every figure is the server's (`result.procurement.risk`). */
import React from 'react';
import type { ProcurementMix, ProcurementRiskResult } from 'app/types';

const num = (v: number | null): string => (v === null ? '-' : v.toLocaleString(undefined, { maximumSignificantDigits: 7 }));
const signed = (m: ProcurementMix): string => m.offers.filter((o) => o.mw > 0).map((o) => `${o.offer} ${num(o.mw)} MW${o.start ? ` from ${o.start}` : ''}${o.energyMwh == null ? '' : ` (${num(o.energyMwh)} MWh)`}`).join(', ') || 'nothing';
const nameOf = (m: ProcurementMix): string => (m.weight !== null && m.weight !== undefined ? `Weight of risk ${num(m.weight)}` : `CVaR at most ${num(m.most ?? null)}`);

export function RiskCard({ risk, currencySymbol: money }: { risk: ProcurementRiskResult; currencySymbol: string }) {
  const head = (text: string) => <th className="sg-table__num">{text} ({money})</th>;
  const costs = (c: { expected: number | null; cvar: number | null; best: number | null; worst: number | null }) => [c.expected, c.cvar, c.best, c.worst].map((v, i) => <td key={i} className="sg-table__num">{num(v)}</td>);
  const from = [risk.drawn > 0 && `${risk.drawn} drawn (start ${risk.seed}, pieces of ${num(risk.blockHours)} h)`, risk.stated.length > 0 && `stated: ${risk.stated.join(', ')}`].filter(Boolean).join('; ');
  return (
    <div className="result-table-card" data-tour="procurement-risk-result">
      <p>{risk.scenarios.length} scenarios, all equally likely: {from}. CVaR at {num(risk.cvarLevel)}: the mean cost of the dearest {num(100 * (1 - risk.cvarLevel))} %.</p>
      <h4>Mixes of contracts</h4>
      <div className="rows-scroll">
        <table className="sg-table" data-table="risk-mixes">
          <thead><tr><th>Mix</th><th>Signed (energy taken)</th>{head('Expected cost')}{head('CVaR')}{head('Cheapest scenario')}{head('Dearest scenario')}</tr></thead>
          <tbody>
            <tr><td><strong>The plan</strong></td><td>{signed(risk.plan)}</td>{costs(risk.plan)}</tr>
            {risk.mixes.map((m) => <tr key={nameOf(m)}><td>{nameOf(m)}</td><td>{m.expected === null ? m.reason : signed(m)}</td>{costs(m)}</tr>)}
          </tbody>
        </table>
      </div>
      <h4>Contracts of the plan</h4>
      <div className="rows-scroll">
        <table className="sg-table" data-table="risk-offers">
          <thead><tr><th>Offer</th>{head('Planned')}{head('Expected cost')}{head('CVaR')}{head('Cheapest scenario')}{head('Dearest scenario')}</tr></thead>
          <tbody>{risk.offers.map((o) => <tr key={o.offer}><td>{o.offer}</td><td className="sg-table__num">{num(o.planned)}</td>{costs(o)}</tr>)}</tbody>
        </table>
      </div>
      <details>
        <summary>Cost of the plan in each scenario</summary>
        <div className="rows-scroll">
          <table className="sg-table" data-table="risk-scenarios">
            <thead><tr><th>Scenario</th>{head('Cost')}</tr></thead>
            <tbody>{[...risk.scenarios].sort((a, b) => a.cost - b.cost).map((s) => <tr key={s.scenario}><td>{s.scenario}</td><td className="sg-table__num">{num(s.cost)}</td></tr>)}</tbody>
          </table>
        </div>
      </details>
      {risk.notes.map((n) => <p key={n} className="result-table-card__note" role="note">{n}</p>)}
    </div>
  );
}
