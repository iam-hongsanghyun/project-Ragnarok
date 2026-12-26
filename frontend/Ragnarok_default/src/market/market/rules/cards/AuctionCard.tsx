/**
 * AuctionCard — what the auction decided: prices per zone, connections and their rent, blocks, who pays and who receives, and the
 * make-whole payments. Every figure is the server's (`result.marketSimulation.auction`).
 */
import React from 'react';
import type { AuctionBlockStatus, MarketSimulationResult } from 'app/types';
import { InteractiveTimeSeriesCard } from 'results/results/analytics/cards/InteractiveTimeSeriesCard';
import { DEFAULT_CARRIER_PALETTE } from 'app/utils/helpers';

const STATUS: Record<AuctionBlockStatus, string> = {
  accepted: 'Accepted',
  part: 'Accepted in part',
  loss: 'Accepted, below its offer',
  rejected: 'Rejected',
  rejectedInTheMoney: 'Rejected, although the price is above its offer',
  dropped: 'Rejected, it would have lost',
  notPossible: 'Not possible, above the available output',
};

const num = (v: number): string => v.toLocaleString(undefined, { maximumFractionDigits: 2 });
const when = (iso: string): string => iso.replace(' ', 'T').slice(0, 16);

export function AuctionCard({ data }: { data: MarketSimulationResult }) {
  const a = data.auction;
  if (!a) return <p className="dashboard-cell-missing">This run used the merit-order stack, not the auction (Market &amp; Policy, Market simulation).</p>;
  const c = data.currency;
  const s = a.settlement;
  const reserves = a.reserves ?? [];
  const paidExtra = data.units.filter((u) => (u.makeWhole ?? 0) > 0 || (u.starts ?? 0) > 0);
  return (
    <div className="result-table-card" data-tour="auction">
      <table className="sg-table" data-table="settlement">
        <thead><tr>
          <th className="sg-table__num">Load pays ({c})</th><th className="sg-table__num">Generators receive ({c})</th><th className="sg-table__num">Storage receives ({c})</th>
          <th className="sg-table__num" title="What the price difference between zones leaves.">Congestion rent ({c})</th><th className="sg-table__num">Make-whole ({c})</th>
          <th className="sg-table__num">Make-whole ({c}/MWh served)</th>
          {reserves.length > 0 && <th className="sg-table__num" title="Paid by the load to the units and storage that held reserve, next to what it pays for energy.">Reserve ({c})</th>}
        </tr></thead>
        <tbody><tr>
          <td className="sg-table__num">{num(s.loadPayment)}</td><td className="sg-table__num">{num(s.unitRevenue)}</td><td className="sg-table__num">{num(s.storageRevenue)}</td>
          <td className="sg-table__num">{num(s.congestionRent)}</td><td className="sg-table__num">{num(s.makeWhole)}</td><td className="sg-table__num">{num(s.makeWholePerMWh)}</td>
          {reserves.length > 0 && <td className="sg-table__num">{num(s.reservePayment ?? 0)}</td>}
        </tr></tbody>
      </table>
      {reserves.length > 0 && (
        <div className="rows-scroll">
          <table className="sg-table" data-table="reserves">
            <thead><tr>
              <th>Reserve</th><th>Direction</th><th className="sg-table__num">Average price ({c}/MW and hour)</th><th className="sg-table__num">Highest</th>
              <th className="sg-table__num" title="MW times hours.">Required (MWh)</th><th className="sg-table__num">Held (MWh)</th><th className="sg-table__num">Missing (MWh)</th>
              <th className="sg-table__num">Paid ({c})</th><th>Held by (MWh, {c})</th>
            </tr></thead>
            <tbody>{reserves.map((r) => (
              <tr key={r.name}>
                <td>{r.name}</td><td>{r.direction === 'up' ? 'Up' : 'Down'}</td><td className="sg-table__num">{num(r.avgPrice)}</td><td className="sg-table__num">{num(r.maxPrice)}</td>
                <td className="sg-table__num">{num(r.requiredMWh)}</td><td className="sg-table__num">{num(r.heldMWh)}</td>
                <td className={`sg-table__num${r.missingMWh > 0 ? ' econ-negative' : ''}`}>{num(r.missingMWh)}</td><td className="sg-table__num">{num(r.payment)}</td>
                <td className="auction-holders">{r.units.map((u) => `${u.name} (${num(u.heldMWh)}, ${num(u.revenue)})`).join('; ')}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {a.zones.length > 1 && (
        <div className="rows-scroll">
          <table className="sg-table" data-table="zones">
            <thead><tr>
              <th>{a.settings.network === 'nodes' ? 'Bus' : 'Zone'}</th><th className="sg-table__num">Average price ({c}/MWh)</th><th className="sg-table__num">Lowest</th>
              <th className="sg-table__num">Highest</th><th className="sg-table__num">Load (MWh)</th><th className="sg-table__num">Generation (MWh)</th><th className="sg-table__num">Unserved (MWh)</th>
            </tr></thead>
            <tbody>{a.zones.map((z) => (
              <tr key={z.zone}>
                <td>{z.zone}</td><td className="sg-table__num">{num(z.avgPrice)}</td><td className="sg-table__num">{num(z.minPrice)}</td><td className="sg-table__num">{num(z.maxPrice)}</td>
                <td className="sg-table__num">{num(z.loadMWh)}</td><td className="sg-table__num">{num(z.generationMWh)}</td><td className="sg-table__num">{num(z.unservedMWh)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {a.settings.network === 'zones' && (
        <div className="auction-chart">
          <InteractiveTimeSeriesCard
            title="Zone prices" description="" mode="line" stacked={false} yAxisTitle={`${c}/MWh`}
            data={a.zonePrices.map((p) => ({ label: p.label, timestamp: p.timestamp, ...Object.fromEntries(a.zones.map((z, i) => [`zone${i}`, p.values[z.zone]])) }))}
            series={a.zones.map((z, i) => ({ key: `zone${i}`, label: z.zone, color: DEFAULT_CARRIER_PALETTE[i % DEFAULT_CARRIER_PALETTE.length] }))}
          />
        </div>
      )}
      {a.connections.length > 0 && (
        <div className="rows-scroll">
          <table className="sg-table" data-table="connections">
            <thead><tr>
              <th>Connection</th><th>From</th><th>To</th><th className="sg-table__num">Forward (MWh)</th><th className="sg-table__num">Back (MWh)</th>
              <th className="sg-table__num">Hours at the limit</th><th className="sg-table__num">Rent ({c})</th>
            </tr></thead>
            <tbody>{a.connections.map((e) => (
              <tr key={e.name}>
                <td>{e.name}</td><td>{e.from}</td><td>{e.to}</td><td className="sg-table__num">{num(e.forwardMWh)}</td><td className="sg-table__num">{num(e.backMWh)}</td>
                <td className="sg-table__num">{num(e.fullHours)}</td><td className="sg-table__num">{e.rent === null ? '—' : num(e.rent)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {a.blocks.length > 0 && (
        <div className="rows-scroll">
          <table className="sg-table" data-table="blocks">
            <thead><tr>
              <th>Block</th><th>Generator</th><th>From</th><th>To</th><th className="sg-table__num">Quantity (MW)</th><th className="sg-table__num">Accepted</th>
              <th className="sg-table__num">Offer ({c}/MWh)</th><th className="sg-table__num">Average price ({c}/MWh)</th><th className="sg-table__num" title="Includes what the unit earned with reserve that it could hold only because it was running.">Above its offer ({c})</th><th>Result</th>
            </tr></thead>
            <tbody>{a.blocks.map((b) => (
              <tr key={b.name}>
                <td>{b.name}</td><td>{b.generator}</td><td>{when(b.from)}</td><td>{when(b.to)}</td><td className="sg-table__num">{num(b.quantityMW)}</td>
                <td className="sg-table__num">{num(b.accepted * 100)}%</td><td className="sg-table__num">{num(b.offerPrice)}</td>
                <td className="sg-table__num">{b.averagePrice === null ? '—' : num(b.averagePrice)}</td>
                <td className={`sg-table__num${b.surplus < 0 ? ' econ-negative' : ''}`}>{num(b.surplus)}</td><td>{STATUS[b.status] ?? b.status}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {paidExtra.length > 0 && (
        <table className="sg-table" data-table="units">
          <thead><tr>
            <th>Generator</th><th className="sg-table__num">Starts</th><th className="sg-table__num">Start-up and stand-by cost ({c})</th><th className="sg-table__num">Make-whole ({c})</th>
          </tr></thead>
          <tbody>{paidExtra.map((u) => (
            <tr key={u.name}><td>{u.name}</td><td className="sg-table__num">{u.starts ?? 0}</td><td className="sg-table__num">{num(u.startCost ?? 0)}</td><td className="sg-table__num">{num(u.makeWhole ?? 0)}</td></tr>
          ))}</tbody>
        </table>
      )}
      <p className="result-table-card__note">
        {a.auctions} auction(s){(a.settings.hours ?? 0) > 0 ? ` of ${num((a.settings.hours ?? 0))} hours` : ''}. Prices are found with the accepted blocks and starts fixed, so start-up costs are not in them.
        {a.gap > 0 ? ` Largest remaining gap ${(a.gap * 100).toPrecision(2)}%.` : ''}
      </p>
    </div>
  );
}
