/**
 * Siting: a renewable potential from the user's file, shared among the buses, cut into plants and added to the model.
 *
 * Ragnarok does not work out a potential (land cover, slope, exclusion); the file is the result of such an analysis. The server calculates
 * (`/api/siting`), this screen asks and shows. The plan of each potential is a setting of the project (`ui:siting:plan:<id>`).
 * Its second part, Screening, compares sites and regions on their history and hands chosen sites on as a potential.
 */
import { placeStorage } from 'app/place/session';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { LatLngBoundsExpression } from 'leaflet';
import { undoJournalEntry } from 'app/journal/api';
import { fetchRunAnalysis } from 'app/runs/api/resultsDerived';
import type { ExpansionAsset, WorkbookModel } from 'app/types';
import { numberValue, stringValue } from 'app/utils/helpers';
import { TopTab, ViewPaneHeader } from 'app/components/primitives';
import { useToast } from 'app/components/Toast';
import { useAsync } from 'app/hooks/useAsync';
import { useDebouncedValue } from 'app/hooks/useDebouncedValue';
import { usePersistedState } from 'app/hooks/usePersistedState';
import * as api from './api';
import type { Applied, IfApplied, Potential, PotentialSummary, Preview } from './api';
import { ACCEPT, mw, type Plan } from './logic/plan';
import { PlanFields } from './PlanFields';
import { PreviewTables } from './PreviewTables';
import { ScreeningPane } from './screening/ScreeningPane';
import { SitingMap } from './SitingMap';

interface Props {
  model: WorkbookModel;
  bounds: LatLngBoundsExpression | null;
  /** Bring the edits of the browser to the server; the preview counts on its model. */
  onSyncModel: () => Promise<unknown>;
  /** The server changed the model: read it again. */
  onModelChanged: () => Promise<void>;
  expansionResults: ExpansionAsset[] | null;
  currencySymbol: string;
  discountRate?: number;
  runName?: string | null;
  period?: number | null;
}

const said = (e: unknown) => (e instanceof Error ? e.message : String(e));
const WAYS: Record<string, string> = { expansion: 'expansion', existing: 'existing plants', market: 'market projects' };

type Part = 'potential' | 'screening';
const PARTS: Array<{ id: Part; label: string }> = [{ id: 'potential', label: 'Potential to plants' }, { id: 'screening', label: 'Screening' }];

/** Model buses that carry coordinates (PyPSA x = lon, y = lat). */
function busesOnMap(buses: WorkbookModel['buses']): Array<{ name: string; x: number; y: number }> {
  const blank = (v: unknown) => v === undefined || v === null || v === '';
  return (buses ?? []).filter((b) => stringValue(b.name) && !blank(b.x) && !blank(b.y)).map((b) => ({ name: stringValue(b.name), x: numberValue(b.x), y: numberValue(b.y) }));
}

export function SitingView(props: Props) {
  const [part, setPart] = usePersistedState<Part>('ui:siting:view', 'potential');
  const buses = useMemo(() => busesOnMap(props.model.buses), [props.model.buses]);
  const openPotential = (id: string) => {
    placeStorage().setItem('ui:siting:potential', JSON.stringify(id));
    setPart('potential');
  };
  return (
    <div className="analytics-view">
      <div className="analytics-view-main">
        <ViewPaneHeader variant="analytics"><div><p className="eyebrow">Siting</p><h2>{part === 'screening' ? 'Site and region screening' : 'Renewable potential to plants'}</h2></div></ViewPaneHeader>
        <TopTab items={PARTS} active={part} onChange={setPart} ariaLabel="Parts of Siting" />
        {part === 'screening'
          ? <div style={{ display: 'flex', flex: 1, minHeight: 0, flexDirection: 'column' }}><ScreeningPane buses={buses} runName={props.runName ?? null} onPotential={openPotential} /></div>
          : <Potentials {...props} />}
      </div>
    </div>
  );
}

function Potentials(props: Props) {
  const { showToast } = useToast();
  const [active, setActive] = usePersistedState<string | null>('ui:siting:potential', null);
  const [potentials, setPotentials] = useState<PotentialSummary[]>([]);
  const [applied, setApplied] = useState<Applied[]>([]);
  const [lastEdit, setLastEdit] = useState<number | null>(null);
  const [busy, setBusy] = useState('');
  /** The next model comes from the server. Saving it back would put an edit on top of the one that Undo takes back. */
  const fromServer = useRef(false);
  const { model, onModelChanged } = props;

  const reload = useCallback(async () => {
    const got = await api.listPotentials();
    setPotentials(got.potentials);
    setApplied(got.applied);
  }, []);
  // The list also changes with the model: an undo elsewhere takes plants out.
  useEffect(() => { reload().catch((e) => showToast(said(e), 'error')); }, [reload, showToast, model]);

  const act = useCallback(async (what: string, fn: () => Promise<void>) => {
    setBusy(what);
    try { await fn(); } catch (e) { showToast(said(e), 'error'); } finally { setBusy(''); }
  }, [showToast]);

  const upload = (files: File[]) => act('upload', async () => { const p = await api.uploadPotential(files); await reload(); setActive(p.id); });
  const drop = (id: string) => act('delete', async () => {
    await api.deletePotential(id);
    placeStorage().removeItem(`ui:siting:plan:${id}`);
    setActive(null);
    await reload();
  });
  const changed = async (edit: number | null) => { setLastEdit(edit); fromServer.current = true; await onModelChanged(); await reload(); };
  const takeOut = (a: Applied) => act('remove', async () => {
    await props.onSyncModel();
    const done = await api.removeApplied([a.application]);
    await changed(done.journalEntry);
    showToast(`${a.name || a.potential} is out of the model.`, 'success');
  });
  const undo = () => act('undo', async () => { if (lastEdit !== null) { await undoJournalEntry(lastEdit); await changed(null); } });

  const here = potentials.some((p) => p.id === active);
  return (
    <Pane
      key={here ? active : 'none'} {...props} id={here ? active : null} busy={busy} act={act} onApplied={changed} fromServer={fromServer}
      head={(
        <section className="scr-card">
          <h3>Potential</h3>
          {potentials.length > 0 && (
            <select className="scr-input" aria-label="Potential" value={here ? active ?? '' : ''} onChange={(e) => setActive(e.target.value || null)}>
              <option value="">Choose</option>
              {potentials.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.filename})</option>)}
            </select>
          )}
          {active && !here && potentials.length > 0 && <p className="scr-hint">The potential this project used is not on this computer. Upload the file again to go on with it.</p>}
          <p className="scr-hint">Points or areas with a carrier and their greatest MW (CSV, XLSX, GeoPackage, shapefile, GeoJSON, KML, FlatGeobuf, GML, GeoParquet), or a raster (GeoTIFF, ASCII grid, NetCDF). Choose the parts of a shapefile together, or a zip. Ragnarok does not work out the potential itself.</p>
          <div className="scr-field-row">
            <label className="tb-btn siting-file">{busy === 'upload' ? 'Reading...' : 'Upload files'}
              <input type="file" accept={ACCEPT} multiple hidden onChange={(e) => { const f = Array.from(e.target.files ?? []); e.target.value = ''; if (f.length) upload(f); }} />
            </label>
            {here && active && <button className="tb-btn tb-btn--muted" disabled={busy !== ''} onClick={() => { if (window.confirm('Delete this file and its plan? Plants in the model stay.')) drop(active); }}>Delete</button>}
          </div>
          {applied.length > 0 && <h3>In the model</h3>}
          {applied.map((a) => (
            <div key={a.application} className="siting-line">
              <span className="scr-label">{a.name || a.potential}: {mw(a.mw)} MW, {a.pieces} plants, {WAYS[a.way] ?? a.way}</span>
              <button className="tb-btn tb-btn--muted" disabled={busy !== ''} onClick={() => takeOut(a)}>Take out</button>
            </div>
          ))}
          {lastEdit !== null && <button className="tb-btn" disabled={busy !== ''} onClick={undo}>Undo the last change</button>}
        </section>
      )}
    />
  );
}

type PaneProps = Props & {
  id: string | null;
  head: React.ReactNode;
  busy: string;
  act: (what: string, fn: () => Promise<void>) => Promise<void>;
  onApplied: (journalEntry: number | null) => Promise<void>;
  fromServer: React.MutableRefObject<boolean>;
};

function Pane({ id, head, ...rest }: PaneProps) {
  const [potential, setPotential] = useState<Potential | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!id) return;
    // The plan of the project in this browser wins over the server's copy; the layer and the coordinates decide which columns there are.
    let kept: Partial<Plan> = {};
    try { kept = JSON.parse(placeStorage().getItem(`ui:siting:plan:${id}`) ?? '{}') as Partial<Plan>; } catch { /* read as none */ }
    api.getPotential(id, kept.mapping?.layer ?? '', kept.mapping?.crs ?? '').then(setPotential, (e) => setError(said(e)));
  }, [id]);
  if (id && potential) return <Planner {...rest} head={head} potential={potential} onPotential={setPotential} />;
  return (
    <div className="scr-layout">
      <aside className="scr-rail siting-rail">{head}{error && <p className="scr-error">{error}</p>}</aside>
      <main className="scr-main"><SitingMap buses={rest.model.buses} bounds={rest.bounds} shown={null} version={0} /><Built {...rest} /></main>
    </div>
  );
}

function Planner({ potential, onPotential, head, model, bounds, onSyncModel, currencySymbol, discountRate, busy, act, onApplied, fromServer, ...rest }: Omit<PaneProps, 'id'> & { potential: Potential; onPotential: (p: Potential) => void }) {
  const { showToast } = useToast();
  const { id } = potential;
  const [stored, setPlan] = usePersistedState<Plan>(`ui:siting:plan:${id}`, potential.plan);
  // A plan kept by an earlier version has no part for what came later.
  const plan = useMemo<Plan>(() => ({ ...potential.plan, ...stored }), [potential.plan, stored]);
  const [ifApplied, setIfApplied] = useState<IfApplied>('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState('');
  const [calculating, setCalculating] = useState(false);
  const [version, setVersion] = useState(0);
  const settled = useDebouncedValue(plan, 400);
  const asked = useRef(0);
  const synced = useRef<WorkbookModel | null>(null);
  const { layer, crs } = plan.mapping;
  const readAs = useRef(`${layer}|${crs}`);

  // Another layer or coordinate system: other columns.
  useEffect(() => {
    if (readAs.current === `${settled.mapping.layer}|${settled.mapping.crs}`) return;
    readAs.current = `${settled.mapping.layer}|${settled.mapping.crs}`;
    api.getPotential(id, settled.mapping.layer, settled.mapping.crs).then((p) => {
      onPotential(p);
      setPlan((old) => ({ ...old, mapping: { ...old.mapping, ...Object.fromEntries(Object.entries(p.proposal ?? {}).filter(([k]) => !old.mapping[k])) } }));
    }, (e) => setError(said(e)));
  }, [id, settled, onPotential, setPlan]);

  useEffect(() => {
    asked.current += 1;
    const mine = asked.current;
    setCalculating(true);
    (async () => {
      try {
        if (synced.current !== model) {
          if (!fromServer.current) await onSyncModel();
          fromServer.current = false;
          synced.current = model;
        }
        const got = await api.previewPlan(id, settled, ifApplied);
        if (mine !== asked.current) return;
        setPreview(got);
        setError('');
        setVersion(mine);
      } catch (e) {
        if (mine === asked.current) { setPreview(null); setError(said(e)); }
      } finally {
        if (mine === asked.current) setCalculating(false);
      }
    })();
  }, [id, settled, ifApplied, model, onSyncModel, potential, fromServer]);

  const carriers = useMemo(() => preview?.carriers.map((c) => c.carrier) ?? [], [preview]);
  const waiting = settled !== plan || calculating;
  const add = () => act('apply', async () => {
    const done = await api.applyPlan(id, plan, ifApplied);
    setIfApplied('');
    await onApplied(done.journalEntry);
    showToast(`${mw(done.attachedMw)} MW added: ${Object.entries(done.added).map(([sheet, n]) => `${n} rows in ${sheet}`).join(', ')}.`, 'success');
  });
  const t = preview?.totals;

  return (
    <div className="scr-layout">
      <aside className="scr-rail siting-rail">
        {head}
        <PlanFields
          potential={potential} plan={plan} onPlan={setPlan} model={model} carriers={carriers} currency={currencySymbol} projectDiscountRate={discountRate} busy={busy}
          onFiles={(files) => act('files', async () => {
            const p = await api.addFiles(id, files);
            onPotential(p);
            setPlan((old) => (old.mapping.layer ? old : { ...old, mapping: { ...old.mapping, layer: p.plan.mapping.layer } }));
          })}
          onAvailability={(file, layout, zone) => act('series', async () => onPotential(await api.uploadAvailability(id, file, layout, zone)))}
          onForget={(kind) => act('series', async () => onPotential(await api.forgetAvailability(id, kind)))}
          onWeather={() => act('weather', async () => onPotential(await api.fillWeather(id, plan)))}
        />
      </aside>
      <main className="scr-main">
        <section className="scr-card siting-bar">
          {t ? (
            <div className="scr-field-row">
              <span><strong>{mw(t.givenMw)}</strong> MW in {(t.cells || t.places).toLocaleString('en-US')} {t.cells ? 'cells' : 'places'}</span>
              <span><strong>{mw(t.attachedMw)}</strong> MW attached: {t.plants.toLocaleString('en-US')} plants at {t.buses} of {t.busesTakingPart} buses</span>
              <span><strong>{mw(t.leftOutMw)}</strong> MW left out</span>
            </div>
          ) : <p className={error ? 'scr-error' : 'scr-hint'}>{error || potential.error || 'Calculating...'}</p>}
          {preview && preview.missing.length > 0 && <div><span className="scr-label">Still needed</span><ul className="scr-list">{preview.missing.map((m) => <li key={m}>{m}</li>)}</ul></div>}
          {preview?.blocked.map((b) => <p key={b} className="scr-warn">{b}</p>)}
          {preview && (preview.blocked.length > 0 || ifApplied) && (
            <div className="scr-field-row">
              <label className="scr-label"><input type="radio" checked={ifApplied === 'replace'} onChange={() => setIfApplied('replace')} /> Replace it</label>
              <label className="scr-label"><input type="radio" checked={ifApplied === 'add'} onChange={() => setIfApplied('add')} /> Add it once more</label>
            </div>
          )}
          <div className="scr-field-row">
            <button className="tb-btn tb-btn--primary" disabled={!preview?.canApply || waiting || busy !== ''} onClick={add}>{busy === 'apply' ? 'Adding...' : 'Add to the model'}</button>
            <span className="scr-hint">{waiting && preview ? 'Calculating...' : 'Nothing is in the model until you add it. It can be undone.'}</span>
          </div>
        </section>
        <SitingMap buses={model.buses} bounds={bounds} shown={preview?.map ?? null} version={version} />
        <p className="scr-hint">{potential.kind === 'raster' ? 'The part of the raster that each bus takes, in the colour of the bus.' : 'A place has the colour of its bus.'} Red outline: not, or not all, attached.</p>
        {preview && <PreviewTables preview={preview} currency={currencySymbol} />}
        {potential.kind !== 'raster' && (
          <details className="scr-card">
            <summary>First rows of {potential.filename} ({potential.rows.toLocaleString('en-US')} rows)</summary>
            <div className="scr-table-scroll">
              <table className="data-table">
                <thead><tr>{potential.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                <tbody>{potential.sample.map((r, i) => <tr key={i}>{potential.columns.map((c) => <td key={c}>{String(r[c] ?? '')}</td>)}</tr>)}</tbody>
              </table>
            </div>
          </details>
        )}
        <Built {...rest} currencySymbol={currencySymbol} />
      </main>
    </div>
  );
}

/** What the shown run built of the plants that Siting added. */
function Built({ expansionResults, currencySymbol, runName = null, period = null }: Pick<Props, 'expansionResults' | 'currencySymbol' | 'runName' | 'period'>) {
  const rows = useMemo(() => (expansionResults ?? []).filter((a) => a.name.startsWith('siting_') && a.component === 'Generator').sort((a, b) => b.delta_mw - a.delta_mw), [expansionResults]);
  const totals = useAsync(runName && rows.length > 0 ? `${runName}|siting-totals|${period ?? ''}` : null, () => fetchRunAnalysis(runName as string, 'totals', { period }));
  if (rows.length === 0) return null;
  return (
    <section className="scr-card">
      <h3>Built in the shown run: {mw(totals.data?.siting?.builtTotalMw ?? 0)} MW, {currencySymbol}{Math.round(totals.data?.siting?.capexAnnual ?? 0).toLocaleString('en-US')} a year</h3>
      <div className="scr-table-scroll">
        <table className="data-table">
          <thead><tr><th>Plant</th><th>Carrier</th><th>Bus</th><th>Built (MW)</th><th>Capital cost a year</th></tr></thead>
          <tbody>{rows.map((a) => (
            <tr key={a.name}><td>{a.name}</td><td>{a.carrier}</td><td>{a.bus}</td><td className="scr-num">{mw(a.delta_mw)}</td><td className="scr-num">{currencySymbol}{a.capex_annual.toLocaleString('en-US')}</td></tr>
          ))}</tbody>
        </table>
      </div>
    </section>
  );
}
