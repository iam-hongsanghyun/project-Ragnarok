/**
 * The offers of a day as a game between companies: which markups does none of them want to change alone? A card of the market
 * screen (`market_clock/cards.ts`). It says how many dispatches a search may take before it can be started.
 */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { getMagoCapability, MAGO_DISABLED_TOOLTIP, magoStatusSummary } from 'app/project_settings/logic/magoCapability';
import { isActive, MARKET_SETTINGS_KEY, type MarketRun, type MarketSettings } from 'app/market_cards/api';
import {
  continueGame, countGame, deleteGame, GAME_SETTINGS_KEY, listGames, startGame, stopGame,
  type Game, type GameCount, type GameResult, type GameSettings, type GameSource, type Profile,
} from './api';

const ASK: Record<string, string> = { all: 'Every combination', round: 'Round by round, all companies', least: 'Round by round, one company at a time' };
const STATUS: Record<string, string> = {
  starting: 'Starting', running: 'Running', stopping: 'Stopping after this dispatch', stopped: 'Stopped', interrupted: 'Interrupted', failed: 'Failed', done: 'Done',
};
const NUMBERS: [keyof GameSettings, string, string][] = [
  ['gain', 'Least gain to move, currency a day', 'any'], ['mostRounds', 'Most rounds', '1'], ['randomStarts', 'Drawn starts', '1'], ['seed', 'Seed', '1'],
  ['roundTo', 'Round payoffs to, currency a day', 'any'],
];
const num = (v: number, digits = 0) => (Number(v.toFixed(digits)) || 0).toLocaleString('en-US', { maximumFractionDigits: digits });
const markups = (p: Profile) => p.companies.map((c) => `${c.company} ${num(c.markup, 2)}`).join(', ');
const prices = (p: Profile) => Object.entries(p.price ?? {}).map(([place, v]) => `${place ? `${place} ` : ''}${num(v, 2)}`).join(', ');

export function OffersGameCard({ runs, pollSeconds }: { runs: readonly MarketRun[]; pollSeconds: number }) {
  const mago = getMagoCapability();
  const magoActive = mago.active;
  const [settings, setSettings] = usePersistedState<GameSettings>(GAME_SETTINGS_KEY, {});
  const [from, setFrom] = usePersistedState<GameSource>('ui:market:game-day', { run: '', day: '' });
  const [open, setOpen] = usePersistedState<string | null>('ui:market:game-open', null);
  const [runSettings] = usePersistedState<MarketSettings>(MARKET_SETTINGS_KEY, {});
  const [count, setCount] = React.useState<GameCount | null>(null);
  const [games, setGames] = React.useState<Game[]>([]);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const refresh = React.useCallback(async () => {
    if (!magoActive) return;
    try { setGames(await listGames()); } catch (e) { setError((e as Error).message); }
  }, [magoActive]);
  React.useEffect(() => {
    if (!magoActive) return;
    void refresh();
  }, [magoActive, refresh]);
  React.useEffect(() => { setCount(null); }, [settings, from, runSettings]);
  const working = games.some((g) => isActive(g.status));
  React.useEffect(() => {
    if (!magoActive || !working) return undefined;
    const timer = setInterval(() => { void refresh(); }, pollSeconds * 1000);
    return () => clearInterval(timer);
  }, [magoActive, working, pollSeconds, refresh]);

  const act = async (work: () => Promise<void>) => {
    if (!magoActive) return;
    setBusy(true);
    setError(null);
    try { await work(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const then = (work: (game: string) => Promise<unknown>, game: string) => act(async () => { await work(game); await refresh(); });
  const play = () => act(async () => { setOpen((await startGame(from, settings, runSettings)).game); setCount(null); await refresh(); });
  const set = (key: keyof GameSettings, value: unknown) => {
    if (!magoActive) return;
    const { [key]: _, ...rest } = settings;
    setSettings(value === '' || value === undefined ? rest : { ...rest, [key]: value });
  };
  const choice = (key: 'ask' | 'turn' | 'ties', label: string, options: [string, string][]) => (
    <label className="msim-field"><span>{label}</span>
      <select aria-label={label} disabled={!magoActive} value={settings[key] ?? ''} onChange={(e) => set(key, e.target.value)}>
        <option value="">Not stated</option>
        {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select>
    </label>
  );
  const shown = games.find((g) => g.game === open);
  const disabledTitle = magoActive ? undefined : MAGO_DISABLED_TOOLTIP;

  return (
    <>
      {!magoActive && (
        <p className="mago-disabled-banner" role="status" title={MAGO_DISABLED_TOOLTIP}>
          {magoStatusSummary(mago)}
        </p>
      )}
      <p className="msim-note">
        Companies whose offer rule has a list of markups play; each set of markups is dispatched and settled as in a run. What is not stated is left to Mago.
      </p>
      <fieldset disabled={!magoActive} className={magoActive ? undefined : 'mago-disabled'} title={disabledTitle} style={magoActive ? { border: 0, padding: 0, margin: 0, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 8 } : undefined}>
        <div className="msim-row">
          <label className="msim-field"><span>State before the day</span>
            <select aria-label="State before the day" disabled={!magoActive} value={from.run} onChange={(e) => setFrom({ ...from, run: e.target.value })}>
              <option value="">Opening state of the project</option>
              {runs.filter((r) => r.done > 0).map((r) => <option key={r.run} value={r.run}>{`Run ${r.title || r.run}`}</option>)}
            </select>
          </label>
          <label className="msim-field"><span>Day</span><input type="date" aria-label="Day of the game" disabled={!magoActive} value={from.day} onChange={(e) => setFrom({ ...from, day: e.target.value })} /></label>
          {choice('ask', 'Search', Object.entries(ASK))}
          {choice('turn', 'Turns', [['in turn', 'In turn'], ['at once', 'At once']])}
          {choice('ties', 'Equally good markups', [['first', 'First'], ['last', 'Last'], ['random', 'Drawn']])}
        </div>
        <div className="msim-row">
          {NUMBERS.map(([key, label, step]) => (
            <label key={key} className="msim-field"><span>{label}</span>
              <input type="number" min={0} step={step} aria-label={label} disabled={!magoActive} value={(settings[key] as number | undefined) ?? ''}
                onChange={(e) => set(key, e.target.value === '' ? '' : Number(e.target.value))} />
            </label>
          ))}
          <label className="msim-field"><span>Order of the companies</span>
            <input aria-label="Order of the companies" disabled={!magoActive} placeholder="A, B or random" value={settings.order ?? ''} onChange={(e) => set('order', e.target.value)} />
          </label>
        </div>
        <div className="msim-row">
          <button type="button" className="ghost-button sm" disabled={!magoActive || busy || !from.day} title={disabledTitle} onClick={() => void act(async () => setCount(await countGame(from, settings, runSettings)))}>Count dispatches</button>
          <button type="button" className="primary-button sm" disabled={!magoActive || busy || !count} title={disabledTitle} onClick={() => void play()}>{count ? `Play, at most ${num(count.most)} dispatches` : 'Play'}</button>
        </div>
      </fieldset>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {count && <Counted count={count} />}
      {games.length > 0 && (
        <table className="msim-table">
          <thead><tr><th>Day</th><th>State before it</th><th>Status</th><th>Dispatches</th><th className="num">s each</th><th /></tr></thead>
          <tbody>
            {games.map((g) => (
              <tr key={g.game} className={g.game === open ? 'is-open' : undefined}>
                <td><button type="button" className="msim-link" onClick={() => setOpen(g.game)}>{g.day}</button></td>
                <td>{g.run ? `Run ${runs.find((r) => r.run === g.run)?.title || g.run}` : 'Opening state'}</td>
                <td>{STATUS[g.status] ?? g.status}</td>
                <td>{g.status === 'done' ? num(g.done) : <><progress value={g.done} max={g.count.most} aria-label={`Dispatches of ${g.day}`} /> {num(g.done)} of at most {num(g.count.most)}</>}</td>
                <td className="num">{g.done ? num(g.seconds / g.done, 1) : '-'}</td>
                <td className="msim-actions">
                  {isActive(g.status)
                    ? <button type="button" className="ghost-button sm" disabled={busy || g.status === 'stopping'} onClick={() => void then(stopGame, g.game)}>Stop</button>
                    : <>
                      {g.status !== 'done' && <button type="button" className="ghost-button sm" disabled={busy} onClick={() => void then(continueGame, g.game)}>Continue</button>}
                      <button type="button" className="ghost-button sm" disabled={busy}
                        onClick={() => { if (window.confirm(`Delete the game of ${g.day} for good?`)) void then(deleteGame, g.game); }}>Delete</button>
                    </>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {shown?.error && <p className="msim-error" role="alert">{shown.error}</p>}
      {shown?.result && <Result result={shown.result} />}
    </>
  );
}

function Counted({ count }: { count: GameCount }) {
  const lists = Object.entries(count.companies).map(([a, ms]) => `${a}: ${ms.map((m) => num(m, 2)).join(', ')}`).join('; ');
  return (
    <p className="msim-note" role="status">
      Markups in currency/MWh: {lists}. All combinations: {num(count.combinations)}.{' '}
      {count.ask !== 'all' && `Searching by rounds: at most ${num(count.per_round)} more per round, for at most ${num(count.rounds)} rounds and ${num(count.starts)} start(s). `}
      At most {num(count.most)} dispatches, with one for everyone at cost.
    </p>
  );
}

function Result({ result }: { result: GameResult }) {
  const places: [string, Profile][] = [
    ...result.equilibria.map((p, i): [string, Profile] => [`Equilibrium ${i + 1}`, p]),
    ...(result.at_cost ? [['Everyone at cost', result.at_cost] as [string, Profile]] : []),
  ];
  const companies = places[0]?.[1].companies.map((c) => c.company) ?? [];
  return (
    <div role="region" aria-label="Result of the game">
      <ul className="msim-list">
        {result.equilibria.length === 0 && <li>{result.complete ? 'No set of the listed markups is an equilibrium.' : 'No equilibrium was found.'}</li>}
        {result.starts.map((s) => (
          <li key={s.start}>
            {s.result === 'settled' && `The search settled at ${s.at ? markups(s.at) : 'a place that is not kept'}${s.gain_left ? `, where a company could still gain ${num(s.gain_left, 2)} a day` : ''}.`}
            {s.result === 'going round' && `The search goes round: ${s.cycle.map(markups).join(' > ')} > and again.`}
            {s.result === 'not settled' && `The search did not settle in ${s.rounds} rounds; it stands at ${s.at ? markups(s.at) : 'a place that is not kept'}.`}
          </li>
        ))}
      </ul>
      {places.length > 0 && (
        <table className="msim-table">
          <thead>
            <tr>
              <th />{companies.map((c) => <th key={c} className="num">{c}: markup, payoff a day</th>)}
              <th className="num">Price, currency/MWh</th><th className="num">Running cost</th><th className="num">Not served, MWh</th>
            </tr>
          </thead>
          <tbody>
            {places.map(([name, p]) => (
              <tr key={name}>
                <td>{name}</td>
                {p.error ? <td colSpan={companies.length + 3}>{p.error}</td> : (
                  <>
                    {p.companies.map((c) => <td key={c.company} className="num">{num(c.markup, 2)}, {c.payoff == null ? '-' : num(c.payoff)}</td>)}
                    <td className="num">{prices(p)}</td><td className="num">{p.cost == null ? 'not known' : num(p.cost)}</td><td className="num">{num(p.lost_mwh ?? 0, 1)}</td>
                  </>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="msim-warning">{result.holds}</p>
    </div>
  );
}
