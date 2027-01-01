/**
 * ProcurementCard — the plan and the bill of a run that solved a site: what is signed, what each line of the bill costs, the own
 * equipment and the total. Every figure is the server's (`result.procurement`).
 */
import React from 'react';
import { RiskCard } from './RiskCard';
import type { ProcurementBillLine, ProcurementOfferResult, ProcurementFigures, ProcurementPlanResult, ProcurementProgramResult, ProcurementSiteResult, ProcurementTargetResult, ProcurementYearResult } from 'app/types';

const num = (v: number | null): string => (v === null ? '-' : v.toLocaleString(undefined, { maximumSignificantDigits: 7 }));
const PRICE_NAME: Record<string, string> = { price: 'price', margin: 'margin', premium: 'premium' };

/** Whether an offer is taken, and if not at what price it would be. */
export function takenText(o: ProcurementOfferResult): string {
  if (o.sameCostUpToMw) return `${o.takenAtReason ?? ''} ${num(o.mw)} MW is the least for this plan; up to ${num(o.sameCostUpToMw)} MW costs the same.`.trim();
  if (o.takenAt === null) return o.takenAtReason ?? '-';
  return `Not taken. It would be at a ${PRICE_NAME[o.takenAtColumn] ?? o.takenAtColumn} of ${num(o.takenAt)} per MWh.`;
}

function Bill({ lines, total, money, id }: { lines: ProcurementBillLine[]; total: number; money: string; id: string }) {
  return (
    <div className="rows-scroll">
      <table className="sg-table" data-table={id}>
        <thead><tr><th>From</th><th>Line</th><th className="sg-table__num">Quantity</th><th className="sg-table__num">Cost ({money})</th></tr></thead>
        <tbody>
          {lines.map((b, i) => (
            <tr key={i}>
              <td>{b.source === 'export' ? 'Sold surplus' : b.name}</td><td>{b.line}{b.note ? ` (${b.note})` : ''}</td>
              <td className="sg-table__num">{b.quantity === null ? '-' : `${num(b.quantity)} ${b.unit}`}</td><td className="sg-table__num">{num(b.cost)}</td>
            </tr>
          ))}
          <tr><td colSpan={3}><strong>Sum</strong></td><td className="sg-table__num"><strong>{num(total)}</strong></td></tr>
        </tbody>
      </table>
    </div>
  );
}

/** The tariffs the site could be under, each solved again. */
function Tariffs({ site: s, money }: { site: ProcurementSiteResult; money: string }) {
  return (
    <>
      <h4>Tariffs</h4>
      <div className="rows-scroll">
        <table className="sg-table" data-table="tariffs">
          <thead><tr><th>Tariff</th><th /><th className="sg-table__num">Bill of the tariff ({money})</th><th className="sg-table__num">Total of the site ({money})</th><th className="sg-table__num">More than the chosen ({money})</th></tr></thead>
          <tbody>
            {s.tariffs.map((t) => (
              <tr key={t.tariff}>
                <td>{t.tariff}{t.energy === 'gas' ? ', gas' : ''}</td><td>{t.chosen ? 'chosen' : t.reason}</td><td className="sg-table__num">{num(t.billTotal)}</td><td className="sg-table__num">{num(t.total)}</td>
                <td className="sg-table__num">{t.chosen ? '-' : num(t.more)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {s.tariffs.map((t) => (!t.chosen && t.bill && t.billTotal !== null
        ? <details key={t.tariff}><summary>Bill under {t.tariff}</summary><Bill lines={t.bill} total={t.billTotal} money={money} id={`bill-${t.tariff}`} /></details> : null))}
    </>
  );
}

function Demand({ site: s, money }: { site: ProcurementSiteResult; money: string }) {
  return (
    <>
      <h4>Demand charge by month</h4>
      <div className="rows-scroll">
        <table className="sg-table" data-table="demand">
          <thead><tr>
            <th>Month</th><th>Line</th><th className="sg-table__num">Highest power (MW)</th><th>At</th><th className="sg-table__num">Paid power (MW)</th><th>Set by</th>
            <th className="sg-table__num">Part of the month</th><th className="sg-table__num">Cost ({money})</th>
          </tr></thead>
          <tbody>
            {s.demand.map((d) => (
              <tr key={`${d.tariff}/${d.line}/${d.month}`}>
                <td>{d.month}</td><td>{d.line}{d.energy === 'gas' ? ', gas' : ''}{d.of === 'meter' ? ' (all through the meter)' : ''}</td><td className="sg-table__num">{num(d.peakMw)}</td><td>{d.peakAt ?? '-'}</td><td className="sg-table__num">{num(d.billedMw)}</td>
                <td>{d.because || 'this month'}</td><td className="sg-table__num">{num(d.share)}</td><td className="sg-table__num">{num(d.cost)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

const percent = (v: number | null): string => (v === null ? '-' : `${(v * 100).toLocaleString(undefined, { maximumFractionDigits: 2 })} %`);
const MATCHED: Record<string, string> = { year: 'over the year', month: 'in each month', hour: 'in each hour' };

function Target({ target: t, money, year }: { target: ProcurementTargetResult; money: string; year: boolean }) {
  return (
    <>
      <h4>Renewable target: {t.target}{year ? `, ${t.year}` : ''}</h4>
      <div className="rows-scroll">
        <table className="sg-table" data-table="target">
          <tbody>
            <tr><td>Wanted, {MATCHED[t.matching] ?? t.matching}</td><td className="sg-table__num">{percent(t.share)}</td></tr>
            <tr><td><strong>Reached</strong></td><td className="sg-table__num"><strong>{percent(t.reached)}</strong></td></tr>
            <tr><td>Over the year</td><td className="sg-table__num">{percent(t.shareYear)}</td></tr>
            <tr><td>By month</td><td className="sg-table__num">{percent(t.shareMonth)}</td></tr>
            <tr><td>By hour</td><td className="sg-table__num">{percent(t.shareHour)}</td></tr>
            <tr><td>Renewable energy</td><td className="sg-table__num">{num(t.renewableMwh)} MWh</td></tr>
            <tr><td>Certificates</td><td className="sg-table__num">{num(t.certificatesMwh)} MWh</td></tr>
            <tr><td>Missing</td><td className="sg-table__num">{num(t.shortfallMwh)} MWh</td></tr>
            {t.shortfallCost !== 0 && <tr><td>Paid for it</td><td className="sg-table__num">{num(t.shortfallCost)} {money}</td></tr>}
          </tbody>
        </table>
      </div>
      <details>
        <summary>Share by month and by hour of the day</summary>
        <table className="sg-table" data-table="target-months">
          <thead><tr><th>Month</th><th className="sg-table__num">Used (MWh)</th><th className="sg-table__num">Renewable (MWh)</th><th className="sg-table__num">Certificates (MWh)</th><th className="sg-table__num">Share</th><th className="sg-table__num">Share by hour</th></tr></thead>
          <tbody>{t.months.map((m) => (
            <tr key={m.month}>
              <td>{m.month}</td><td className="sg-table__num">{num(m.usedMwh)}</td><td className="sg-table__num">{num(m.renewableMwh)}</td><td className="sg-table__num">{num(m.certificatesMwh)}</td>
              <td className="sg-table__num">{percent(m.share)}</td><td className="sg-table__num">{percent(m.hourShare)}</td>
            </tr>
          ))}</tbody>
        </table>
        <table className="sg-table" data-table="target-hours">
          <thead><tr><th>Hour of the day</th><th className="sg-table__num">Used (MWh)</th><th className="sg-table__num">Share by hour</th></tr></thead>
          <tbody>{t.hoursOfDay.map((h) => <tr key={h.hour}><td>{h.hour}</td><td className="sg-table__num">{num(h.usedMwh)}</td><td className="sg-table__num">{percent(h.share)}</td></tr>)}</tbody>
        </table>
      </details>
    </>
  );
}

function Programs({ programs, money, year }: { programs: ProcurementProgramResult[]; money: string; year: boolean }) {
  const said = Array.from(new Set(programs.map((p) => `${p.program}: ${p.how}`)));
  return (
    <>
      <h4>Programs</h4>
      <div className="rows-scroll">
        <table className="sg-table" data-table="programs">
          <thead><tr>
            <th>Program</th>{year && <th>Year</th>}<th className="sg-table__num">Promised (MW)</th><th className="sg-table__num">For readiness ({money})</th><th className="sg-table__num">Delivered (MWh)</th><th className="sg-table__num">For delivery ({money})</th>
            <th className="sg-table__num">Missed (MWh)</th><th className="sg-table__num">Penalty ({money})</th><th className="sg-table__num">Income ({money})</th><th>From</th>
          </tr></thead>
          <tbody>
            {programs.map((p) => (
              <tr key={`${p.program}/${p.year}`}>
                <td>{p.program}</td>{year && <td>{p.year}</td>}<td className="sg-table__num">{num(p.mw)}</td><td className="sg-table__num">{num(p.availablePayment)}</td><td className="sg-table__num">{num(p.deliveredMwh)}</td><td className="sg-table__num">{num(p.deliveredPayment)}</td>
                <td className="sg-table__num">{num(p.missedMwh)}</td><td className="sg-table__num">{num(p.penalty)}</td><td className="sg-table__num">{num(p.income)}</td><td>{p.equipment.map((e) => e.name).join(', ') || '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {said.map((text) => <p key={text} className="result-table-card__note" role="note">{text}</p>)}
    </>
  );
}

const FIGURES: [keyof ProcurementFigures, string, string][] = [
  ['gasMwh', 'Gas bought', 'MWh'], ['powerMwh', 'Power bought', 'MWh'], ['gasBill', 'Bill of gas', ''], ['powerBill', 'Bill of power', ''], ['equipment', 'Own equipment', ''], ['total', 'Total', ''], ['tonnes', 'CO2', 't'],
];
/** A site with gas: what the plan changes against the equipment of today. */
function Compared({ site: s, money }: { site: ProcurementSiteResult; money: string }) {
  const { today, plan, change, reason } = s.compared!;
  return (
    <>
      <h4>Against the equipment of today</h4>
      {!today || !plan || !change ? <p className="result-table-card__note" role="note">{reason}</p> : (
        <div className="rows-scroll">
          <table className="sg-table" data-table="compared">
            <thead><tr><th /><th className="sg-table__num">Today</th><th className="sg-table__num">Plan</th><th className="sg-table__num">Change</th></tr></thead>
            <tbody>
              {FIGURES.filter(([key]) => key !== 'tonnes' || plan.tonnes !== null).map(([key, label, unit]) => (
                <tr key={key}><td>{label} ({unit || money})</td><td className="sg-table__num">{num(today[key])}</td><td className="sg-table__num">{num(plan[key])}</td><td className="sg-table__num">{num(change[key])}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(s.emissions?.missing.length ?? 0) > 0 && <p className="result-table-card__note" role="note">No CO2 is shown: co2_emissions is not stated for the carrier {s.emissions!.missing.join(', ')}.</p>}
    </>
  );
}

const spanOf = (from: number | null | undefined, to: number | null | undefined): string => (from === null || from === undefined ? '-' : to === null || to === undefined ? `from ${from}` : to === from ? `${from}` : `${from}-${to}`);

/** What holds and what it costs in each modelled year, side by side. */
function Years({ years, money }: { years: ProcurementYearResult[]; money: string }) {
  const cells = (of: (y: ProcurementYearResult) => string) => years.map((y) => <td key={y.year} className="sg-table__num">{of(y)}</td>);
  const names = <T,>(rows: (y: ProcurementYearResult) => T[], name: (row: T) => string) => Array.from(new Set(years.flatMap((y) => rows(y).map(name))));
  const lineOf = (b: ProcurementBillLine) => `${b.source === 'export' ? 'Sold surplus' : b.name}, ${b.line}${b.note ? ` (${b.note})` : ''}`;
  const head = (text: string) => <tr><td colSpan={years.length + 1}><strong>{text}</strong></td></tr>;
  const cost = (y: ProcurementYearResult, name: string) => { const mine = y.bill.filter((b) => lineOf(b) === name); return mine.length ? num(mine.reduce((sum, b) => sum + b.cost, 0)) : '-'; };
  const size = (y: ProcurementYearResult, name: string) => { const e = y.equipment.find((x) => x.name === name); return e?.size ? `${num(e.size)} ${e.unit}` : '-'; };
  const offers = names((y) => y.offers.filter((o) => o.mw > 0 || (o.certificatesMwh ?? 0) > 0), (o) => o.offer);
  const signed = (y: ProcurementYearResult, name: string) => {
    const o = y.offers.find((x) => x.offer === name);
    return !o || !o.inForce ? '-' : o.kind === 'certificate' ? `${num(o.certificatesMwh ?? 0)} MWh` : `${num(o.mw)} MW`;
  };
  const targets = names((y) => y.targets, (t) => t.target);
  return (
    <>
      <h4>By year</h4>
      <div className="rows-scroll">
        <table className="sg-table" data-table="years">
          <thead><tr><th>Costs of one year, not discounted ({money})</th>{years.map((y) => <th key={y.year} className="sg-table__num">{spanOf(y.year, y.to)}</th>)}</tr></thead>
          <tbody>
            {offers.length > 0 && head('Contracts in force')}
            {offers.map((n) => <tr key={`o/${n}`}><td>{n}</td>{cells((y) => signed(y, n))}</tr>)}
            {names((y) => y.equipment, (e) => e.name).length > 0 && head('Own equipment that stands')}
            {names((y) => y.equipment, (e) => e.name).map((n) => <tr key={`e/${n}`}><td>{n}</td>{cells((y) => size(y, n))}</tr>)}
            {head('Costs')}
            {names((y) => y.bill, lineOf).map((n) => <tr key={`b/${n}`}><td>{n}</td>{cells((y) => cost(y, n))}</tr>)}
            <tr><td>Bill</td>{cells((y) => num(y.billTotal))}</tr>
            <tr><td>Own equipment</td>{cells((y) => num(y.equipmentTotal))}</tr>
            <tr><td><strong>Total of the year</strong></td>{cells((y) => num(y.total))}</tr>
            <tr><td>Counts in the present value with</td>{cells((y) => num(y.weight))}</tr>
            {targets.length > 0 && head('Renewable share reached')}
            {targets.map((n) => <tr key={`t/${n}`}><td>{n}</td>{cells((y) => { const t = y.targets.find((x) => x.target === n); return t ? `${percent(t.reached)} of ${percent(t.share)}` : '-'; })}</tr>)}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Site({ site: s, money, one }: { site: ProcurementSiteResult; money: string; one: boolean }) {
  const gas = (s.gasMwh ?? 0) > 0 || Boolean(s.compared);
  const several = (s.years ?? []).length > 1;
  const dated = s.offers.some((o) => typeof o.start === 'number');
  const sum = several ? ', present value' : '';
  return (
    <div data-procurement-site={s.site}>
      {!one && <h4>{s.site}</h4>}
      <div className="rows-scroll">
        <table className="sg-table" data-table="total">
          <tbody>
            <tr><td>Bill{sum}</td><td className="sg-table__num">{num(s.billTotal)} {money}</td></tr>
            {gas && s.bills && <tr><td>of it gas</td><td className="sg-table__num">{num(s.bills.gas)} {money}</td></tr>}
            <tr><td>Own equipment{sum}</td><td className="sg-table__num">{num(s.equipmentTotal)} {money}</td></tr>
            <tr><td><strong>Total{sum}</strong></td><td className="sg-table__num"><strong>{num(s.total)} {money}</strong></td></tr>
            {several && <tr><td>Total of all years, not discounted</td><td className="sg-table__num">{num(s.undiscounted ?? null)} {money}</td></tr>}
            {s.averageCost !== null && <tr><td>Cost per MWh used</td><td className="sg-table__num">{num(s.averageCost)} {money}/MWh</td></tr>}
            <tr><td>{gas ? 'Power used' : 'Energy used'}</td><td className="sg-table__num">{num(s.demandMwh)} MWh</td></tr>
            {(s.otherDemand ?? []).map((d) => <tr key={d.carrier}><td>Used, {d.carrier}</td><td className="sg-table__num">{num(d.mwh)} MWh</td></tr>)}
            <tr><td>{gas ? 'Power bought' : 'Bought at the meter'}</td><td className="sg-table__num">{num(s.boughtMwh)} MWh</td></tr>
            {gas && <tr><td>Gas bought</td><td className="sg-table__num">{num(s.gasMwh ?? 0)} MWh</td></tr>}
            {s.unservedMwh > 0 && <tr><td>Not served</td><td className="sg-table__num">{num(s.unservedMwh)} MWh</td></tr>}
          </tbody>
        </table>
      </div>
      {several && <Years years={s.years!} money={money} />}
      {s.offers.length > 0 && (
        <>
          <h4>Purchase plan{several ? ', all years' : ''}</h4>
          <div className="rows-scroll">
            <table className="sg-table" data-table="plan">
              <thead><tr><th>Offer</th><th>Seller</th><th>Structure</th>{dated && <th>Years</th>}<th className="sg-table__num">Signed (MW)</th><th className="sg-table__num">Energy (MWh)</th><th className="sg-table__num">Cost ({money})</th><th>Taken</th></tr></thead>
              <tbody>
                {s.offers.map((o) => (
                  <tr key={o.offer}>
                    <td>{o.offer}</td><td>{o.seller}</td><td>{o.kind === 'certificate' ? 'certificate' : o.structure}{o.kind === 'settled' ? ', settled' : ''}{o.energy === 'gas' ? ', gas' : ''}</td>{dated && <td>{o.mw > 0 || (o.certificatesMwh ?? 0) > 0 ? spanOf(o.start, o.end) : '-'}</td>}
                    <td className="sg-table__num">{o.kind === 'certificate' ? '-' : `${num(o.mw)} of ${num(o.maxMw)}`}</td>
                    <td className="sg-table__num">{o.kind === 'settled' ? '-' : num(o.kind === 'certificate' ? o.certificatesMwh ?? 0 : o.energyMwh)}</td>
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
          <h4>Bill{several ? ', all years' : ''}</h4>
          <Bill lines={s.bill} total={s.billTotal} money={money} id="bill" />
        </>
      )}
      {s.compared && <Compared site={s} money={money} />}
      {(s.targets ?? []).map((t) => <Target key={`${t.target}/${t.year}`} target={t} money={money} year={several} />)}
      {(s.programs ?? []).length > 0 && <Programs programs={s.programs!} money={money} year={several} />}
      {(s.demand ?? []).length > 0 && <Demand site={s} money={money} />}
      {(s.tariffs ?? []).some((t) => !t.chosen) && <Tariffs site={s} money={money} />}
      {s.equipment.length > 0 && (
        <>
          <h4>Own equipment{several ? ', all years' : ''}</h4>
          <div className="rows-scroll">
            <table className="sg-table" data-table="equipment">
              <thead><tr>
                <th>Name</th><th>Carrier</th><th className="sg-table__num">Size</th><th>Size from</th>{several && <th>Stands</th>}<th className="sg-table__num">Energy (MWh)</th>
                <th className="sg-table__num">Fixed cost ({money})</th><th className="sg-table__num">Running cost ({money})</th>
              </tr></thead>
              <tbody>
                {s.equipment.map((e) => (
                  <tr key={`${e.component}/${e.name}`}>
                    <td>{e.name}</td><td>{e.carrier}</td><td className="sg-table__num">{e.size === null ? '-' : `${num(e.size)} ${e.unit}`}</td><td>{e.chosen ? 'the run' : 'the model'}{e.sameCostAbove ? `, the least; ${e.sameCostUpTo ? `up to ${num(e.sameCostUpTo)} ${e.unit}` : 'a larger one'} costs the same` : ''}</td>{several && <td>{spanOf(e.standsFrom, e.standsTo)}</td>}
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

/** `withRisk`: also the risk, where it has no place of its own. */
export function ProcurementCard({ data, currencySymbol, withRisk = true }: { data: ProcurementPlanResult; currencySymbol: string; withRisk?: boolean }) {
  return (
    <div className="result-table-card" data-tour="procurement-plan">
      {data.sites.map((s) => <Site key={s.site} site={s} money={currencySymbol} one={data.sites.length === 1} />)}
      {data.sites.length > 1 && <p><strong>All sites: {num(data.total)} {currencySymbol}</strong></p>}
      {withRisk && data.risk && <><h4>Risk</h4><RiskCard risk={data.risk} currencySymbol={currencySymbol} /></>}
      {data.notes.map((n) => <p key={n} className="result-table-card__note" role="note">{n}</p>)}
      <p className="result-table-card__note">{data.definition}</p>
    </div>
  );
}
