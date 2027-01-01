/**
 * The page of a function: what the menu entry opens.
 *
 * A function that is one whole view shows just that view. Otherwise its items are listed beside the open one, or above it when
 * one of them is a whole view, which needs the width. Every item draws itself, and `children` stays over whichever view is open.
 */
import React, { useEffect } from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { LeftRail } from 'app/components/primitives';
import { ExperimentalFunctionNotice } from 'app/project_settings/ExperimentalBanner';
import { experimentalEntryForItem, isExperimentalItem } from 'app/project_settings/logic/experimental';
import { SettingProblemsNote } from 'app/project_settings/SettingProblems';
import { ResizablePanels } from './ResizablePanels';
import { shownItems } from './tabs/hidden';
import { functionLabel, functionOfTab, placeOf, storageKeyOf } from './tabs/registry';
import { isView, type FunctionMenu, type MenuItem } from './tabs/types';
import type { AppParts } from './tabs/appParts';
import { allOf } from 'app/register/register';

/** The function whose page draws items for this tab, null where only a view is shown. */
export function pageOfTab(tab: string): FunctionMenu | null {
  const fn = functionOfTab(tab);
  return fn && (fn.items.length > 1 || fn.items.some((i) => !isView(i))) ? fn : null;
}

export function FunctionPage({ app, children }: { app: AppParts; children?: React.ReactNode }) {
  const { views } = app;
  // A hidden place is left for a shown one before anything of it is drawn.
  if (views.leaving) return null;
  const fn = pageOfTab(views.tab);
  if (fn) {
    return <Page key={fn.id} fn={fn} app={app}>{children}</Page>;
  }
  const wholeFn = functionOfTab(views.tab);
  const wholeItem = wholeFn?.items.find((i) => isView(i) && i.tab === views.tab) ?? wholeFn?.items[0];
  const plain = allOf('plainViews').find((v) => v.tab === views.tab);
  const view = <>{wholeItem && isView(wholeItem) ? wholeItem.view(app) : plain?.render(app)}{children}</>;
  const expEntry = wholeFn && wholeItem ? experimentalEntryForItem(wholeFn.id, wholeItem.id) : undefined;
  if (!expEntry) return view;
  return (
    <div className="function-page">
      <ExperimentalFunctionNotice entry={expEntry} />
      <div className="function-page-main">{view}</div>
    </div>
  );
}

function Page({ fn, app, children }: { fn: FunctionMenu; app: AppParts; children?: React.ReactNode }) {
  const { tab, openItem, showExperimental } = app.views;
  // With the switch off the experimental items are not in the list.
  const items = shownItems(fn, showExperimental);
  const [last, setLast] = usePersistedState<string>(storageKeyOf(fn), items[0].id);
  // The tab says which whole view is open; the tab of the function itself shows the last section.
  const open: MenuItem = items.find((i) => isView(i) && i.tab === tab)
    ?? items.find((i) => !isView(i) && i.id === last)
    ?? items.find((i) => !isView(i))
    ?? items[0];
  // An agent or a host may name a hidden item while the page is open: said like any other way to one.
  const hiddenLast = !isView(open) && !items.some((i) => i.id === last) && fn.items.some((i) => i.id === last) ? last : null;
  useEffect(() => { if (hiddenLast) openItem(hiddenLast, fn.id); }, [hiddenLast, openItem, fn.id]);
  useEffect(() => { setLast(open.id); }, [open.id, setLast]);

  const title = functionLabel(fn);
  const buttons = (className: string, active: string) => items.map((i) => {
    const isExp = isExperimentalItem(fn.id, i.id);
    return (
      <button
        key={i.id}
        type="button"
        data-settings-section={i.id}
        data-experimental={isExp ? 'true' : undefined}
        aria-current={i.id === open.id ? 'page' : undefined}
        className={`${className}${i.id === open.id ? ` ${active}` : ''}${isExp ? ' is-experimental' : ''}`}
        onClick={() => openItem(i.id, fn.id)}
      >
        <span>{i.label}</span>
        {isExp && <span className="experimental-badge">Experimental</span>}
      </button>
    );
  });

  const expEntry = experimentalEntryForItem(fn.id, open.id);
  const expNotice = expEntry ? <ExperimentalFunctionNotice entry={expEntry} /> : null;

  const note = (
    <SettingProblemsNote
      section={open.id}
      label={(id) => placeOf(id)?.item.label ?? id}
      onOpen={(id) => (fn.items.some((i) => i.id === id) ? openItem(id, fn.id) : openItem(id))}
    />
  );
  const content = isView(open) ? (
    <>{expNotice}{open.view(app)}{children}</>
  ) : open.plain ? (
    <>{expNotice}{note}{open.render(app.sections)}</>
  ) : (
    <main className="settings-section-main">
      {expNotice}
      {note}
      {open.withNextRun && <p className="sg-setting-hint">This study is carried out by the next run: state it here, then press Run. Its result is in Results → Results → Analytics.</p>}
      {open.render(app.sections)}
    </main>
  );

  if (fn.items.some(isView)) {
    return (
      <div className="function-page">
        <nav className="subnav function-page-items" aria-label={title}>{buttons('subnav-btn', 'subnav-btn--active')}</nav>
        <div className="function-page-main">{content}</div>
      </div>
    );
  }
  return (
    <ResizablePanels id="settings-rail" direction="horizontal" className="settings-view" initialSizes={[20, 80]} minSize={180}>
      <LeftRail title={title} ariaLabel={`${title} sections`} className="settings-section-nav">
        <div className="settings-nav-group">{buttons('settings-nav-item', 'settings-nav-item--active')}</div>
      </LeftRail>
      <div className="function-page-main">{content}</div>
    </ResizablePanels>
  );
}
