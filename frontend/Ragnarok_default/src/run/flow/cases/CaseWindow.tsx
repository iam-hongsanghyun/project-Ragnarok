/**
 * The window of a case: the pages of its module on a copy of the project (*Inputs*), and the cases beside each other (*Compare*).
 *
 * It works on a draft of the Flow. *Save* hands the draft over, *Cancel* drops it. The pages get a place of their own (`app/place/place.ts`): the session of the copy,
 * the model and the settings of the case. Whatever else a page could change in the project is refused here by name, so that nothing of a case reaches it.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { LeftRail } from 'app/components/primitives';
import { getNewRowDefaults } from 'app/constants/pypsa_schema';
import { PlaceProvider, type Place, type PlaceDraft } from 'app/place/place';
import { getSessionFullModel, patchSheet, putStaticModel } from 'app/session/api/session';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import { isView, type FunctionMenu, type SectionItem } from 'app/shell/tabs/types';
import type { GridRow, SheetName, WorkbookModel } from 'app/types';
import { mergeWorkbookFragmentRemote } from 'app/workbook/mergeFragment';
import { addCase, changeCase, closePlace, collectPlace, openPlace, type OpenedPlace } from '../api/flowApi';
import { moduleBox, windowChanged } from '../logic/cases';
import type { FlowDefinition } from '../logic/types';
import { CompareTable } from './CompareTable';
import { RowEditor, type RowEdit } from './RowEditor';

const said = (e: unknown) => (e instanceof Error ? e.message : String(e));
type Opened = OpenedPlace & { caseId: string; model: WorkbookModel };
type View = 'inputs' | 'compare';

export interface CaseWindowProps {
  /** The Flow as it is when the window opens. */
  flow: FlowDefinition;
  groupId: string;
  caseId: string;
  view?: View;
  /** The module's menu; without one the window has only *Compare*. */
  menu?: FunctionMenu;
  sections: SectionProps;
  /** Throws when there is no place to save to. */
  onSave: (draft: FlowDefinition) => void;
  onClose: () => void;
}

/** The setters of the app, each refused by its name: a page that is not ready for a case says so and changes nothing. */
function refused(sections: SectionProps, say: (text: string) => void): Partial<SectionProps> {
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(sections)) {
    if (/^on[A-Z]/.test(key) && typeof value === 'function') out[key] = () => say(`This cannot be changed in a case yet, and nothing was changed (${key}).`);
  }
  return out as Partial<SectionProps>;
}

export function CaseWindow({ flow: opened, groupId, caseId: firstCase, view: firstView = 'inputs', menu, sections, onSave, onClose }: CaseWindowProps) {
  const pages = menu?.flow;
  const items = useMemo(() => (menu?.items ?? []).filter((i): i is SectionItem => !isView(i) && Boolean(pages?.items.includes(i.id))), [menu, pages]);
  const [draft, setDraft] = useState(opened);
  const [caseId, setCaseId] = useState(firstCase);
  const [view, setView] = useState<View>(items.length > 0 ? firstView : 'compare');
  const [item, setItem] = useState(items[0]?.id ?? '');
  const [place, setPlace] = useState<Opened | null>(null);
  const [settings, setSettings] = useState<Record<string, unknown>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [row, setRow] = useState<RowEdit | null>(null);
  const memory = useRef(new Map<string, unknown>()).current;
  const drafts = useRef(new Map<object, () => PlaceDraft>()).current;
  const open = useRef<string | null>(null);
  const window_ = useRef<HTMLDivElement>(null);

  const box = moduleBox(draft, groupId);
  const cases = box?.cases ?? [];
  const name = cases.find((c) => c.id === caseId)?.name ?? '';

  // ── the copy of the project ──
  const leavePlace = useCallback(() => {
    const was = open.current;
    open.current = null;
    setPlace(null);
    setSettings({});
    return was ? closePlace(was).catch(() => undefined) : Promise.resolve();
  }, []);
  const enter = useCallback(async (from: FlowDefinition, id: string, live: () => boolean = () => true) => {
    const made = await openPlace(from, groupId, id);
    const model = live() ? await getSessionFullModel({ sessionId: made.place, staticOnly: true }) : null;
    if (!live()) { void closePlace(made.place); return; }
    open.current = made.place;
    setPlace({ ...made, caseId: id, model: model ?? ({} as WorkbookModel) });
  }, [groupId]);
  const reload = useCallback(async () => {
    const at = open.current;
    const model = at ? await getSessionFullModel({ sessionId: at, staticOnly: true }) : null;
    if (model && at === open.current) setPlace((p) => p && { ...p, model });
  }, []);
  useEffect(() => {
    let live = true;
    if (view === 'inputs') enter(opened, firstCase, () => live).catch((e) => { if (live) setError(said(e)); });
    return () => { live = false; if (open.current) void closePlace(open.current).catch(() => undefined); open.current = null; };
    // once: later changes of case and view open their own copy
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** One thing at a time; what goes wrong is said, and the window stays where it is. */
  const job = async (work: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try { await work(); } catch (e) { setError(said(e)); } finally { setBusy(false); }
  };
  const writeDrafts = async () => {
    for (const held of Array.from(drafts.values())) if (held().changed) await held().write();
  };
  /** What was edited in *Inputs* goes into the draft of the Flow. */
  const takeOver = async (): Promise<FlowDefinition> => {
    if (!place) return draft;
    await writeDrafts();
    const { flow } = await collectPlace(draft, groupId, place.caseId, place.place, settings);
    setDraft(flow);
    return flow;
  };

  const openItem = (id: string) => void job(async () => {
    if (!items.some((i) => i.id === id)) throw new Error('That page is not part of a case. Save or cancel this window to open it.');
    await writeDrafts();
    await reload();
    setItem(id);
  });
  const openCase = (id: string, at?: { item: string; tab?: string }) => void job(async () => {
    const flow = await takeOver();
    await leavePlace();
    if (at) {
      setItem(at.item);
      if (at.tab) { const [tabs, tab] = at.tab.split('.'); memory.set(`ui:section-tab:${tabs}`, tab); }
    }
    setCaseId(id);
    setView('inputs');
    await enter(flow, id);
  });
  const openCompare = () => void job(async () => { await takeOver(); await leavePlace(); setView('compare'); });

  const save = () => void job(async () => { onSave(await takeOver()); onClose(); });
  const cancel = () => {
    if (asking) { setAsking(false); return; }
    void job(async () => {
      let changed = windowChanged(opened, draft, groupId) || Array.from(drafts.values()).some((held) => held().changed);
      if (!changed && place) {
        // a button of a page may have written into the copy; where that cannot be found out, the user is asked
        changed = await collectPlace(draft, groupId, place.caseId, place.place, settings).then((r) => windowChanged(opened, r.flow, groupId), () => true);
      }
      if (changed) setAsking(true); else onClose();
    });
  };

  // ── rows of the model ──
  const editRow = (sheet: string, rowName: string) => {
    const found = ((place?.model[sheet] ?? []) as GridRow[]).find((r) => String(r.name ?? '') === rowName);
    if (found) setRow({ sheet, row: found, isNew: false, base: (place?.base[sheet] ?? []).find((r) => String(r.name ?? '') === rowName) ?? null });
  };
  const writeRow = (edit: RowEdit, values: GridRow, series: { attribute: string; values: number[] } | null) => void job(async () => {
    const at = place!;
    await writeDrafts();
    const rows = (at.model[edit.sheet] ?? []) as GridRow[];
    if (edit.isNew) {
      if (rows.some((r) => String(r.name ?? '') === values.name)) throw new Error(`${edit.sheet} has a row ${String(values.name)} already. Give another name.`);
      await patchSheet(edit.sheet, [{ op: 'addRow', values }], at.place);
    } else if (Object.keys(values).length > 0) {
      const i = rows.indexOf(edit.row);
      await patchSheet(edit.sheet, Object.entries(values).map(([column, value]) => ({ op: 'set' as const, row: i, column, value })), at.place);
    }
    setRow(null);
    if (!series) { await reload(); return; }
    // a series is a change of the case itself: the copy is made again with it
    const flow = (await changeCase(await takeOver(), groupId, at.caseId, { changes: [{ sheet: `${edit.sheet}-${series.attribute}`, series: String(edit.isNew ? values.name : edit.row.name), values: series.values }] })).flow;
    setDraft(flow);
    await leavePlace();
    await enter(flow, at.caseId);
  });
  const removeRow = (edit: RowEdit) => void job(async () => {
    await patchSheet(edit.sheet, [{ op: 'deleteRows', rows: [((place!.model[edit.sheet] ?? []) as GridRow[]).indexOf(edit.row)] }], place!.place);
    setRow(null);
    await reload();
  });
  const newRow = (sheet: string, bus: string) => setRow({ sheet, row: { ...getNewRowDefaults(sheet), name: '', bus }, isNew: true, base: null });

  // ── what the pages get ──
  const placeId = place?.place;
  const base = place?.base;
  const editRowNow = useRef(editRow);
  editRowNow.current = editRow;
  const value: Place | null = useMemo(() => (placeId && base ? {
    sessionId: placeId,
    inCase: { name, base: (sheet: string) => base[sheet] ?? [], memory, drafts, openRow: (sheet: string, rowName: string) => editRowNow.current(sheet, rowName) },
  } : null), [placeId, base, name, memory, drafts]);

  const ofCase = (): SectionProps => {
    const at = place!;
    const own: Record<string, unknown> = {};
    // the setting K of a module is read from the prop K and written with onKChange
    for (const key of Object.keys(at.settings)) {
      const held = key in settings ? settings[key] : at.settings[key];
      const there = (sections as unknown as Record<string, unknown>)[key];
      own[key] = held && typeof held === 'object' && !Array.isArray(held) ? { ...(there as object), ...held } : held;
      own[`on${key[0].toUpperCase()}${key.slice(1)}Change`] = (next: unknown) => setSettings((s) => ({ ...s, [key]: next }));
    }
    return {
      ...sections, ...refused(sections, setError), ...own,
      model: at.model,
      onNavigate: openItem,
      // the copy is what is edited, so there is nothing to push to it first
      onSessionSync: async () => undefined,
      onSessionReload: reload,
      onWorkbookChanged: () => { void reload(); },
      onUpdateRow: (sheet, rowIndex, column, next) => void job(async () => { await patchSheet(sheet, [{ op: 'set', row: rowIndex, column, value: next }], at.place); await reload(); }),
      onAddOnBus: (sheet: SheetName, bus: string) => newRow(sheet, bus),
      onBuildOnBus: (tab, bus) => (tab.startsWith('storage/') ? newRow('storage_units', bus) : setError('A composite plant can be built only in the project so far. In a case, add its parts as rows.')),
      onApplyConversion: (fragment) => void job(async () => {
        await putStaticModel(await mergeWorkbookFragmentRemote(at.model, fragment), { sessionId: at.place });
        await reload();
      }),
    };
  };

  // ── keyboard ──
  const escape = useRef(() => undefined as void);
  escape.current = () => { if (row) setRow(null); else cancel(); };
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    window_.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      const el = window_.current;
      if (!el || e.defaultPrevented) return;
      // a dialog of a page, or of the app over this window, takes the key itself
      if (document.querySelector('.modal-backdrop') || Array.from(document.querySelectorAll('.modal-backdrop, [role="dialog"]')).some((d) => !el.contains(d) && !d.contains(el))) return;
      if (e.key === 'Escape') { e.preventDefault(); escape.current(); }
      if (e.key !== 'Tab') return;
      const scope = el.querySelector<HTMLElement>('.case-window__over') ?? el;
      const reach = Array.from(scope.querySelectorAll<HTMLElement>('button, input, select, textarea, a[href], [tabindex="0"]')).filter((n) => !(n as HTMLButtonElement).disabled && n.getClientRects().length > 0);
      const [firstOne, last] = [reach[0], reach[reach.length - 1]];
      const now = document.activeElement;
      if (!firstOne) return;
      if (!scope.contains(now) || (e.shiftKey ? now === firstOne || now === el : now === last)) { e.preventDefault(); (e.shiftKey ? last : firstOne).focus(); }
    };
    window.addEventListener('keydown', onKey);
    return () => { window.removeEventListener('keydown', onKey); before?.focus?.(); };
  }, []);

  const page = items.find((i) => i.id === item);
  const report = place ? [...place.problems.map((p) => p.text), ...place.notes] : [];
  return createPortal(
    <div className="case-window-backdrop">
      <div ref={window_} className="case-window" role="dialog" aria-modal="true" aria-label={`${box?.name ?? 'Module'}, ${name}`} tabIndex={-1} data-case-window={caseId}>
        <header className="case-window__head">
          <h2>{box?.name ?? 'Module'}</h2>
          <label>Case{' '}
            <select className="sg-select" aria-label="Case" disabled={busy || view === 'compare'} value={caseId} onChange={(e) => openCase(e.target.value)}>
              {cases.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
          <div className="flow-mode-switch" role="group" aria-label="View of the case">
            {items.length > 0 && <button type="button" className={`tb-btn${view === 'inputs' ? ' flow-mode-btn--active' : ' tb-btn--muted'}`} aria-pressed={view === 'inputs'} disabled={busy} onClick={() => { if (view !== 'inputs') openCase(caseId); }}>Inputs</button>}
            <button type="button" className={`tb-btn${view === 'compare' ? ' flow-mode-btn--active' : ' tb-btn--muted'}`} aria-pressed={view === 'compare'} disabled={busy} onClick={() => { if (view !== 'compare') openCompare(); }}>Compare</button>
          </div>
          <span className="case-window__space" />
          {asking ? (
            <span role="alertdialog" aria-label="Discard the changes?" className="case-window__ask">
              Discard what was changed in this window?
              <button type="button" className="tb-btn" onClick={onClose}>Discard</button>
              <button type="button" className="tb-btn tb-btn--muted" autoFocus onClick={() => setAsking(false)}>Go on editing</button>
            </span>
          ) : (
            <>
              <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={cancel}>Cancel</button>
              <button type="button" className="run-button" disabled={busy} onClick={save}>{busy ? 'Working...' : 'Save'}</button>
            </>
          )}
        </header>
        {error && <p className="case-window__error" role="alert">{error}</p>}
        {view === 'inputs' && report.length > 0 && <ul className="case-window__error" aria-label="What the case reports">{report.map((t) => <li key={t}>{t}</li>)}</ul>}
        {view === 'compare' ? (
          <div className="case-window__body case-window__body--compare">
            <CompareTable
              flow={draft} groupId={groupId} pages={pages} busy={busy}
              onChange={(id, change) => void job(async () => { setDraft((await changeCase(draft, groupId, id, change)).flow); })}
              onAdd={(copyOf) => void job(async () => { setDraft((await addCase(draft, groupId, { copyOf })).flow); })}
              onOpen={(id) => openCase(id)}
              onOpenSeries={(id, at) => openCase(id, at)}
            />
          </div>
        ) : (
          <div className="case-window__body settings-view">
            <LeftRail title={menu?.label ?? ''} ariaLabel="Pages of the case" className="settings-section-nav">
              <div className="settings-nav-group">
                {items.map((i) => (
                  <button key={i.id} type="button" data-case-page={i.id} disabled={busy} aria-current={i.id === item ? 'page' : undefined} className={`settings-nav-item${i.id === item ? ' settings-nav-item--active' : ''}`} onClick={() => openItem(i.id)}>
                    <span>{i.label}</span>
                  </button>
                ))}
              </div>
            </LeftRail>
            <main className="settings-section-main">
              {value && page ? <PlaceProvider value={value}><React.Fragment key={`${placeId}/${item}`}>{page.render(ofCase())}</React.Fragment></PlaceProvider> : !error && <p className="sg-setting-hint">Opening the case...</p>}
            </main>
          </div>
        )}
        {row && <RowEditor key={`${row.sheet}/${String(row.row.name)}`} {...row} busy={busy} onSave={(values, series) => writeRow(row, values, series)} onRemove={() => removeRow(row)} onClose={() => setRow(null)} />}
      </div>
    </div>,
    document.body,
  );
}
