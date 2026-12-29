/**
 * Contracts, PPAs that may be signed, and the renewable obligation (RPS) with its certificates. The server says what each column means, what a row still
 * needs and which edits a choice makes; nothing is filled in here. The market rules they need are changed on the card of the market rules.
 */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import type { MarketSettings } from 'market/structure/stages/market_clock/api';
import { Fold } from 'market/market/rules/market_rules/MarketRulesCard';
import { text, type OnEdit, type Sheets as Model } from 'market/market/rules/market_rules/ruleEdits';
import { getContracts, planContract, type Sheets } from './api';
import { PartnersPart } from './PartnersPart';
import { SheetPart } from './SheetPart';
import { useSheetEdits, useSheets } from './sheetEdits';

const EDITED = ['RAGNAROK_SimContracts', 'RAGNAROK_SimTariffs', 'RAGNAROK_SimPpaOffers', 'RAGNAROK_SimObligations', 'RAGNAROK_SimCertificates'];
const READS = [...EDITED, 'RAGNAROK_SimMarket', 'RAGNAROK_SimActors', 'RAGNAROK_SimSites', 'RAGNAROK_SimDemands', 'RAGNAROK_SimProjects', 'RAGNAROK_SimPolicies'];
/** Of plants only what a name is chosen from is sent. */
const PLANTS = { generators: ['name', 'carrier'], storage_units: ['name', 'carrier'], stores: ['name', 'carrier'], links: ['name', 'carrier'] };

interface ContractsCardProps { model: Model; onEdit: OnEdit; settings: MarketSettings; saved: () => Promise<unknown> }

export function ContractsCard({ model, onEdit, settings, saved }: ContractsCardProps) {
  const [cfg, setCfg] = usePersistedState<{ year?: string }>('ui:market:contracts', {});
  const sheets = useSheets(model, READS, PLANTS);
  const year = cfg.year ? Number(cfg.year) : settings.fromYear ?? null;
  const read = React.useCallback((s: Sheets) => getContracts(s, year), [year]);
  const { answer, error, notes, choose } = useSheetEdits({ sheets, edited: EDITED, read, plan: planContract, onEdit });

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
          {(answer.notes ?? []).map((n) => <p key={n} className="sg-setting-hint">{n}</p>)}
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
