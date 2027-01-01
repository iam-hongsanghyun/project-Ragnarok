/**
 * ChainView — the Chain tab: the plans a rolling run follows (yearly limits, storage levels) and the settings that decide
 * how closely it follows them.
 *
 * A plan is typed in, or made by an MT run: one coarse solve of the whole run window, an ordinary job of the queue. What
 * it made is shown first and reaches the project only with Apply.
 *
 * The user composes the chain from cards (`Compose.tsx`): stages, their order and settings, what passes and how, or a template.
 *
 * "Run chain" does it at once: LT chooses the capacities that are free, PASA gives dates to maintenance that has none, then MT, then a rolling run (ST) on its plans, as one job. What passes and the ST windows are
 * the chain definition, a project setting too (`CHAIN_DEFINITION_KEY`). Its results are compared in the sub-tab Results, and ST alone can be
 * solved again with the definition and settings now on the screen.
 *
 * With a reliability target on, LT and PASA take turns in that job until PASA measures the target, and the results show every pass.
 *
 * With forced outages on, ST is solved once per outage sample in that job, and the results show mean and range.
 *
 * Plans are rows of the workbook sheet `RAGNAROK_ChainPaths`, edited through the backend so that the screen and the MCP
 * tools share one check. Settings are a project setting (`CHAIN_SETTINGS_KEY` in localStorage, saved in `_app_state`);
 * their labels, units, bounds and measured effects come from the backend.
 */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { SectionTab, SectionTabs, ViewPaneHeader, ViewPanel } from 'app/components/primitives';
import {
  applyCapacities, applyMadePlan, buildChainPaths, CHAIN_DEFINITION_KEY, CHAIN_SETTINGS_KEY, compareChainRun, deleteChainPath, getChainPaths,
  getChainRuns, getChainTables, getMadePlan, planLinks, setInflowScenarios, pointsToText, previewChain, rerunChainSt, runChain, setChainPath,
  STANDARD_CHAIN, textToPoints, type ChainComparison, type ChainDefinition, type AdequacyFigures, type ChainAdequacy, type ChainFigures,
  type ChainOutages, type OutagePick, type ChosenCapacities, type ChainPeriods, type ChainRunRow, type ChainPreview, type ChainTables,
  type ChainPath, type ChainPathsInfo, type ChainSetting, type ChainSettings, type MadePlan, type PathEdit, type PathKind, type PlanUpdate,
  type SettingValue,
} from 'structure/stages/chain/api';
import { placeMaintenance, setMaintenance, setPartialOutages } from 'app/outages/api';
import type { QueueJob } from 'app/types';
import { progressLabel } from 'app/utils/runProgress';
import { addStage, withoutStages, withSetting } from './composition';
import { Compose, useChainCheck } from './Compose';
import { NumberField, TextField } from './fields';
import { Maintenance, OutageTable } from 'app/outages/Maintenance';
import { PartialOutages } from 'app/outages/PartialOutages';
import { NetworkResult, PasaRegionsPanel, usedNetworkSpecs } from './PasaRegions';
import { InflowScenariosPanel, MadeWaterResult, WaterResult } from './WaterValues';
import 'app/outages/outages.css';
import './chain.css';

const KIND_LABELS: Record<PathKind, string> = { yearly_limits: 'Yearly limit', storage_level: 'Storage level' };
const VALUE_HINT: Record<PathKind, string> = {
  yearly_limits: 'value = used since the start of the limit period (MWh or tCO2)',
  storage_level: 'value = stored energy (MWh)',
};

export interface ChainViewProps {
  /** The browser's workbook; the plans are read again when it changes. */
  model: object;
  hasModel: boolean;
  /** Push the browser's workbook to the session (the server reads the session). */
  onSessionSync: () => Promise<void>;
  /** Pull the session's sheets back after the server wrote them. */
  onSessionRefresh: () => Promise<void>;
  /** The run body of the screen's settings, as the Run button would send it. */
  buildRunBody: () => { scenario: object; options: object };
  /** The run queue, polled by the app. */
  jobs: QueueJob[];
  /** Read the queue now. */
  onQueued: () => void;
}

function SettingsTable({ specs, stated, onChange }: {
  specs: ChainSetting[];
  stated: ChainSettings;
  onChange: (key: string, value: SettingValue | null) => void;
}) {
  return (
    <table className="chain-table">
      <thead><tr><th>Setting</th><th>Value</th><th>Unit</th><th>What it does</th></tr></thead>
      <tbody>
        {specs.map((s) => {
          const isSet = s.key in stated;
          const value = isSet ? stated[s.key] : s.startingValue;
          return (
            <tr key={s.key}>
              <td>{s.label}</td>
              <td>
                {s.choices.length
                  ? (
                    <select aria-label={s.label} value={String(value)} onChange={(e) => onChange(s.key, e.target.value)}>
                      {s.choices.map((c) => <option key={c} value={c}>{c}</option>)}
                    </select>
                  )
                  : s.text
                    ? <TextField label={s.label} value={value} onCommit={(v) => onChange(s.key, v)} />
                    : <NumberField label={s.label} value={value} bounds={s} placeholder={s.startingValue === null ? 'not stated' : undefined} onCommit={(v) => onChange(s.key, v)} />}
                {isSet
                  ? <button type="button" className="chain-link" onClick={() => onChange(s.key, null)}>Back to {String(s.startingValue ?? '') || 'blank'}</button>
                  : <span className="chain-muted"> starting value</span>}
              </td>
              <td className="chain-muted">{s.unit}</td>
              <td>{s.meaning}{s.effect && <p className="chain-effect">{s.effect}</p>}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** What names a plan: a limit or storage may have one plan per investment period. */
const planRef = (p: ChainPath) => ({ kind: p.kind, name: p.name, ...(p.period == null ? {} : { period: p.period }) });
const planLabel = (p: ChainPath) => (p.period == null ? p.name : `${p.name} ${p.period}`);

function PathEditor({ path, info, busy, onSave, onCancel }: {
  /** null = a new plan. */
  path: ChainPath | null;
  info: ChainPathsInfo;
  busy: boolean;
  onSave: (edit: PathEdit) => void;
  onCancel: () => void;
}) {
  const [kind, setKind] = React.useState<PathKind>(path?.kind ?? 'yearly_limits');
  const [name, setName] = React.useState(path?.name ?? '');
  const [period, setPeriod] = React.useState('');
  const [text, setText] = React.useState(() => pointsToText(path?.rows ?? []));
  const [error, setError] = React.useState<string | null>(null);
  const targets = info.canFollow[kind];
  const target = targets.find((t) => t.name === name);

  const save = () => {
    try {
      const rows = textToPoints(text);
      if (!rows.length) throw new Error('Write at least one line.');
      if (period.trim() && !/^\d+$/.test(period.trim())) throw new Error('Investment period must be a year.');
      setError(null);
      onSave({ ...(path ? planRef(path) : { kind, name: name.trim(), ...(period.trim() ? { period: Number(period) } : {}) }), rows, ...(path ? {} : { unit: target?.unit }) });
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="chain-editor">
      {!path && (
        <div className="chain-row">
          <label className="chain-field">
            <span>What it plans</span>
            <select value={kind} onChange={(e) => { setKind(e.target.value as PathKind); setName(''); }}>
              {(Object.keys(KIND_LABELS) as PathKind[]).map((k) => <option key={k} value={k}>{KIND_LABELS[k]}</option>)}
            </select>
          </label>
          <label className="chain-field">
            <span>Name</span>
            <input type="text" value={name} list="chain-targets" aria-label="Name of the limit or storage" onChange={(e) => setName(e.target.value)} />
            <datalist id="chain-targets">{targets.map((t) => <option key={t.name} value={t.name} />)}</datalist>
          </label>
          <label className="chain-field">
            <span>Investment period (blank = a run of one year)</span>
            <input type="text" value={period} inputMode="numeric" aria-label="Investment period of the plan" placeholder="none" onChange={(e) => setPeriod(e.target.value)} />
          </label>
          {target?.total !== undefined && target.total !== null && <span className="chain-muted">Total {target.total} {target.unit}</span>}
          {!targets.length && <span className="chain-muted">The workbook has no {KIND_LABELS[kind].toLowerCase()} to plan.</span>}
        </div>
      )}
      <label className="chain-field">
        <span>One line per point: time, value, price. {VALUE_HINT[kind]}, linear in between; price in currency per unit. Paste from a spreadsheet works.</span>
        <textarea value={text} rows={8} spellCheck={false} aria-label="Points of the plan" placeholder={'2030-01-01 00:00\t0\t25\n2030-12-31 23:00\t1000000\t25'}
          onChange={(e) => setText(e.target.value)} />
      </label>
      {error && <p className="chain-error" role="alert">{error}</p>}
      <div className="chain-row">
        <button type="button" className="primary-button sm" disabled={busy || !name.trim()} onClick={save}>Save plan</button>
        <button type="button" className="ghost-button sm" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

const ACTIVE = ['queued', 'staged', 'running'];

function MtPlan({ specs, stated, jobs, busy, onSetting, onBuild, onApply }: {
  specs: ChainSetting[];
  stated: ChainSettings;
  jobs: QueueJob[];
  busy: boolean;
  onSetting: (key: string, value: SettingValue | null) => void;
  /** Queue the MT run; resolves to its job id, or null when it could not be queued. */
  onBuild: () => Promise<string | null>;
  onApply: (run: string, names?: string[]) => void;
}) {
  const [made, setMade] = React.useState<MadePlan | null>(null);
  const [jobId, setJobId] = React.useState<string | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  const job = jobs.find((j) => j.id === jobId);
  const running = !!jobId && (!job || ACTIVE.includes(job.status));
  const finished = job && !ACTIVE.includes(job.status) ? job.status : '';

  // The newest plan: when the tab opens, and again when the run queued here has finished.
  React.useEffect(() => {
    let live = true;
    getMadePlan().then(
      (next) => { if (live) { setMade(next); setProblem(null); } },
      (e: Error) => { if (live) setProblem(e.message); },
    );
    return () => { live = false; };
  }, [finished]);

  return (
    <section className="chain-section">
      <div className="chain-row">
        <h4>Make plans with an MT run</h4>
        <button type="button" className="primary-button sm" disabled={busy || running}
          onClick={() => void onBuild().then((id) => { if (id) setJobId(id); })}>Make plans</button>
        {running && <span className="chain-muted" role="status">{job ? `The MT run is ${job.status}.` : 'The MT run is queued.'}</span>}
      </div>
      <p className="chain-note">
        An MT (medium-term) run solves the whole run window once on coarse time steps and reads from it how much of each
        yearly limit to use by each date, how full each long storage should be, and what they are worth. It uses the run
        settings of the Run button, with capacities fixed and rolling off. The project changes only when you apply the result.
      </p>
      {finished === 'error' && <p className="chain-error" role="alert">The MT run failed: {job?.error ?? 'see Run → Queue.'}</p>}
      {finished === 'cancelled' && <p className="chain-warning" role="status">The MT run was cancelled.</p>}
      <SettingsTable specs={specs} stated={stated} onChange={onSetting} />
      {problem && <p className="chain-error" role="alert">{problem}</p>}
      {made?.run && (
        <>
          <div className="chain-row">
            <h4>Result of {made.run}</h4>
            <span className="chain-muted">{made.stepHours} h steps, unit commitment {made.commitment}, {made.runStart?.slice(0, 10)} to {made.runEnd?.slice(0, 10)}</span>
            {made.paths.length > 0 && (
              <button type="button" className="primary-button sm" disabled={busy} onClick={() => onApply(made.run as string)}>Apply all</button>
            )}
          </div>
          {made.paths.length > 0 ? (
            <table className="chain-table">
              <thead><tr><th>Plan</th><th>Price</th><th>Points</th><th>Last value</th><th /></tr></thead>
              <tbody>
                {made.paths.map((p) => (
                  <tr key={`${p.kind}/${p.name}`}>
                    <td><strong>{p.name}</strong><br /><span className="chain-muted">{KIND_LABELS[p.kind]}</span></td>
                    <td>{priceText(p)}</td>
                    <td title={`${p.firstTime} to ${p.lastTime}`}>{p.points}</td>
                    <td>{shortNumber(p.lastValue)} {p.unit}</td>
                    <td className="chain-row-actions">
                      <button type="button" className="ghost-button sm" disabled={busy} aria-label={`Apply ${p.name}`}
                        onClick={() => onApply(made.run as string, [p.name])}>Apply</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <p className="chain-note">This run found no limit or long storage to plan.</p>}
          {made.hasWaterValues && <MadeWaterResult run={made.run} />}
          {made.leftOut.length > 0 && (
            <details className="chain-note"><summary>{made.leftOut.length} without a plan</summary><ul>{made.leftOut.map((t) => <li key={t}>{t}</li>)}</ul></details>
          )}
        </>
      )}
    </section>
  );
}

function useChainDefinition() {
  const [saved, setSaved] = usePersistedState<ChainDefinition>(CHAIN_DEFINITION_KEY, STANDARD_CHAIN);
  return [Array.isArray(saved?.stages) && Array.isArray(saved?.links) ? saved : STANDARD_CHAIN, setSaved] as const;
}

const OPTIONAL_STAGES: { kind: string; name: string; text: string }[] = [
  { kind: 'invest', name: 'LT chooses capacities', text: 'LT: choose the capacities that are extendable, then keep them fixed' },
  { kind: 'adequacy', name: 'PASA places maintenance', text: 'PASA: place maintenance, for units that need it and have no dates' },
];

function ChainRun({ definition, onDefinition, tables, outageSpecs, loopSpecs, stated, onSetting, band, method, jobs, busy, onCheck, onRun }: {
  definition: ChainDefinition;
  onDefinition: (definition: ChainDefinition) => void;
  /** What a chain can be made of. */
  tables: ChainTables;
  /** Forced outages: whether units fail, and how. */
  outageSpecs: ChainSetting[];
  /** Building to a reliability target. */
  loopSpecs: ChainSetting[];
  stated: ChainSettings;
  onSetting: (key: string, value: SettingValue | null) => void;
  /** The module settings a link without its own method or band uses. */
  band: string;
  method: string;
  jobs: QueueJob[];
  busy: boolean;
  onCheck: (definition: ChainDefinition) => Promise<ChainPreview | null>;
  /** Queue the run; resolves to its job id, or null when it could not be queued. */
  onRun: (definition: ChainDefinition) => Promise<string | null>;
}) {
  const [jobId, setJobId] = React.useState<string | null>(null);
  const [preview, setPreview] = React.useState<ChainPreview | null>(null);
  const job = jobs.find((j) => j.id === jobId);
  const running = !!jobId && (!job || ACTIVE.includes(job.status));

  const save = (next: ChainDefinition) => { setPreview(null); onDefinition(next); };
  const { seen, failed } = useChainCheck(definition);
  const blocked = !!seen?.problems.length;
  // A stage may state a setting itself. The switches of the run then show and change that value, not the project's.
  const ownerOf = (key: string) => definition.stages.find((s) => s.settings && key in s.settings);
  const own: ChainSettings = Object.assign({}, ...definition.stages.map((s) => s.settings ?? {}));
  const values = { ...stated, ...own };
  const valueOf = (key: string) => values[key] ?? [...outageSpecs, ...loopSpecs].find((s) => s.key === key)?.startingValue;
  const change = (key: string, value: SettingValue | null) => {
    setPreview(null);
    const owner = ownerOf(key);
    if (owner) onDefinition(withSetting(definition, owner.id, key, value, tables, stated));
    else onSetting(key, value);
  };
  /** A switch goes back to off; a stage that states it keeps saying so. */
  const turn = (key: string, value: string) => change(key, value === 'off' && !ownerOf(key) ? null : value);
  /** "Back to" leads from a stage's own value to the project's. */
  const shown = (specs: ChainSetting[]) => specs.map((s) => (s.key in own ? { ...s, startingValue: stated[s.key] ?? s.startingValue } : s));
  const outages = valueOf('outages') ?? 'off';
  const ranks = outages === 'samples' && (valueOf('outagePick') ?? 'first') !== 'first';
  const networkSpecs = usedNetworkSpecs(loopSpecs, valueOf);
  // The number of samples PASA draws also sets how many are ranked for ST.
  const usedSpecs = [
    ...outageSpecs.filter((s) => s.key !== 'outages' && outages === 'samples'),
    ...(ranks ? loopSpecs.filter((s) => ['loleSamples', 'pasaReserve'].includes(s.key) || (s.group === 'network' && networkSpecs.includes(s))) : []),
  ];
  const loop = valueOf('adequacyLoop') === 'on';
  const hasStages = (['invest', 'adequacy'] as const).every((kind) => definition.stages.some((s) => s.kind === kind));
  // PASA needs these settings of the outages too; those that forced outages already show are in the sub-tab of the outages.
  const usedLoopSpecs = [...loopSpecs.filter((s) => s.key !== 'adequacyLoop' && !usedSpecs.includes(s) && (s.group !== 'network' || networkSpecs.includes(s))), ...outageSpecs.filter((s) => s.key === 'largeUnitWarnPct' && (outages === 'off' || !usedSpecs.includes(s)))];
  const status = !job ? 'Queued.' : job.progress ? `${progressLabel(job.progress)}.` : `The run is ${job.status}.`;

  return (
    <section className="chain-section">
      <div className="chain-row">
        <h4>Run the chain</h4>
        <button type="button" className="primary-button sm" disabled={busy || running || blocked}
          onClick={() => { setPreview(null); void onRun(definition).then((id) => { if (id) setJobId(id); }); }}>Run chain</button>
        <button type="button" className="ghost-button sm" disabled={busy || blocked}
          onClick={() => void onCheck(definition).then(setPreview)}>Check</button>
        {running && <span className="chain-muted" role="status">{status}</span>}
        {job?.status === 'done' && <span role="status">Finished. The result is {job.runName ?? 'the newest run'}; it is compared with its MT run under Results.</span>}
      </div>
      <p className="chain-note">
        One run in steps. LT chooses the capacities that are extendable. PASA gives dates to maintenance that has none. MT then solves the whole run window on coarse time steps and makes the plans; ST then solves it in
        windows and follows them. Capacities, dates and plans stay in the run: the project does not change. MT uses the settings
        under "Make plans with an MT run" (sub-tab Plans), unless its card states its own; everything else comes from the run settings of the Run button.
        When those have a multi-year pathway, LT solves all investment periods together, and PASA, MT and ST then run for each period as a year of its own. Without LT, limits over all periods are divided by years. A reliability target holds in every period.
      </p>
      {job?.status === 'error' && <p className="chain-error" role="alert">The run failed. {job.error ?? 'See Run → Queue.'}</p>}
      {job?.status === 'cancelled' && <p className="chain-warning" role="status">The run was cancelled.</p>}
      <SectionTabs id="chainRun" label="What the chain runs">
        <SectionTab id="stages" label="Stages and links">
          {OPTIONAL_STAGES.map((o) => (
            <label key={o.kind}>
              <input type="checkbox" aria-label={o.name} checked={definition.stages.some((s) => s.kind === o.kind)}
                onChange={(e) => save(e.target.checked ? addStage(definition, o.kind, tables) : withoutStages(definition, (s) => s.kind === o.kind, tables))} />{' '}
              {o.text}
            </label>
          ))}
          <Compose definition={definition} onDefinition={save} tables={tables} seen={seen} failed={failed} stated={stated} method={method} band={band} busy={busy} />
        </SectionTab>
        {outageSpecs.length > 0 && (
          <SectionTab id="outages" label="Outages">
            <div className="chain-row">
              <label className="chain-field">
                <span>Forced outages</span>
                <select aria-label="Forced outages" value={String(outages)}
                  onChange={(e) => turn('outages', e.target.value)}>
                  <option value="off">Off: no unit fails</option>
                  <option value="average">Average: every unit smaller by its outage rate</option>
                  <option value="samples">Samples: units fail, ST solved once per sample</option>
                </select>
              </label>
              {outages === 'samples' && <span className="chain-muted">{String(valueOf('outageSamples'))} ST run(s), one after the other{ranks && `, chosen from the ${String(valueOf('loleSamples'))} samples that PASA ranks`}</span>}
            </div>
            {outages !== 'off' && (
              <>
                <p className="chain-note">
                  Dispatchable generators fail, and links that state a rate. The columns <code>forced_outage_rate</code> (share of time),{' '}
                  <code>mean_time_to_repair</code> (h) and <code>outage_unit_mw</code> (size of one unit, for a row that stands for several) set
                  one unit; <em>Partial outages</em> (sub-tab PASA) adds a state in which a part is left. LT and MT always use the average, since they must not know when a unit fails.
                </p>
                <SettingsTable specs={shown(usedSpecs)} stated={values} onChange={change} />
              </>
            )}
          </SectionTab>
        )}
        {loopSpecs.length > 0 && (
          <SectionTab id="reliability" label="Reliability target" problem={loop && !hasStages && 'This needs the LT and PASA stages.'}>
            <label className="chain-row">
              <input type="checkbox" aria-label="Build to a reliability target" checked={loop}
                onChange={(e) => turn('adequacyLoop', e.target.checked ? 'on' : 'off')} />
              <span>Build to a reliability target: LT builds more until PASA measures it</span>
            </label>
            {loop && !hasStages && <p className="chain-warning" role="status">This needs the LT and PASA stages. Switch both on.</p>}
            {loop && (
              <>
                <p className="chain-note">
                  PASA draws outages on the capacities LT chose and counts the hours per year without enough power (LOLE). Above the target, LT is
                  solved again and must build more firm capacity. Units fail by the same columns and settings as under <em>Forced outages</em>, also
                  when that is off. An extendable row that stands for several units needs <code>outage_unit_mw</code>: without it the row fails as one
                  block, and building more of it does not lower LOLE. PASA sees the electric system as one bus, so it does not see a shortfall behind a line.
                </p>
                <SettingsTable specs={shown(usedLoopSpecs)} stated={values} onChange={change} />
              </>
            )}
          </SectionTab>
        )}
      </SectionTabs>
      {preview && !preview.canRun && <p className="chain-error" role="alert">It cannot run: {preview.problem}</p>}
      {preview?.canRun && preview.mt && preview.st && (
        <p className="chain-note" role="status">
          It can run.{!!preview.periods?.length && (preview.definition?.stages.some((s) => s.kind === 'invest')
            ? ` LT solves ${preview.periods.length} investment period(s) together (${preview.periods.map((p) => p.period).join(', ')}); the other stages run once for each.`
            : ` The stages run once for each of ${preview.periods.length} investment period(s) (${preview.periods.map((p) => p.period).join(', ')}). Without LT, limits over all periods are divided by years.`)} MT: {preview.mt.stepHours} h steps, unit commitment {preview.mt.commitment}{!!preview.mt.inflowScenarios && (preview.mt.sddp ? `, SDDP over ${preview.mt.sddp.stages} stages with ${preview.mt.sddp.outcomes} inflow scenario(s)` : `, mean of ${preview.mt.inflowScenarios} inflow scenario(s)`)}. ST: {preview.st.window === 'month'
            ? `one window per month, ${preview.st.lookaheadDays ?? 0} days look-ahead`
            : preview.st.windowHours != null ? `${preview.st.windowHours} h windows, ${preview.st.overlapHours ?? 0} h look-ahead` : 'windows of the rolling run settings'}.{' '}
          The workbook has {preview.canPlan.yearly_limits} yearly limit(s) and {preview.canPlan.storage_level} storage(s) that could get a plan.
          {!!preview.free?.length && preview.lt && ` LT chooses the capacity of ${preview.free.length} asset(s) on ${preview.lt.ltStepHours} h steps.`}
          {preview.retirement && ' LT also chooses how much of the units that may retire is kept (Retirement, under Generation, Renewables and Storage).'}
          {!!preview.waiting?.length && ` PASA gives dates to ${preview.waiting.length} unit(s).`}
          {preview.outages && preview.outages.mode !== 'off' && ` ${preview.outages.units.length} unit(s) can fail${preview.outages.units.some((u) => u.partialRate) ? `, ${preview.outages.units.filter((u) => u.partialRate).length} of them also in part` : ''}.`}
          {preview.adequacy?.adequacyLoop === 'on' && ` LT is solved at most ${preview.adequacy.maxRounds} more time(s) to reach a LOLE of ${preview.adequacy.loleTarget ?? '(not stated: enter the target)'} h per year.`}
        </p>
      )}
    </section>
  );
}

const FIGURES: { key: keyof ChainFigures; label: string; unit: (currency: string) => string }[] = [
  { key: 'cost', label: 'Cost, load shedding and missing reserve included', unit: (c) => c },
  { key: 'sheddingCost', label: 'Cost of load shedding', unit: (c) => c },
  { key: 'shedMwh', label: 'Load shed', unit: () => 'MWh' },
  { key: 'emissionsTco2', label: 'Emissions', unit: () => 'tCO2' },
  { key: 'averagePrice', label: 'Average price', unit: (c) => `${c}/MWh` },
];
const RESERVE_SHORT: (typeof FIGURES)[number] = { key: 'reserveShortMwh', label: 'Reserve missing', unit: () => 'MWh' };
/** The rows to show: missing reserve only where a run could have any. */
const figuresFor = (...runs: ({ reserveShortMwh?: unknown } | null | undefined)[]) => (runs.some((r) => r?.reserveShortMwh != null) ? [...FIGURES, RESERVE_SHORT] : FIGURES);
const grouped = (n: number | null | undefined) => (n == null ? 'not known' : Number(n.toPrecision(6)).toLocaleString('en-US', { maximumFractionDigits: 6 }));

/** Every investment period of a pathway, and their weighted total. */
function Years({ years, currency, run, onShow }: { years: ChainPeriods; currency: string; run: string; onShow: (run: string) => void }) {
  const cell = (n: number | null) => (n == null ? 'no result' : grouped(n));
  const reserve = years.rows.some((y) => y.reserveShortMwh != null);
  return (
    <>
      <h4>Investment periods</h4>
      <p className="chain-note">
        {years.limitsNote ?? 'LT solved all periods together; each is then a year of its own.'} Costs are in {currency} for one year. The total is the sum of investment and ST cost times the weight.
        {years.total != null && years.atMostPercent != null && ` LT alone costs ${grouped(years.ltCost)} ${currency}, which no full solve can beat, so the total is at most ${Math.max(0, years.atMostPercent).toFixed(2)} % above the best possible cost.`}
      </p>
      <table className="chain-table">
        <thead><tr><th>Period</th><th>Years</th><th>Weight</th><th>Investment</th><th>MT cost</th><th>ST cost</th><th>ST against MT</th><th>Load shed (MWh)</th>{reserve && <th>Reserve missing (MWh)</th>}<th>Investment and ST</th><th>Details</th></tr></thead>
        <tbody>
          {years.rows.map((y) => (
            <tr key={y.period}>
              <td><strong>{y.period}</strong></td><td>{grouped(y.years)}</td><td>{grouped(y.weight)}</td><td>{grouped(y.investment)}</td>
              <td>{cell(y.mtCost)}</td><td>{cell(y.cost)}</td><td>{y.gapPercent == null ? '' : `${y.gapPercent >= 0 ? '+' : ''}${y.gapPercent.toFixed(2)} %`}</td>
              <td>{cell(y.shedMwh)}</td>{reserve && <td>{cell(y.reserveShortMwh ?? null)}</td>}<td>{cell(y.yearCost)}</td>
              <td>{y.run === run ? 'shown below' : y.run && <button type="button" className="ghost-button sm" onClick={() => onShow(y.run!)}>Show {y.period}</button>}</td>
            </tr>
          ))}
          <tr><td colSpan={reserve ? 9 : 8}><strong>Total, weighted</strong></td><td><strong>{cell(years.total)}</strong></td><td /></tr>
        </tbody>
      </table>
    </>
  );
}

function Capacities({ lt, periods, toTarget, currency, busy, onApply }: { lt: ChosenCapacities; periods: ChainPeriods | null; toTarget: boolean; currency: string; busy: boolean; onApply: () => void }) {
  return (
    <>
      <div className="chain-row">
        <h4>Capacities LT chose</h4>
        <button type="button" className="ghost-button sm" disabled={busy} title="Writes these values into the project. The assets are no longer extendable."
          onClick={onApply}>Apply capacities</button>
      </div>
      <p className="chain-note">
        Investment and fixed cost {grouped(lt.investment)} {currency}, for {periods ? `one year of ${periods.period}` : 'the run window'}. MT and ST do not hold it.
        {lt.chainCost != null && ` With it ${periods ? 'this year' : 'the chain'} costs ${grouped(lt.chainCost)} ${currency}.`}
        {lt.atMostPercent != null && ` LT alone costs ${grouped(lt.cost)} ${currency}, which no full solve can beat, so the chain is at most ${Math.max(0, lt.atMostPercent).toFixed(2)} % above the best possible cost${toTarget ? ' of a system with the same firm capacity and maintenance dates' : ''}.`}
        {lt.reserveShortMwh != null && ` LT leaves ${grouped(lt.reserveShortMwh)} MWh of reserve missing.`}
      </p>
      <table className="chain-table">
        <thead><tr><th>Asset</th><th>Carrier</th><th>Before</th>{periods ? periods.rows.map((y) => <th key={y.period}>In {y.period}</th>) : <th>Chosen</th>}<th>Unit</th></tr></thead>
        <tbody>
          {lt.capacities.map((c) => (
            <tr key={`${c.component}/${c.name}`}>
              <td><strong>{c.name}</strong><br /><span className="chain-muted">{c.component}</span></td>
              <td>{c.carrier}</td><td>{grouped(c.before)}</td>{periods
                ? periods.rows.map((y) => <td key={y.period}>{!c.periods || c.periods.includes(y.period) ? grouped(c.value) : 'none'}</td>)
                : <td>{grouped(c.value)}</td>}<td className="chain-muted">{c.unit}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

const SHOWN: Record<NonNullable<ChainOutages['show']>, string> = {
  mean: 'the one with cost nearest the mean', median: 'the one with the median cost', highest: 'the one with the highest cost', lowest: 'the one with the lowest cost',
};
const RANKED: Record<NonNullable<ChainOutages['rankBy']>, string> = {
  unserved: 'unserved energy, then by the smallest reserve margin', hours: 'the hours in which something is missing, then by unserved energy', margin: 'the smallest reserve margin, then by unserved energy',
};

const ENDED: Record<ChainAdequacy['status'], string> = {
  met: 'The target is met.',
  tolerance: 'The target is not met, but less is missing than the tolerance.',
  rounds: 'The target is not met: the most LT runs were used. The chain went on with the pass that is nearest the target.',
  fixed: 'The target is not met: no asset is extendable, so nothing could be built.',
};

/** What differs when there are several investment periods. */
const ENDED_YEARS: Partial<Record<ChainAdequacy['status'], string>> = {
  rounds: 'The target is not met in every period: the most LT runs were used. The chain went on with the pass whose worst period is nearest the target.',
  fixed: 'The target is not met in every period: no asset that exists where capacity is missing is extendable.',
};

/** Every pass of LT and PASA, and whether the target is met. */
function Adequacy({ adequacy, currency }: { adequacy: ChainAdequacy; currency: string }) {
  const cell = (n: number | null | undefined) => (n == null ? '-' : grouped(n));
  const years = adequacy.periods;
  const missed = years?.filter((y) => !y.met) ?? [];
  const energy = adequacy.measure === 'eue';
  const measured = (y: { lole?: number; eue?: number }) => (energy ? y.eue : y.lole);
  const [name, unit] = energy ? ['Unserved energy', 'MWh per year'] : ['LOLE', 'h per year'];
  return (
    <>
      <h4>Reliability target</h4>
      <p className="chain-note">
        {name} {years ? years.map((y) => `${cell(measured(y))} in ${y.period}`).join(', ') : cell(measured(adequacy))} {unit}, target {grouped(adequacy.target)}{years && ' in every period'}, after {adequacy.passes.length} pass(es) of LT and PASA. {(years && ENDED_YEARS[adequacy.status]) ?? ENDED[adequacy.status]}
        {missed.length > 0 && ` Missing: ${missed.map((y) => `${grouped(y.shortfallMw)} MW of firm capacity in ${y.period}`).join(', ')}.`}
        {' '}It is measured on the capacities below, with {adequacy.samples} outage sample(s), seed {adequacy.seed}.{adequacy.reserve && ` ${adequacy.reserve.note}`}
      </p>
      <table className="chain-table">
        <thead>
          <tr>
            <th>Pass</th>{years && <th>Period</th>}<th>Firm capacity asked of LT (MW)</th><th>Firm capacity built (MW)</th><th>{name} ({unit})</th><th>Standard error</th>
            <th>Still missing (MW)</th><th>Investment ({currency})</th>
          </tr>
        </thead>
        <tbody>
          {adequacy.passes.flatMap((p) => (p.periods ?? [p]).map((y: Partial<AdequacyFigures> & { period?: number }, i) => (
            <tr key={`${p.pass}/${y.period ?? ''}`}>
              <td>{i === 0 && <>{p.pass}{p.pass === adequacy.used ? ' (used)' : ''}</>}</td>{years && <td>{y.period}</td>}
              <td>{cell(y.requiredMw)}</td><td>{cell(y.firmMw)}</td><td>{cell(measured(y))}</td>
              <td>{cell(y.standardError)}</td><td>{cell(y.shortfallMw)}</td><td>{i === 0 && cell(p.investment)}</td>
            </tr>
          )))}
        </tbody>
      </table>
      {adequacy.network && <NetworkResult network={adequacy.network} />}
      {years?.map((y) => y.network && <NetworkResult key={y.period} network={y.network} period={y.period} />)}
      {adequacy.credits.length > 0 && (
        <details className="chain-note">
          <summary>Firm capacity per MW of each asset LT can size</summary>
          <table className="chain-table">
            <thead><tr><th>Asset</th>{years && <th>Period</th>}<th>Credit (MW per MW)</th></tr></thead>
            <tbody>
              {adequacy.credits.map((c) => (
                <tr key={`${c.component}/${c.name}/${c.period ?? ''}`}><td><strong>{c.name}</strong> <span className="chain-muted">{c.component}</span></td>{years && <td>{c.period}</td>}<td>{c.credit.toFixed(3)}</td></tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </>
  );
}

const PICKED: Record<OutagePick, string> = {
  first: 'ST solved the first samples drawn; they were not ranked.',
  middle: 'ST solved the middle one of each equal group of the ranking.',
  groups: 'ST solved one sample at random from each equal group of the ranking.',
};

/** Mean, standard error and range over the outage samples, then each sample. */
function Outages({ outages, currency }: { outages: ChainOutages; currency: string }) {
  if (outages.mode === 'average') {
    return <p className="chain-note">Forced outages: {outages.units.length} unit(s) were smaller by their mean outage loss in the whole run. No unit failed at a certain time.</p>;
  }
  const { spread, samples } = outages;
  const ranked = !!outages.ranked;
  const figures = figuresFor(spread, ...samples);
  const renewed = samples.some((s) => s.planUpdates != null);
  const cell = (n: number | null | undefined) => (n == null ? '-' : grouped(n));
  return (
    <>
      <h4>ST over {samples.length} outage sample(s)</h4>
      {spread && (
        <table className="chain-table">
          <thead><tr><th /><th>Mean</th><th>Standard error</th><th>Lowest</th><th>Highest</th><th>Unit</th></tr></thead>
          <tbody>
            {figures.map((f) => {
              const s = spread[f.key];
              return (
                <tr key={f.label}>
                  <td>{f.label}</td><td>{cell(s?.mean)}</td><td>{cell(s?.standardError)}</td><td>{cell(s?.lowest)}</td><td>{cell(s?.highest)}</td>
                  <td className="chain-muted">{f.unit(currency)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      <p className="chain-note">
        The ST run above is sample {outages.shown}, {SHOWN[outages.show ?? 'mean']}: hourly results show one year that can happen.
        {samples.length === 1 && ' One sample is an example, not an average.'}
        {' '}ST knows the outages inside its own window, so a long window prepares for them.
      </p>
      <p className="chain-note">
        {ranked
          ? <>PASA ranked {outages.ranked} samples by {RANKED[outages.rankBy ?? 'unserved']}, {outages.network ? `with ${outages.network.regions.length} regions` : 'with the system as one bus'}. {PICKED[outages.pick ?? 'first']}{outages.reserve && ` ${outages.reserve.note}`}</>
          : PICKED.first}
      </p>
      {outages.network && <NetworkResult network={outages.network} />}
      <details className="chain-note">
        <summary>Every sample (seed {outages.seed})</summary>
        <table className="chain-table">
          <thead><tr><th>Sample</th>{ranked && <><th>Rank (1 = hardest)</th><th>Unserved in PASA (MWh per year)</th><th>Smallest reserve margin (MW)</th></>}<th>Outages</th>{renewed && <th>Plans made again</th>}{figures.map((f) => <th key={f.label}>{f.label} ({f.unit(currency)})</th>)}</tr></thead>
          <tbody>
            {samples.map((s) => (
              <tr key={s.sample}>
                <td>{s.sample}{s.failedWindow ? `: no solution in window ${s.failedWindow}` : ''}</td>
                {ranked && <><td>{cell(s.rank)}</td><td>{cell(s.unservedMwh)}</td><td>{cell(s.marginMw)}</td></>}
                <td>{s.outages}</td>
                {renewed && <td>{s.planUpdates ?? '-'}</td>}
                {figures.map((f) => <td key={f.label}>{s.failedWindow ? '-' : cell(s[f.key])}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  );
}

/** When MT was solved again during ST, and why. */
function Updates({ updates, sample }: { updates: PlanUpdate[]; sample?: number }) {
  const where = sample == null ? 'this ST run' : `the ST run shown (sample ${sample})`;
  if (!updates.length) return <p className="chain-note">The plans were not made again in {where}: nothing called for it.</p>;
  return (
    <details className="chain-note">
      <summary>Plans made again {updates.filter((u) => u.problem == null).length} time(s) in {where}</summary>
      <table className="chain-table">
        <thead><tr><th>Before window</th><th>From</th><th>Why</th><th>New plans</th><th>Time (s)</th></tr></thead>
        <tbody>
          {updates.map((u) => (
            <tr key={u.window}>
              <td>{u.window}</td><td>{u.time}</td><td>{u.reason}</td>
              <td>{u.problem ? `none, the old plans stayed: ${u.problem}` : u.plans.join(', ') || 'none: what is left fits into one window'}</td>
              <td>{u.seconds.toFixed(1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

function ChainResults({ definition, specs, stated, jobs, busy, onSetting, onAgain, onCapacities }: {
  definition: ChainDefinition;
  /** When to warn. */
  specs: ChainSetting[];
  stated: ChainSettings;
  jobs: QueueJob[];
  busy: boolean;
  onSetting: (key: string, value: SettingValue | null) => void;
  /** Queue ST again; resolves to its job id, or null when it could not be queued. */
  onAgain: (run: string) => Promise<string | null>;
  /** Write the capacities of this run into the project. */
  onCapacities: (run: string) => void;
}) {
  const [rows, setRows] = React.useState<ChainRunRow[]>([]);
  const [chosen, setChosen] = React.useState<string | null>(null);
  const [seen, setSeen] = React.useState<ChainComparison | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [jobId, setJobId] = React.useState<string | null>(null);
  const job = jobs.find((j) => j.id === jobId);
  const running = !!jobId && (!job || ACTIVE.includes(job.status));
  const finished = jobs.filter((j) => j.chain && j.status === 'done').map((j) => `${j.id}${j.finishedAt ?? ''}`).join();
  const run = rows.some((r) => r.run === chosen) ? chosen : rows[0]?.run ?? null;
  const fail = (e: Error) => setProblem(e.message);
  const thresholds = specs.map((s) => stated[s.key] ?? s.startingValue).join();

  // A run that has just finished is the one to look at.
  React.useEffect(() => {
    let live = true;
    getChainRuns().then((next) => { if (live) { setRows(next.runs); setChosen(null); } }, (e: Error) => { if (live) fail(e); });
    return () => { live = false; };
  }, [finished]);
  React.useEffect(() => {
    if (!run) { setSeen(null); return undefined; }
    let live = true;
    compareChainRun(run).then((next) => { if (live) { setSeen(next); setProblem(null); } }, (e: Error) => { if (live) { setSeen(null); fail(e); } });
    return () => { live = false; };
  }, [run, thresholds]);

  return (
    <section className="chain-section">
      <h4>Results of Run chain</h4>
      {!rows.length && !problem && <p className="chain-note">No chain has been run yet.</p>}
      {problem && <p className="chain-error" role="alert">{problem}</p>}
      {rows.length > 0 && (
        <table className="chain-table">
          <thead><tr><th>ST run</th><th>How ST was set</th><th>On the plans of</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.run}>
                <td><label><input type="radio" name="chain-run" checked={r.run === run} onChange={() => setChosen(r.run)} /> {r.run}{r.period != null && ` (${r.period})`}</label></td>
                <td>{r.about || 'not stored'}</td>
                <td className="chain-muted">{r.mtRun ?? 'deleted MT run'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {seen && seen.run === run && (
        <>
          {seen.warnings.map((w) => <p key={w} className="chain-warning" role="status">{w}</p>)}
          {seen.periods && <Years years={seen.periods} currency={seen.currency} run={seen.run} onShow={setChosen} />}
          {seen.periods && <h4>MT against ST in {seen.periods.period}</h4>}
          <table className="chain-table">
            <thead><tr><th /><th>MT{seen.mt?.stepHours ? ` (${seen.mt.stepHours} h steps)` : ''}</th><th>ST{seen.outages?.shown ? ` (outage sample ${seen.outages.shown})` : ''}</th><th>Unit</th></tr></thead>
            <tbody>
              {figuresFor(seen.mt, seen.st).map((f) => (
                <tr key={f.label}>
                  <td>{f.label}</td>
                  <td>{seen.mt ? grouped(seen.mt[f.key]) : 'no MT run'}</td>
                  <td>{grouped(seen.st[f.key])}</td>
                  <td className="chain-muted">{f.unit(seen.currency)}</td>
                </tr>
              ))}
              {seen.gapPercent != null && <tr><td>Cost of ST{seen.outages?.spread ? ', mean of the samples,' : ''} against MT</td><td /><td>{seen.gapPercent >= 0 ? '+' : ''}{seen.gapPercent.toFixed(2)}</td><td className="chain-muted">%</td></tr>}
            </tbody>
          </table>
          <p className="chain-note">
            MT has longer time steps and may leave out unit commitment, so it is usually cheaper. The difference holds that and the loss
            from solving in windows. It is not the distance of ST to the best possible result.
          </p>
          {seen.outages && <Outages outages={seen.outages} currency={seen.currency} />}
          {seen.updates && <Updates updates={seen.updates} sample={seen.outages?.mode === 'samples' ? seen.outages.shown : undefined} />}
          {seen.plans.length > 0 && (
            <table className="chain-table">
              <thead><tr><th>Plan</th><th>Followed by</th><th>Planned at the end</th><th>ST at the end</th><th>Most above the plan</th><th>Most below</th></tr></thead>
              <tbody>
                {seen.plans.map((p) => (
                  <tr key={`${p.kind}/${p.name}`}>
                    <td><strong>{p.name}</strong><br /><span className="chain-muted">{KIND_LABELS[p.kind]}</span></td>
                    <td>{p.method}{p.band != null ? ` ${p.band}` : ''}</td>
                    <td>{grouped(p.plannedEnd)} {p.unit}</td>
                    <td>{grouped(p.end)} {p.unit}</td>
                    <td>{grouped(p.above)} {p.unit}{p.above > 0 && <><br /><span className="chain-muted">{p.aboveTime}</span></>}</td>
                    <td>{grouped(p.below)} {p.unit}{p.below > 0 && <><br /><span className="chain-muted">{p.belowTime}</span></>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {seen.water && <WaterResult run={seen.run} water={seen.water} currency={seen.currency} />}
          {seen.adequacy && <Adequacy adequacy={seen.adequacy} currency={seen.currency} />}
          {seen.lt && <Capacities lt={seen.lt} periods={seen.periods ?? null} toTarget={!!seen.adequacy} currency={seen.currency} busy={busy} onApply={() => onCapacities(seen.run)} />}
          {seen.maintenance && (
            <details className="chain-note">
              <summary>PASA placed {seen.maintenance.placed} outage(s) in this run</summary>
              {seen.maintenance.reserve && <p>{seen.maintenance.reserve.note}</p>}
              <OutageTable units={seen.maintenance.units} />
            </details>
          )}
          <div className="chain-row">
            <button type="button" className="primary-button sm" disabled={busy || running || !seen.canRerun || !planLinks(definition).length}
              onClick={() => void onAgain(seen.run).then((id) => { if (id) setJobId(id); })}>Run ST again</button>
            {running && <span className="chain-muted" role="status">{job?.progress ? `${progressLabel(job.progress)}.` : `The run is ${job?.status ?? 'queued'}.`}</span>}
          </div>
          <p className="chain-note">
            Solves only ST, on the same MT plans, with the methods, bands, windows and outage samples now stated in Chain. The model and all other settings
            are those stored with the chosen run. For a changed model or MT step, use Run chain.
          </p>
          {job?.status === 'error' && <p className="chain-error" role="alert">The run failed. {job.error ?? 'See Run → Queue.'}</p>}
        </>
      )}
      <SettingsTable specs={specs} stated={stated} onChange={onSetting} />
    </section>
  );
}

const shortNumber = (n: number) => String(Number(n.toPrecision(6)));
const priceText = (p: ChainPath) => {
  const [low, high] = [shortNumber(p.minPrice), shortNumber(p.maxPrice)];
  return low === high ? low : `${low} to ${high}`;
};

export function ChainView({ model, hasModel, onSessionSync, onSessionRefresh, buildRunBody, jobs, onQueued }: ChainViewProps) {
  const [saved, setSaved] = usePersistedState<ChainSettings>(CHAIN_SETTINGS_KEY, {});
  const stated = saved && typeof saved === 'object' ? saved : {};
  const [definition, setDefinition] = useChainDefinition();
  const [info, setInfo] = React.useState<ChainPathsInfo | null>(null);
  const [tables, setTables] = React.useState<ChainTables | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [warning, setWarning] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [editing, setEditing] = React.useState<ChainPath | 'new' | null>(null);

  const syncRef = React.useRef(onSessionSync);
  syncRef.current = onSessionSync;

  /** Run one server action; errors land on the screen. */
  const run = React.useCallback(async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await action(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }, []);

  React.useEffect(() => {
    if (!hasModel) { setInfo(null); return undefined; }
    let live = true;
    void run(async () => {
      await syncRef.current();
      const [next, made] = await Promise.all([getChainPaths(), getChainTables()]);
      if (live) { setInfo(next); setTables(made); }
    });
    return () => { live = false; };
  }, [model, hasModel, run]);

  const change = (action: () => Promise<{ warning?: string | null }>) => run(async () => {
    await onSessionSync();
    const result = await action();
    setWarning(result.warning ?? null);
    await onSessionRefresh();
    setInfo(await getChainPaths());
    setEditing(null);
  });
  const write = (edit: PathEdit) => void change(() => setChainPath(edit));
  const openEditor = (p: ChainPath) => void run(async () => {
    const full = await getChainPaths({ kind: p.kind, name: p.name });
    setEditing(full.paths.find((x) => (x.period ?? null) === (p.period ?? null)) ?? null);
  });
  const build = async (): Promise<string | null> => {
    let id: string | null = null;
    await run(async () => {
      await onSessionSync();
      id = (await buildChainPaths(buildRunBody(), stated)).id;
      onQueued();
    });
    return id;
  };
  const solveStAgain = async (name: string): Promise<string | null> => {
    let id: string | null = null;
    await run(async () => {
      const follow = (info?.settings ?? []).filter((s) => s.group === 'follow' || s.group === 'outages').map((s) => [s.key, stated[s.key] ?? s.startingValue]);
      const n = info?.settings.find((s) => s.key === 'loleSamples');
      if (n && follow.some(([key, value]) => key === 'outagePick' && value !== 'first')) follow.push([n.key, stated[n.key] ?? n.startingValue]);
      id = (await rerunChainSt(name, definition, Object.fromEntries(follow))).id;
      onQueued();
    });
    return id;
  };
  const queueChain = async (chain: ChainDefinition): Promise<string | null> => {
    let id: string | null = null;
    await run(async () => {
      await onSessionSync();
      id = (await runChain(buildRunBody(), chain, stated)).id;
      onQueued();
    });
    return id;
  };
  const checkChain = async (chain: ChainDefinition): Promise<ChainPreview | null> => {
    let preview: ChainPreview | null = null;
    await run(async () => {
      await onSessionSync();
      preview = await previewChain(buildRunBody(), chain, stated);
    });
    return preview;
  };
  const setSetting = (key: string, value: SettingValue | null) => {
    const { [key]: _old, ...rest } = stated;
    setSaved(value === null ? rest : { ...rest, [key]: value });
  };

  const setting = (key: string) => {
    const s = info?.settings.find((x) => x.key === key);
    return stated[key] ?? s?.startingValue ?? '';
  };
  const bandSpec = info?.settings.find((s) => s.key === 'band') ?? { min: 0, below: 1 };

  return (
    <ViewPanel name="chain">
      <ViewPaneHeader variant="analytics">
        <div className="chain-header">
          <strong>Chain</strong>
          <span className="chain-muted">{info ? `${info.paths.length} plan${info.paths.length === 1 ? '' : 's'}` : ''}</span>
        </div>
      </ViewPaneHeader>
      <div className="chain-scroll">
        <p className="chain-note">
          A rolling run solves one window at a time and cannot see the rest of the year. A plan tells it how much of a yearly
          limit may be used by each date, or what level a storage should hold. Plans are rows of the sheet{' '}
          <code>RAGNAROK_ChainPaths</code>; the settings are saved in the project.
        </p>
        {!hasModel && <p className="chain-note">Load or build a model first.</p>}
        {error && <p className="chain-error" role="alert">{error}</p>}
        {warning && <p className="chain-warning" role="status">{warning}</p>}
        {info?.problem && <p className="chain-error" role="alert">The plans cannot be read, and a run would stop: {info.problem}</p>}
        {info && info.paths.length > 0 && !info.rolling && (
          <p className="chain-warning" role="status">Rolling horizon is off in the saved run settings. Plans act only in a rolling run. Run chain switches it on for its own run.</p>
        )}

        {info && (
          <SectionTabs id="chain" label="Chain">
            {tables && (
              <SectionTab id="run" label="Run">
                <ChainRun definition={definition} onDefinition={setDefinition} tables={tables} outageSpecs={info.settings.filter((s) => s.group === 'outages')} loopSpecs={info.settings.filter((s) => s.group === 'loop' || s.group === 'network' || s.key === 'pasaReserve')} stated={stated} onSetting={setSetting} method={String(setting('method'))} band={String(setting('band'))} jobs={jobs} busy={busy} onCheck={checkChain} onRun={queueChain} />
              </SectionTab>
            )}
            <SectionTab id="results" label="Results">
                <ChainResults definition={definition} specs={info.settings.filter((s) => s.group === 'report')} stated={stated} jobs={jobs} busy={busy}
                  onSetting={setSetting} onAgain={solveStAgain} onCapacities={(name) => void change(() => applyCapacities(name).then(() => ({})))} />
            </SectionTab>
            <SectionTab id="lt" label="LT and periods">
                <section className="chain-section">
                  <h4>How LT chooses capacities</h4>
                  <SettingsTable specs={info.settings.filter((s) => s.group === 'lt')} stated={stated} onChange={setSetting} />
                </section>

                <section className="chain-section">
                  <h4>What an investment period hands to the next</h4>
                  <p className="chain-note">Used only by a run with a multi-year pathway.</p>
                  <SettingsTable specs={info.settings.filter((s) => s.group === 'periods')} stated={stated} onChange={setSetting} />
                </section>
            </SectionTab>
            <SectionTab id="pasa" label="PASA">
                <Maintenance version={info} values={stated} busy={busy} sync={onSessionSync}
                  settings={<SettingsTable specs={info.settings.filter((s) => s.group === 'pasa')} stated={stated} onChange={setSetting} />}
                  onApply={() => change(() => placeMaintenance(stated).then(() => ({})))}
                  onSave={(sheets) => change(() => setMaintenance(sheets).then(() => ({})))} />

                <PasaRegionsPanel version={info} values={stated} busy={busy} sync={onSessionSync}
                  settings={<SettingsTable specs={usedNetworkSpecs(info.settings, setting)} stated={stated} onChange={setSetting} />} />
                <PartialOutages version={info} busy={busy} onSave={(rows) => change(() => setPartialOutages(rows).then(() => ({})))} />
            </SectionTab>
            <SectionTab id="water" label="Water">
                <InflowScenariosPanel version={info} on={['on', 'sddp'].includes(String(setting('inflowScenarios')))} busy={busy}
                  settings={<SettingsTable specs={info.settings.filter((s) => s.group === 'water' || (s.group === 'sddp' && setting('inflowScenarios') === 'sddp'))} stated={stated} onChange={setSetting} />}
                  onSave={(body) => change(() => setInflowScenarios(body).then(() => ({})))} />
            </SectionTab>
            <SectionTab id="plans" label="Plans">
                <section className="chain-section">
                  <div className="chain-row">
                    <h4>Plans</h4>
                    <button type="button" className="primary-button sm" disabled={busy || !!editing} onClick={() => setEditing('new')}>Add plan</button>
                  </div>
                  {editing === 'new' && <PathEditor path={null} info={info} busy={busy} onSave={write} onCancel={() => setEditing(null)} />}
                  {info.paths.length > 0 ? (
                    <table className="chain-table">
                      <thead><tr><th>Plan</th><th>Method</th><th>Band</th><th>Price</th><th>Points</th><th>Last value</th><th /></tr></thead>
                      <tbody>
                        {info.paths.map((p) => {
                          const method = p.ownMethod ?? String(setting('method'));
                          return (
                            <React.Fragment key={`${p.kind}/${planLabel(p)}`}>
                              <tr>
                                <td><strong>{p.name}</strong><br /><span className="chain-muted">{KIND_LABELS[p.kind]}{p.period == null ? '' : `, period ${p.period}`}</span></td>
                                <td>
                                  <select aria-label={`Method of ${planLabel(p)}`} value={p.ownMethod ?? 'default'} disabled={busy}
                                    onChange={(e) => write({ ...planRef(p), method: e.target.value })}>
                                    <option value="default">As the setting ({String(setting('method'))})</option>
                                    {info.methods.map((m) => <option key={m} value={m}>{m}</option>)}
                                    {p.ownMethod === 'cuts' && <option value="cuts">cuts (SDDP)</option>}
                                  </select>
                                </td>
                                <td>
                                  {method === 'target'
                                    ? (
                                      <NumberField label={`Band of ${planLabel(p)}`} value={p.ownBand} bounds={bandSpec} placeholder={`${setting('band')} (setting)`}
                                        onCommit={(v) => write({ ...planRef(p), band: v ?? 'default' })} />
                                    )
                                    : <span className="chain-muted">not used</span>}
                                </td>
                                <td>{priceText(p)}</td>
                                <td title={`${p.firstTime} to ${p.lastTime}`}>{p.points}</td>
                                <td>{shortNumber(p.lastValue)} {p.unit}</td>
                                <td className="chain-row-actions">
                                  <button type="button" className="ghost-button sm" disabled={busy || !!editing} onClick={() => openEditor(p)}>Edit points</button>
                                  <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void change(() => deleteChainPath(planRef(p)).then(() => ({})))}>Delete</button>
                                </td>
                              </tr>
                              {editing && editing !== 'new' && editing.kind === p.kind && planLabel(editing) === planLabel(p) && (
                                <tr><td colSpan={7}><PathEditor path={editing} info={info} busy={busy} onSave={write} onCancel={() => setEditing(null)} /></td></tr>
                              )}
                            </React.Fragment>
                          );
                        })}
                      </tbody>
                    </table>
                  ) : (!editing && <p className="chain-note">No plans. Without one, each window gets a share of a yearly limit by its hours.</p>)}
                </section>

                <MtPlan specs={info.settings.filter((s) => s.group === 'mt')} stated={stated} jobs={jobs} busy={busy} onSetting={setSetting}
                  onBuild={build} onApply={(name, names) => void change(() => applyMadePlan(name, names))} />

                <section className="chain-section">
                  <h4>How a rolling run follows its plans</h4>
                  <SettingsTable specs={info.settings.filter((s) => s.group === 'follow')} stated={stated} onChange={setSetting} />
                </section>
            </SectionTab>
          </SectionTabs>
        )}
      </div>
    </ViewPanel>
  );
}
