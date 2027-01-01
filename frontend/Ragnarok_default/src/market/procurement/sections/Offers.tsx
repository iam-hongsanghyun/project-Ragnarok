/** Offers: a list, and the open one in three groups. Only the fields that its kind and structure use are shown. */
import React from 'react';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { freeName, offerFields, offerYearFields, setOffer, SHEETS, showsYears, SITE_OF, STRUCTURES, yearsOf } from '../logic/tables';
import { useTable, type TableProps } from '../useTable';
import { OldForm } from './OldForm';
import { Fields, Header, ModelledYears, NameList, SaveBar, Suggestions } from './Parts';

export function OffersSection(props: TableProps) {
  const table = useTable('offers', props);
  const { draft, change } = table;
  const [at, setAt] = usePersistedState<number>('ui:procurement:offer', 0);
  const open = Math.min(Math.max(at, 0), draft.length - 1);
  const row = draft[open];
  const set = (key: string, value: string) => change(draft.map((r, i) => (i === open ? setOffer(r, key, value) : r)));
  const sites = (props.model[SHEETS.sites] ?? []).map((r) => String(r.site ?? ''));
  const fields = row && offerFields(row);
  const siteField = { ...SITE_OF, blank: sites.length > 1 ? 'needed' : SITE_OF.blank, options: sites.map((s): [string, string] => [s, s]) };
  return (
    <section className="constraints-workspace-section" data-tour="procurement-offers">
      <Header title="Offers">
        Contracts for power or gas that the buyer could sign, or has signed. The run takes those that make the run cheapest, each between its least and its most power.
      </Header>
      <OldForm {...props} />
      <NameList
        label="Offer" names={draft.map((r) => r.offer ?? '')} added={table.added} open={open} onOpen={setAt}
        onAdd={() => { change([...draft, { offer: freeName('Offer', table.names) }]); setAt(draft.length); }}
        onRemove={() => { change(draft.filter((_, i) => i !== open)); setAt(Math.max(open - 1, 0)); }}
      />
      {!row && <p className="sg-setting-hint">No offers. The site then buys under its tariff or uses its own equipment.</p>}
      {row && fields && (
        <SectionTabs id="procurementOffers" label={`Offer ${row.offer ?? ''}`}>
          <SectionTab id="basics" label="Basics">
            <Fields row={row} base={table.base?.of[open]} onChange={set} fields={[{ key: 'offer', label: 'Name', blank: 'needed' }, ...fields.basics, ...(sites.length > 1 || row.site ? [siteField] : [])]} />
          </SectionTab>
          <SectionTab id="price" label="Price">
            <Fields row={row} base={table.base?.of[open]} onChange={set} fields={row.kind === 'certificate' ? fields.price : [{ key: 'structure', label: 'Structure', blank: 'needed', options: STRUCTURES }, ...fields.price]} />
          </SectionTab>
          <SectionTab id="volume" label="Volume">
            <Fields row={row} base={table.base?.of[open]} onChange={set} fields={fields.volume} />
          </SectionTab>
          {showsYears(props.pathwayConfig, draft) && (
            <SectionTab id="years" label="Years and term">
              <ModelledYears years={yearsOf(props.pathwayConfig)} />
              <Fields row={row} base={table.base?.of[open]} onChange={set} fields={offerYearFields(row)} />
            </SectionTab>
          )}
        </SectionTabs>
      )}
      <Suggestions model={props.model} series={table.stored?.series ?? []} groups={draft.map((r) => r.choose_one ?? '')} />
      <SaveBar table={table} about={SHEETS.offers} />
    </section>
  );
}
