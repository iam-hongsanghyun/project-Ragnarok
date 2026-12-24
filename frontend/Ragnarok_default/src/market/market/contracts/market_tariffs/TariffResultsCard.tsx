/** What a run found by year: cost and debt of the grid, the tariffs that followed cost with the deficit they left, and the refunds. */
import React from 'react';
import type { RunCardProps } from 'market/structure/stages/market_clock/cards';
import type { Cell } from 'market/structure/stages/market_clock/api';
import { show } from 'market/structure/stages/market_clock/RunTable';
import { text, type Row } from 'market/market/rules/market_rules/ruleEdits';
import { getState } from './api';

/** A column, its heading, and whether it is a year or a name and not a quantity. */
type Column = [name: string, title: string];
interface Shown { table: string; title: string; about: string; columns: Column[] }
const GRID: Shown[] = [
  { table: 'state_grid_years', title: 'Cost of the grid by year (currency)', about: 'Recovery pays back what was invested with what it has to earn, without the public grant.',
    columns: [['year', 'Year'], ['actor', 'Owner'], ['recovery', 'Recovery'], ['operation', 'Operation'], ['cost', 'Yearly cost'], ['invested', 'Invested'], ['granted', 'Grants'], ['drawn', 'Borrowed'], ['interest', 'Interest'], ['repaid', 'Repaid'], ['debt', 'Debt']] },
  { table: 'state_grid', title: 'Investments in the grid', about: '',
    columns: [['investment', 'Investment'], ['line', 'Line'], ['actor', 'Owner'], ['status', 'Status'], ['mw', 'MW'], ['begun', 'Begun'], ['online', 'In operation'], ['cost', 'Cost (currency)'], ['grant', 'Grant (currency)'], ['note', 'Note']] },
];
const TARIFFS: Shown[] = [
  { table: 'state_tariff_years', title: 'Cost and income of the tariffs (currency)', about: 'A deficit stays with the seller. Due: what is to be recovered of it in the year.',
    columns: [['year', 'Year'], ['seller', 'Seller'], ['cost', 'Cost'], ['grid', 'Of it grid'], ['due', 'Due'], ['income', 'Income'], ['deficit', 'Deficit'], ['next_due', 'Due next year']] },
  { table: 'state_tariff_prices', title: 'Tariffs by group', about: 'The mean stated price and what is added to it, with what the price would be at full cost.',
    columns: [['year', 'Year'], ['seller', 'Seller'], ['group', 'Group'], ['stated', 'Stated (currency/MWh)'], ['adder', 'Added (currency/MWh)'], ['capacity_price', 'Capacity (currency/MW/year)'], ['cost_level', 'At full cost (currency/MWh)']] },
  { table: 'state_refunds', title: 'Refunds', about: '',
    columns: [['year', 'Incomes of'], ['refund', 'Refund'], ['payer', 'Payer'], ['income', 'Incomes'], ['fund', 'From them'], ['rest', 'From the payer of the rest'], ['way', 'Way'], ['pay', 'Paid'], ['paid', 'Handed back'], ['note', 'Note']] },
];
const WORDS = new Set(['year', 'begun', 'online']);

export const GridResultsCard = (props: RunCardProps) => <StateTables {...props} shown={GRID} none="no grid finance is stated" />;
export const TariffResultsCard = (props: RunCardProps) => <StateTables {...props} shown={TARIFFS} none="neither a tariff that follows cost nor a refund is stated" />;

function StateTables({ run, done, shown, none }: RunCardProps & { shown: Shown[]; none: string }) {
  const [tables, setTables] = React.useState<Record<string, Row[]> | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  React.useEffect(() => {
    if (!done) { setTables({}); return undefined; }
    let live = true;
    getState(run)
      .then((t) => { if (live) { setTables(t); setError(null); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [run, done]);

  if (error) return <p className="msim-error" role="alert">{error}</p>;
  if (!tables) return <p className="msim-note">Reading...</p>;
  const found = shown.filter((t) => tables[t.table]?.length);
  if (!found.length) return <p className="msim-note">Nothing yet: no year is finished, or {none}.</p>;
  return (
    <>
      {found.map((t) => (
        <React.Fragment key={t.table}>
          <h4>{t.title}</h4>
          {t.about && <p className="msim-note">{t.about}</p>}
          <div className="msim-scroll-x">
            <table className="msim-table" aria-label={t.title}>
              <thead><tr>{t.columns.map(([c, title]) => <th key={c}>{title}</th>)}</tr></thead>
              <tbody>
                {tables[t.table].map((r, i) => (
                  <tr key={i}>{t.columns.map(([c]) => <td key={c} className={typeof r[c] === 'number' && !WORDS.has(c) ? 'num' : undefined}>{WORDS.has(c) ? text(r[c]) : show(r[c] as Cell)}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </React.Fragment>
      ))}
    </>
  );
}
