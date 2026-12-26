/** Which row of the set holds for each candidate project and each standing plant, and why, as the server resolves it. */
import React from 'react';
import { text } from 'market/market/rules/market_rules/ruleEdits';
import type { Held, Policies } from './api';
import { words } from './Block';

const PLACE: Record<string, string> = { plant: 'the plant itself', project: 'the project itself', actor: 'its company', type: 'its type of company', carrier: 'its technology', all: 'all' };
const why = (h: Held) => `Row ${h.row}, for ${PLACE[h.place] ?? h.place}${h.place === 'all' ? '' : ` (${h.applies_to})`}${h.region ? ` in ${h.region}` : ''}${h.over.length ? `; narrower than row ${h.over.join(', ')}` : ''}`;

const chosen = (said: Policies, h: Held) => {
  const block = said.instruments.find((i) => i.name === h.instrument)?.block;
  return said.rules.blocks.some((b) => b.block === block && b.applies === 'chosen');
};
const Row = ({ held: h, said }: { held: Held; said: Policies }) => (
  <>
    <td>{words(h.instrument)}</td><td>{text(h.value)} {h.unit && h.unit !== '-' ? h.unit : ''}{h.without !== undefined && ` (without the policy ${text(h.without)})`}</td>
    <td>{why(h)}{!h.read && '. No part reads it'}{h.unused && `. Not used: ${h.why_unused ?? 'the loan terms follow from risk'}`}{chosen(said, h) && '. Only if its company chooses it and gets it'}</td>
  </>
);

export function Holding({ said }: { said: Policies }) {
  if (!said.projects.length && !said.plants.length) return <p className="msim-note">{said.problems.length ? 'It cannot be worked out yet.' : 'There are no candidate projects.'}</p>;
  return (
    <>
      {said.unreached.length > 0 && <p className="msim-note">No row reaches: {said.unreached.join(', ')}.</p>}
      <table className="msim-table" aria-label="What holds">
        <thead><tr><th>Project or plant</th><th>Company</th><th>Instrument</th><th>Value</th><th>Why</th></tr></thead>
        <tbody>
          {said.projects.filter((p) => p.held.length > 0 || p.wrong.length > 0).map((p) => {
            const key = `${p.project}/${p.actors.join('/')}`;
            const trouble = [...p.wrong, ...Object.entries(p.missing).map(([block, parts]) => `${words(block)} still needs ${parts.map(words).join(', ')}.`)];
            const span = p.held.length + (trouble.length ? 1 : 0);
            const whose = <><td rowSpan={span}><strong>{p.project}</strong></td><td rowSpan={span}>{p.actors.join(', ')}</td></>;
            return (
              <React.Fragment key={key}>
                {p.held.map((h, i) => (
                  <tr key={h.instrument}>
                    {i === 0 && whose}
                    <Row held={h} said={said} />
                  </tr>
                ))}
                {trouble.length > 0 && <tr>{p.held.length === 0 && whose}<td colSpan={3}>{trouble.map((t) => <div key={t} className="msim-wrong">{t}</div>)}</td></tr>}
              </React.Fragment>
            );
          })}
          {said.plants.map((p) => p.held.map((h, i) => (
            <tr key={`${p.plant}/${h.instrument}`}>
              {i === 0 && <><td rowSpan={p.held.length}><strong>{p.plant}</strong> (stands)</td><td rowSpan={p.held.length}>{p.actor}</td></>}
              <Row held={h} said={said} />
            </tr>
          )))}
        </tbody>
      </table>
    </>
  );
}
