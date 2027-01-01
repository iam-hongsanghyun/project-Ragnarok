/**
 * The page of a function: what the menu entry opens.
 *
 * A function that is one whole view shows just that view. Otherwise its items are listed beside the open one, or above it when
 * one of them is a whole view, which needs the width. `App` draws the whole views (`children`); a section draws itself.
 */
import React, { useEffect } from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { LeftRail } from 'app/components/primitives';
import { ExperimentalFunctionNotice } from 'app/project_settings/ExperimentalBanner';
import { experimentalEntryForItem, isExperimentalItem } from 'app/project_settings/logic/experimental';
import { SWITCHED_OFF } from 'app/project_settings/ExperimentalSwitch';
import { SettingProblemsNote } from 'app/project_settings/SettingProblems';
import { ResizablePanels } from './ResizablePanels';
import { functionLabel, functionOfTab, placeOf, storageKeyOf } from './tabs/registry';
import type { SectionProps } from './tabs/sectionProps';
import { isView, type FunctionMenu, type MenuItem } from './tabs/types';
import type { Views } from './useViews';

/** The function whose page draws items for this tab, null where only a view is shown. */
export function pageOfTab(tab: string): FunctionMenu | null {
  const fn = functionOfTab(tab);
  return fn && (fn.items.length > 1 || fn.items.some((i) => !isView(i))) ? fn : null;
}

export function FunctionPage({ views, sections, children }: { views: Views; sections: SectionProps; children: React.ReactNode }) {
  const fn = pageOfTab(views.tab);
  if (fn) {
    return <Page key={fn.id} fn={fn} views={views} sections={sections}>{children}</Page>;
  }
  const wholeFn = functionOfTab(views.tab);
  const wholeItem = wholeFn?.items.find((i) => isView(i) && i.tab === views.tab) ?? wholeFn?.items[0];
  const expEntry = wholeFn && wholeItem ? experimentalEntryForItem(wholeFn.id, wholeItem.id) : undefined;
  if (!expEntry) return <>{children}</>;
  return (
    <div className="function-page">
      <ExperimentalFunctionNotice
        entry={expEntry}
        showExperimental={views.showExperimental}
        onEnable={sections.onShowExperimentalChange ? () => sections.onShowExperimentalChange(true) : undefined}
      />
      <div className="function-page-main">{children}</div>
    </div>
  );
}

function Page({ fn, views, sections, children }: { fn: FunctionMenu; views: Views; sections: SectionProps; children: React.ReactNode }) {
  const { tab, openItem, showExperimental } = views;
  // With the switch off every item stays in the list, greyed where it is experimental; the page opens at one that can be used.
  const isOff = (i: MenuItem) => !showExperimental && isExperimentalItem(fn.id, i.id);
  const first = fn.items.find((i) => !isOff(i)) ?? fn.items[0];
  const [last, setLast] = usePersistedState<string>(storageKeyOf(fn), first.id);
  // The tab says which whole view is open; the tab of the function itself shows the last section.
  const open: MenuItem = fn.items.find((i) => isView(i) && i.tab === tab)
    ?? fn.items.find((i) => !isView(i) && i.id === last)
    ?? fn.items.find((i) => !isView(i) && !isOff(i))
    ?? fn.items.find((i) => !isView(i))
    ?? fn.items[0];
  useEffect(() => { setLast(open.id); }, [open.id, setLast]);

  const title = functionLabel(fn);
  const buttons = (className: string, active: string) => fn.items.map((i) => {
    const isExp = isExperimentalItem(fn.id, i.id);
    return (
      <button
        key={i.id}
        type="button"
        data-settings-section={i.id}
        data-experimental={isExp ? 'true' : undefined}
        aria-current={i.id === open.id ? 'page' : undefined}
        className={`${className}${i.id === open.id ? ` ${active}` : ''}${isExp ? ' is-experimental' : ''}${isOff(i) ? ' is-off' : ''}`}
        title={isOff(i) ? SWITCHED_OFF : undefined}
        onClick={() => openItem(i.id, fn.id)}
      >
        <span>{i.label}</span>
        {isExp && <span className="experimental-badge">Experimental</span>}
      </button>
    );
  });

  const expEntry = experimentalEntryForItem(fn.id, open.id);
  const expNotice = expEntry ? (
    <ExperimentalFunctionNotice
      entry={expEntry}
      showExperimental={showExperimental}
      onEnable={sections.onShowExperimentalChange ? () => sections.onShowExperimentalChange(true) : undefined}
    />
  ) : null;

  const note = (
    <SettingProblemsNote
      section={open.id}
      label={(id) => placeOf(id)?.item.label ?? id}
      onOpen={(id) => (fn.items.some((i) => i.id === id) ? openItem(id, fn.id) : openItem(id))}
    />
  );
  const content = isView(open) ? (
    <>{expNotice}{children}</>
  ) : open.plain ? (
    <>{expNotice}{note}{open.render(sections)}</>
  ) : (
    <main className="settings-section-main">
      {expNotice}
      {note}
      {open.withNextRun && <p className="sg-setting-hint">This study is carried out by the next run: state it here, then press Run. Its result is in Results → Results → Analytics.</p>}
      {open.render(sections)}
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
