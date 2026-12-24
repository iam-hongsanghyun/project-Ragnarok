/**
 * MarketSimView: the Actor market tab. The first screen sets up a run, checks its inputs, starts it and lists the runs; Policies and each stage that is
 * not off have a tab of their own (`cards.ts`). Settings are a project setting (`MARKET_SETTINGS_KEY`); a run works in its own process on the server.
 */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { useServerChange } from 'app/hooks/useServerChange';
import { ViewPaneHeader, ViewPanel } from 'app/components/primitives';
import {
  checkInputs, continueRun, deleteRun, getRun, getStored, isActive, listRuns, MARKET_SETTINGS_KEY, setsOf, STAGES, startRun, stopRun, wayOf,
  type ChainSettingsUsed, type Connected, type InputCheck, type MarketRun, type MarketRunDetail, type MarketSettings, type Stage,
} from './api';
import { cardsOf, TAB_LABEL, tabsOf, type InputCardProps, type MarketTab, type ResultCard } from './cards';
import type { ChainSetting } from 'structure/stages/chain/api';
import type { OnEdit } from 'market/rules/market_rules/ruleEdits';
import { ChainValues } from './ChainValues';
import { CheckResult, Remarks } from './RunNotes';
import { RunList } from './RunList';
import { RunDays, RunSettings } from './Settings';
import { StageTiming } from './StageTiming';
import './market-sim.css';

const PART: Record<string, string> = { dispatch: 'Dispatch and prices', ledger: 'Ledger', finance: 'Project finance', pasa: 'PASA' };

export interface MarketSimViewProps {
  /** The browser's workbook: names of policies, and a check that no longer fits is dropped when it changes. */
  model: Record<string, unknown>;
  /** Edit a sheet of the workbook: undoable, and sent to the session. */
  onEdit: OnEdit;
  /** How often a run at work is asked how far it is (s). */
  pollSeconds: number;
  /** Opens the Chain tab, where the settings of the chain are. */
  onOpenChain: () => void;
}

export function MarketSimView({ model, onEdit, pollSeconds, onOpenChain }: MarketSimViewProps) {
  const [settings, setSettings] = usePersistedState<MarketSettings>(MARKET_SETTINGS_KEY, {});
  const [open, setOpen] = usePersistedState<string | null>('ui:market:run', null);
  const [chosen, setChosen] = usePersistedState<MarketTab>('ui:market:tab', 'run');
  // The runs of the card "Runs side by side". A start with several policy sets puts its runs there.
  const [compared, setCompared] = usePersistedState<string[]>('ui:market:side-by-side', []);
  const [connected, setConnected] = React.useState<Connected | null>(null);
  const [chainUsed, setChainUsed] = React.useState<ChainSettingsUsed>({});
  const [checked, setChecked] = React.useState<InputCheck | null>(null);
  const [runs, setRuns] = React.useState<MarketRun[]>([]);
  const [detail, setDetail] = React.useState<MarketRunDetail | null>(null);
  const [title, setTitle] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [readError, setReadError] = React.useState<string | null>(null);
  const shown = React.useRef(open);
  shown.current = open;
  // An edit that is still on its way: a check or a run reads the session, so it waits for it.
  const saving = React.useRef<Promise<unknown>>(Promise.resolve());
  const edit: OnEdit = (sheet, ops) => { const sent = onEdit(sheet, ops); saving.current = Promise.all([saving.current, sent]); return sent; };

  const there = tabsOf(settings);
  const tab = there.includes(chosen) ? chosen : 'run';
  // A tab that was opened stays drawn, so an answer that took long is still there when the user comes back.
  const visited = React.useRef(new Set<MarketTab>());
  visited.current.add(tab);

  const policies = React.useMemo(() => {
    const rows = Array.isArray(model.RAGNAROK_SimPolicies) ? (model.RAGNAROK_SimPolicies as Record<string, unknown>[]) : [];
    return Array.from(new Set(rows.map((r) => String(r.policy ?? '')).filter(Boolean)));
  }, [model]);

  const refresh = React.useCallback(async () => {
    try {
      const all = await listRuns();
      setRuns(all);
      const name = shown.current;
      const found = name && all.some((r) => r.run === name) ? await getRun(name) : null;
      if (shown.current === name) setDetail(found);
      setReadError(null);
    } catch (e) {
      setReadError((e as Error).message);
    }
  }, []);

  React.useEffect(() => {
    getStored().then((r) => { setConnected(r.connected); setChainUsed(r.chainSettings ?? {}); }).catch(() => setConnected(null));
  }, []);
  React.useEffect(() => { void refresh(); }, [refresh, open]);
  React.useEffect(() => { setChecked(null); }, [settings, model]);
  useServerChange(['market'], () => { void refresh(); });
  const working = runs.some((r) => isActive(r.status));
  React.useEffect(() => {
    if (!working) return undefined;
    const timer = setInterval(() => { void refresh(); }, pollSeconds * 1000);
    return () => clearInterval(timer);
  }, [working, pollSeconds, refresh]);

  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await work(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const check = () => act(async () => { await saving.current; const found = await checkInputs(settings); setChecked(found); setConnected(found.connected); });
  const start = () => act(async () => {
    await saving.current;
    const made = await startRun(title.trim(), settings);
    if (made.together && made.together.length > 1) setCompared(made.together);
    setOpen(made.run);
    setTitle('');
    await refresh();
  });
  const onRun = (work: (run: string) => Promise<unknown>) => (run: string) => { void act(async () => { await work(run); await refresh(); }); };
  const remove = (r: MarketRun) => {
    if (window.confirm(`Delete ${r.title || r.run} for good?`)) onRun(deleteRun)(r.run);
  };

  const result = detail && detail.run === open ? detail : null;
  const inputs: InputCardProps = { runs, compared, onCompared: setCompared, pollSeconds, model: model as InputCardProps['model'], onEdit: edit, settings, onSettings: setSettings, saved: () => saving.current };
  const sets = setsOf(settings).length;
  const missed = result ? STAGES.filter((s) => !result.stages.includes(s)) : [];

  const first = (
    <>
      <section className="msim-section" aria-label="Set up a run">
        <h4>Set up a run</h4>
        <RunSettings settings={settings} onChange={setSettings} policies={policies} connected={connected} />
        {connected && (
          <p className="msim-note">
            {Object.entries(PART).map(([key, label]) => `${label}: ${connected[key] ? 'connected' : 'not connected'}`).join('. ')}.
          </p>
        )}
        <div className="msim-row">
          <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void check()}>Check inputs</button>
          <label className="msim-field"><span>Title</span><input aria-label="Title of the run" value={title} onChange={(e) => setTitle(e.target.value)} /></label>
          <button type="button" className="primary-button sm" disabled={busy} onClick={() => void start()}>{sets > 1 ? `Run ${sets} policy sets` : 'Run'}</button>
        </div>
        {error && <p className="msim-error" role="alert">{error}</p>}
        {checked ? <CheckResult checked={checked} /> : <p className="msim-note">Check inputs shows what is still missing and how many steps each stage takes. A run is checked before it starts too.</p>}
      </section>
      <section className="msim-section" aria-label="Runs">
        <h4>Runs</h4>
        {readError && <p className="msim-error" role="alert">{readError}</p>}
        {runs.length === 0 && !readError && <p className="msim-note">No runs yet.</p>}
        {runs.length > 0 && <RunList runs={runs} open={open} busy={busy} onOpen={setOpen} onStop={onRun(stopRun)} onContinue={onRun(continueRun)} onDelete={remove} />}
      </section>
      {result && <Remarks detail={result} />}
      {missed.length > 0 && <p className="msim-note">{missed.join(', ')} did not run, so there is no result of {missed.length === 1 ? 'it' : 'them'}.</p>}
    </>
  );

  return (
    <ViewPanel name="market-sim">
      <ViewPaneHeader>
        <nav className="subnav" aria-label="Actor market">
          {there.map((t) => (
            <button key={t} type="button" data-subtab={t} aria-current={t === tab ? 'page' : undefined} className={`subnav-btn${t === tab ? ' subnav-btn--active' : ''}`} onClick={() => setChosen(t)}>
              {TAB_LABEL[t]}
            </button>
          ))}
        </nav>
      </ViewPaneHeader>
      {there.filter((t) => visited.current.has(t)).map((t) => (
        <div key={t} className="msim-scroll" data-tab={t} style={t === tab ? undefined : { display: 'none' }}>
          {t === 'run' && first}
          {t !== 'run' && t !== 'policies' && <StageHead stage={t} settings={settings} onChange={setSettings} chain={chainUsed[t]} onOpenChain={onOpenChain} />}
          {cardsOf(t, there).map((c) => c.place === 'inputs' && (!c.asks || wayOf(settings.stages, c.asks) === 'simulate') && (
            <section key={c.id} className="msim-section" aria-label={c.title}><h4>{c.title}</h4><c.Card {...inputs} /></section>
          ))}
          <Results cards={cardsOf(t, there).filter((c): c is ResultCard => c.place === 'run')} tab={t} runs={runs} open={open} detail={result} onOpen={setOpen} />
        </div>
      ))}
    </ViewPanel>
  );
}

function StageHead({ stage, settings, onChange, chain, onOpenChain }: {
  stage: Stage; settings: MarketSettings; onChange: (s: MarketSettings) => void; chain?: ChainSetting[]; onOpenChain: () => void;
}) {
  return (
    <section className="msim-section" aria-label={`When ${stage} decides`}>
      <h4>When {stage} decides</h4>
      {wayOf(settings.stages, stage) === 'optimise' && <p className="msim-note">{stage} is optimised: it is solved for the least cost of the whole system, and no company decides in it.</p>}
      {stage === 'LT' && wayOf(settings.stages, 'LT') === 'optimise' && <LtPlan settings={settings} onChange={onChange} />}
      {wayOf(settings.stages, stage) === 'optimise' && chain && chain.length > 0 && <ChainValues settings={chain} onOpenChain={onOpenChain} />}
      <StageTiming stage={stage} settings={settings} onChange={onChange} />
      {stage === 'ST' && <RunDays settings={settings} onChange={onChange} />}
    </section>
  );
}

/** How an optimised LT looks at the years. Until it is chosen it follows the order of the years. */
function LtPlan({ settings, onChange }: { settings: MarketSettings; onChange: (s: MarketSettings) => void }) {
  return (
    <>
      <label className="msim-field"><span>Solve the years</span>
        <select aria-label="Solve the years" value={settings.ltPlan ?? (settings.order === 'once' ? 'whole' : 'yearly')} onChange={(e) => onChange({ ...settings, ltPlan: e.target.value as MarketSettings['ltPlan'] })}>
          <option value="yearly">At every LT, with what is known then</option>
          <option value="whole">All together, in the first LT</option>
        </select>
      </label>
      <p className="msim-note">The hours it solves, its last year, whether plants may close and the discount rate are in the sheet RAGNAROK_SimBaseline. Check inputs names what is missing.</p>
    </>
  );
}

/** The results of the open run that belong to one tab. On every tab but the first the run can be chosen too. */
function Results({ cards, tab, runs, open, detail, onOpen }: {
  cards: readonly ResultCard[]; tab: MarketTab; runs: readonly MarketRun[]; open: string | null; detail: MarketRunDetail | null; onOpen: (run: string | null) => void;
}) {
  const stage = tab === 'run' || tab === 'policies' ? null : tab;
  const of = stage ?? 'the policies';
  return (
    <>
      {tab !== 'run' && (
        <section className="msim-section" aria-label={`Results of ${of}`}>
          <h4>Results of {of}</h4>
          <label className="msim-field"><span>Run</span>
            <select aria-label={`Run whose ${stage ?? 'policy'} results are shown`} value={detail ? open ?? '' : ''} onChange={(e) => onOpen(e.target.value || null)}>
              <option value="">{runs.length ? 'Choose...' : 'No runs yet'}</option>
              {runs.map((r) => <option key={r.run} value={r.run}>{r.title || r.run}</option>)}
            </select>
          </label>
          {stage && detail && !detail.stages.includes(stage) && <p className="msim-note">{stage} did not run in {detail.title || detail.run}, so there is no result of it.</p>}
        </section>
      )}
      {detail && cards.map((c) => c.stages.some((s) => detail.stages.includes(s)) && (
        <section key={c.id} className="msim-section" aria-label={c.title}>
          <h4>{c.stages.filter((s) => detail.stages.includes(s)).join(', ')} | {c.title}: {detail.title || detail.run}</h4>
          <c.Card run={detail.run} done={detail.done} detail={detail} />
        </section>
      ))}
    </>
  );
}
