/**
 * The view switches in the top bar: one menu per group (`GroupMenus`), and the entries at the right (`SingleViews`).
 *
 * Works like a desktop menu bar. A group with parts lists them, and a part unfolds its functions in the same menu.
 * The open group shows its current function beside its name, so the user sees where they
 * are with every menu closed. Which menu is open is known only here; the views do not render again when one opens.
 */
import React, { useEffect, useId, useRef, useState } from 'react';
import type { WorkspaceTab } from 'app/types';
import { PopupMenu, type InitialFocus, type MenuEntry } from './PopupMenu';
import { usePointedView } from './pointedView';
import type { GroupId } from './tabs/parts';
import { viewsOf, type Group, type ViewEntry } from './tabs/viewsOnOffer';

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

const badgesOf = (views: readonly ViewEntry[], badges: Badges) => views.map((v) => <React.Fragment key={v.id}>{badgeOf(v, badges)}</React.Fragment>);

interface GroupMenusProps extends Badges {
  groups: Group[];
  tab: WorkspaceTab;
  onOpen: (entry: ViewEntry) => void;
}

export function GroupMenus({ groups, tab, onOpen, ...badges }: GroupMenusProps) {
  const [open, setOpen] = useState<{ id: GroupId; focus: InitialFocus } | null>(null);
  /** The button the Tab key reaches. */
  const [reached, setReached] = useState<GroupId | null>(null);
  const buttons = useRef(new Map<GroupId, HTMLButtonElement>());
  const menuId = useId();
  const pointed = usePointedView();

  const active = groups.find((a) => viewsOf(a).some((v) => holds(v, tab))) ?? null;
  const pointedGroup = pointed ? groups.find((a) => navNames(viewsOf(a)).includes(pointed)) ?? null : null;
  const pointedId = pointedGroup?.id ?? null;
  const pointedPart = pointedGroup?.parts.find((p) => navNames(p.views).includes(pointed!))?.id;
  useEffect(() => {
    if (!pointedId) return undefined;
    setOpen({ id: pointedId, focus: 'none' });
    return () => setOpen(null);
    // `pointed` too: the next step may point at another view of the same group after the user closed the menu.
  }, [pointedId, pointed]);

  const hasMenu = (a: Group) => viewsOf(a).length > 1;
  const openGroup = open ? groups.find((a) => a.id === open.id) ?? null : null;
  const anchor = openGroup ? buttons.current.get(openGroup.id) : undefined;
  const tabStop = groups.some((a) => a.id === reached) ? reached : groups[0]?.id;

  const activate = (a: Group, focus: InitialFocus) => {
    if (!hasMenu(a)) { setOpen(null); onOpen(viewsOf(a)[0]); }
    else if (open?.id === a.id && focus === 'none') setOpen(null);
    else setOpen({ id: a.id, focus });
  };
  /** Move to a neighbour; an open menu moves along. */
  const step = (from: GroupId, to: number | 'first' | 'last') => {
    const last = groups.length - 1;
    const at = groups.findIndex((a) => a.id === from);
    const index = to === 'first' ? 0 : to === 'last' ? last : (at + to + groups.length) % groups.length;
    const next = groups[index];
    setReached(next.id);
    buttons.current.get(next.id)?.focus();
    if (open) setOpen({ id: next.id, focus: 'first' });
  };

  const onKeyDown = (a: Group) => (e: React.KeyboardEvent) => {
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

  const entryOf = (v: ViewEntry): MenuEntry => ({
    id: v.id,
    label: v.label,
    hint: v.hint,
    icon: v.icon,
    badge: badgeOf(v, badges),
    current: holds(v, tab),
    experimental: v.experimental,
    off: v.off,
    tourId: tourName(v),
    onSelect: () => onOpen(v),
  });
  const entries = (a: Group): MenuEntry[] => [
    ...a.parts.map((p) => ({
      id: p.id,
      label: p.label,
      hint: p.views.map((v) => v.label).join(', '),
      badge: badgesOf(p.views, badges),
      current: p.views.some((v) => holds(v, tab)),
      tourId: `part-${p.id}`,
      entries: p.views.map(entryOf),
    })),
    ...a.views.map(entryOf),
  ];
  /** The open function as the menus lead to it: "Network → Reduction". */
  const openName = (a: Group): string | undefined => {
    const part = a.parts.find((p) => p.views.some((v) => holds(v, tab)));
    const view = viewsOf(a).find((v) => holds(v, tab));
    return part && view ? `${part.label} → ${view.label}` : view?.label;
  };

  return (
    <nav className="menubar" aria-label="Views" data-tour="areas">
      <div role="menubar" aria-label="Groups" className="menubar-row">
        {groups.map((a) => {
          const isActive = a.id === active?.id;
          const name = isActive ? openName(a) : undefined;
          const expanded = openGroup?.id === a.id && hasMenu(a);
          return (
            <button
              key={a.id}
              ref={(el) => { if (el) buttons.current.set(a.id, el); else buttons.current.delete(a.id); }}
              type="button"
              role="menuitem"
              className={`nav-entry${isActive ? ' is-active' : ''}${expanded ? ' is-open' : ''}`}
              tabIndex={a.id === tabStop ? 0 : -1}
              data-tour={`area-${a.id}`}
              data-nav-views={navNames(viewsOf(a)).join(' ')}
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
              <span className="nav-entry-name">{a.label}{name && <span className="nav-entry-view">: {name}</span>}</span>
              {badgesOf(viewsOf(a), badges)}
            </button>
          );
        })}
      </div>
      {openGroup && anchor && hasMenu(openGroup) && (
        <PopupMenu
          key={openGroup.id}
          id={menuId}
          anchor={anchor}
          label={openGroup.label}
          entries={entries(openGroup)}
          focus={open?.focus ?? 'none'}
          held={openGroup.id === pointedId}
          unfolded={openGroup.id === pointedId ? pointedPart : undefined}
          onStep={(direction) => step(openGroup.id, direction)}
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
