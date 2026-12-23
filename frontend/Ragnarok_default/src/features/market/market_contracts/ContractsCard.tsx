/**
 * Contracts, PPAs that may be signed, and the renewable obligation (RPS) with its certificates. The server says what each column means, what a row still
 * needs and which edits a choice makes; nothing is filled in here. The market rules they need are changed on the card of the market rules.
 */
import React from 'react';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import type { MarketSettings } from '../market_clock/api';
import { Fold } from '../market_rules/MarketRulesCard';
import { rowsOf, text, type OnEdit, type Row, type Sheets as Model } from '../market_rules/ruleEdits';
import { getContracts, planContract, type Contracts, type Sheets } from './api';
import { PartnersPart } from './PartnersPart';
import { SheetPart, type Choose } from './SheetPart';

const EDITED = ['RAGNAROK_SimContracts', 'RAGNAROK_SimTariffs', 'RAGNAROK_SimPpaOffers', 'RAGNAROK_SimObligations', 'RAGNAROK_SimCertificates'];
const READS = [...EDITED, 'RAGNAROK_SimMarket', 'RAGNAROK_SimActors', 'RAGNAROK_SimSites', 'RAGNAROK_SimDemands', 'RAGNAROK_SimProjects', 'RAGNAROK_SimPolicies'];
/** Of plants only what a name is chosen from is sent. */
const PLANTS = ['generators', 'storage_units', 'stores', 'links'];
const COLUMNS = ['name', 'carrier'];

interface ContractsCardProps { model: Model; onEdit: OnEdit; settings: MarketSettings; saved: () => Promise<unknown> }

function useSheets(model: Model): Sheets {
  const names = [...READS, ...PLANTS];
  const rows = names.map((sheet) => rowsOf(model, sheet));
  return React.useMemo(() => Object.fromEntries(names.map((sheet, i) => [
    sheet, PLANTS.includes(sheet) ? rows[i].map((r): Row => Object.fromEntries(COLUMNS.filter((c) => c in r).map((c) => [c, r[c]]))) : rows[i],
  ])), rows); // eslint-disable-line react-hooks/exhaustive-deps
}

export function ContractsCard({ model, onEdit, settings, saved }: ContractsCardProps) {
  const [cfg, setCfg] = usePersistedState<{ year?: string }>('ui:market:contracts', {});
  const [answer, setAnswer] = React.useState<Contracts | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [notes, setNotes] = React.useState<string[]>([]);
  const sheets = useSheets(model);
  const now = React.useRef(sheets);
  now.current = sheets;
  const queue = React.useRef<Promise<unknown>>(Promise.resolve());
  const year = cfg.year ? Number(cfg.year) : settings.fromYear ?? null;

  React.useEffect(() => {
    let live = true;
    getContracts(sheets, year)
      .then((found) => { if (live) { setAnswer(found); setError(null); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [sheets, year]);

  /** Plan a choice and make its edits, one after the other. A row is only touched while it is the one that is shown under its number. */
  const choose: Choose = (kind, choice) => {
    const shown = answer?.sheets.find((s) => s.id === choice.sheet);
    const seen = shown?.rows.find((r) => r.row === choice.row);
    const work = async () => {
      for (;;) {
        const from = now.current;
        if (shown && seen) {
          const row = from[shown.sheet]?.[seen.row - 1];
          if (!row || shown.key.some((k) => text(row[k]) !== text(seen.values[k]))) throw new Error('The rows changed in the meantime; look again');
        }
        const plan = await planContract(from, kind, choice);
        if (EDITED.some((s) => now.current[s] !== from[s])) continue;
        // What a row still needs is shown at the row.
        setNotes(plan.notes.filter((n) => !/^Row \d+: /.test(n)));
        if (plan.ops.length) await onEdit(plan.sheet, plan.ops);
        return null;
      }
    };
    const done = queue.current.then(work);
    queue.current = done.catch(() => undefined);
    return done.catch((e: Error) => { if (kind === 'remove') setError(e.message); return e.message; });
  };

  return (
    <>
      <div className="msim-row">
        <label className="msim-field"><span>Year</span>
          <input type="number" aria-label="Year of the contracts" value={cfg.year ?? ''} placeholder={settings.fromYear ? String(settings.fromYear) : ''} onChange={(e) => setCfg({ year: e.target.value })} />
        </label>
      </div>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {notes.map((n) => <p key={n} className="msim-warning" role="status">{n}</p>)}
      {!answer && !error && <p className="msim-note">Reading the contracts.</p>}
      {answer && (
        <>
          {answer.problems.map((p) => <p key={p} className="msim-warning" role="status">{p}</p>)}
          {answer.sheets.map((s) => <SheetPart key={s.id} sheet={s} names={answer.names} choose={choose} />)}
          <Fold title="Rules of the market for these" note="changed under Market rules" open={false}>
            <table className="msim-table msim-table--narrow" aria-label="Rules for contracts">
              <tbody>
                {answer.rules.map((r) => (
                  <tr key={r.name}><td>{r.name}</td><td>{r.stated.map((s) => `${text(s.value)}${text(s.from_date) ? ` from ${text(s.from_date)}` : ''}`).join(', ') || 'Not stated'}</td><td className="msim-note">{r.about}</td></tr>
                ))}
              </tbody>
            </table>
          </Fold>
          {answer.sheets.some((s) => s.id === 'offers' && s.rows.length > 0) && (
            <Fold title="Partners for PPAs" note="the price range of each pair, and who signs" open><PartnersPart year={year} policy={text(settings.policy)} choose={choose} saved={saved} of={sheets} /></Fold>
          )}
        </>
      )}
    </>
  );
}
