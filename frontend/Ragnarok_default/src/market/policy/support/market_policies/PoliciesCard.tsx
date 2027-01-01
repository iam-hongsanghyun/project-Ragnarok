/**
 * Policy sets (`RAGNAROK_SimPolicies`): make, copy, rename and delete one, state its instruments for whom and when, switch them, and see which row holds
 * for each project. The server says which instruments there are, resolves what holds and turns every choice into the edits; nothing is filled in here.
 */
import React from 'react';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { setsOf, withSets, type MarketSettings } from 'app/market_cards/api';
import { Fold } from 'app/market_cards/Fold';
import { OtherRows } from 'app/market_cards/OtherRows';
import { removeRows, rowsOf, text, type OnEdit, type Row, type Sheets as Model } from 'app/market_cards/sheetRows';
import { getFormulas, type FormulaRegistry } from 'app/market_cards/formulas';
import { About } from 'app/market_cards/About';
import { getPolicies, planPolicy, type Kind, type Plan, type Policies, type Sheets } from './api';
import { BlockPart, type Choose, type Look } from './Block';
import { Holding } from './Holding';
import { Options, RulesPart } from './RulesPart';
import { use } from 'app/register/register';

const ComparePolicies = use('companies.ComparePolicies');

const POLICIES = 'RAGNAROK_SimPolicies';
/** The sheets that a choice edits. */
const EDITED = [POLICIES, 'RAGNAROK_SimPolicyRules', 'RAGNAROK_SimPolicyPairs', 'RAGNAROK_SimPolicyLimits'];
const READS = [...EDITED, 'RAGNAROK_SimActors', 'RAGNAROK_SimProjects', 'RAGNAROK_SimFinance', 'RAGNAROK_SimContracts', 'RAGNAROK_SimPpaOffers', 'RAGNAROK_SimMarket', 'RAGNAROK_Sim_state_assets', 'buses'];
/** Sheets with plants, and what a target, a region and an owner need of them. */
const PLANTS = ['generators', 'storage_units', 'stores', 'links'];
const COLUMNS = ['name', 'carrier', 'bus', 'bus1', 'owner'];

interface PoliciesCardProps {
  model: Model;
  onEdit: OnEdit;
  settings: MarketSettings;
  onSettings: (settings: MarketSettings) => void;
  saved: () => Promise<unknown>;
}
/** `made`: a set that has no row yet, so that only this card knows its name. */
interface Shown { policy: string; made?: string; year?: string; against?: string; actor?: string }

/** The sheets a policy is read with; of the plants only the columns that say which they are. */
function useSheets(model: Model): Sheets {
  const names = [...READS, ...PLANTS];
  const rows = names.map((sheet) => rowsOf(model, sheet));
  return React.useMemo(() => Object.fromEntries(names.map((sheet, i) => [
    sheet, PLANTS.includes(sheet) ? rows[i].map((r): Row => Object.fromEntries(COLUMNS.filter((c) => c in r).map((c) => [c, r[c]]))) : rows[i],
  ])), rows); // eslint-disable-line react-hooks/exhaustive-deps
}

export function PoliciesCard({ model, onEdit, settings, onSettings, saved }: PoliciesCardProps) {
  const [cfg, setCfg] = usePersistedState<Shown>('ui:market:policies', { policy: '' });
  const [answer, setAnswer] = React.useState<{ said: Policies; of: Sheets } | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [notes, setNotes] = React.useState<string[]>([]);
  const [registry, setRegistry] = React.useState<FormulaRegistry | null>(null);
  const [name, setName] = React.useState('');
  const sheets = useSheets(model);
  const now = React.useRef(sheets);
  now.current = sheets;
  const run = React.useRef(settings);
  run.current = settings;
  const queue = React.useRef<Promise<unknown>>(Promise.resolve());

  const sets = React.useMemo(() => Array.from(new Set(sheets[POLICIES].filter((r) => text(r.policy)).map((r) => String(r.policy)))), [sheets]);
  const policy = sets.includes(cfg.policy) || (cfg.made && cfg.made === cfg.policy) ? cfg.policy : sets[0] ?? '';
  const typedYear = cfg.year && cfg.year.trim() !== '' && Number.isFinite(Number(cfg.year)) ? Number(cfg.year) : null;
  const year = typedYear ?? settings.fromYear ?? null;

  React.useEffect(() => { getFormulas().then(setRegistry).catch(() => setRegistry(null)); }, []);
  React.useEffect(() => {
    let live = true;
    getPolicies(sheets, policy, year)
      .then((found) => { if (live) { setAnswer({ said: found, of: sheets }); setError(null); } })
      .catch((e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [sheets, policy, year]);

  /** Plan a choice and make its edits, one after the other. Where the rows changed while the server worked, it is planned again. */
  const choose = (kind: Kind, choice: Record<string, unknown>): Promise<Plan> => {
    const work = async () => {
      for (;;) {
        const from = now.current;
        const plan = await planPolicy(from, kind, choice);
        if (EDITED.some((s) => now.current[s] !== from[s])) continue;
        setNotes(plan.notes);
        for (const p of [plan, ...(plan.also ?? [])]) if (p.ops.length) await onEdit(p.sheet, p.ops);
        return plan;
      }
    };
    const done = queue.current.then(work);
    queue.current = done.catch(() => undefined);
    return done;
  };
  /** The same as an answer for a field: why it was refused, or nothing. */
  const change: Choose = (kind, choice) => choose(kind, { policy, ...choice }).then(() => null, (e: Error) => e.message);

  const look: Look = (block, place) => getPolicies(sheets, policy, year, { instrument: block, ...place }).then((r) => r.look ?? []);

  const whole = async (kind: 'copy' | 'rename' | 'delete') => {
    setError(null);
    try {
      const plan = await choose(kind, { policy, ...(kind === 'delete' ? {} : { new_name: name }) });
      setCfg((c) => ({
        ...c, policy: kind === 'delete' ? '' : plan.policy, made: undefined, against: plan.renamed && c.against === plan.renamed.from ? plan.renamed.to : c.against,
      }));
      const { renamed } = plan;
      if (renamed && setsOf(run.current).includes(renamed.from)) onSettings(withSets(run.current, setsOf(run.current).map((s) => (s === renamed.from ? renamed.to : s))));
      setName('');
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const make = () => {
    const made = name.trim();
    if (sets.includes(made)) { setError(`There is a policy set ${made} already.`); return; }
    setError(null);
    setNotes([]);
    setCfg({ ...cfg, policy: made, made });
    setName('');
  };

  const named = name.trim() !== '';
  const stated = sets.includes(policy);
  const shown = answer && answer.said.policy === policy ? answer.said : null;
  const entry = shown?.sets.find((s) => s.policy === policy);
  const formulas = registry?.formulas ?? [];
  const comparing = React.useMemo(() => ({}), [sheets, policy, year, cfg.against, cfg.actor]); // eslint-disable-line react-hooks/exhaustive-deps
  const other = shown?.rows.filter((r) => !r.block || !text(r.applies_to)) ?? [];
  return (
    <>
      <div className="msim-row">
        <label className="msim-field"><span>Policy set</span>
          <select aria-label="Policy set" value={policy} onChange={(e) => { setNotes([]); setError(null); setCfg({ ...cfg, policy: e.target.value }); }}>
            {!policy && <option value="">None yet</option>}
            {cfg.made && !sets.includes(cfg.made) && <option value={cfg.made}>{cfg.made} (no rows yet)</option>}
            {sets.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </label>
        <label className="msim-field"><span>Year of the decision</span>
          <NumberDraftInput
            aria-label="Year of the decision"
            integer
            min={1}
            value={typedYear}
            whenEmpty={settings.fromYear ?? null}
            onCommit={(v) => setCfg({ ...cfg, year: v === null ? '' : String(v) })}
          />
        </label>
        {stated && (setsOf(settings).includes(policy)
          ? <span className="msim-note">The run uses this set.</span>
          : <button type="button" className="ghost-button sm" onClick={() => onSettings(withSets(settings, [policy]))}>Use it in the run</button>)}
        {stated && <button type="button" className="ghost-button sm" onClick={() => void whole('delete')}>Delete {policy}</button>}
      </div>
      <div className="msim-row">
        <label className="msim-field"><span>Name</span><input aria-label="Name of a policy set" value={name} onChange={(e) => setName(e.target.value)} /></label>
        <button type="button" className="ghost-button sm" disabled={!named} onClick={make}>New set</button>
        {stated && <button type="button" className="ghost-button sm" disabled={!named} onClick={() => void whole('copy')}>Copy {policy}</button>}
        {stated && <button type="button" className="ghost-button sm" disabled={!named} onClick={() => void whole('rename')}>Rename {policy}</button>}
      </div>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {notes.map((n) => <p key={n} className="msim-warning" role="status">{n}</p>)}
      {!policy && <p className="msim-note">There is no policy set yet: name one.</p>}
      {policy && !shown && !error && <p className="msim-note">Reading the policies.</p>}
      {policy && shown && (
        <>
          {entry && entry.on === 0 && <p className="msim-warning" role="status">Every row of {policy} is off, so it changes nothing.</p>}
          {shown.problems.map((p) => <p key={p} className="msim-warning" role="status">{p}</p>)}
          {shown.groups.map((g) => {
            const blocks = shown.blocks.filter((b) => b.group === g.group);
            const names = new Set(blocks.map((b) => b.block));
            const rows = shown.rows.filter((r) => r.block && names.has(r.block)).length;
            return (
              <Fold key={`${policy}/${g.group}`} title={g.title} note={rows ? `${rows} row(s)` : 'nothing stated'} open={rows > 0}>
                {blocks.map((b) => (
                  <BlockPart key={b.block} block={b} said={shown} choose={change} look={look} about={(ids) => <About ids={ids} formulas={formulas} registry={registry} />} />
                ))}
              </Fold>
            );
          })}
          {stated && <RulesPart key={`${policy}/rules`} said={shown} choose={change} />}
          {stated && shown.rules.active && (
            <Fold key={`${policy}/options`} title="What a project may choose" note={shown.year === null ? '' : `decided in ${shown.year}`} open={false}>
              <Options said={shown} sheets={sheets} saved={saved} />
            </Fold>
          )}
          {other.length > 0 && (
            <OtherRows
              note="No part reads the instrument of these rows, or they are for nobody. They are kept." columns={['instrument', 'applies_to', 'region', 'value', 'unit', 'active']}
              rows={other.map((r) => ({ at: r.row - 1, row: { instrument: r.instrument, applies_to: r.applies_to, region: r.region, value: r.value as Row[string], unit: r.unit, active: r.on === false ? 'off' : '' } }))}
              onRemove={(at) => { if (answer?.of[POLICIES] === sheets[POLICIES]) void onEdit(POLICIES, removeRows([at])); }}
            />
          )}
          {stated && <Fold key={`${policy}/holds`} title="What holds for each project and plant" note={shown.year === null ? '' : `projects decided and plants run in ${shown.year}`} open><Holding said={shown} /></Fold>}
          {stated && (
            <Fold key={`${policy}/compare`} title="WACC and needed price" note={`${policy} against ${cfg.against || 'no policy'}`} open={false}>
              <ComparePolicies year={year} actor={cfg.actor ?? ''} against={cfg.against ?? ''} policies={[policy]} label={`Compare ${policy}`} saved={saved} of={comparing}>
                <label className="msim-field"><span>Compare with</span>
                  <select aria-label="Compare with" value={cfg.against ?? ''} onChange={(e) => setCfg({ ...cfg, against: e.target.value })}>
                    <option value="">No policy</option>
                    {cfg.against && !sets.includes(cfg.against) && <option value={cfg.against}>{cfg.against} (gone)</option>}
                    {sets.filter((p) => p !== policy).map((p) => <option key={p} value={p}>{p}</option>)}
                  </select>
                </label>
                <label className="msim-field"><span>Company</span>
                  <select aria-label="Company that builds" value={cfg.actor ?? ''} onChange={(e) => setCfg({ ...cfg, actor: e.target.value })}>
                    <option value="">The only one who may build</option>
                    {shown.targets.filter((t) => t.kind === 'actor').map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
                  </select>
                </label>
              </ComparePolicies>
            </Fold>
          )}
        </>
      )}
    </>
  );
}
