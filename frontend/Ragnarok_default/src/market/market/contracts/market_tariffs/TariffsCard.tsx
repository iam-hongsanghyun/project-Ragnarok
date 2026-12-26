/**
 * Two cards on one answer of the server: who widens and finances the grid (tab LT), and supply tariffs that follow cost with refunds to consumers (tab Policies).
 * The server says what each column means and what a row still needs; nothing is filled in here.
 * Public money for lines is stated on the card of the policies.
 */
import React from 'react';
import type { InputCardProps } from 'market/structure/stages/market_clock/cards';
import type { Sheets } from '../market_contracts/api';
import { SheetPart } from '../market_contracts/SheetPart';
import { useSheetEdits, useSheets } from '../market_contracts/sheetEdits';
import { text } from 'market/market/rules/market_rules/ruleEdits';
import { getFormulas, type FormulaRegistry } from 'market/market/companies/project_finance/api';
import { About } from 'market/market/companies/project_finance/ProjectFinanceCard';
import { getTariffs, planTariff } from './api';

const EDITED = ['RAGNAROK_SimLines', 'RAGNAROK_SimLinePlan', 'RAGNAROK_SimGridFinance', 'RAGNAROK_SimGridAssets', 'RAGNAROK_SimDebtLimits', 'RAGNAROK_SimTariffRules', 'RAGNAROK_SimTariffGroups', 'RAGNAROK_SimRefunds'];
const READS = [...EDITED, 'RAGNAROK_SimMarket', 'RAGNAROK_SimActors', 'RAGNAROK_SimSites', 'RAGNAROK_SimDemands', 'RAGNAROK_SimContracts', 'RAGNAROK_SimPolicies', 'lines', 'links', 'buses'];
interface Part { title: string; sheets: string[]; formulas: string[]; about: string }
const GRID: Part[] = [
  { title: 'Grid finance', sheets: ['lines', 'line_plan', 'grid_finance', 'grid_assets', 'debt_limits'], formulas: ['grid_recovery', 'line_widening', 'debt_limit'], about: 'Loans and own money of the line owners. Which lines are widened each year is set by line_rule under Market rules. Public money for lines is stated under Policies.' },
];
const TARIFFS: Part[] = [
  { title: 'Tariffs that follow cost', sheets: ['tariff_rules', 'tariff_groups'], formulas: ['supply_tariff', 'tariff_deficit'], about: 'The tariff of a year is set from the cost of the year before. Consumers see it when the year begins; what they then use sets the next one.' },
  { title: 'Refunds to consumers', sheets: ['refunds'], formulas: ['refund'], about: 'What came in under stated reasons, handed back. Consumers count a refund per MWh in the price of a further MWh, and a lump sum not.' },
];

type Props = Pick<InputCardProps, 'model' | 'onEdit' | 'settings'>;
export const GridFinanceCard = (props: Props) => <PartsCard {...props} parts={GRID} />;
export const TariffsCard = (props: Props) => <PartsCard {...props} parts={TARIFFS} />;

function PartsCard({ model, onEdit, settings, parts }: Props & { parts: Part[] }) {
  const [registry, setRegistry] = React.useState<FormulaRegistry | null>(null);
  const sheets = useSheets(model, READS, {});
  const year = settings.fromYear ?? null;
  const policy = text(settings.policy);
  const read = React.useCallback((s: Sheets) => getTariffs(s, year, policy), [year, policy]);
  const { answer, error, notes, choose } = useSheetEdits({ sheets, edited: EDITED, read, plan: planTariff, onEdit });
  React.useEffect(() => { getFormulas().then(setRegistry).catch(() => setRegistry(null)); }, []);

  return (
    <>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {notes.map((n) => <p key={n} className="msim-warning" role="status">{n}</p>)}
      {!answer && !error && <p className="msim-note">Reading the sheets.</p>}
      {answer && (
        <>
          {answer.problems.map((p) => <p key={p} className="msim-warning" role="status">{p}</p>)}
          {answer.notes.map((n) => <p key={n} className="msim-note">{n}</p>)}
          {parts.map((part) => (
            <section key={part.title} aria-label={part.title}>
              <h4>{part.title}<About ids={part.formulas} formulas={registry?.formulas ?? []} registry={registry} /></h4>
              <p className="msim-note">{part.about}</p>
              {answer.sheets.filter((s) => part.sheets.includes(s.id)).map((s) => <SheetPart key={s.id} sheet={s} names={answer.names} choose={choose} />)}
            </section>
          ))}
        </>
      )}
    </>
  );
}
