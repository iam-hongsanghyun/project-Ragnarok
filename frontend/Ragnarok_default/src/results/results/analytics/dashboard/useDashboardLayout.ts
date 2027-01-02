/**
 * Dashboard layout state hook with localStorage persistence.
 *
 * Owns the active layout plus a list of named saved layouts. Writes
 * back to localStorage on every change so the user gets autosave; named
 * layouts give them recall slots when they want to switch.
 *
 * With `followRun` the default layout is the one built for the opened run (the Result tab). It is shown as it is until
 * the person changes it. A changed layout is kept, and the cards that this run has and no run before had are added to it.
 */
import { placeStorage } from 'app/place/session';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { DashboardLayout, NamedLayout, STORAGE_KEY } from 'results/results/analytics/logic/dashboard/types';

interface Stored {
  active: DashboardLayout;
  saved: NamedLayout[];
  /** The person changed `active`. Not stated by layouts saved before this was recorded: taken as changed. */
  edited?: boolean;
  /** Card kinds the default layouts have offered so far: one of these that is not in `active` was taken out. */
  offered?: string[];
}

/** The card kinds of a layout, each once. */
export const cardKinds = (layout: DashboardLayout): string[] => Array.from(new Set(layout.cards.map((card) => card.kind as string)));

/** `active` with the rows of `preset` whose cards are of a kind not yet in `offered`, above the closing run notes. */
export function withNewCards(active: DashboardLayout, preset: DashboardLayout, offered: string[]): DashboardLayout {
  const known = new Set([...offered, ...cardKinds(active)]);
  const fresh = new Set(preset.cards.filter((card) => !known.has(card.kind)).map((card) => card.id));
  const rows = preset.rows.filter((row) => row.cells.some((cell) => cell.cardId && fresh.has(cell.cardId)));
  if (rows.length === 0) return active;
  const wanted = new Set(rows.flatMap((row) => row.cells.map((cell) => cell.cardId)));
  const notes = new Set(active.cards.filter((card) => card.kind === 'notes').map((card) => card.id));
  const last = active.rows[active.rows.length - 1];
  const at = last?.cells.some((cell) => cell.cardId && notes.has(cell.cardId)) ? active.rows.length - 1 : active.rows.length;
  return {
    rows: [...active.rows.slice(0, at), ...rows, ...active.rows.slice(at)],
    cards: [...active.cards, ...preset.cards.filter((card) => wanted.has(card.id))],
  };
}

interface UseDashboardLayout {
  layout: DashboardLayout;
  setLayout: (next: DashboardLayout) => void;
  /** Edit-mode toggle (drag handles, resize bars, +/- buttons). */
  editing: boolean;
  setEditing: (v: boolean) => void;
  /** Named layouts the user has saved. */
  savedLayouts: NamedLayout[];
  saveAs: (name: string) => void;
  load: (name: string) => void;
  remove: (name: string) => void;
  resetToDefault: () => void;
}

function readStored(key: string): Stored | null {
  try {
    const raw = placeStorage().getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Stored;
    if (!parsed?.active?.rows || !Array.isArray(parsed.saved)) return null;
    return parsed;
  } catch {
    return null;
  }
}

function writeStored(key: string, value: Stored): void {
  try {
    placeStorage().setItem(key, JSON.stringify(value));
  } catch {
    /* quota or privacy mode — silently drop */
  }
}

export function useDashboardLayout(
  defaultLayout: DashboardLayout,
  /** Pass `null` to disable persistence entirely — the layout is rebuilt from
   *  `defaultLayout` on every mount (used by the Result tab, whose curated
   *  preset must always reflect the current code, never a stale cache). */
  storageKey: string | null = STORAGE_KEY,
  followRun = false,
): UseDashboardLayout {
  const stored = useMemo(() => (storageKey ? readStored(storageKey) : null), [storageKey]);
  // The default as it was when this dashboard opened: going back to it (Cancel) is no change.
  const [opened] = useState(defaultLayout);
  const [layout, setLayoutState] = useState<DashboardLayout>(() => {
    if (!stored || (followRun && stored.edited === false)) return opened;
    return followRun ? withNewCards(stored.active, opened, stored.offered ?? []) : stored.active;
  });
  const [edited, setEdited] = useState(!!stored && stored.edited !== false);
  const [offered] = useState(() => Array.from(new Set([...(stored?.offered ?? []), ...cardKinds(opened)])));
  const [savedLayouts, setSavedLayouts] = useState<NamedLayout[]>(stored?.saved ?? []);
  const [editing, setEditing] = useState(false);

  // Autosave: debounce writes to localStorage so resize-drag doesn't write 60x/s.
  const writeTimer = useRef<number | null>(null);
  useEffect(() => {
    if (!storageKey) return;
    if (writeTimer.current !== null) window.clearTimeout(writeTimer.current);
    writeTimer.current = window.setTimeout(() => {
      writeStored(storageKey, { active: layout, saved: savedLayouts, edited, offered });
    }, 200);
    return () => {
      if (writeTimer.current !== null) window.clearTimeout(writeTimer.current);
    };
  }, [layout, savedLayouts, storageKey, edited, offered]);

  const setLayout = useCallback((next: DashboardLayout) => {
    setLayoutState(next);
    setEdited((now) => now || next !== opened);
  }, [opened]);

  const saveAs = useCallback((name: string) => {
    const trimmed = name.trim();
    if (!trimmed) return;
    setSavedLayouts((prev) => {
      const without = prev.filter((s) => s.name !== trimmed);
      return [...without, { name: trimmed, layout, updatedAt: Date.now() }];
    });
  }, [layout]);

  const load = useCallback((name: string) => {
    // Read savedLayouts directly — calling setLayoutState inside a
    // setSavedLayouts updater is a nested-update anti-pattern that React
    // can drop, which is why "Load" did nothing.
    const found = savedLayouts.find((s) => s.name === name);
    if (found) setLayout(found.layout);
  }, [savedLayouts, setLayout]);

  const remove = useCallback((name: string) => {
    setSavedLayouts((prev) => prev.filter((s) => s.name !== name));
  }, []);

  const resetToDefault = useCallback(() => { setLayoutState(defaultLayout); setEdited(false); }, [defaultLayout]);

  return { layout, setLayout, editing, setEditing, savedLayouts, saveAs, load, remove, resetToDefault };
}
