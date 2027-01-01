/**
 * ProcurementCard — the plan and the bill of a run that solved a site: what is signed, what each line of the bill costs, the own
 * equipment and the total. Every figure is the server's (`result.procurement`).
 */
import React from 'react';
import type { ProcurementOfferResult, ProcurementPlanResult, ProcurementSiteResult } from 'app/types';

const num = (v: number | null): string => (v === null ? '-' : v.toLocaleString(undefined, { maximumSignificantDigits: 7 }));
const PRICE_NAME: Record<string, string> = { price: 'price', margin: 'margin', premium: 'premium' };

/** Whether an offer is taken, and if not at what price it would be. */
export function takenText(o: ProcurementOfferResult): string {
  if (o.takenAt === null) return o.takenAtReason ?? '-';
  return `Not taken. It would be at a ${PRICE_NAME[o.takenAtColumn] ?? o.takenAtColumn} of ${num(o.takenAt)} per MWh.`;
}

function Site({ site: s, money, one }: { site: ProcurementSiteResult; money: string; one: boolean }) {
  return (
    <div data-procurement-site={s.site}>
      {!one && <h4>{s.site}</h4>}
      <div className="rows-scroll">
        <table className="sg-table" data-table="total">
          <tbody>
            <tr><td>Bill</td><td className="sg-table__num">{num(s.billTotal)} {money}</td></tr>
            <tr><td>Own equipment</td><td className="sg-table__num">{num(s.equipmentTotal)} {money}</td></tr>
            <tr><td><strong>Total</strong></td><td className="sg-table__num"><strong>{num(s.total)} {money}</strong></td></tr>
            <tr><td>Cost per MWh used</td><td className="sg-table__num">{num(s.averageCost)} {money}/MWh</td></tr>
            <tr><td>Energy used</td><td className="sg-table__num">{num(s.demandMwh)} MWh</td></tr>
            <tr><td>Bought at the meter</td><td className="sg-table__num">{num(s.boughtMwh)} MWh</td></tr>
            {s.unservedMwh > 0 && <tr><td>Not served</td><td className="sg-table__num">{num(s.unservedMwh)} MWh</td></tr>}
          </tbody>
        </table>
      </div>
      {s.offers.length > 0 && (
        <>
          <h4>Purchase plan</h4>
          <div className="rows-scroll">
            <table className="sg-table" data-table="plan">
              <thead><tr><th>Offer</th><th>Seller</th><th>Structure</th><th className="sg-table__num">Signed (MW)</th><th className="sg-table__num">Energy (MWh)</th><th className="sg-table__num">Cost ({money})</th><th>Taken</th></tr></thead>
              <tbody>
                {s.offers.map((o) => (
                  <tr key={o.offer}>
                    <td>{o.offer}</td><td>{o.seller}</td><td>{o.structure}{o.kind === 'settled' ? ', settled' : ''}</td>
                    <td className="sg-table__num">{num(o.mw)} of {num(o.maxMw)}</td>
                    <td className="sg-table__num">{o.kind === 'settled' ? '-' : num(o.energyMwh)}</td>
                    <td className="sg-table__num">{num(o.cost)}</td><td>{takenText(o)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {s.bill.length > 0 && (
        <>
          <h4>Bill</h4>
          <div className="rows-scroll">
            <table className="sg-table" data-table="bill">
              <thead><tr><th>From</th><th>Line</th><th className="sg-table__num">Quantity</th><th className="sg-table__num">Cost ({money})</th></tr></thead>
              <tbody>
                {s.bill.map((b, i) => (
                  <tr key={i}>
                    <td>{b.source === 'export' ? 'Sold surplus' : b.name}</td><td>{b.line}</td>
                    <td className="sg-table__num">{b.quantity === null ? '-' : `${num(b.quantity)} ${b.unit}`}</td><td className="sg-table__num">{num(b.cost)}</td>
                  </tr>
                ))}
                <tr><td colSpan={3}><strong>Sum</strong></td><td className="sg-table__num"><strong>{num(s.billTotal)}</strong></td></tr>
              </tbody>
            </table>
          </div>
        </>
      )}
      {s.equipment.length > 0 && (
        <>
          <h4>Own equipment</h4>
          <div className="rows-scroll">
            <table className="sg-table" data-table="equipment">
              <thead><tr>
                <th>Name</th><th>Carrier</th><th className="sg-table__num">Size</th><th>Size from</th><th className="sg-table__num">Energy (MWh)</th>
                <th className="sg-table__num">Fixed cost ({money})</th><th className="sg-table__num">Running cost ({money})</th>
              </tr></thead>
              <tbody>
                {s.equipment.map((e) => (
                  <tr key={`${e.component}/${e.name}`}>
                    <td>{e.name}</td><td>{e.carrier}</td><td className="sg-table__num">{e.size === null ? '-' : `${num(e.size)} ${e.unit}`}</td><td>{e.chosen ? 'the run' : 'the model'}</td>
                    <td className="sg-table__num">{num(e.energyMwh)}</td><td className="sg-table__num">{num(e.fixedCost)}</td><td className="sg-table__num">{num(e.runningCost)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {s.notes.map((n) => <p key={n} className="result-table-card__note" role="note">{n}</p>)}
    </div>
  );
}

export function ProcurementCard({ data, currencySymbol }: { data: ProcurementPlanResult; currencySymbol: string }) {
  return (
    <div className="result-table-card" data-tour="procurement-plan">
      {data.sites.map((s) => <Site key={s.site} site={s} money={currencySymbol} one={data.sites.length === 1} />)}
      {data.sites.length > 1 && <p><strong>All sites: {num(data.total)} {currencySymbol}</strong></p>}
      {data.notes.map((n) => <p key={n} className="result-table-card__note" role="note">{n}</p>)}
      <p className="result-table-card__note">{data.definition}</p>
    </div>
  );
}
