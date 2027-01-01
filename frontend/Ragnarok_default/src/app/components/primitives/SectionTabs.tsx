/**
 * SectionTabs — the sub-tabs of one rail item, as a strip at the top of the main area.
 *
 * An item whose inputs differ in meaning is split into groups, one `SectionTab` each, and one group is shown at a time.
 * The title, the short description and an On/Off switch of the item stand above this part, so they are in every sub-tab.
 *
 *   <SectionTabs id="ess" label="ESS business case">
 *     <SectionTab id="storage" label="Storage">…rows…</SectionTab>
 *     <SectionTab id="costs" label="Costs" problem={noCost && 'No cost is stated.'}>…rows…</SectionTab>
 *   </SectionTabs>
 *
 * Every group stays mounted and the closed ones are `hidden`, so a typed value that is not stored yet is kept.
 * Nothing wrong is hidden without a sign. A tab is marked when its group holds
 *   - a message with `role="alert"` (error),
 *   - an empty input whose placeholder is `needed`, or that is `aria-required` (warning),
 *   - an element with `data-unfinished`, for what is typed and not stored or applied yet (warning),
 *   - what the screen itself states in `problem` (warning), for a cause that no single input shows.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { TopTab } from './TopTab';

export interface SectionTabProps {
  /** Unique within the item; part of the saved setting, so it does not change with the label. */
  id: string;
  label: string;
  /** Why a run would refuse what this group holds; empty when nothing is wrong. */
  problem?: string | false | null;
  children?: React.ReactNode;
}

/** One group of inputs. Only `SectionTabs` draws it. */
export function SectionTab({ children }: SectionTabProps) {
  return <>{children}</>;
}

const REVEAL_EVENT = 'ragnarok:reveal-section-tab';
const MISSING = 'An input marked as needed is empty here.';

interface Mark { kind: 'error' | 'warn'; text: string }

function markOf(panel: Element): Mark | null {
  const alert = Array.from(panel.querySelectorAll('[role="alert"]')).find((e) => e.textContent?.trim());
  if (alert) return { kind: 'error', text: alert.textContent!.trim() };
  const unfinished = panel.querySelector('[data-unfinished]');
  if (unfinished) return { kind: 'warn', text: unfinished.textContent?.trim() || MISSING };
  const fields = Array.from(panel.querySelectorAll<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>('input, select, textarea'));
  const missing = fields.some((f) => !f.disabled && !f.value.trim()
    && (f.getAttribute('placeholder')?.startsWith('needed') || f.getAttribute('aria-required') === 'true'));
  return missing ? { kind: 'warn', text: MISSING } : null;
}

/** True when the element is in a closed sub-tab. */
export const inClosedTab = (element: Element): boolean => element.closest('[data-section-tab][hidden]') !== null;

/** Open the sub-tab that holds the element (and the one around it), for a tour or a walkthrough that points at it. */
export function revealSectionTab(element: Element) {
  for (let panel = element.closest('[data-section-tab][hidden]'); panel; panel = panel.parentElement?.closest('[data-section-tab][hidden]') ?? null) {
    panel.dispatchEvent(new CustomEvent(REVEAL_EVENT, { bubbles: true }));
  }
}

interface SectionTabsProps {
  /** Id of the rail item; the open sub-tab is kept under `ui:section-tab:<id>` in the project. */
  id: string;
  /** Name of the strip for a screen reader. */
  label: string;
  children: React.ReactNode;
}

export function SectionTabs({ id, label, children }: SectionTabsProps) {
  const tabs = React.Children.toArray(children)
    .filter((c): c is React.ReactElement<SectionTabProps> => React.isValidElement(c) && c.type === SectionTab)
    .map((c) => c.props);
  const [saved, setSaved] = usePersistedState<string>(`ui:section-tab:${id}`, '');
  // A saved tab that is not there (renamed, or not offered by the present settings) shows the first one.
  const active = tabs.find((t) => t.id === saved)?.id ?? tabs[0]?.id ?? '';

  const body = useRef<HTMLDivElement>(null);
  const [marks, setMarks] = useState<Record<string, Mark>>({});
  const scan = useCallback(() => {
    const found: Record<string, Mark> = {};
    for (const panel of Array.from(body.current?.children ?? [])) {
      const mark = markOf(panel);
      if (mark) found[(panel as HTMLElement).dataset.sectionTabId ?? ''] = mark;
    }
    setMarks((old) => (JSON.stringify(old) === JSON.stringify(found) ? old : found));
  }, []);
  useEffect(scan);
  useEffect(() => {
    const el = body.current;
    if (!el) return undefined;
    const reveal = (e: Event) => {
      const panel = e.target as HTMLElement;
      if (panel.parentElement === el && panel.dataset.sectionTabId) setSaved(panel.dataset.sectionTabId);
    };
    // What a group draws from a state of its own changes without a render of this part.
    const watch = new MutationObserver(scan);
    watch.observe(el, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['placeholder', 'value', 'disabled', 'aria-required'] });
    el.addEventListener('input', scan);
    el.addEventListener('change', scan);
    el.addEventListener(REVEAL_EVENT, reveal);
    return () => {
      watch.disconnect();
      el.removeEventListener('input', scan);
      el.removeEventListener('change', scan);
      el.removeEventListener(REVEAL_EVENT, reveal);
    };
  }, [scan, setSaved]);

  const mark = (tab: SectionTabProps): Mark | null => {
    const own = marks[tab.id];
    if (own?.kind === 'error' || !tab.problem) return own ?? null;
    return { kind: 'warn', text: tab.problem };
  };

  return (
    <>
      {tabs.length > 1 && (
        <TopTab
          className="section-tabs"
          ariaLabel={label}
          active={active}
          onChange={setSaved}
          items={tabs.map((t) => { const m = mark(t); return { id: t.id, label: t.label, modifier: m ? `subnav-btn--${m.kind}` : undefined }; })}
          renderExtra={(item) => {
            const m = mark(tabs.find((t) => t.id === item.id)!);
            return m && <span className="section-tab-mark" role="img" aria-label={m.text} title={m.text}>!</span>;
          }}
        />
      )}
      <div className="section-tab-body" ref={body}>
        {tabs.map((t) => (
          <div key={t.id} className="section-tab" role="group" aria-label={t.label} data-section-tab-id={t.id} data-section-tab={`${id}.${t.id}`} hidden={t.id !== active}>
            {t.children}
          </div>
        ))}
      </div>
    </>
  );
}
