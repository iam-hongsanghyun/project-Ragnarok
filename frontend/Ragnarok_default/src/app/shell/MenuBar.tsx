/**
 * The view switches in the top bar: one menu per part (`PartMenus`), and the entries at the right (`SingleViews`).
 *
 * Works like a desktop menu bar. The open part shows its current function beside its name, so the user sees where they
 * are with every menu closed. Which menu is open is known only here; the views do not render again when one opens.
 */
import React, { useEffect, useId, useRef, useState } from 'react';
import type { WorkspaceTab } from 'app/types';
import { PopupMenu, type InitialFocus, type MenuEntry } from './PopupMenu';
import { usePointedView } from './pointedView';
import type { PartId } from './tabs/parts';
import type { Part, ViewEntry } from './tabs/viewsOnOffer';

export interface ValidationResult {
  valid: boolean;
  errors: string[];
  warnings: string[];
}

interface Badges {
  /** Shown on Analytics. */
  validateResult: ValidationResult | null;
  /** Shown on Plugins. */
  pluginCount: number;
}

/** A view keeps the name it had; a page of sections is named after its folder: `nav-history`, `nav-policy-carbon`. */
const navName = (tab: WorkspaceTab) => tab.toLowerCase().replace(/\//g, '-');
const navNames = (views: readonly ViewEntry[]) => views.flatMap((v) => v.tabs.map(navName));
const tourName = (v: ViewEntry) => (v.tabs.length > 0 ? `nav-${navName(v.tabs[0])}` : `nav-${navName(v.id)}`);
const holds = (v: ViewEntry, tab: WorkspaceTab) => v.tabs.includes(tab);

/** ✓ when the last validation passed, else the number of errors and warnings; the plug-in count on Plugins. */
function badgeOf({ id }: ViewEntry, { validateResult, pluginCount }: Badges): React.ReactNode {
  if (id === 'results/analytics' && validateResult) {
    const count = validateResult.errors.length + validateResult.warnings.length;
    const text = validateResult.valid ? 'The model passed the last validation' : `Validation: ${count} errors and warnings`;
    return (
      <span className={`nav-badge ${validateResult.valid ? 'is-ok' : 'is-error'}`} title={text}>
        {validateResult.valid ? '✓' : count}
      </span>
    );
  }
  if (id === 'plugins' && pluginCount > 0) {
    return <span className="nav-badge is-ok" title={`${pluginCount} installed`}>{pluginCount}</span>;
  }
  return null;
}

interface PartMenusProps extends Badges {
  parts: Part[];
  tab: WorkspaceTab;
  onOpen: (entry: ViewEntry) => void;
}

export function PartMenus({ parts, tab, onOpen, ...badges }: PartMenusProps) {
  const [open, setOpen] = useState<{ id: PartId; focus: InitialFocus } | null>(null);
  /** The button the Tab key reaches. */
  const [reached, setReached] = useState<PartId | null>(null);
  const buttons = useRef(new Map<PartId, HTMLButtonElement>());
  const menuId = useId();
  const pointed = usePointedView();

  const active = parts.find((a) => a.views.some((v) => holds(v, tab))) ?? null;
  const pointedPart = pointed ? parts.find((a) => navNames(a.views).includes(pointed)) ?? null : null;
  const pointedId = pointedPart?.id ?? null;
  useEffect(() => {
    if (!pointedId) return undefined;
    setOpen({ id: pointedId, focus: 'none' });
    return () => setOpen(null);
    // `pointed` too: the next step may point at another view of the same part after the user closed the menu.
  }, [pointedId, pointed]);

  const hasMenu = (a: Part) => a.views.length > 1;
  const openPart = open ? parts.find((a) => a.id === open.id) ?? null : null;
  const anchor = openPart ? buttons.current.get(openPart.id) : undefined;
  const tabStop = parts.some((a) => a.id === reached) ? reached : parts[0]?.id;

  const activate = (a: Part, focus: InitialFocus) => {
    if (!hasMenu(a)) { setOpen(null); onOpen(a.views[0]); }
    else if (open?.id === a.id && focus === 'none') setOpen(null);
    else setOpen({ id: a.id, focus });
  };
  /** Move to a neighbour; an open menu moves along. */
  const step = (from: PartId, to: number | 'first' | 'last') => {
    const last = parts.length - 1;
    const at = parts.findIndex((a) => a.id === from);
    const index = to === 'first' ? 0 : to === 'last' ? last : (at + to + parts.length) % parts.length;
    const next = parts[index];
    setReached(next.id);
    buttons.current.get(next.id)?.focus();
    if (open) setOpen({ id: next.id, focus: 'first' });
  };

  const onKeyDown = (a: Part) => (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowRight') step(a.id, 1);
    else if (e.key === 'ArrowLeft') step(a.id, -1);
    else if (e.key === 'Home') step(a.id, 'first');
    else if (e.key === 'End') step(a.id, 'last');
    else if (e.key === 'ArrowDown' && hasMenu(a)) activate(a, 'first');
    else if (e.key === 'ArrowUp' && hasMenu(a)) activate(a, 'last');
    else if (e.key === 'Enter' || e.key === ' ') activate(a, 'first');
    else { if (e.key === 'Tab') setOpen(null); return; }
    e.preventDefault();
    e.stopPropagation();
  };

  const entries = (a: Part): MenuEntry[] => a.views.map((v) => ({
    id: v.id,
    label: v.label,
    hint: v.hint,
    icon: v.icon,
    badge: badgeOf(v, badges),
    current: holds(v, tab),
    tourId: tourName(v),
    onSelect: () => onOpen(v),
  }));

  return (
    <nav className="menubar" aria-label="Views" data-tour="areas">
      <div role="menubar" aria-label="Parts" className="menubar-row">
        {parts.map((a) => {
          const isActive = a.id === active?.id;
          const view = isActive ? a.views.find((v) => holds(v, tab)) : undefined;
          const expanded = openPart?.id === a.id && hasMenu(a);
          return (
            <button
              key={a.id}
              ref={(el) => { if (el) buttons.current.set(a.id, el); else buttons.current.delete(a.id); }}
              type="button"
              role="menuitem"
              className={`nav-entry${isActive ? ' is-active' : ''}${expanded ? ' is-open' : ''}`}
              tabIndex={a.id === tabStop ? 0 : -1}
              data-tour={`area-${a.id}`}
              data-nav-views={navNames(a.views).join(' ')}
              aria-haspopup={hasMenu(a) ? 'menu' : undefined}
              aria-expanded={hasMenu(a) ? expanded : undefined}
              aria-controls={expanded ? menuId : undefined}
              aria-current={isActive ? 'true' : undefined}
              onFocus={() => setReached(a.id)}
              onClick={() => activate(a, 'none')}
              onPointerEnter={(e) => {
                if (e.pointerType !== 'mouse' || !open || open.id === a.id || pointedId) return;
                if (document.getElementById(menuId)?.contains(document.activeElement)) buttons.current.get(a.id)?.focus();
                setOpen({ id: a.id, focus: 'none' });
              }}
              onKeyDown={onKeyDown(a)}
            >
              <span className="nav-entry-name">{a.label}{view && <span className="nav-entry-view">: {view.label}</span>}</span>
              {a.views.map((v) => <React.Fragment key={v.id}>{badgeOf(v, badges)}</React.Fragment>)}
            </button>
          );
        })}
      </div>
      {openPart && anchor && hasMenu(openPart) && (
        <PopupMenu
          key={openPart.id}
          id={menuId}
          anchor={anchor}
          label={openPart.label}
          entries={entries(openPart)}
          focus={open?.focus ?? 'none'}
          held={openPart.id === pointedId}
          onStep={(direction) => step(openPart.id, direction)}
          onClose={(returnFocus) => {
            setOpen(null);
            if (returnFocus) anchor.focus();
          }}
        />
      )}
    </nav>
  );
}

/** The views with an entry of their own: Training, Plugins and Settings. */
export function SingleViews({ views, tab, onOpen, ...badges }: Badges & {
  views: ViewEntry[];
  tab: WorkspaceTab;
  onOpen: (entry: ViewEntry) => void;
}) {
  return (
    <nav className="menubar" aria-label="Training, plugins and settings">
      {views.map((v) => (
        <button
          key={v.id}
          type="button"
          className={`nav-entry nav-entry--single${holds(v, tab) ? ' is-active' : ''}`}
          data-tour={tourName(v)}
          title={`${v.label}: ${v.hint}`}
          aria-label={v.label}
          aria-current={holds(v, tab) ? 'page' : undefined}
          onClick={() => onOpen(v)}
        >
          <span className="nav-entry-icon">{v.icon}</span>
          <span className="nav-entry-name">{v.label}</span>
          {badgeOf(v, badges)}
        </button>
      ))}
    </nav>
  );
}

/** The file name, with what can be done to the whole project in a menu below it. */
export function FileMenu({ filename, entries }: { filename: string; entries: MenuEntry[] }) {
  const [focus, setFocus] = useState<InitialFocus | null>(null);
  const [anchor, setAnchor] = useState<HTMLButtonElement | null>(null);
  const menuId = useId();
  return (
    <>
      <button
        ref={setAnchor}
        type="button"
        className={`nav-entry topbar-file${focus ? ' is-open' : ''}`}
        title={filename}
        aria-haspopup="menu"
        aria-expanded={focus !== null}
        aria-controls={focus ? menuId : undefined}
        onClick={() => setFocus(focus ? null : 'none')}
        onKeyDown={(e) => {
          if (!['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) return;
          e.preventDefault();
          e.stopPropagation();
          setFocus(e.key === 'ArrowUp' ? 'last' : 'first');
        }}
      >
        <span className="topbar-file-name">{filename}</span>
        <span className="topbar-file-caret" aria-hidden="true" />
      </button>
      {focus && anchor && (
        <PopupMenu
          id={menuId}
          anchor={anchor}
          label={filename}
          entries={entries}
          focus={focus}
          onClose={(returnFocus) => { setFocus(null); if (returnFocus) anchor.focus(); }}
        />
      )}
    </>
  );
}
