/**
 * Welcome view — first-time landing page.
 *
 *  1. A start chooser: "Start from scratch" or "Start with an example"
 *     (examples are bundled SQLite starter projects loaded via the backend).
 *  2. A short paragraph of what Ragnarok is.
 *  3. A quick manual (numbered steps the user reads top-to-bottom).
 *  4. A grid of tiles, one per workspace view, that double as navigation.
 *
 * Click the "Ragnarok" word in the top-bar to return here from anywhere.
 */
import React, { useEffect, useState } from 'react';
import { WorkspaceTab } from 'app/types';
import { RagnarokLogo } from 'app/shell/RagnarokLogo';
import { ExampleMeta, listExamples } from './project_file/api';
import { use, type Offered } from 'app/register/register';

type StarterPack = Awaited<ReturnType<Offered<'data.listStarterPacks'>>>[number];
const listStarterPacks = use('data.listStarterPacks');

interface Props {
  onNavigate: (tab: WorkspaceTab) => void;
  /** Start a brand-new empty model (and go to Build). */
  onStartScratch?: () => void;
  /** Load a bundled example into the session by id. */
  onLoadExample?: (id: string) => void | Promise<void>;
  /** Build a country starter pack (a workbook assembled from its recipe). */
  onLoadStarterPack?: (iso3: string, year: string | number) => void | Promise<void>;
}

interface Tile {
  id: WorkspaceTab;
  title: string;
  blurb: string;
}

const TILES: Tile[] = [
  {
    id: 'Data',
    title: 'Data',
    blurb:
      'Country-first import: select a region on the map to pull network, plant, demand, and renewable-profile data from open databases (OSM, WRI GPPD, OPSD, World Bank).',
  },
  {
    id: 'Build',
    title: 'Build',
    blurb:
      'Map-driven editor for the network: click to place buses, drag to link them, edit component attributes in the right rail.',
  },
  {
    id: 'Model',
    title: 'Model',
    blurb:
      'Full workbook view — every sheet, column, and snapshot; edit cells directly, paste from spreadsheets, manage time series.',
  },
  {
    id: 'Forge',
    title: 'Forge',
    blurb:
      'Change numbers in bulk: round, ceil or floor numeric attributes, shift or scale them, and reach a target capacity.',
  },
  {
    id: 'structure/horizon',
    title: 'Horizon',
    blurb:
      'How the model is solved over time: window, pathway, rolling and stochastic runs. The other questions of a run are in the menu of their part: N-1 under Network, prices of carbon under Policy.',
  },
  {
    id: 'Settings',
    title: 'Settings',
    blurb:
      'The settings of the app itself: project defaults with currency and discount rate, limits, API keys, appearance, sessions.',
  },
  {
    id: 'Analytics',
    title: 'Analytics',
    blurb:
      'Validation, results, comparison across scenarios, per-asset drill-downs, custom charts, run history, solver logs.',
  },
  {
    id: 'Training',
    title: 'Training',
    blurb:
      'Guided step-by-step tutorials. Each step says where to be, explains what it is for, and lists the '
      + 'exact values to type, files to import, and runs to start — you do the work, so it sticks.',
  },
  {
    id: 'Plugins',
    title: 'Plugins',
    blurb:
      'Local plugins for data import, custom analytics, and workbook transforms — drop a folder under your plugins root and Ragnarok loads it.',
  },
];

type PickMode = null | 'example' | 'starter';

function StartChooser({ onStartScratch, onLoadExample, onLoadStarterPack }: {
  onStartScratch?: () => void;
  onLoadExample?: (id: string) => void | Promise<void>;
  onLoadStarterPack?: (iso3: string, year: string | number) => void | Promise<void>;
}) {
  const [picking, setPicking] = useState<PickMode>(null);
  const [examples, setExamples] = useState<ExampleMeta[] | null>(null);
  const [packs, setPacks] = useState<StarterPack[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadingId, setLoadingId] = useState<string | null>(null);
  /** The pack whose contents are shown; it is built only with its own button. */
  const [openPack, setOpenPack] = useState<string | null>(null);

  useEffect(() => {
    if (picking === 'example' && !examples) {
      let cancelled = false;
      setLoading(true); setError(null);
      listExamples()
        .then((list) => { if (!cancelled) setExamples(list); })
        .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : 'Could not load examples.'); })
        .finally(() => { if (!cancelled) setLoading(false); });
      return () => { cancelled = true; };
    }
    if (picking === 'starter' && !packs) {
      let cancelled = false;
      setLoading(true); setError(null);
      listStarterPacks()
        .then((list) => { if (!cancelled) setPacks(list); })
        .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : 'Could not load starter packs.'); })
        .finally(() => { if (!cancelled) setLoading(false); });
      return () => { cancelled = true; };
    }
  }, [picking, examples, packs]);

  const pickExample = async (id: string) => {
    if (!onLoadExample) return;
    setLoadingId(id);
    try { await onLoadExample(id); } finally { setLoadingId(null); }
  };
  const pickPack = async (p: StarterPack) => {
    if (!onLoadStarterPack) return;
    const key = `${p.iso3}/${p.year}`;
    setLoadingId(key);
    try { await onLoadStarterPack(p.iso3, p.year); } finally { setLoadingId(null); }
  };

  return (
    <section className="welcome-section welcome-start" data-tour="start-example">
      <h2>Get started</h2>
      {picking === null ? (
        <div className="welcome-start-choices">
          {/* `data-tour` is the stable hook the Training walkthrough rings. */}
          <button type="button" data-tour="start-scratch" className="welcome-start-card" onClick={onStartScratch}>
            <span className="welcome-start-card__title">Start from scratch</span>
            <span className="welcome-start-card__blurb">Start with an empty model and build it on the map or in the tables.</span>
          </button>
          <button type="button" className="welcome-start-card" onClick={() => setPicking('example')}>
            <span className="welcome-start-card__title">Start with an example</span>
            <span className="welcome-start-card__blurb">Open a ready-made network that already solves, as a reference or a starting point.</span>
          </button>
          {onLoadStarterPack && (
            <button type="button" className="welcome-start-card" onClick={() => setPicking('starter')}>
              <span className="welcome-start-card__title">Start with a country pack</span>
              <span className="welcome-start-card__blurb">Select a country and year, see the datasets and settings of the pack, and build a model from them.</span>
            </button>
          )}
        </div>
      ) : picking === 'example' ? (
        <div className="welcome-examples">
          <button type="button" className="welcome-back" onClick={() => setPicking(null)}>Back</button>
          {loading && <p className="welcome-examples-note">Loading examples…</p>}
          {error && <p className="welcome-examples-note welcome-examples-note--error">{error}</p>}
          {!loading && !error && examples && examples.length === 0 && (
            <p className="welcome-examples-note">No examples available.</p>
          )}
          <div className="welcome-examples-list">
            {(examples ?? []).map((ex) => (
              <button key={ex.id} type="button" className="welcome-example-card"
                disabled={loadingId !== null} onClick={() => void pickExample(ex.id)}>
                <span className="welcome-example-card__title">{ex.label}{loadingId === ex.id ? ' · loading…' : ''}</span>
                {ex.description && <span className="welcome-example-card__blurb">{ex.description}</span>}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="welcome-examples">
          <button type="button" className="welcome-back" onClick={() => setPicking(null)}>Back</button>
          {loading && <p className="welcome-examples-note">Loading country packs…</p>}
          {error && <p className="welcome-examples-note welcome-examples-note--error">{error}</p>}
          {!loading && !error && packs && packs.length === 0 && (
            <p className="welcome-examples-note">No country packs available yet.</p>
          )}
          <div className="welcome-examples-list">
            {(packs ?? []).map((p) => {
              const key = `${p.iso3}/${p.year}`;
              return (
                <React.Fragment key={key}>
                  <button type="button" className="welcome-example-card" aria-expanded={openPack === key}
                    onClick={() => setOpenPack(openPack === key ? null : key)}>
                    <span className="welcome-example-card__title">{p.label || key}</span>
                    {p.description && <span className="welcome-example-card__blurb">{p.description}</span>}
                  </button>
                  {openPack === key && (
                    <div className="welcome-pack">
                      <p className="welcome-examples-note">The pack fetches these datasets with these settings and adds them to the workbook:</p>
                      {(p.steps ?? []).map((step, i) => (
                        <p key={i} className="welcome-examples-note">
                          <b>{step.datasets.join(', ')}</b>
                          {Object.entries(step.filters ?? {}).map(([id, value]) => ` · ${id}: ${typeof value === 'string' ? value || 'empty' : JSON.stringify(value)}`)}
                        </p>
                      ))}
                      <button type="button" className="run-button" disabled={loadingId !== null} onClick={() => void pickPack(p)}>
                        {loadingId === key ? 'Building…' : 'Build this pack'}
                      </button>
                    </div>
                  )}
                </React.Fragment>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}

export function WelcomeView({ onNavigate, onStartScratch, onLoadExample, onLoadStarterPack }: Props) {
  return (
    <div className="view welcome-view">
      <div className="welcome-content">
        <header className="welcome-header">
          <RagnarokLogo size={68} title="" className="welcome-logo" />
          <h1>Ragnarok</h1>
          <p className="welcome-tagline">
            Browser-based PyPSA modelling. Build a network from public data,
            solve capacity-expansion and dispatch cases, analyse results, and
            share the project.
          </p>
        </header>

        {(onStartScratch || onLoadExample || onLoadStarterPack) && (
          <StartChooser
            onStartScratch={onStartScratch}
            onLoadExample={onLoadExample}
            onLoadStarterPack={onLoadStarterPack}
          />
        )}

        <section className="welcome-section">
          <h2>Quick start</h2>
          <ol className="welcome-steps">
            <li>
              Select <b>Start with an example</b> to open a ready-made network,
              or <b>Start from scratch</b> for an empty model. Import your own
              data from <b>Data</b> by selecting a country on the map.
            </li>
            <li>
              Refine the network in <b>Build</b> (map-driven) or <b>Model</b>
              (edit any sheet / cell / snapshot directly).
            </li>
            <li>
              In <b>Settings</b>, select the run mode (single-period, pathway,
              rolling-horizon, stochastic, N-1) and any scenario presets.
            </li>
            <li>
              Run the case from the top-bar. Track progress in the solver
              log; results land in <b>Analytics</b>.
            </li>
            <li>
              Export the project (`.xlsx`) or the run results to share.
              Re-import the same file later to restore full state.
            </li>
          </ol>
        </section>

        <section className="welcome-section">
          <h2>Where to go</h2>
          <div className="welcome-tiles">
            {TILES.map((t) => (
              <button
                key={t.id}
                type="button"
                className="welcome-tile"
                onClick={() => onNavigate(t.id)}
              >
                <span className="welcome-tile__title">{t.title}</span>
                <span className="welcome-tile__blurb">{t.blurb}</span>
              </button>
            ))}
          </div>
        </section>

        <footer className="welcome-footer">
          <p>
            Built on <a href="https://pypsa.readthedocs.io" target="_blank" rel="noreferrer">PyPSA</a>.
            Click the <b>Ragnarok</b> wordmark in the top-bar any time to come back here.
          </p>
        </footer>
      </div>
    </div>
  );
}
