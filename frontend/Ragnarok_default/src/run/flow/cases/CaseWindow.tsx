/**
 * The window of a case: the page of its function on a copy of the project (*Inputs*), and the cases beside each other (*Compare*).
 *
 * It works on a draft of the Flow. *Save* hands the draft over, *Cancel* drops it. *Inputs* is the app itself, opened in a frame on the session of the copy
 * (`app/place/frame.ts`), so every page of every function works there as in the project, and the project is out of its reach. The server finds what was edited in the copy.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { FRAME_NEWS, type FrameNews } from 'app/place/frame';
import type { FrameOfCase } from 'app/place/place';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { addCase, beginPlace, changeCase, closePlace, collectPlace, openPlace, type OpenedPlace } from '../api/flowApi';
import { moduleBox, windowChanged } from '../logic/cases';
import type { FlowDefinition } from '../logic/types';
import { CompareTable } from './CompareTable';

const said = (e: unknown) => (e instanceof Error ? e.message : String(e));
type Opened = OpenedPlace & { caseId: string };
type View = 'inputs' | 'compare';

/** The app on the session `place`, at the page of a function. What else is in the address stays, such as the server it talks to. */
export function frameAddress(place: string, functionId: string, here: string = window.location.href): string {
  const url = new URL(here);
  url.hash = '';
  url.searchParams.delete('view');
  url.searchParams.set('session', place);
  url.searchParams.set('function', functionId);
  return url.toString();
}

export interface CaseWindowProps {
  /** The Flow as it is when the window opens. */
  flow: FlowDefinition;
  groupId: string;
  caseId: string;
  view?: View;
  /** The function of the module; without one (it is not on this screen) the window has only *Compare*. */
  menu?: FunctionMenu;
  /** Throws when there is no place to save to. */
  onSave: (draft: FlowDefinition) => void;
  onClose: () => void;
}

export function CaseWindow({ flow: opened, groupId, caseId: firstCase, view: firstView = 'inputs', menu, onSave, onClose }: CaseWindowProps) {
  const [draft, setDraft] = useState(opened);
  const [caseId, setCaseId] = useState(firstCase);
  const [view, setView] = useState<View>(menu ? firstView : 'compare');
  const [place, setPlace] = useState<Opened | null>(null);
  const [ready, setReady] = useState(false);
  /** The function whose page the frame shows: a link on a page can lead to another one. */
  const [page, setPage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const open = useRef<string | null>(null);
  const window_ = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLIFrameElement | null>(null);

  const box = moduleBox(draft, groupId);
  const cases = box?.cases ?? [];
  const name = cases.find((c) => c.id === caseId)?.name ?? '';

  // ── the copy of the project ──
  const leavePlace = useCallback(() => {
    const was = open.current;
    open.current = null;
    setPlace(null);
    setReady(false);
    return was ? closePlace(was).catch(() => undefined) : Promise.resolve();
  }, []);
  const enter = useCallback(async (from: FlowDefinition, id: string, live: () => boolean = () => true) => {
    const made = await openPlace(from, groupId, id);
    if (!live()) { void closePlace(made.place); return; }
    open.current = made.place;
    setPlace({ ...made, caseId: id });
  }, [groupId]);
  useEffect(() => {
    let live = true;
    if (view === 'inputs') enter(opened, firstCase, () => live).catch((e) => { if (live) setError(said(e)); });
    return () => { live = false; if (open.current) void closePlace(open.current).catch(() => undefined); open.current = null; };
    // once: later changes of case and view open their own copy
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ── what the frame tells ──
  const heard = useRef((_news: FrameNews) => undefined as void);
  heard.current = (news) => {
    const at = open.current;
    if (news.what === 'ready' && at) beginPlace(at).then(() => { if (open.current === at) setReady(true); }, (e) => setError(said(e)));
    if (news.what === 'failed' || news.what === 'refused') setError(news.text);
    if (news.what === 'page') setPage(news.functionId);
    if (news.what === 'escape') cancel();
  };
  const hold = useCallback((el: HTMLIFrameElement | null) => {
    frame.current = el;
    if (!el) return;
    Object.assign(el, { caseName: name, caseBase: place?.base } satisfies FrameOfCase); // before the page in it has loaded
    el.addEventListener(FRAME_NEWS, (e) => heard.current((e as CustomEvent<FrameNews>).detail));
    // the frame is made anew for each copy
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [place?.place]);
  const inFrame = () => frame.current?.contentWindow?.ragnarokCase;

  /** One thing at a time; what goes wrong is said, and the window stays where it is. */
  const job = async (work: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try { await work(); } catch (e) { setError(said(e)); } finally { setBusy(false); }
  };
  /** What was edited in *Inputs*, in the draft of the Flow. Before the pages are open there is nothing. */
  const edited = async (): Promise<FlowDefinition> => {
    if (!place || !ready) return draft;
    await inFrame()?.flush();
    return (await collectPlace(draft, groupId, place.caseId, place.place)).flow;
  };
  const takeOver = async () => { const flow = await edited(); setDraft(flow); return flow; };

  const openCase = (id: string) => void job(async () => {
    const flow = await takeOver();
    await leavePlace();
    setCaseId(id);
    setView('inputs');
    await enter(flow, id);
  });
  const openCompare = () => void job(async () => { await takeOver(); await leavePlace(); setView('compare'); });

  const save = () => void job(async () => { onSave(await takeOver()); onClose(); });
  const cancel = () => {
    if (asking) { setAsking(false); return; }
    void job(async () => {
      let changed = windowChanged(opened, draft, groupId) || Boolean(inFrame()?.hasDraft());
      // where it cannot be found out what a page wrote into the copy, the user is asked
      if (!changed && place) changed = await edited().then((flow) => windowChanged(opened, flow, groupId), () => true);
      if (changed) setAsking(true); else onClose();
    });
  };

  // ── keyboard ──
  const escape = useRef(cancel);
  escape.current = cancel;
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const app = document.getElementById('root');
    app?.setAttribute('inert', ''); // nothing behind the window takes the focus
    window_.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.defaultPrevented) { e.preventDefault(); escape.current(); }
    };
    window.addEventListener('keydown', onKey);
    return () => { window.removeEventListener('keydown', onKey); app?.removeAttribute('inert'); before?.focus?.(); };
  }, []);

  const report = place ? [...place.problems.map((p) => p.text), ...place.notes] : [];
  const elsewhere = view === 'inputs' && ready && menu && page !== menu.id;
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
            {menu && <button type="button" className={`tb-btn${view === 'inputs' ? ' flow-mode-btn--active' : ' tb-btn--muted'}`} aria-pressed={view === 'inputs'} disabled={busy} onClick={() => { if (view !== 'inputs') openCase(caseId); }}>Inputs</button>}
            <button type="button" className={`tb-btn${view === 'compare' ? ' flow-mode-btn--active' : ' tb-btn--muted'}`} aria-pressed={view === 'compare'} disabled={busy} onClick={() => { if (view !== 'compare') openCompare(); }}>Compare</button>
          </div>
          {elsewhere && <button type="button" className="tb-btn" disabled={busy} onClick={() => inFrame()?.open(menu.id)}>Back to {menu.label}</button>}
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
              <button type="button" className="run-button" disabled={busy || (view === 'inputs' && !ready)} onClick={save}>{busy ? 'Working...' : 'Save'}</button>
            </>
          )}
        </header>
        {error && <p className="case-window__error" role="alert">{error}</p>}
        {view === 'inputs' && report.length > 0 && <ul className="case-window__error" aria-label="What the case reports">{report.map((t) => <li key={t}>{t}</li>)}</ul>}
        {view === 'compare' ? (
          <div className="case-window__body case-window__body--compare">
            <CompareTable
              flow={draft} groupId={groupId} busy={busy}
              onChange={(id, change) => void job(async () => { setDraft((await changeCase(draft, groupId, id, change)).flow); })}
              onAdd={(copyOf) => void job(async () => { setDraft((await addCase(draft, groupId, { copyOf })).flow); })}
              onOpen={menu ? openCase : undefined}
            />
          </div>
        ) : (
          <div className="case-window__body case-window__body--page" aria-busy={!ready}>
            {!ready && !error && <p className="sg-setting-hint">Opening the case...</p>}
            {place && menu && (
              <iframe
                key={place.place} ref={hold} title={`${menu.label} of ${name}`} data-case-page={menu.id} src={frameAddress(place.place, menu.id)}
                className={`case-window__frame${ready ? '' : ' case-window__frame--opening'}`}
              />
            )}
          </div>
        )}
      </div>
    </div>,
    document.body,
  );
}
