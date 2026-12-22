/**
 * The view switches in the top bar: one menu per area (`AreaMenus`), and the entries of single views (`SingleViews`).
 *
 * Works like a desktop menu bar. The open area shows its current view beside its name, so the user sees where they
 * are with every menu closed. Which menu is open is known only here; the views do not render again when one opens.
 */
import React, { useEffect, useId, useRef, useState } from 'react';
import type { WorkspaceTab } from 'lib/types';
import { PopupMenu, type InitialFocus, type MenuEntry } from './PopupMenu';
import { usePointedView } from './pointedView';
import type { Area, AreaId, ViewEntry } from './tabs/areas';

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

const tourName = (view: string) => `nav-${view.toLowerCase()}`;

/** ✓ when the last validation passed, else the number of errors and warnings; the plug-in count on Plugins. */
function badgeOf(view: string, { validateResult, pluginCount }: Badges): React.ReactNode {
  if (view === 'Analytics' && validateResult) {
    const count = validateResult.errors.length + validateResult.warnings.length;
    const text = validateResult.valid ? 'The model passed the last validation' : `Validation: ${count} errors and warnings`;
    return (
      <span className={`nav-badge ${validateResult.valid ? 'is-ok' : 'is-error'}`} title={text}>
        {validateResult.valid ? '✓' : count}
      </span>
    );
  }
  if (view === 'Plugins' && pluginCount > 0) {
    return <span className="nav-badge is-ok" title={`${pluginCount} installed`}>{pluginCount}</span>;
  }
  return null;
}

interface AreaMenusProps extends Badges {
  areas: Area[];
  tab: WorkspaceTab;
  onTabChange: (t: WorkspaceTab) => void;
}

export function AreaMenus({ areas, tab, onTabChange, ...badges }: AreaMenusProps) {
  const [open, setOpen] = useState<{ id: AreaId; focus: InitialFocus } | null>(null);
  /** The button the Tab key reaches. */
  const [reached, setReached] = useState<AreaId | null>(null);
  const buttons = useRef(new Map<AreaId, HTMLButtonElement>());
  const menuId = useId();
  const pointed = usePointedView();

  const active = areas.find((a) => a.views.some((v) => v.id === tab)) ?? null;
  const pointedArea = pointed ? areas.find((a) => a.views.some((v) => v.id.toLowerCase() === pointed)) ?? null : null;
  const pointedId = pointedArea?.id ?? null;
  useEffect(() => {
    if (!pointedId) return undefined;
    setOpen({ id: pointedId, focus: 'none' });
    return () => setOpen(null);
    // `pointed` too: the next step may point at another view of the same area after the user closed the menu.
  }, [pointedId, pointed]);

  const hasMenu = (a: Area) => a.views.length > 1;
  const openArea = open ? areas.find((a) => a.id === open.id) ?? null : null;
  const anchor = openArea ? buttons.current.get(openArea.id) : undefined;
  const tabStop = areas.some((a) => a.id === reached) ? reached : areas[0]?.id;

  const activate = (a: Area, focus: InitialFocus) => {
    if (!hasMenu(a)) { setOpen(null); onTabChange(a.views[0].id as WorkspaceTab); }
    else if (open?.id === a.id && focus === 'none') setOpen(null);
    else setOpen({ id: a.id, focus });
  };
  /** Move to a neighbour; an open menu moves along. */
  const step = (from: AreaId, to: number | 'first' | 'last') => {
    const last = areas.length - 1;
    const at = areas.findIndex((a) => a.id === from);
    const index = to === 'first' ? 0 : to === 'last' ? last : (at + to + areas.length) % areas.length;
    const next = areas[index];
    setReached(next.id);
    buttons.current.get(next.id)?.focus();
    if (open) setOpen({ id: next.id, focus: 'first' });
  };

  const onKeyDown = (a: Area) => (e: React.KeyboardEvent) => {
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

  const entries = (a: Area): MenuEntry[] => a.views.map((v) => ({
    id: v.id,
    label: v.label,
    hint: v.hint,
    icon: v.icon,
    badge: badgeOf(v.id, badges),
    current: v.id === tab,
    tourId: tourName(v.id),
    onSelect: () => onTabChange(v.id as WorkspaceTab),
  }));

  return (
    <nav className="menubar" aria-label="Views" data-tour="areas">
      <div role="menubar" aria-label="Areas" className="menubar-row">
        {areas.map((a) => {
          const isActive = a.id === active?.id;
          const view = isActive ? a.views.find((v) => v.id === tab) : undefined;
          const expanded = openArea?.id === a.id && hasMenu(a);
          return (
            <button
              key={a.id}
              ref={(el) => { if (el) buttons.current.set(a.id, el); else buttons.current.delete(a.id); }}
              type="button"
              role="menuitem"
              className={`nav-entry${isActive ? ' is-active' : ''}${expanded ? ' is-open' : ''}`}
              tabIndex={a.id === tabStop ? 0 : -1}
              data-tour={`area-${a.id}`}
              data-nav-views={a.views.map((v) => v.id.toLowerCase()).join(' ')}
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
              {a.views.map((v) => <React.Fragment key={v.id}>{badgeOf(v.id, badges)}</React.Fragment>)}
            </button>
          );
        })}
      </div>
      {openArea && anchor && hasMenu(openArea) && (
        <PopupMenu
          key={openArea.id}
          id={menuId}
          anchor={anchor}
          label={openArea.label}
          entries={entries(openArea)}
          focus={open?.focus ?? 'none'}
          held={openArea.id === pointedId}
          onStep={(direction) => step(openArea.id, direction)}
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
export function SingleViews({ views, tab, onTabChange, ...badges }: Badges & {
  views: ViewEntry[];
  tab: WorkspaceTab;
  onTabChange: (t: WorkspaceTab) => void;
}) {
  return (
    <nav className="menubar" aria-label="Training, plugins and settings">
      {views.map((v) => (
        <button
          key={v.id}
          type="button"
          className={`nav-entry nav-entry--single${tab === v.id ? ' is-active' : ''}`}
          data-tour={tourName(v.id)}
          title={`${v.label}: ${v.hint}`}
          aria-label={v.label}
          aria-current={tab === v.id ? 'page' : undefined}
          onClick={() => onTabChange(v.id as WorkspaceTab)}
        >
          <span className="nav-entry-icon">{v.icon}</span>
          <span className="nav-entry-name">{v.label}</span>
          {badgeOf(v.id, badges)}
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
